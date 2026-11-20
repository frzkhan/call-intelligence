"""Starts the worker as a child process of the server and restarts it if it crashes."""
from __future__ import annotations

import logging
import subprocess
import sys
import threading
import time

log = logging.getLogger("callintel.supervisor")


class WorkerSupervisor:
    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None
        self.stop = threading.Event()
        self.restarts = 0
        self.last_exit: int | None = None
        self._thread = threading.Thread(target=self._run, name="worker-supervisor", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def _spawn(self) -> None:
        # --force-recover: this server owns the only worker, so any 'running' job is orphaned.
        self.proc = subprocess.Popen([sys.executable, "-m", "callintel", "worker", "--force-recover"])
        log.info("worker started (pid %s)", self.proc.pid)

    def _run(self) -> None:
        backoff = 2.0
        while not self.stop.is_set():
            self._spawn()
            started = time.monotonic()
            while self.proc.poll() is None and not self.stop.wait(1):
                pass
            if self.stop.is_set():
                break
            self.last_exit = self.proc.returncode
            self.restarts += 1
            backoff = 2.0 if time.monotonic() - started > 60 else min(backoff * 2, 60)
            log.warning("worker exited with code %s; restarting in %.0fs", self.last_exit, backoff)
            self.stop.wait(backoff)

    def shutdown(self, timeout: float = 5.0) -> None:
        self.stop.set()
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout)
            except subprocess.TimeoutExpired:
                # Busy in a model call; the interrupted job is requeued on next start.
                self.proc.kill()

    def status(self) -> dict:
        running = self.proc is not None and self.proc.poll() is None
        return {"managed": True, "running": running, "pid": self.proc.pid if running else None,
                "restarts": self.restarts, "last_exit_code": self.last_exit}
