"""Rebuilds or checks the summary documents the owner's screens read (app/firestore_db/summaries.py).

    python -m app.tasks.firestore_summaries rebuild            # dry run: reports mismatches, changes nothing
    python -m app.tasks.firestore_summaries rebuild --apply    # stores what the records say
    python -m app.tasks.firestore_summaries rebuild --company <id> [--apply]

Uses the Firestore project of the environment (GOOGLE_CLOUD_PROJECT / FIRESTORE_EMULATOR_HOST). Prints counts and
document ids only, never names or phone numbers. Exit code 1 when a dry run found mismatches or homes without summaries.
"""
import argparse
import json
import sys

from app.firestore_db.client import db
from app.firestore_db.summaries import rebuild_summaries


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.tasks.firestore_summaries")
    sub = parser.add_subparsers(dest="command", required=True)
    rebuild = sub.add_parser("rebuild", help="rebuild (with --apply) or check the summary documents")
    rebuild.add_argument("--apply", action="store_true", help="store the rebuilt documents (default: dry run)")
    rebuild.add_argument("--company", help="only this company id (default: every company)")
    rebuild.add_argument("--details", action="store_true", help="also list which documents and fields differ")
    args = parser.parse_args(argv)

    companies = [args.company] if args.company else [s.id for s in db().collection("companies").select([]).stream()]
    found = 0
    for company_id in companies:
        report = rebuild_summaries(company_id, apply=args.apply)
        found += report["mismatched_fields"] + report["homes_without_summaries"]
        if not args.details:
            report["details"] = [{k: v for k, v in h.items() if k != "mismatches"} for h in report["details"]]
        print(json.dumps(report, indent=2, sort_keys=True))
    return 1 if found and not args.apply else 0


if __name__ == "__main__":
    sys.exit(main())
