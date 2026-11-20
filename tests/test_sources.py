import contextlib
import os
import time

from callintel.models import AudioSource, Call
from callintel.sources.scanner import scan_source


def test_folder_source_imports_once_and_waits_for_fresh_files(db, tmp_path, tone):
    inbox = tmp_path / "inbox"
    old = tone("inbox/old.m4a", freq=300)
    os.utime(old, (time.time() - 120, time.time() - 120))
    fresh = tone("inbox/sub/fresh.mp3", freq=500)  # just written: must wait one scan
    (inbox / "notes.txt").write_text("ignore me")

    src = AudioSource(type="local_folder", name="PBX", config={"path": str(inbox), "recursive": True})
    db.add(src)
    db.commit()

    c1 = scan_source(db, src)
    assert c1["imported"] == 1 and c1["waiting"] == 1
    c2 = scan_source(db, src)  # fresh file unchanged since last scan -> import
    assert c2["imported"] == 1
    c3 = scan_source(db, src)
    assert c3["imported"] == 0 and c3["waiting"] == 0
    assert {c.original_filename for c in db.query(Call)} == {"old.m4a", "fresh.mp3"}
    assert fresh.exists() and old.exists()  # source folder untouched


def test_missing_folder_reports_error(db, tmp_path):
    src = AudioSource(type="local_folder", name="gone", config={"path": str(tmp_path / "nope")})
    db.add(src)
    db.commit()
    with contextlib.suppress(Exception):
        scan_source(db, src)
    assert "not found" in (src.last_error or "")
