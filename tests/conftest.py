import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

# Must happen before callintel.config is imported anywhere.
_TMP = Path(tempfile.mkdtemp(prefix="callintel-test-"))
os.environ["CALLINTEL_DATA_DIR"] = str(_TMP)

from callintel import migrate  # noqa: E402
from callintel.db import Base, engine  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_db():
    Base.metadata.drop_all(engine)
    with engine.begin() as c:
        c.exec_driver_sql("DROP TABLE IF EXISTS alembic_version")
    migrate.upgrade()
    yield
    shutil.rmtree(_TMP / "audio", ignore_errors=True)


@pytest.fixture(autouse=True)
def signed_in_admin(request, fresh_db, monkeypatch):
    """API tests run as a signed-in admin. Mark a test `real_auth` to go through actual sign-in."""
    if request.node.get_closest_marker("real_auth"):
        yield None
        return
    from callintel import auth
    from callintel.db import SessionLocal
    from callintel.models import User
    with SessionLocal() as s:
        u = User(username="test-admin", display_name="Test admin", role="admin", password_hash="-", active=True)
        s.add(u)
        s.commit()
        uid = u.id
    monkeypatch.setattr(auth, "session_user", lambda req, db: db.get(User, uid))
    yield uid


@pytest.fixture
def db():
    from callintel.db import SessionLocal
    with SessionLocal() as s:
        yield s


def make_tone(path: Path, seconds: float = 1.5, freq: int = 440) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    f"sine=frequency={freq}:duration={seconds}", str(path)], check=True)
    return path


@pytest.fixture
def tone(tmp_path):
    return lambda name="a.wav", freq=440, seconds=1.5: make_tone(tmp_path / name, seconds, freq)
