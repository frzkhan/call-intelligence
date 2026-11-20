from callintel import jobs
from callintel import models as m
from callintel.ingest import IngestError, ingest_file
from callintel.models import ProcessingJob


def test_ingest_creates_call_and_job(db, tone):
    r = ingest_file(db, tone(), "call one.wav", import_method="upload", meta={"agent_ref": "A7"})
    assert r.created and r.call.duration_s > 1 and r.call.agent_ref == "A7"
    assert [j.status for j in r.call.jobs] == ["queued"]
    assert r.call.jobs[0].config["asr"]["language"] == "ur"


def test_duplicate_is_detected(db, tone):
    f = tone()
    a = ingest_file(db, f, "x.wav", import_method="upload")
    b = ingest_file(db, f, "renamed.wav", import_method="upload")
    assert not b.created and b.call.id == a.call.id and "Already imported" in b.message


def test_rejects_empty_unsupported_and_fake_audio(db, tmp_path):
    empty = tmp_path / "e.wav"
    empty.write_bytes(b"")
    fake = tmp_path / "f.wav"
    fake.write_text("not audio at all")
    for path, name, msg in [(empty, "e.wav", "empty"), (fake, "f.txt", "not supported"),
                            (fake, "f.wav", "could not be read as audio")]:
        try:
            ingest_file(db, path, name, import_method="upload")
        except IngestError as e:
            assert msg in str(e)
        else:
            raise AssertionError(f"{name} should be rejected")
    assert db.query(m.Call).count() == 0


def test_claim_recover_retry_cancel(db, tone):
    call = ingest_file(db, tone(), "a.wav", import_method="upload").call
    jid = jobs.claim_next(db)
    assert jid == call.jobs[0].id and jobs.claim_next(db) is None
    job = db.get(ProcessingJob, jid)
    db.refresh(job)
    assert job.status == m.VALIDATING and job.attempts == 1

    assert jobs.recover_interrupted(db, force=True) == [jid]  # server restarted mid-job
    db.refresh(job)
    assert job.status == m.QUEUED

    jobs.request_cancel(db, job)
    db.commit()
    assert job.status == m.CANCELLED
    jobs.retry(db, job)
    db.commit()
    assert job.status == m.QUEUED and jobs.claim_next(db) == jid


def test_cannot_enqueue_twice(db, tone):
    call = ingest_file(db, tone(), "a.wav", import_method="upload").call
    try:
        jobs.enqueue(db, call, reason="reprocess")
    except jobs.JobStateError:
        pass
    else:
        raise AssertionError("second active job allowed")
