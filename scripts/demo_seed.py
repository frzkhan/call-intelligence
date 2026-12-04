# ruff: noqa: E501  (conversation scripts are long string literals)
"""Fill an EMPTY, separate data folder with realistic demo data: calls, transcripts, analyses, QA, flags, people.

For screenshots, design work and sales demos. Never runs against the real database:

    CALLINTEL_DATA_DIR=/path/to/demo-data .venv/bin/python scripts/demo_seed.py
    CALLINTEL_DATA_DIR=/path/to/demo-data .venv/bin/python -m callintel serve

Demo sign-ins (demo data only): demo.admin / demo.manager / ayesha, all with the password `demo-password`.
Audio is synthesised (speech-shaped noise), one file per conversation script, so the player and waveform work.
"""
from __future__ import annotations

import hashlib
import math
import os
import random
import struct
import sys
import wave
from datetime import datetime, timedelta
from pathlib import Path

if not os.environ.get("CALLINTEL_DATA_DIR"):
    sys.exit("Set CALLINTEL_DATA_DIR to a separate, empty folder. This script never touches the real database.")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from callintel import config, migrate  # noqa: E402

if config.DATA_DIR.resolve() == (config.ROOT / "data").resolve():
    sys.exit("CALLINTEL_DATA_DIR points at the real data folder. Use a separate folder for demo data.")
config.DATA_DIR.mkdir(parents=True, exist_ok=True)
migrate.upgrade()

from sqlalchemy import func, select  # noqa: E402

from callintel import auth, cases, moments, scorecards, settings  # noqa: E402
from callintel import models as m  # noqa: E402
from callintel.db import SessionLocal  # noqa: E402
from callintel.pipeline import analyze  # noqa: E402
from callintel.scorecards import ScorecardIn  # noqa: E402
from callintel.worker import _refresh_flags  # noqa: E402

PASSWORD = "demo-password"
RNG = random.Random(7)
NOW = datetime(2026, 12, 4, 17, 0)
DAYS = 70

TEAMS = {
    "Support": [("Ayesha Khan", 0.93), ("Hamza Raza", 0.78), ("Zainab Ali", 0.86)],
    "Retention": [("Bilal Ahmed", 0.88), ("Mariam Siddiqui", 0.71)],
    "Sales": [("Sana Iqbal", 0.9), ("Usman Tariq", 0.66), ("Fahad Malik", 0.82)],
}

A, C = "agent", "customer"

