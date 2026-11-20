"""Upgrading the schema must never lose data (SQLite batch mode rebuilds tables)."""
from alembic import command

from callintel import migrate
from callintel.db import Base, engine

INITIAL = "e212334ec890"
ANALYSIS = "4cfb62f5a72e"


def test_upgrade_keeps_transcripts():
    Base.metadata.drop_all(engine)
    with engine.begin() as c:
        c.exec_driver_sql("DROP TABLE IF EXISTS alembic_version")
    command.upgrade(migrate.alembic_config(), INITIAL)
    with engine.begin() as c:
        c.exec_driver_sql("INSERT INTO calls (id, original_filename, file_size, sha256, imported_at, import_method) "
                          "VALUES (1, 'a.wav', 10, 'x', '2026-01-01', 'upload')")
        c.exec_driver_sql("INSERT INTO processing_jobs (id, call_id, reason, status, stage_log, attempts, "
                          "cancel_requested, config, created_at, updated_at) "
                          "VALUES (1, 1, 'import', 'completed', '[]', 1, 0, '{}', '2026-01-01', '2026-01-01')")
        c.exec_driver_sql("UPDATE calls SET current_job_id = 1")
        c.exec_driver_sql("INSERT INTO speakers (id, job_id, call_id, label, role, role_source, updated_at) "
                          "VALUES (1, 1, 1, 'SPEAKER_00', 'agent', 'manual', '2026-01-01')")
        c.exec_driver_sql("INSERT INTO transcript_segments (job_id, call_id, idx, start, end, text, "
                          "speaker_id_original, speaker_id) VALUES (1, 1, 0, 0, 1, 'hi', 1, 1)")

    command.upgrade(migrate.alembic_config(), ANALYSIS)
    with engine.begin() as c:
        c.exec_driver_sql("INSERT INTO processing_jobs (id, call_id, kind, source_job_id, reason, status, stage_log, "
                          "attempts, cancel_requested, config, created_at, updated_at) VALUES (2, 1, 'analyze', 1, "
                          "'auto', 'completed', '[]', 1, 0, '{}', '2026-01-01', '2026-01-01')")
        c.exec_driver_sql("INSERT INTO call_analyses (job_id, call_id, transcript_job_id, model, prompt_version, result, "
                          "basis, created_at) VALUES (2, 1, 1, 'm', '1', '{}', 'b', '2026-01-01')")

    migrate.upgrade()

    with engine.connect() as c:
        assert c.exec_driver_sql("SELECT count(*) FROM call_analyses").scalar() == 1
        assert c.exec_driver_sql("SELECT source_job_id FROM processing_jobs WHERE id = 2").scalar() == 1
        assert c.exec_driver_sql("SELECT current_job_id FROM calls").scalar() == 1
        assert c.exec_driver_sql("SELECT kind FROM processing_jobs").scalar() == "transcribe"
        assert c.exec_driver_sql("SELECT role FROM speakers").scalar() == "agent"
        assert c.exec_driver_sql("SELECT count(*) FROM transcript_segments").scalar() == 1
        assert c.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
        assert c.exec_driver_sql("SELECT count(*) FROM insight_runs").scalar() == 0
