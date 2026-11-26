"""A synthetic set of analysed calls with known answers, for testing insights without the speech pipeline.

Rows are written straight into the database (no LLM), so the expected groups are known:
complaints fall into night-time speed / billing / SIM / call drops; objections into price / contract;
some calls want to cancel; agents A and B (and some calls without an agent) are scored on closing.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta

from callintel import models as m
from callintel import scorecards
from callintel.models import (
    Call,
    CallAnalysis,
    CallEvaluation,
    CriterionEvaluation,
    ProcessingJob,
    Speaker,
    TranscriptSegment,
)
from callintel.pipeline.analyze import PROMPT_VERSION
from callintel.scorecards import ScorecardIn

COMPLAINTS = {
    "speed": ["Internet very slow at night", "Mobile data speed drops after 9pm", "4G barely works in the evenings",
              "Browsing slow during night hours", "YouTube buffers every night", "Data slow in the evening"],
    "billing": ["Charged twice for the monthly package", "Balance deducted without any usage",
                "Unknown deduction of Rs 50 from balance", "Package fee taken but bundle not activated"],
    "sim": ["New SIM not activated after two days", "Replacement SIM shows no service", "SIM activation failed"],
    "drops": ["Calls drop after a few seconds", "Voice breaks up during calls", "Call disconnects repeatedly at home"],
}
PRODUCTS = {"speed": "4G data", "billing": "Monthly bundle", "sim": "SIM replacement", "drops": "Voice calls"}
OBJECTIONS = {"price": ["The package is too expensive", "Competitor offers more data for less",
                        "Price is higher than last month"],
              "contract": ["Doesn't want a long commitment", "Worried about being locked in for a year"]}
UNMET = ["Asked for a family plan, which isn't offered", "Wanted unlimited night data, not available",
         "Asked for 5G in Peshawar, not available yet"]
CANCEL = ["Moving to a competitor because of slow internet", "Too expensive", "Moving abroad"]


def build(db, now: datetime | None = None, n: int = 40) -> dict:
    now = now or datetime(2026, 11, 17, 12, 0)
    sc = scorecards.create(db, ScorecardIn(**scorecards.TEMPLATES["sales"]))
    db.flush()
    version = db.get(m.ScorecardVersion, sc.current_version_id)
    closing = next(c for c in version.criteria if "clos" in c.key)
    groups = list(COMPLAINTS)
    truth = {"complaint_group": {}, "cancel": [], "this_month": []}
    for i in range(n):
        imported = now - timedelta(days=(i * 47) // n)  # spread over ~47 days: two calendar months
        agent = ["agent_a", "agent_b", None, "agent_a", "agent_c"][i % 5]
        call = Call(original_filename=f"call_{i:03}.wav", file_size=1000, sha256=hashlib.sha256(str(i).encode()).hexdigest(),
                    duration_s=120.0, imported_at=imported, import_method="upload", agent_ref=agent)
        db.add(call)
        db.flush()
        job = ProcessingJob(call_id=call.id, kind=m.TRANSCRIBE, status=m.COMPLETED, config={}, stage_log=[])
        db.add(job)
        db.flush()
        call.current_job_id = job.id
        spk = Speaker(job_id=job.id, call_id=call.id, label="SPEAKER_00", role="agent", role_source="manual")
        db.add(spk)
        db.flush()
        for k in range(6):
            db.add(TranscriptSegment(job_id=job.id, call_id=call.id, idx=k, start=k * 10.0, end=k * 10.0 + 8,
                                     text=f"line {k}", speaker_id=spk.id, speaker_id_original=spk.id))
        g = groups[i % len(groups)]
        complaint = COMPLAINTS[g][i % len(COMPLAINTS[g])]
        has_complaint = i % 7 != 6
        result = {
            "summary": "s", "customer_intent": {"value": "x", "basis": "explicit", "evidence": [1]},
            "reason_for_contact": {"value": complaint, "basis": "explicit", "evidence": [1]},
            "questions": [], "speaker_roles": [], "resolution_status": "unresolved",
            "objections": ([{"text": OBJECTIONS["price"][i % 3], "evidence": [2]}] if i % 3 == 0 else
                           [{"text": OBJECTIONS["contract"][i % 2], "evidence": [2]}] if i % 5 == 1 else []),
            "unresolved_issues": [{"text": complaint, "evidence": [3]}] if i % 2 else [],
            "products": [{"name": PRODUCTS[g], "evidence": [1]}],
            "complaints": [{"text": complaint, "product": PRODUCTS[g], "evidence": [1]}] if has_complaint else [],
            "unmet_requests": [{"text": UNMET[i % 3], "evidence": [4]}] if i % 6 == 0 else [],
            "cancellation": ({"wants_to_cancel": "yes", "reason": CANCEL[i % 3], "evidence": [5]} if i % 8 == 0
                             else {"wants_to_cancel": "no", "reason": None, "evidence": []}),
            "call_category": {"value": {"speed": "technical", "drops": "technical",
                                        "billing": "billing", "sim": "support"}[g], "evidence": [1]},
            "sentiment": {"customer": "frustrated" if g == "drops" else "neutral", "agent": "neutral",
                          "evidence": [1]},
            "next_steps": [], "commitments": [],
            "escalation": {"needed": "no", "reason": None, "evidence": []},
        }
        if has_complaint:
            truth["complaint_group"][call.id] = g
        if i % 8 == 0:
            truth["cancel"].append(call.id)
        if imported >= now.replace(day=1, hour=0, minute=0, second=0, microsecond=0):
            truth["this_month"].append(call.id)
        aj = ProcessingJob(call_id=call.id, kind=m.ANALYZE, status=m.COMPLETED, source_job_id=job.id, config={},
                           stage_log=[])
        db.add(aj)
        db.flush()
        db.add(CallAnalysis(job_id=aj.id, call_id=call.id, transcript_job_id=job.id, model="synthetic",
                            prompt_version=PROMPT_VERSION.split()[0], result=result, basis="b"))
        # QA: agent_b fails closing often, agent_a mostly passes.
        ej = ProcessingJob(call_id=call.id, kind=m.EVALUATE, status=m.COMPLETED, source_job_id=job.id,
                           scorecard_version_id=version.id, config={}, stage_log=[])
        db.add(ej)
        db.flush()
        ev = CallEvaluation(job_id=ej.id, call_id=call.id, transcript_job_id=job.id, scorecard_version_id=version.id,
                            model="synthetic", prompt_version="3", basis="b")
        db.add(ev)
        db.flush()
        status = {"agent_a": "pass", "agent_b": "fail", "agent_c": "partial"}.get(agent or "", "pass")
        for pos, c in enumerate(version.criteria):
            st = status if c.id == closing.id else "pass"
            db.add(CriterionEvaluation(evaluation_id=ev.id, criterion_id=c.id, position=pos, weight=c.weight,
                                       status=st, explanation="e", evidence=[5], confidence="high"))
    db.commit()
    truth["closing_key"] = closing.key
    return truth