# Each script: the conversation, the analysis the local model would return (1-based evidence lines,
# as the model sees them), and which team handles it.
SCRIPTS: list[dict] = [
    {
        "key": "double_charge", "teams": ["Support"], "direction": "inbound",
        "lines": [
            (A, "Thank you for calling Nexa Telecom, this is {agent}. How can I help you today?"),
            (C, "Hi, I've been charged twice for my monthly package this month. Two deductions of 1,499 on the same day."),
            (A, "I'm sorry about that. Can I have the number on the account so I can check the billing history?"),
            (C, "Yes, it's 0300 1234567."),
            (A, "Thank you. I can see two charges on the 2nd of December. The second one is a duplicate."),
            (C, "So will I get it back? I need that balance for the rest of the month."),
            (A, "Yes. I've raised a refund for 1,499. It will be back in your balance within 48 hours."),
            (C, "Okay. Will I get a message when it's done?"),
            (A, "You'll get an SMS as soon as the refund is processed. Your reference number is RF-20931."),
            (C, "Great, thank you for sorting it out quickly."),
            (A, "You're welcome. Is there anything else I can help with today?"),
            (C, "No, that's all."),
            (A, "Thank you for calling Nexa Telecom. Have a good day."),
        ],
        "analysis": {
            "summary": "Customer was charged twice for the monthly package. Agent confirmed the duplicate charge, raised a refund of Rs 1,499 and gave reference RF-20931.",
            "customer_intent": {"value": "Get the duplicate package charge refunded", "basis": "explicit", "evidence_lines": [2, 6]},
            "reason_for_contact": {"value": "Charged twice for the monthly package", "basis": "explicit", "evidence_lines": [2]},
            "questions": [{"text": "Will the duplicate charge be refunded?", "asked_by": "SPEAKER_01", "answered": "yes", "evidence_lines": [6, 7]},
                          {"text": "Will there be a confirmation message?", "asked_by": "SPEAKER_01", "answered": "yes", "evidence_lines": [8, 9]}],
            "objections": [], "unresolved_issues": [], "resolution_status": "resolved",
            "products": [{"name": "Monthly bundle", "evidence_lines": [2]}],
            "complaints": [{"text": "Charged twice for the monthly package", "product": "Monthly bundle", "evidence_lines": [2]}],
            "unmet_requests": [], "cancellation": {"wants_to_cancel": "no", "reason": "", "evidence_lines": []},
            "call_category": {"value": "billing", "evidence_lines": [2]},
            "sentiment": {"customer": "positive", "agent": "positive", "evidence_lines": [10]},
            "next_steps": [{"text": "Refund of Rs 1,499 processed within 48 hours; SMS confirmation", "evidence_lines": [7, 9]}],
            "commitments": [{"text": "Refund back in balance within 48 hours", "evidence_lines": [7]}],
            "escalation": {"needed": "no", "reason": "", "evidence_lines": []},
        },
    },
    {
        "key": "night_speed", "teams": ["Support"], "direction": "inbound",
        "lines": [
            (A, "Assalam o alaikum, Nexa Telecom se {agent} baat kar rahi hoon. Main aap ki kya madad kar sakti hoon?"),
            (C, "Walaikum assalam. Mera internet raat ko bohat slow ho jata hai, har roz nau baje ke baad."),
            (A, "Main maazrat chahti hoon. Aap kis area se baat kar rahe hain?"),
            (C, "Gulberg, Lahore. Teen hafte se yehi masla hai, aur main pehle bhi do dafa call kar chuka hoon."),
            (A, "Main check karti hoon. Aap ke area ki tower par raat ko load zyada hai, network team ko pata hai."),
            (C, "Yeh to har dafa yehi kehte hain. Main poore paise de raha hoon aur speed nahi mil rahi. This is really frustrating."),
            (A, "Main samajh sakti hoon. Main aap ki complaint escalate kar rahi hoon aur technician visit bhi book kar deti hoon."),
            (C, "Technician kab aayega?"),
            (A, "Kal dopehar do se chaar baje ke darmiyan. Complaint number TC-55812 hai."),
            (C, "Theek hai, lekin agar phir bhi theek na hua to main connection band karwa doon ga."),
            (A, "Main poori koshish karoon gi ke masla hal ho. Kya main aur kuch madad kar sakti hoon?"),
            (C, "Nahi, bas yeh theek karwa dein."),
        ],
        "analysis": {
            "summary": "Customer in Gulberg, Lahore has had slow internet after 9pm for three weeks and has called twice before. Agent escalated the complaint and booked a technician visit for tomorrow 2–4pm (TC-55812). Customer threatened to cancel if not fixed.",
            "customer_intent": {"value": "Get night-time internet speed fixed", "basis": "explicit", "evidence_lines": [2]},
            "reason_for_contact": {"value": "Internet very slow at night", "basis": "explicit", "evidence_lines": [2, 4]},
            "questions": [{"text": "When will the technician come?", "asked_by": "SPEAKER_01", "answered": "yes", "evidence_lines": [8, 9]}],
            "objections": [], "unresolved_issues": [{"text": "Night-time speed still slow; depends on technician visit", "evidence_lines": [5, 9]}],
            "resolution_status": "partially_resolved",
            "products": [{"name": "4G data", "evidence_lines": [2]}],
            "complaints": [{"text": "Internet very slow at night for three weeks", "product": "4G data", "evidence_lines": [2, 4]},
                           {"text": "Repeated calls without a fix", "product": "4G data", "evidence_lines": [4, 6]}],
            "unmet_requests": [], "cancellation": {"wants_to_cancel": "unknown", "reason": "", "evidence_lines": [10]},
            "call_category": {"value": "technical", "evidence_lines": [2]},
            "sentiment": {"customer": "frustrated", "agent": "positive", "evidence_lines": [6, 10]},
            "next_steps": [{"text": "Technician visit tomorrow 2–4pm", "evidence_lines": [9]}],
            "commitments": [{"text": "Complaint escalated to the network team", "evidence_lines": [7]}],
            "escalation": {"needed": "yes", "reason": "Repeat complaint; customer threatening to cancel", "evidence_lines": [4, 10]},
        },
    },
    {
        "key": "cancel_competitor", "teams": ["Retention"], "direction": "inbound",
        "lines": [
            (A, "Thank you for calling Nexa Telecom, my name is {agent}. How may I help you?"),
            (C, "I want to cancel my connection. Another network is giving me double the data for the same price."),
            (A, "I'm sorry to hear you want to leave. May I ask how long you've been with us?"),
            (C, "Almost four years. But the package is too expensive now."),
            (A, "I understand. Since you're a long-standing customer, I can offer you 20 GB extra each month at no extra cost for six months."),
            (C, "That's still more expensive than what they're offering."),
            (A, "I can also take 200 rupees off the monthly fee for the same period. That brings it below their price."),
            (C, "Hmm. And I won't be locked into a contract?"),
            (A, "No contract. You can cancel any time, and the discount stays for six months."),
            (C, "Okay, fine. I'll stay for now. Please apply it."),
            (A, "Done. You'll see the extra data and the new price from your next cycle. Thank you for staying with us."),
        ],
        "analysis": {
            "summary": "Long-standing customer wanted to cancel because a competitor offers more data for the same price. Agent offered 20 GB extra data and Rs 200 off for six months with no contract; customer agreed to stay.",
            "customer_intent": {"value": "Cancel the connection and move to a competitor", "basis": "explicit", "evidence_lines": [2]},
            "reason_for_contact": {"value": "Wants to cancel: competitor offers more data for less", "basis": "explicit", "evidence_lines": [2, 4]},
            "questions": [{"text": "Will there be a contract lock-in?", "asked_by": "SPEAKER_01", "answered": "yes", "evidence_lines": [8, 9]}],
            "objections": [{"text": "Package is too expensive", "raised_by": "SPEAKER_01", "handled": "yes", "evidence_lines": [4, 5]},
                           {"text": "Competitor offers more data for less", "raised_by": "SPEAKER_01", "handled": "yes", "evidence_lines": [6, 7]},
                           {"text": "Worried about being locked in", "raised_by": "SPEAKER_01", "handled": "yes", "evidence_lines": [8, 9]}],
            "unresolved_issues": [], "resolution_status": "resolved",
            "products": [{"name": "Monthly bundle", "evidence_lines": [4]}],
            "complaints": [{"text": "Package too expensive compared to competitors", "product": "Monthly bundle", "evidence_lines": [4]}],
            "unmet_requests": [], "cancellation": {"wants_to_cancel": "yes", "reason": "Competitor offers more data for less", "evidence_lines": [2]},
            "call_category": {"value": "cancellation", "evidence_lines": [2]},
            "sentiment": {"customer": "neutral", "agent": "positive", "evidence_lines": [10]},
            "next_steps": [{"text": "Extra 20 GB and Rs 200 discount applied from next cycle for six months", "evidence_lines": [11]}],
            "commitments": [{"text": "Discount for six months, cancel any time", "evidence_lines": [9]}],
            "escalation": {"needed": "no", "reason": "", "evidence_lines": []},
        },
    },
    {
        "key": "sim_activation", "teams": ["Support"], "direction": "inbound",
        "lines": [
            (A, "السلام علیکم، نیکسا ٹیلی کام، میں {agent} بات کر رہی ہوں۔"),
            (C, "وعلیکم السلام۔ میں نے دو دن پہلے نئی سم لی تھی لیکن ابھی تک ایکٹیو نہیں ہوئی۔"),
            (A, "معذرت چاہتی ہوں۔ کیا آپ مجھے سم کا نمبر بتا سکتے ہیں؟"),
            (C, "جی، نمبر ہے 0312 7654321۔"),
            (A, "شکریہ۔ آپ کی بائیومیٹرک تصدیق مکمل نہیں ہوئی تھی، اس لیے سم بند ہے۔"),
            (C, "تو اب مجھے کیا کرنا ہوگا؟"),
            (A, "میں نے تصدیق دوبارہ بھیج دی ہے۔ پندرہ منٹ میں سم ایکٹیو ہو جائے گی۔"),
            (C, "ٹھیک ہے، بہت شکریہ۔"),
            (A, "کوئی اور مدد چاہیے تو ضرور بتائیں۔ اللہ حافظ۔"),
        ],
        "analysis": {
            "summary": "نئی سم دو دن سے ایکٹیو نہیں ہوئی تھی کیونکہ بائیومیٹرک تصدیق مکمل نہیں تھی۔ ایجنٹ نے تصدیق دوبارہ بھیجی؛ سم پندرہ منٹ میں ایکٹیو ہو جائے گی۔",
            "customer_intent": {"value": "نئی سم ایکٹیو کروانا", "basis": "explicit", "evidence_lines": [2]},
            "reason_for_contact": {"value": "نئی سم ایکٹیو نہیں ہوئی", "basis": "explicit", "evidence_lines": [2]},
            "questions": [{"text": "اب کیا کرنا ہوگا؟", "asked_by": "SPEAKER_01", "answered": "yes", "evidence_lines": [6, 7]}],
            "objections": [], "unresolved_issues": [], "resolution_status": "resolved",
            "products": [{"name": "SIM replacement", "evidence_lines": [2]}],
            "complaints": [{"text": "نئی سم دو دن سے ایکٹیو نہیں", "product": "SIM replacement", "evidence_lines": [2]}],
            "unmet_requests": [], "cancellation": {"wants_to_cancel": "no", "reason": "", "evidence_lines": []},
            "call_category": {"value": "support", "evidence_lines": [2]},
            "sentiment": {"customer": "positive", "agent": "positive", "evidence_lines": [8]},
            "next_steps": [{"text": "سم پندرہ منٹ میں ایکٹیو ہو جائے گی", "evidence_lines": [7]}],
            "commitments": [], "escalation": {"needed": "no", "reason": "", "evidence_lines": []},
        },
        "language": "ur",
    },
    {
        "key": "fiber_sale", "teams": ["Sales"], "direction": "outbound",
        "lines": [
            (A, "Good afternoon, this is {agent} from Nexa Telecom. Am I speaking with Mr. Saleem?"),
            (C, "Yes, speaking."),
            (A, "We've just launched fibre in your area, DHA Phase 6. Do you mind if I ask how you use the internet at home?"),
            (C, "We're five people, lots of streaming, and I work from home two days a week."),
            (A, "Then our 50 Mbps fibre plan would suit you. It's 4,999 a month and includes free installation."),
            (C, "That's more than I pay now. And I don't want to be stuck in a two-year contract."),
            (A, "I understand. There's a 12-month option at the same price, and the first month is free, so you can try it."),
            (C, "What if the speed isn't as advertised?"),
            (A, "If the speed drops below 40 Mbps on a speed test, you can cancel in the first month without any charge."),
            (C, "Okay, that sounds fair. Let's do it."),
            (A, "Great. I'll book installation for Saturday morning. You'll get an SMS with the technician's details."),
            (C, "Perfect, thanks."),
        ],
        "analysis": {
            "summary": "Outbound fibre offer in DHA Phase 6. Agent asked about household usage, recommended the 50 Mbps plan, handled price and contract objections with a 12-month option and a free first month; customer signed up. Installation booked for Saturday.",
            "customer_intent": {"value": "Faster home internet without a long contract", "basis": "inferred", "evidence_lines": [4, 6]},
            "reason_for_contact": {"value": "Outbound offer: fibre launched in the customer's area", "basis": "explicit", "evidence_lines": [3]},
            "questions": [{"text": "What if the speed isn't as advertised?", "asked_by": "SPEAKER_01", "answered": "yes", "evidence_lines": [8, 9]}],
            "objections": [{"text": "More expensive than the current plan", "raised_by": "SPEAKER_01", "handled": "yes", "evidence_lines": [6, 7]},
                           {"text": "Doesn't want a two-year contract", "raised_by": "SPEAKER_01", "handled": "yes", "evidence_lines": [6, 7]}],
            "unresolved_issues": [], "resolution_status": "resolved",
            "products": [{"name": "Fibre 50 Mbps", "evidence_lines": [5]}],
            "complaints": [], "unmet_requests": [], "cancellation": {"wants_to_cancel": "no", "reason": "", "evidence_lines": []},
            "call_category": {"value": "sales", "evidence_lines": [3, 5]},
            "sentiment": {"customer": "positive", "agent": "positive", "evidence_lines": [10]},
            "next_steps": [{"text": "Fibre installation Saturday morning; SMS with technician details", "evidence_lines": [11]}],
            "commitments": [{"text": "Cancel free in the first month if speed is below 40 Mbps", "evidence_lines": [9]}],
            "escalation": {"needed": "no", "reason": "", "evidence_lines": []},
        },
    },
    {
        "key": "supervisor", "teams": ["Support", "Retention"], "direction": "inbound",
        "lines": [
            (A, "Nexa Telecom, {agent} speaking. How can I help?"),
            (C, "This is the fourth time I'm calling. My calls keep dropping at home and nobody has fixed it."),
            (A, "I'm sorry. Let me look at your previous complaints."),
            (C, "I don't want you to look. I want to speak to your manager right now."),
            (A, "I understand you're upset. I can see a network ticket from last week that's still open."),
            (C, "Still open! I've been paying for a service that doesn't work. This is unacceptable."),
            (A, "I'll transfer you to my supervisor and mark the ticket as urgent."),
            (C, "Fine. And I want compensation for this month."),
            (A, "I'll note that request for my supervisor. Please hold while I transfer you."),
        ],
        "analysis": {
            "summary": "Customer's fourth call about calls dropping at home; a network ticket from last week is still open. Customer demanded a manager and compensation. Agent marked the ticket urgent and transferred to a supervisor.",
            "customer_intent": {"value": "Get the call-drop problem fixed and be compensated", "basis": "explicit", "evidence_lines": [2, 8]},
            "reason_for_contact": {"value": "Calls drop repeatedly at home", "basis": "explicit", "evidence_lines": [2]},
            "questions": [], "objections": [],
            "unresolved_issues": [{"text": "Call drops at home; network ticket still open", "evidence_lines": [2, 5]},
                                  {"text": "Compensation request not decided", "evidence_lines": [8, 9]}],
            "resolution_status": "unresolved",
            "products": [{"name": "Voice calls", "evidence_lines": [2]}],
            "complaints": [{"text": "Calls keep dropping at home after four calls", "product": "Voice calls", "evidence_lines": [2, 6]}],
            "unmet_requests": [{"text": "Compensation for this month", "evidence_lines": [8]}],
            "cancellation": {"wants_to_cancel": "no", "reason": "", "evidence_lines": []},
            "call_category": {"value": "complaint", "evidence_lines": [2]},
            "sentiment": {"customer": "frustrated", "agent": "neutral", "evidence_lines": [4, 6]},
            "next_steps": [{"text": "Transferred to supervisor; ticket marked urgent", "evidence_lines": [7]}],
            "commitments": [], "escalation": {"needed": "yes", "reason": "Customer asked for a manager", "evidence_lines": [4]},
        },
    },
    {
        "key": "roaming", "teams": ["Support", "Sales"], "direction": "inbound",
        "lines": [
            (A, "Hello, Nexa Telecom, this is {agent}. How can I help you?"),
            (C, "Hi, I'm travelling to Dubai next week. Will my number work there?"),
            (A, "Yes. You can activate the UAE roaming bundle: 5 GB data and 60 minutes for 3,500 rupees, valid for seven days."),
            (C, "Achha, and incoming calls bhi free hon gi?"),
            (A, "Incoming calls are included in the 60 minutes. Main abhi activate kar doon?"),
            (C, "Haan, please kar dein. Travel date 12 December hai."),
            (A, "Done. It will start automatically when you connect to a network in the UAE on the 12th."),
            (C, "Perfect, thank you so much."),
            (A, "Have a safe trip!"),
        ],
        "analysis": {
            "summary": "Customer travelling to Dubai asked about roaming. Agent explained the UAE bundle (5 GB, 60 minutes, Rs 3,500 for 7 days) and activated it from 12 December.",
            "customer_intent": {"value": "Use their number while in Dubai", "basis": "explicit", "evidence_lines": [2]},
            "reason_for_contact": {"value": "Roaming for a trip to the UAE", "basis": "explicit", "evidence_lines": [2]},
            "questions": [{"text": "Will the number work in Dubai?", "asked_by": "SPEAKER_01", "answered": "yes", "evidence_lines": [2, 3]},
                          {"text": "Are incoming calls free?", "asked_by": "SPEAKER_01", "answered": "yes", "evidence_lines": [4, 5]}],
            "objections": [], "unresolved_issues": [], "resolution_status": "resolved",
            "products": [{"name": "UAE roaming bundle", "evidence_lines": [3]}],
            "complaints": [], "unmet_requests": [], "cancellation": {"wants_to_cancel": "no", "reason": "", "evidence_lines": []},
            "call_category": {"value": "information", "evidence_lines": [2]},
            "sentiment": {"customer": "positive", "agent": "positive", "evidence_lines": [8]},
            "next_steps": [{"text": "Roaming bundle starts on 12 December in the UAE", "evidence_lines": [7]}],
            "commitments": [], "escalation": {"needed": "no", "reason": "", "evidence_lines": []},
        },
    },
    {
        "key": "family_plan_sale", "teams": ["Sales"], "direction": "outbound",
        "lines": [
            (A, "Hello, I'm calling from Nexa Telecom about your postpaid plan."),
            (C, "Yes?"),
            (A, "We have a new 30 GB package. It's 2,499 a month. Should I switch you?"),
            (C, "What I really want is a family plan for my three numbers. Do you have that?"),
            (A, "We don't have a family plan right now, sorry."),
            (C, "Then I'm not interested. The other company has one."),
            (A, "The 30 GB package is a very good deal though."),
            (C, "No thanks. Bye."),
        ],
        "analysis": {
            "summary": "Outbound upsell of a 30 GB package. Customer wanted a family plan for three numbers, which isn't offered, and declined. Agent did not ask about needs first or offer an alternative.",
            "customer_intent": {"value": "A family plan for three numbers", "basis": "explicit", "evidence_lines": [4]},
            "reason_for_contact": {"value": "Outbound offer: 30 GB postpaid package", "basis": "explicit", "evidence_lines": [3]},
            "questions": [{"text": "Is there a family plan?", "asked_by": "SPEAKER_01", "answered": "yes", "evidence_lines": [4, 5]}],
            "objections": [{"text": "Competitor has a family plan", "raised_by": "SPEAKER_01", "handled": "no", "evidence_lines": [6, 7]}],
            "unresolved_issues": [], "resolution_status": "unresolved",
            "products": [{"name": "30 GB postpaid package", "evidence_lines": [3]}],
            "complaints": [], "unmet_requests": [{"text": "Family plan for three numbers", "evidence_lines": [4, 5]}],
            "cancellation": {"wants_to_cancel": "no", "reason": "", "evidence_lines": []},
            "call_category": {"value": "sales", "evidence_lines": [3]},
            "sentiment": {"customer": "negative", "agent": "neutral", "evidence_lines": [6, 8]},
            "next_steps": [], "commitments": [], "escalation": {"needed": "no", "reason": "", "evidence_lines": []},
        },
    },
    {
        "key": "moving_abroad", "teams": ["Retention"], "direction": "inbound",
        "lines": [
            (A, "Assalam o alaikum, Nexa Telecom, main {agent}. Kya madad kar sakta hoon?"),
            (C, "Mujhe apna connection cancel karwana hai. Main next month Canada shift ho raha hoon."),
            (A, "Bohat mubarak ho. Kya aap number band karne ke bajaye low-cost plan par rakhna chahen ge, taake OTPs milte rahen?"),
            (C, "Achha, yeh option hai? Kitne ka hai?"),
            (A, "Sirf 150 rupay mahina. Number active rahe ga aur bank ke messages milte rahen ge."),
            (C, "Yeh to acha hai. Theek hai, isi par shift kar dein."),
            (A, "Ho gaya. Agle bill se aap ka plan 150 wala ho jaye ga. Aur kuch?"),
            (C, "Nahi, shukriya."),
        ],
        "analysis": {
            "summary": "Customer moving to Canada wanted to cancel. Agent offered a Rs 150/month keep-number plan so OTPs keep arriving; customer switched instead of cancelling.",
            "customer_intent": {"value": "Cancel because they are moving abroad", "basis": "explicit", "evidence_lines": [2]},
            "reason_for_contact": {"value": "Moving abroad", "basis": "explicit", "evidence_lines": [2]},
            "questions": [{"text": "How much is the low-cost plan?", "asked_by": "SPEAKER_01", "answered": "yes", "evidence_lines": [4, 5]}],
            "objections": [], "unresolved_issues": [], "resolution_status": "resolved",
            "products": [{"name": "Keep-number plan", "evidence_lines": [3, 5]}],
            "complaints": [], "unmet_requests": [],
            "cancellation": {"wants_to_cancel": "yes", "reason": "Moving abroad", "evidence_lines": [2]},
            "call_category": {"value": "cancellation", "evidence_lines": [2]},
            "sentiment": {"customer": "positive", "agent": "positive", "evidence_lines": [6]},
            "next_steps": [{"text": "Plan changes to Rs 150 keep-number plan from next bill", "evidence_lines": [7]}],
            "commitments": [], "escalation": {"needed": "no", "reason": "", "evidence_lines": []},
        },
    },
    {
        "key": "unknown_deduction", "teams": ["Support", "Retention"], "direction": "inbound",
        "lines": [
            (A, "Thank you for calling Nexa Telecom. You're speaking with {agent}."),
            (C, "Fifty rupees were deducted from my balance yesterday and I didn't use anything."),
            (A, "Let me check. I can see a subscription to a cricket score service started two days ago."),
            (C, "I never subscribed to that. I don't even know what it is."),
            (A, "I'll unsubscribe it now. Unfortunately I can't refund charges from value-added services on this call."),
            (C, "Why not? I didn't ask for it."),
            (A, "You can submit a refund request on the app; it usually takes five to seven working days."),
            (C, "This happens every few months. It's really annoying."),
            (A, "I've also blocked all value-added services on your number so it won't happen again."),
            (C, "Okay. At least that."),
        ],
        "analysis": {
            "summary": "Customer had Rs 50 deducted for a cricket score service they never subscribed to. Agent unsubscribed and blocked value-added services but could not refund on the call; customer must request the refund in the app.",
            "customer_intent": {"value": "Get the unknown deduction reversed", "basis": "explicit", "evidence_lines": [2, 6]},
            "reason_for_contact": {"value": "Unknown deduction of Rs 50 from balance", "basis": "explicit", "evidence_lines": [2]},
            "questions": [{"text": "Why can't it be refunded now?", "asked_by": "SPEAKER_01", "answered": "partly", "evidence_lines": [6, 7]}],
            "objections": [], "unresolved_issues": [{"text": "Rs 50 refund not given on the call", "evidence_lines": [5, 7]}],
            "resolution_status": "partially_resolved",
            "products": [{"name": "Value-added services", "evidence_lines": [3]}],
            "complaints": [{"text": "Unknown deduction of Rs 50 from balance", "product": "Value-added services", "evidence_lines": [2, 4]},
                           {"text": "Unwanted subscriptions keep happening", "product": "Value-added services", "evidence_lines": [8]}],
            "unmet_requests": [{"text": "Refund on the call", "evidence_lines": [5, 6]}],
            "cancellation": {"wants_to_cancel": "no", "reason": "", "evidence_lines": []},
            "call_category": {"value": "billing", "evidence_lines": [2]},
            "sentiment": {"customer": "negative", "agent": "neutral", "evidence_lines": [8]},
            "next_steps": [{"text": "Customer to request the refund in the app (5–7 working days)", "evidence_lines": [7]}],
            "commitments": [{"text": "Value-added services blocked on the number", "evidence_lines": [9]}],
            "escalation": {"needed": "no", "reason": "", "evidence_lines": []},
        },
    },
]

