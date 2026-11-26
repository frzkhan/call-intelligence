from fastapi.testclient import TestClient

from callintel.api.app import create_app
from callintel.models import ProcessingJob, Speaker, TranscriptSegment


def test_upload_list_detail_and_corrections(db, tone):
    client = TestClient(create_app())
    with open(tone(), "rb") as f1, open(tone("b.flac", freq=600), "rb") as f2:
        r = client.post("/api/calls", files=[("files", ("a.wav", f1, "audio/wav")),
                                             ("files", ("b.flac", f2, "audio/flac"))])
    res = r.json()["results"]
    assert [x["ok"] for x in res] == [True, True]
    r = client.post("/api/calls", files=[("files", ("bad.wav", b"junk", "audio/wav"))])
    assert r.json()["results"][0]["ok"] is False

    calls = client.get("/api/calls").json()
    assert calls["total"] == 2 and calls["items"][0]["status"] == "queued"
    cid = res[0]["call_id"]

    audio = client.get(f"/api/calls/{cid}/audio", headers={"Range": "bytes=0-99"})
    assert audio.status_code == 206 and len(audio.content) == 100

    # simulate a finished job with two speakers
    job = db.query(ProcessingJob).filter_by(call_id=cid).one()
    job.status = "completed"
    a, b = Speaker(job_id=job.id, call_id=cid, label="SPEAKER_00"), Speaker(job_id=job.id, call_id=cid,
                                                                              label="SPEAKER_01")
    db.add_all([a, b])
    db.flush()
    seg = TranscriptSegment(job_id=job.id, call_id=cid, idx=0, start=0, end=1, text="سلام",
                            speaker_id=a.id, speaker_id_original=a.id)
    db.add(seg)
    job.call.current_job_id = job.id
    db.commit()

    assert client.patch(f"/api/speakers/{b.id}", json={"role": "agent"}).json()["role_source"] == "manual"
    s = client.patch(f"/api/segments/{seg.id}", json={"speaker_id": b.id}).json()
    assert s["edited"] and s["speaker_id_original"] == a.id
    d = client.get(f"/api/calls/{cid}").json()
    assert d["segments"][0]["speaker_id"] == b.id and d["speakers"][1]["role"] == "agent"
    assert client.post(f"/api/calls/{cid}/reprocess").status_code == 200
    assert client.post(f"/api/calls/{cid}/reprocess").status_code == 409


def test_call_stats_cover_all_calls_and_split_review(db, tone):
    client = TestClient(create_app())
    with open(tone(), "rb") as f1, open(tone("b.flac", freq=600), "rb") as f2:
        res = client.post("/api/calls", files=[("files", ("a.wav", f1, "audio/wav")),
                                               ("files", ("b.flac", f2, "audio/flac"))]).json()["results"]
    a_id, b_id = res[0]["call_id"], res[1]["call_id"]
    s = client.get("/api/calls/stats").json()
    assert s["total"] == 2 and s["processing"] == 2 and s["failed"] == 0 and s["roles_to_confirm"] == 0

    # a: finished with two speakers, roles still to confirm · b: failed
    ja = db.query(ProcessingJob).filter_by(call_id=a_id).one()
    ja.status = "completed"
    ja.call.current_job_id = ja.id
    db.add_all([Speaker(job_id=ja.id, call_id=a_id, label="SPEAKER_00"),
                Speaker(job_id=ja.id, call_id=a_id, label="SPEAKER_01")])
    db.query(ProcessingJob).filter_by(call_id=b_id).one().status = "failed"
    db.commit()

    s = client.get("/api/calls/stats").json()
    assert (s["processing"], s["failed"], s["roles_to_confirm"]) == (0, 1, 1)
    # stats ignore search; the list honours it and pages in SQL
    assert client.get("/api/calls", params={"q": "a.wav"}).json()["total"] == 1
    assert client.get("/api/calls/stats", params={"q": "a.wav"}).json()["total"] == 2
    page = client.get("/api/calls", params={"limit": 1, "offset": 1}).json()
    assert page["total"] == 2 and len(page["items"]) == 1
    assert client.get("/api/calls", params={"status": "failed"}).json()["items"][0]["id"] == b_id


def test_settings_roundtrip_and_validation():
    client = TestClient(create_app())
    s = client.get("/api/settings").json()
    s["diarization"]["min_speakers"], s["diarization"]["max_speakers"] = 3, 2
    assert client.put("/api/settings", json=s).status_code == 422
    s["diarization"]["min_speakers"] = 2
    assert client.put("/api/settings", json=s).json()["diarization"]["max_speakers"] == 2


def test_source_validation(tmp_path):
    client = TestClient(create_app())
    r = client.post("/api/sources", json={"type": "local_folder", "name": "x", "config": {"path": "/no/such"}})
    assert r.status_code == 400 and "not found" in r.json()["detail"]
    r = client.post("/api/sources", json={"type": "local_folder", "name": "x", "config": {"path": str(tmp_path)}})
    assert r.status_code == 201
    assert client.post(f"/api/sources/{r.json()['id']}/scan").json()["scan"]["seen"] == 0
