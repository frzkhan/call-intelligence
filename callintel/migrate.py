"""Schema migrations (Alembic), run automatically by `callintel serve`."""
from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config

MIGRATIONS = Path(__file__).parent / "migrations"


def alembic_config() -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    return cfg


def upgrade() -> None:
    command.upgrade(alembic_config(), "head")


def revision(message: str) -> None:
    command.revision(alembic_config(), message=message, autogenerate=True)