# What a reviewer would read for each criterion outcome.
EXPLAIN = {
    "pass": "Agent met this criterion; see the cited lines.",
    "partial": "Agent partly met this criterion: the intent was there but a step was missed.",
    "fail": "Agent did not meet this criterion in this call.",
    "not_applicable": "Not applicable: nothing in the call called for it.",
}
SPECIFIC = {
    ("fail", "greeting"): "Agent started without greeting the customer or giving their name or the company.",
    ("fail", "requirements"): "Agent pitched the package without asking what the customer needed.",
    ("fail", "objections"): "Customer said a competitor has a family plan; the agent repeated the offer instead of addressing it.",
    ("fail", "closing"): "The call ended without a next step or a polite close.",
    ("partial", "closing"): "Agent confirmed the outcome but didn't check if anything else was needed.",
    ("fail", "empathy"): "Agent did not acknowledge the customer's frustration before moving on.",
    ("partial", "verification"): "Agent greeted the customer but did not confirm the account holder.",
    ("fail", "resolved"): "Customer left without a fix or a clear next step.",
}
NOTES = [
    "Good save on the retention offer. Use this one in the next team huddle.",
    "Check with billing whether duplicate charges are a known issue this month.",
    "Customer called back the next day; technician didn't show up.",
    "Agent handled a difficult customer calmly. Share with new joiners.",
]


