"""Command line: `powerq recompute --from YYYY-MM-DD --to YYYY-MM-DD`."""

import argparse
import time
from datetime import date

from powerq import aggregate, db
from powerq.config import Settings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="powerq")
    sub = parser.add_subparsers(dest="command", required=True)
    rec = sub.add_parser("recompute", help="rebuild energy_5min from the raw tables")
    rec.add_argument("--from", dest="first", type=date.fromisoformat, required=True)
    rec.add_argument("--to", dest="last", type=date.fromisoformat, required=True)
    args = parser.parse_args(argv)

    if args.last < args.first:
        parser.error("--to must not be before --from")
    settings = Settings()
    conn = db.connect(settings.powerq_db_path)
    try:
        count = aggregate.recompute_days(
            conn, args.first, args.last, settings.tz, settings.p1_poll_seconds, int(time.time())
        )
    finally:
        conn.close()
    print(f"recomputed {count} slots")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
