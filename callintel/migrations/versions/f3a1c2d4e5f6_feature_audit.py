"""risk flags, coaching, calibration, retention, scorecard targeting and rule criteria

Adds the review/governance tables and search index promised by the product brief, plus the
columns needed for stereo channel roles, legal hold and deterministic criteria.

Revision ID: f3a1c2d4e5f6
Revises: 9b3e51d7a2c4
Create Date: 2026-11-26 12:00:00
"""
from alembic import op
import sqlalchemy as sa


revision = "f3a1c2d4e5f6"
down_revision = "9b3e51d7a2c4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("calls", schema=None) as batch:
        batch.add_column(sa.Column("legal_hold", sa.Boolean(), nullable=False, server_default=sa.text("0")))
    with op.batch_alter_table("speakers", schema=None) as batch:
        batch.add_column(sa.Column("display_name", sa.String(length=120), nullable=True))
    with op.batch_alter_table("scorecards", schema=None) as batch:
        batch.add_column(sa.Column("target", sa.JSON(), nullable=False, server_default=sa.text("'{}'")))
    with op.batch_alter_table("scorecard_criteria", schema=None) as batch:
        batch.add_column(sa.Column("kind", sa.String(length=10), nullable=False, server_default="llm"))
        batch.add_column(sa.Column("rule", sa.JSON(), nullable=True))

    op.create_table(
        "call_flags",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("call_id", sa.Integer(), nullable=False),
        sa.Column("job_id", sa.Integer(), nullable=True),
        sa.Column("type", sa.String(length=60), nullable=False),
        sa.Column("severity", sa.String(length=10), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("confidence", sa.String(length=10), nullable=False),
        sa.Column("source", sa.String(length=10), nullable=False),
        sa.Column("review_status", sa.String(length=12), nullable=False),
        sa.Column("review_note", sa.Text(), nullable=True),
        sa.Column("reviewed_by", sa.String(length=80), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["call_id"], ["calls.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["job_id"], ["processing_jobs.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("call_flags", schema=None) as batch:
        batch.create_index(op.f("ix_call_flags_call_id"), ["call_id"], unique=False)
        batch.create_index(op.f("ix_call_flags_job_id"), ["job_id"], unique=False)
        batch.create_index(op.f("ix_call_flags_type"), ["type"], unique=False)
        batch.create_index(op.f("ix_call_flags_review_status"), ["review_status"], unique=False)

    op.create_table(
        "coaching_tasks",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("agent_ref", sa.String(length=200), nullable=False),
        sa.Column("call_id", sa.Integer(), nullable=True),
        sa.Column("scorecard_id", sa.Integer(), nullable=True),
        sa.Column("criterion_key", sa.String(length=40), nullable=True),
        sa.Column("criterion_name", sa.String(length=200), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=12), nullable=False),
        sa.Column("created_by", sa.String(length=80), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("done_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["call_id"], ["calls.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["scorecard_id"], ["scorecards.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("coaching_tasks", schema=None) as batch:
        batch.create_index(op.f("ix_coaching_tasks_agent_ref"), ["agent_ref"], unique=False)
        batch.create_index(op.f("ix_coaching_tasks_status"), ["status"], unique=False)

    op.create_table(
        "call_reviews",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("criterion_evaluation_id", sa.Integer(), nullable=False),
        sa.Column("reviewer_id", sa.Integer(), nullable=True),
        sa.Column("reviewer", sa.String(length=80), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["criterion_evaluation_id"], ["criterion_evaluations.id"],
                                name="fk_reviews_item", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["reviewer_id"], ["users.id"], name="fk_reviews_user", ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("criterion_evaluation_id", "reviewer_id"),
    )
    with op.batch_alter_table("call_reviews", schema=None) as batch:
        batch.create_index(op.f("ix_call_reviews_criterion_evaluation_id"),
                           ["criterion_evaluation_id"], unique=False)

    _fts_upgrade()


def _fts_upgrade() -> None:
    """Full-text index over transcript lines. Optional: search falls back to LIKE without FTS5."""
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        return
    try:
        bind.exec_driver_sql(
            "CREATE VIRTUAL TABLE IF NOT EXISTS segment_fts USING fts5("
            "text, content='transcript_segments', content_rowid='id', "
            "tokenize=\"unicode61 remove_diacritics 2\")")
        for name in ("segment_fts_ai", "segment_fts_ad", "segment_fts_au"):
            bind.exec_driver_sql(f"DROP TRIGGER IF EXISTS {name}")
        bind.exec_driver_sql(
            "CREATE TRIGGER segment_fts_ai AFTER INSERT ON transcript_segments BEGIN "
            "INSERT INTO segment_fts(rowid, text) VALUES (new.id, new.text); END")
        bind.exec_driver_sql(
            "CREATE TRIGGER segment_fts_ad AFTER DELETE ON transcript_segments BEGIN "
            "INSERT INTO segment_fts(segment_fts, rowid, text) VALUES ('delete', old.id, old.text); END")
        bind.exec_driver_sql(
            "CREATE TRIGGER segment_fts_au AFTER UPDATE OF text ON transcript_segments BEGIN "
            "INSERT INTO segment_fts(segment_fts, rowid, text) VALUES ('delete', old.id, old.text); "
            "INSERT INTO segment_fts(rowid, text) VALUES (new.id, new.text); END")
        bind.exec_driver_sql("INSERT INTO segment_fts(segment_fts) VALUES ('rebuild')")
    except Exception:  # noqa: BLE001 - SQLite built without FTS5: search degrades to LIKE
        pass


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        for name in ("segment_fts_ai", "segment_fts_ad", "segment_fts_au"):
            bind.exec_driver_sql(f"DROP TRIGGER IF EXISTS {name}")
        bind.exec_driver_sql("DROP TABLE IF EXISTS segment_fts")
    op.drop_table("call_reviews")
    op.drop_table("coaching_tasks")
    op.drop_table("call_flags")
    with op.batch_alter_table("scorecard_criteria", schema=None) as batch:
        batch.drop_column("rule")
        batch.drop_column("kind")
    with op.batch_alter_table("scorecards", schema=None) as batch:
        batch.drop_column("target")
    with op.batch_alter_table("speakers", schema=None) as batch:
        batch.drop_column("display_name")
    with op.batch_alter_table("calls", schema=None) as batch:
        batch.drop_column("legal_hold")