def wav(path: Path, segments: list[tuple[float, float, str]], duration: float) -> None:
    """Speech-shaped noise per segment (syllable-rate envelope), silence between. 8 kHz, 16-bit mono."""
    sr = 8000
    n = int(duration * sr)
    buf = bytearray(n * 2)
    rnd = random.Random(path.name)
    for start, end, role in segments:
        pitch = 150 if role == A else 210
        for i in range(int(start * sr), min(int(end * sr), n)):
            t = i / sr
            env = max(0.0, math.sin(2 * math.pi * 3.7 * t)) ** 0.7 * (0.6 + 0.4 * math.sin(2 * math.pi * 0.31 * t))
            v = env * (0.55 * math.sin(2 * math.pi * pitch * t) + 0.45 * (rnd.random() * 2 - 1)) * 9000
            struct.pack_into("<h", buf, i * 2, int(v))
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(bytes(buf))


def timeline(lines: list[tuple[str, str]]) -> tuple[list[tuple[float, float]], float]:
    t, out = 1.2, []
    for _, text in lines:
        d = max(2.0, len(text.split()) * 0.42)
        out.append((t, t + d))
        t += d + 0.7
    return out, t + 1.0


def crit_key(name: str) -> str:
    n = name.lower()
    for k in ("greeting", "requirements", "objections", "closing", "empathy", "verification", "resolved"):
        if k in n or (k == "requirements" and "understood" in n) or (k == "resolved" and "resolv" in n):
            return k
    return n


