from __future__ import annotations

import argparse
import importlib
import json
import sys
from collections.abc import Sequence

from rusty_alchemy.engine import create_engine
from rusty_alchemy.migrate import Migrator
from rusty_alchemy.model import Model


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="rusty-alchemy",
        description="rusty_alchemy CLI for schema migrations and inspection",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    mig = sub.add_parser("migrate", help="Manage database schema migrations")
    mig.add_argument("--url", default="sqlite:///app.db", help="Database connection URL")
    mig.add_argument("--dir", default="migrations", help="Directory for migration files")
    mig.add_argument(
        "--models",
        action="append",
        default=[],
        help="Dotted Python module path declaring models (e.g. app.models)",
    )
    mig_sub = mig.add_subparsers(dest="action", required=True)

    mig_sub.add_parser("init", help="Create migrations directory")

    rev = mig_sub.add_parser("revision", help="Generate a new migration file")
    rev.add_argument("-m", "--message", required=True, help="Migration summary")
    rev.add_argument(
        "--no-autogenerate",
        action="store_true",
        help="Create an empty migration template without inspecting live schema",
    )

    up = mig_sub.add_parser("upgrade", help="Apply pending migrations")
    up.add_argument("target", nargs="?", default="head", help="Target revision or 'head'")

    down = mig_sub.add_parser("downgrade", help="Revert applied migrations")
    down.add_argument("target", nargs="?", default="-1", help="Target revision, '-1', or 'base'")

    mig_sub.add_parser("current", help="Show current applied revision")
    mig_sub.add_parser("history", help="Show migration history as JSON")

    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.command == "migrate":
        for mod_name in args.models:
            importlib.import_module(mod_name)
        engine = create_engine(args.url)
        try:
            migrator = Migrator(engine, migrations_dir=args.dir)
            if args.action == "init":
                path = migrator.init()
                print(f"Initialized migrations directory: {path}")
            elif args.action == "revision":
                path = migrator.makemigrations(
                    args.message,
                    metadata=Model.metadata,
                    autogenerate=not args.no_autogenerate,
                )
                print(f"Generated migration: {path}")
            elif args.action == "upgrade":
                applied = migrator.upgrade(args.target)
                print(f"Applied revisions: {applied}")
            elif args.action == "downgrade":
                reverted = migrator.downgrade(args.target)
                print(f"Reverted revisions: {reverted}")
            elif args.action == "current":
                print(migrator.current() or "<base>")
            elif args.action == "history":
                print(json.dumps(migrator.history(), indent=2))
        finally:
            engine.dispose()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main(sys.argv[1:]))
