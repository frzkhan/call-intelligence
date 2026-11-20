from alembic import context

from callintel import models  # noqa: F401  (registers tables)
from callintel.db import Base, engine

target_metadata = Base.metadata


def run_migrations_online() -> None:
    with engine.connect() as connection:
        sqlite = connection.dialect.name == "sqlite"
        if sqlite:
            # Batch mode changes a SQLite table by copying it, dropping the old one and renaming.
            # With foreign keys on, that DROP fires ON DELETE CASCADE / SET NULL and wipes every row
            # that points at the table (transcripts, speakers, ...). Keys stay off for the migration
            # and are checked afterwards. (PRAGMA foreign_keys is ignored inside a transaction.)
            connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
            connection.commit()
        context.configure(connection=connection, target_metadata=target_metadata,
                          render_as_batch=True,  # SQLite needs batch mode for ALTER TABLE
                          compare_type=True)
        with context.begin_transaction():
            context.run_migrations()
        if sqlite:
            broken = connection.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")
            connection.commit()
            if broken:
                raise RuntimeError(f"Migration left rows with broken references: {broken[:10]}")


run_migrations_online()