def judge(script: dict, criterion: str, skill: float, rnd: random.Random) -> str:
    k = crit_key(criterion)
    key = script["key"]
    if key == "family_plan_sale" and k in ("greeting", "requirements", "objections", "closing"):
        return "fail"
    if k == "objections" and not script["analysis"]["objections"]:
        return "not_applicable"
    r = rnd.random()
    if r < skill:
        return "pass"
    return "partial" if r < skill + (1 - skill) * 0.55 else "fail"


EXTRA_MOMENTS = [
    {"name": "Cancellation request", "speaker": "customer",
     "description": "The customer asks to cancel or close their connection.",
     "phrases": ["cancel my connection", "cancel karwana", "band karwa", "want to cancel"]},
    {"name": "Customer called before", "speaker": "customer",
     "description": "The customer says this isn't their first call about the problem.",
     "phrases": ["fourth time", "pehle bhi", "do dafa call", "called before", "again and again"]},
]

# Scripts where the customer is likely to call back about the same problem.
REPEAT_PRONE = {"night_speed", "supervisor", "unknown_deduction", "double_charge", "sim_activation"}


_SEEN: dict[str, int] = {}


def customer_for(i: int, script: dict, rnd: random.Random) -> str | None:
    """Account numbers: most calls have one; lingering problems bring the same customer back a few days later."""
    if i % 8 == 5:
        return None  # not every call is linked to a customer account
    key = script["key"]
    if key in REPEAT_PRONE and rnd.random() < 0.75:
        n = _SEEN[key] = _SEEN.get(key, 0) + 1
        group = 3 if key == "supervisor" else 2  # the escalation script is the customer's third call
        return f"AC-{40000 + sorted(REPEAT_PRONE).index(key) * 1000 + n // group}"
    return f"AC-{50000 + i * 37}"


