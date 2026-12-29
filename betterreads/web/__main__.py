"""Run BetterReads, or look after its accounts.

    python -m betterreads.web                        start the app
    python -m betterreads.web invite                 make an invite link
    python -m betterreads.web reset-password NAME    give a reader a new password
"""

from __future__ import annotations

import argparse
import os
import secrets
import sys

import uvicorn

from . import security
from .app import create_app
from .config import Config
from .db import connect, migrate


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="python -m betterreads.web", description="A private reading log."
    )
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("invite", help="make an invite link")
    reset = commands.add_parser("reset-password", help="give a reader a new password")
    reset.add_argument("username")
    args = parser.parse_args()
    config = Config.from_env()

    if args.command is None:
        uvicorn.run(
            create_app(config),
            host=os.environ.get("BETTERREADS_HOST", "127.0.0.1"),
            port=int(os.environ.get("BETTERREADS_PORT", "8000")),
            # Requests hold search terms and book IDs, so they are never logged.
            access_log=False,
            proxy_headers=False,
            server_header=False,
        )
        return

    migrate(config.database)
    db = connect(config.database)
    if args.command == "invite":
        code = security.first_run_invite(db) or security.create_invite(db)
        print(f"Works once, within 7 days: /join/{code}")
    else:
        row = db.execute("SELECT id FROM readers WHERE username = ?", (args.username,)).fetchone()
        if row is None:
            sys.exit(f"Nobody is called {args.username}.")
        password = secrets.token_urlsafe(12)
        security.set_password(db, row["id"], password)
        print(f"New password for {args.username}: {password}")
        print("They are signed out everywhere, and can change it on the You page.")


if __name__ == "__main__":
    main()
