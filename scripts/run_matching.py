"""Run Loop 2 by hand.

  uv run python -m scripts.run_matching --dry-run   # rank and print only
  uv run python -m scripts.run_matching             # rank, print, save matches above the threshold
  uv run python -m scripts.run_matching --only Onyeka --threshold 70   # one member, one call

Calls the model once per member ranked. Sends no email.
"""

import argparse
import logging
import sys

from sqlalchemy import select

from app.config import settings
from app.db import SessionLocal
from app.matching import persist_matches, rank_all
from app.models import Member
from scripts.seed import PLANTED_PAIRS, inbox_address


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.WARNING)
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--only", nargs="+", metavar="NAME", help="rank only these members (first names)")
    parser.add_argument("--threshold", type=int, help="override the score needed to save a match")
    args = parser.parse_args()

    with SessionLocal() as session:
        names = {m.id: m.name for m in session.scalars(select(Member))}
        by_email = {m.email: m.id for m in session.scalars(select(Member))}
        planted = set()
        for need_side, offer_side in PLANTED_PAIRS:
            ids = (by_email.get(inbox_address(need_side)), by_email.get(inbox_address(offer_side)))
            if None not in ids:
                planted.add(tuple(sorted(ids)))

        only = None
        if args.only:
            wanted = {n.lower() for n in args.only}
            only = {i for i, name in names.items() if name.split()[0].lower() in wanted}
            if len(only) != len(wanted):
                raise SystemExit(f"Not every name matched one member: {', '.join(args.only)}")
        ranked = rank_all(session, only)
        threshold = settings.match_score_threshold if args.threshold is None else args.threshold
        print(f"{len(ranked)} pairs considered. Threshold {threshold}.\n")
        for rank, p in enumerate(ranked, 1):
            is_planted = (p.member_a_id, p.member_b_id) in planted
            flag = "PLANTED" if is_planted else ""
            line = "above" if p.score >= threshold else "below"
            print(f"{rank:>2}. {p.score:>3} {line} {flag:<8} {names[p.member_a_id]} + {names[p.member_b_id]}\n      {p.reason}")

        if args.dry_run:
            print("Dry run: nothing saved.")
        else:
            created = persist_matches(session, ranked)
            status = "approved" if settings.auto_approve else "pending"
            print(f"Saved {len(created)} new matches as {status}.")


if __name__ == "__main__":
    main()