DISPUTE_REASONS = [
    "I did confirm the account holder's name at the start, it's on the second line.",
    "The customer hung up before I could summarise. I couldn't recap the resolution.",
    "I offered the retention discount, the customer refused it. It should count as handled.",
    "The greeting was there, it just overlapped with the customer speaking.",
    "I gave the reference number by SMS as the process says, not on the call.",
    "The customer interrupted the verification, I completed it later in the call.",
    "I explained the charge twice; the customer just didn't accept it.",
]


def seed_disputes_and_acks(db) -> None:
    """A few agents disagree with a score; Ayesha has read most of her scorecards."""
    ayesha = db.scalar(select(m.User).where(m.User.username == "ayesha"))
    rows = db.execute(select(m.CriterionEvaluation, m.CallEvaluation, m.Call)
                      .join(m.CallEvaluation, m.CallEvaluation.id == m.CriterionEvaluation.evaluation_id)
                      .join(m.Call, m.Call.id == m.CallEvaluation.call_id)
                      .where(m.CriterionEvaluation.status.in_(["fail", "partial"]),
                             m.CriterionEvaluation.override_status.is_(None))
                      .order_by(m.Call.imported_at.desc())).all()
    picked, seen_calls = [], set()
    for item, ev, call in rows:
        if call.id in seen_calls:
            continue
        if call.agent_ref == "Ayesha Khan" or len(picked) % 2 == 0:
            picked.append((item, ev, call))
            seen_calls.add(call.id)
        if len(picked) == 7:
            break
    plan = ["open", "open", "open", "upheld", "rejected", "open", "rejected"]
    for k, ((item, _ev, call), status) in enumerate(zip(picked, plan, strict=False)):
        raised = min(call.imported_at + timedelta(days=1, hours=2), NOW - timedelta(hours=3 + k))
        d = m.QADispute(call_id=call.id, criterion_evaluation_id=item.id, agent_ref=call.agent_ref,
                        raised_by_id=ayesha.id if call.agent_ref == "Ayesha Khan" else None,
                        raised_by="ayesha" if call.agent_ref == "Ayesha Khan" else call.agent_ref.split()[0].lower(),
                        reason=DISPUTE_REASONS[k % len(DISPUTE_REASONS)], status=status, created_at=raised)
        if status != "open":
            d.resolved_by, d.resolved_at = "demo.manager", raised + timedelta(days=1)
            if status == "upheld":
                d.resolution_note = "Checked the recording, you're right."
                item.override_status, item.override_reason = "pass", "Dispute upheld: Checked the recording, you're right."
                item.override_at = d.resolved_at
            else:
                d.resolution_note = "The recap has to happen on the call, even if it's short. Score stands."
        db.add(d)

    evs = db.scalars(select(m.CallEvaluation).join(m.Call, m.Call.id == m.CallEvaluation.call_id)
                     .where(m.Call.agent_ref == "Ayesha Khan").order_by(m.Call.imported_at)).all()
    for ev in evs:
        if ev.created_at < NOW - timedelta(days=6):
            db.add(m.EvaluationAck(evaluation_id=ev.id, user_id=ayesha.id, username="ayesha",
                                   created_at=ev.created_at + timedelta(days=2),
                                   comment="Noted, will work on the recap." if ev.id % 5 == 0 else None))
    db.flush()


