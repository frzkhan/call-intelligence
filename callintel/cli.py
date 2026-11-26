"""Command line entry point.

  callintel serve            API + dashboard + worker + source scanner (normal use)
  callintel worker           processing worker only
  callintel migrate          apply database migrations
  callintel import FILE...   import recordings from the command line
  callintel user add NAME --role admin     create a user (asks for the password)
  callintel user reset-password NAME       set a new password, e.g. when the only admin forgot theirs
"""
from __future__ import annotations

import argparse
import getpass
import logging
import sys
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
    up = sub.add_parser("user", help="manage sign-in accounts (recovery when no admin can sign in)")
    usub = up.add_subparsers(dest="user_cmd", required=True)
    ua = usub.add_parser("add", help="create a user")
    ua.add_argument("username")
    ua.add_argument("--role", choices=["admin", "manager", "agent"], default="admin")
    ua.add_argument("--name", help="display name (defaults to the username)")
    ua.add_argument("--agent-name", help="for agents: the name their calls are recorded under")
    ur = usub.add_parser("reset-password", help="set a new password and sign the user out everywhere")
    ur.add_argument("username")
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

    if args.cmd == "user":
        sys.exit(_user_command(args))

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
    # Open dashboards keep a live-updates stream open; without a timeout, stopping the server waits forever.
    uvicorn.run(app, host=host, port=port, log_level="info", timeout_graceful_shutdown=3)


def _ask_password() -> str:
    from callintel.auth import MIN_PASSWORD
    while True:
        p1 = getpass.getpass("New password: ")
        if len(p1) < MIN_PASSWORD:
            print(f"Use at least {MIN_PASSWORD} characters.")
            continue
        if getpass.getpass("Repeat it: ") == p1:
            return p1
        print("The two passwords don't match.")


def _user_command(args) -> int:
    from sqlalchemy import select

    from callintel import auth
    from callintel.db import SessionLocal
    from callintel.models import User

    name = args.username.strip().lower()
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.username == name))
        if args.user_cmd == "add":
            if u:
                print(f"User {name} already exists. Use reset-password to change its password.")
                return 1
            if args.role == "agent" and not args.agent_name:
                print("Agents need --agent-name (the name their calls are recorded under).")
                return 1
            u = User(username=name, display_name=args.name or name, role=args.role, active=True,
                     agent_name=args.agent_name if args.role == "agent" else None,
                     password_hash=auth.hash_password(_ask_password()))
            db.add(u)
            db.flush()
            auth.record(db, None, "user_created", username="(command line)", target=f"user:{name}", role=args.role)
            db.commit()
            print(f"Created {args.role} {name}.")
            return 0
        if not u:
            print(f"No user called {name}.")
            return 1
        u.password_hash = auth.hash_password(_ask_password())
        u.active = True
        auth.end_sessions(db, u.id)
        auth.record(db, None, "password_reset", username="(command line)", target=f"user:{name}")
        db.commit()
        print(f"Password changed for {name}. They are signed out everywhere and the account is active.")
        return 0
