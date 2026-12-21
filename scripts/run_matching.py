"""Run Loop 2 by hand.

  uv run python -m scripts.run_matching --dry-run   # rank and print only
  uv run python -m scripts.run_matching             # rank, print, save matches above the threshold

Calls the model once per eligible member. Sends no email.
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
    args = parser.parse_args()

    with SessionLocal() as session:
        names = {m.id: m.name for m in session.scalars(select(Member))}
        by_email = {m.email: m.id for m in session.scalars(select(Member))}
        planted = set()
        for need_side, offer_side in PLANTED_PAIRS:
            ids = (by_email.get(inbox_address(need_side)), by_email.get(inbox_address(offer_side)))
            if None not in ids:
                planted.add(tuple(sorted(ids)))

        ranked = rank_all(session)
        threshold = settings.match_score_threshold
        print(f"{len(ranked)} pairs considered. Threshold {threshold}.\n")
        planted_ranks = []
        for rank, p in enumerate(ranked, 1):
            is_planted = (p.member_a_id, p.member_b_id) in planted
            if is_planted:
                planted_ranks.append(rank)
            flag = "PLANTED" if is_planted else ""
            line = "above" if p.score >= threshold else "below"
            print(f"{rank:>2}. {p.score:>3} {line} {flag:<8} {names[p.member_a_id]} + {names[p.member_b_id]}\n      {p.reason}")

        if planted:
            top = set(range(1, len(planted) + 1))
            verdict = "PASS" if set(planted_ranks) == top else "NOT YET"
            print(f"\nPlanted pairs ranked {sorted(planted_ranks)} of {len(planted)} expected at the top: {verdict}")

        if args.dry_run:
            print("Dry run: nothing saved.")
        else:
            created = persist_matches(session, ranked)
            status = "approved" if settings.auto_approve else "pending"
            print(f"Saved {len(created)} new matches as {status}.")


if __name__ == "__main__":
    main()