def seed_sessions(db) -> None:
    """Coaching sessions built from open tasks: some held and signed off, some coming up."""
    def tasks_for(agent: str, status: str) -> list:
        return list(db.scalars(select(m.CoachingTask).where(m.CoachingTask.agent_ref == agent,
                                                            m.CoachingTask.status == status)
                               .order_by(m.CoachingTask.created_at)))

    def session(agent, title, when, status, notes, task_status, ack=None, n_tasks=3):
        s = m.CoachingSession(agent_ref=agent, title=title, scheduled_for=when, status=status, notes=notes,
                              created_by="demo.manager", created_at=when - timedelta(days=4),
                              completed_at=when if status == "completed" else None)
        db.add(s)
        db.flush()
        ts = tasks_for(agent, task_status)[:n_tasks]
        for t in ts:
            t.session_id = s.id
        call_ids = list(dict.fromkeys(t.call_id for t in ts if t.call_id))
        if not call_ids:  # nothing assigned yet: listen to their two most recent calls before the session
            call_ids = list(db.scalars(select(m.Call.id).where(m.Call.agent_ref == agent, m.Call.imported_at < when)
                                       .order_by(m.Call.imported_at.desc()).limit(2)))
        for cid in call_ids:
            db.add(m.CoachingSessionCall(session_id=s.id, call_id=cid))
        if ack:
            s.agent_ack_at, s.agent_comment = when + timedelta(days=1), ack
        return s

    session("Hamza Raza", "Recapping the resolution before closing", NOW - timedelta(days=33), "completed",
            "Went through two calls where the call ended without a recap. Practised a 2-line summary.", "done",
            ack="Helpful, I'll use the summary line.")
    session("Mariam Siddiqui", "Retention offers: when to lead with the discount", NOW - timedelta(days=40), "completed",
            "Reviewed the cancellation call. Agreed to ask about usage before offering anything.", "done",
            ack="Agreed.")
    session("Ayesha Khan", "Monthly check-in", NOW - timedelta(days=2), "completed",
            "Scores are strong. One reminder about confirming the account holder before changes.", "done", n_tasks=1)
    session("Usman Tariq", "Needs discovery on sales calls", NOW + timedelta(days=2, hours=-5), "planned",
            "Listen to the family plan call together. Focus: ask what the customer needs before pitching.", "open")
    session("Mariam Siddiqui", "Handling customers who want to leave", NOW + timedelta(days=5, hours=-3), "planned",
            None, "open")
    db.flush()


