"""Command line entry point.

  callintel serve            API + dashboard + worker + source scanner (normal use)
  callintel worker           processing worker only
  callintel migrate          apply database migrations
  callintel import FILE...   import recordings from the command line
"""
from __future__ import annotations

import argparse
import logging
from pathlib import Path


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="callintel")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sp = sub.add_parser("serve", help="run the dashboard, API, worker and source scanner")
    sp.add_argument("--host")
    sp.add_argument("--port", type=int)
    sp.add_argument("--no-worker", action="store_true", help="don't start a processing worker")
    sp.add_argument("--no-scanner", action="store_true", help="don't poll audio sources")
    wp = sub.add_parser("worker", help="run only the processing worker")
    wp.add_argument("--once", action="store_true", help="exit when the queue is empty")
    wp.add_argument("--force-recover", action="store_true", help=argparse.SUPPRESS)
    sub.add_parser("migrate", help="apply database migrations")
    ip = sub.add_parser("import", help="import recordings")
    ip.add_argument("files", nargs="+", type=Path)
    args = ap.parse_args(argv)

    if args.cmd == "worker":
        from callintel.worker import main as worker_main
        worker_main(once=args.once, force_recover=args.force_recover)
        return

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    from callintel import migrate
    migrate.upgrade()
    if args.cmd == "migrate":
        return

    if args.cmd == "import":
        from callintel.db import SessionLocal
        from callintel.ingest import IngestError, ingest_file
        with SessionLocal() as db:
            for f in args.files:
                try:
                    r = ingest_file(db, f, f.name, import_method="cli")
                    print(f"{f.name}: {r.message}")
                except IngestError as e:
                    print(f"{f.name}: REJECTED - {e}")
        return

    import uvicorn

    from callintel import config
    from callintel.api.app import create_app
    app = create_app(start_worker=not args.no_worker, start_scanner=not args.no_scanner)
    host, port = args.host or config.HOST, args.port or config.PORT
    print(f"\n  Call Intelligence running at http://{host}:{port}\n  data: {config.DATA_DIR}\n")
    uvicorn.run(app, host=host, port=port, log_level="info")
