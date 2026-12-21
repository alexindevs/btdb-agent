"""Send, or preview, the introductions for approved matches.

  uv run python -m scripts.send_intros --preview   # print both styles, send nothing (3 model calls per match)
  uv run python -m scripts.send_intros             # send in the configured style
  uv run python -m scripts.send_intros --mode separate
  uv run python -m scripts.send_intros --reset     # testing only: put intros back to approved
"""

import argparse
import logging
import sys

from sqlalchemy import select, update

from app.config import settings
from app.db import SessionLocal
from app.intros import compose, send_intros
from app.models import Match, MatchStatus


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.WARNING)
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["shared", "separate"])
    parser.add_argument("--preview", action="store_true")
    parser.add_argument("--reset", action="store_true")
    args = parser.parse_args()

    with SessionLocal() as session:
        if args.reset:
            if not settings.restrict_to_test_inbox:
                raise SystemExit("--reset is only allowed while sends are restricted to the test inbox.")
            n = session.execute(
                update(Match)
                .where(Match.status.in_([MatchStatus.SENT, MatchStatus.ASKED, MatchStatus.DECLINED, MatchStatus.EXPIRED, MatchStatus.SCHEDULING, MatchStatus.CANCELLED]))
                .values(
                    status=MatchStatus.APPROVED,
                    asked_at=None, a_gmail_thread_id=None, b_gmail_thread_id=None,
                    a_answer=None, b_answer=None,
                    a_last_message_id=None, b_last_message_id=None,
                    waiting_on=None, proposed_by=None, meeting_time=None,
                    meeting_mode=None, meeting_place=None, meeting_start=None, reminded=False,
                    intro_thread_id=None, intro_last_message_id=None, intro_active_at=None,
                    calendar_event_id=None, move_time=None, move_start=None, move_side=None, move_asked_at=None,
                )
            ).rowcount
            session.commit()
            print(f"Reset {n} matches to approved.")
        elif args.preview:
            matches = session.scalars(select(Match).order_by(Match.id)).all()
            if not matches:
                print("No matches saved. Run: uv run python -m scripts.run_matching")
            for mode in [args.mode] if args.mode else ["shared", "separate"]:
                print(f"\n========== {mode.upper()} ==========")
                for match in matches:
                    for recipients, subject, body in compose(match, mode):
                        print(f"\n--- To: {', '.join(recipients)} [{match.status}]\nSubject: {subject}\n\n{body}")
        else:
            sent = send_intros(session, args.mode)
            for m in sent:
                print(f"Sent: {m.member_a.name} + {m.member_b.name}")
            print(f"{len(sent)} introductions sent.")


if __name__ == "__main__":
    main()