def main() -> None:
    db = SessionLocal()
    if db.scalar(select(func.count()).select_from(m.User)) or db.scalar(select(func.count()).select_from(m.Call)):
        sys.exit(f"{config.DATA_DIR} already has data. Point CALLINTEL_DATA_DIR at an empty folder.")

    pw = auth.hash_password(PASSWORD)
    db.add_all([
        m.User(username="demo.admin", display_name="Nadia Hussain", password_hash=pw, role="admin"),
        m.User(username="demo.manager", display_name="Omar Farooq", password_hash=pw, role="manager"),
        m.User(username="ayesha", display_name="Ayesha Khan", password_hash=pw, role="agent", agent_name="Ayesha Khan"),
    ])

    sales = scorecards.create(db, ScorecardIn(**{**scorecards.TEMPLATES["sales"], "target": {"teams": ["Sales"]}}))
    support = scorecards.create(db, ScorecardIn(**{**scorecards.TEMPLATES["support"],
                                                   "target": {"teams": ["Support", "Retention"]}}))
    db.flush()
    versions = {s.id: db.get(m.ScorecardVersion, s.current_version_id) for s in (sales, support)}

    for mo in [*moments.DEFAULTS, *EXTRA_MOMENTS]:
        db.add(m.Moment(name=mo["name"], description=mo["description"], phrases=mo["phrases"], speaker=mo["speaker"],
                        created_by="demo.manager", created_at=NOW - timedelta(days=DAYS + 5)))
    db.flush()

    audio_dir = config.DATA_DIR / "audio" / "demo"
    timings = {}
    for s in SCRIPTS:
        spans, dur = timeline(s["lines"])
        timings[s["key"]] = (spans, dur)
        wav(audio_dir / f"{s['key']}.wav", [(a, b, role) for (a, b), (role, _) in zip(spans, s["lines"], strict=True)], dur)

    by_team = {t: [s for s in SCRIPTS if t in s["teams"]] for t in TEAMS}
    calls = []
    n_calls = 84
    turn = dict.fromkeys(TEAMS, 0)  # rotate through each team's conversations so every one appears
    for i in range(n_calls):
        team = list(TEAMS)[i % 3] if i % 7 else "Support"
        agent, skill = TEAMS[team][(i // 3) % len(TEAMS[team])]
        # Skills improve a little over time, so trends move.
        age = (i * DAYS) // n_calls
        skill = min(0.98, skill + (DAYS - age) / DAYS * 0.06)
        script = by_team[team][(turn[team] * 5 + turn[team] // len(by_team[team])) % len(by_team[team])]
        turn[team] += 1
        rnd = random.Random(i)
        when = (NOW - timedelta(days=age)).replace(hour=9 + rnd.randint(0, 8), minute=rnd.randint(0, 59))
        spans, dur = timings[script["key"]]
        first = agent.split()[0].lower()
        fn = f"{first}-{when:%Y%m%d-%H%M}.wav"
        call = m.Call(original_filename=fn, file_size=int(dur * 16000), format="wav", codec="pcm_s16le",
                      sha256=hashlib.sha256(fn.encode() + bytes([i])).hexdigest(), duration_s=round(dur, 1),
                      sample_rate=8000, channels=1, imported_at=when, import_method="source",
                      external_call_id=f"NX-{104200 + i}", agent_ref=agent, team_ref=team,
                      direction=script["direction"], legal_hold=(i == 9), customer_ref=customer_for(i, script, rnd))
        db.add(call)
        db.flush()
        db.add(m.AudioAsset(call_id=call.id, kind="original", path=f"audio/demo/{script['key']}.wav", format="wav",
                            sample_rate=8000, channels=1, size=int(dur * 16000), created_at=when))
        tj = m.ProcessingJob(call_id=call.id, kind=m.TRANSCRIBE, status=m.COMPLETED, reason="import",
                             config={"asr": {"language": script.get("language", "auto")}}, stage_log=[],
                             result_meta={"language": script.get("language", "en")},
                             created_at=when, started_at=when, finished_at=when + timedelta(minutes=2))
        db.add(tj)
        db.flush()
        call.current_job_id = tj.id
        src = "manual" if i % 6 else "heuristic"  # a few recent calls still need a reviewer to confirm roles
        agent_spk = m.Speaker(job_id=tj.id, call_id=call.id, label="SPEAKER_00", role="agent", role_source=src,
                              display_name=agent)
        cust_spk = m.Speaker(job_id=tj.id, call_id=call.id, label="SPEAKER_01", role="customer", role_source=src)
        db.add_all([agent_spk, cust_spk])
        db.flush()
        segs = []
        for k, ((role, text), (a, b)) in enumerate(zip(script["lines"], spans, strict=True)):
            spk = agent_spk if role == A else cust_spk
            seg = m.TranscriptSegment(job_id=tj.id, call_id=call.id, idx=k, start=round(a, 2), end=round(b, 2),
                                      text=text.format(agent=agent.split()[0]), confidence=0.9 - rnd.random() * 0.15,
                                      speaker_id=spk.id, speaker_id_original=spk.id)
            db.add(seg)
            segs.append(seg)
        agent_spk.speech_seconds = sum(s.end - s.start for s in segs if s.speaker_id == agent_spk.id)
        cust_spk.speech_seconds = sum(s.end - s.start for s in segs if s.speaker_id == cust_spk.id)
        db.flush()

        aj = m.ProcessingJob(call_id=call.id, kind=m.ANALYZE, status=m.COMPLETED, reason="auto", source_job_id=tj.id,
                             config={}, stage_log=[], created_at=when, finished_at=when + timedelta(minutes=3))
        db.add(aj)
        db.flush()
        result = analyze.validate({**script["analysis"], "speaker_roles": [
            {"speaker": "SPEAKER_00", "role": "agent", "evidence_lines": [1]},
            {"speaker": "SPEAKER_01", "role": "customer", "evidence_lines": [2]}]},
            len(segs), {"SPEAKER_00", "SPEAKER_01"})
        fp = analyze.basis_fingerprint({"SPEAKER_00": "agent", "SPEAKER_01": "customer"},
                                       ["SPEAKER_00" if r == A else "SPEAKER_01" for r, _ in script["lines"]])
        db.add(m.CallAnalysis(job_id=aj.id, call_id=call.id, transcript_job_id=tj.id, model="qwen3:8b",
                              prompt_version=analyze.PROMPT_VERSION, result=result, basis=fp,
                              created_at=when + timedelta(minutes=3)))
        _refresh_flags(db, aj, call, [agent_spk, cust_spk], segs, result["resolution_status"], result)

        sc = sales if team == "Sales" else support
        version = versions[sc.id]
        ej = m.ProcessingJob(call_id=call.id, kind=m.EVALUATE, status=m.COMPLETED, reason="auto", source_job_id=tj.id,
                             scorecard_version_id=version.id, config={}, stage_log=[], created_at=when,
                             finished_at=when + timedelta(minutes=4))
        db.add(ej)
        db.flush()
        ev = m.CallEvaluation(job_id=ej.id, call_id=call.id, transcript_job_id=tj.id, scorecard_version_id=version.id,
                              model="qwen3:8b", prompt_version="3", basis=fp, created_at=when + timedelta(minutes=4))
        db.add(ev)
        db.flush()
        n = len(segs)
        for pos, c in enumerate(version.criteria):
            st = judge(script, c.name, skill, rnd)
            ev_lines = [] if st == "not_applicable" else sorted({0 if pos == 0 else min(n - 1, 1 + pos), n - 1})
            item = m.CriterionEvaluation(
                evaluation_id=ev.id, criterion_id=c.id, position=pos, weight=c.weight, status=st,
                explanation=SPECIFIC.get((st, crit_key(c.name)), EXPLAIN[st]), evidence=ev_lines,
                confidence="high" if st == "pass" else rnd.choice(["high", "medium", "medium", "low"]))
            db.add(item)
            if st == "fail" and i % 9 == 0:
                item.override_status, item.override_reason = "partial", "Agent did offer a callback; giving partial credit."
                item.override_at = when + timedelta(days=1)
            if st in ("fail", "partial") and (i % 3 == 1 or i % 5 == 2):
                db.add(m.CoachingTask(agent_ref=agent, call_id=call.id, scorecard_id=sc.id, criterion_key=c.key,
                                      criterion_name=c.name, note=f"Listen back to this call together: {c.name.lower()}.",
                                      status="done" if age > 30 else "open", created_by="demo.manager",
                                      created_at=when + timedelta(days=1),
                                      done_at=when + timedelta(days=6) if age > 30 else None))
        if i % 11 == 3:
            db.add(m.CallNote(call_id=call.id, username="demo.manager", text=NOTES[i % len(NOTES)],
                              created_at=when + timedelta(hours=5)))
        calls.append(call)
        db.flush()

    # Customers who called back about the same issue form cases, oldest call first.
    for call in sorted(calls, key=lambda c: c.imported_at):
        cases.attach(db, call)
    for case in db.scalars(select(m.Case).where(m.Case.last_call_at < NOW - timedelta(days=30))):
        cases.close(case, "demo.manager")
        case.closed_at = case.last_call_at + timedelta(days=3)

    seed_disputes_and_acks(db)
    seed_sessions(db)

    # Older flags have been worked through; recent ones are waiting.
    for f in db.scalars(select(m.CallFlag).join(m.Call).where(m.Call.imported_at < NOW - timedelta(days=21))):
        f.review_status = "confirmed" if f.severity == "high" else "dismissed"
        f.reviewed_by, f.reviewed_at = "demo.manager", NOW - timedelta(days=14)

    # Agents see masked personal details; managers see everything and can show it to others.
    pol = settings.get_policies(db)
    pol.privacy.mask_for = "agents"
    settings.put_policies(db, pol)  # commits
    print(f"Demo data ready in {config.DATA_DIR}: {len(calls)} calls, "
          f"{db.scalar(select(func.count()).select_from(m.CallFlag))} flags. Sign in as demo.admin / {PASSWORD}.")


if __name__ == "__main__":
    main()
