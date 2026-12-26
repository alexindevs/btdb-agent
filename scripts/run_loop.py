"""Drive Loop 1 by hand.

  uv run python -m scripts.run_loop start "Tola Adebayo"   # send the opening email
  uv run python -m scripts.run_loop tick                    # answer replies, close silent threads
  uv run python -m scripts.run_loop tick --timeout-hours 0  # treat every silent thread as timed out
  uv run python -m scripts.run_loop check-in                # start with the next member(s) due
  uv run python -m scripts.run_loop due                     # who is due; no model calls
  uv run python -m scripts.run_loop status                  # threads, needs and offers

Sends real email, but only to plus-addresses of TEST_INBOX (enforced in app/gmail.py).
"""

import argparse
import logging
import sys

from sqlalchemy import select

from app.db import SessionLocal
from app.inbound import process_inbound
from app.intros import process_intro_replies
from app.loop import CannotStart, check_in, due_for_check_in, start_thread, tick
from app.models import Member, Need, Offer, Thread


def show_status() -> None:
    with SessionLocal() as session:
        for t in session.scalars(select(Thread).order_by(Thread.id)):
            print(
                f"thread {t.id} | {t.member.name if t.member else t.sender} | {t.kind} | {t.status} | turns={t.agent_turns}"
                f" | reason={t.close_reason} | gmail={t.gmail_thread_id}"
            )
        for m in session.scalars(select(Member).where(Member.opted_out)):
            print(f"opted out: {m.name}")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("start").add_argument("name")
    tick_p = sub.add_parser("tick")
    tick_p.add_argument("--timeout-hours", type=float, default=None)
    sub.add_parser("status")
    sub.add_parser("check-in")
    sub.add_parser("due")
    args = parser.parse_args()

    if args.cmd == "status":
        show_status()
        return

    with SessionLocal() as session:
        if args.cmd == "due":
            print("\n".join(m.name for m in due_for_check_in(session)) or "Nobody is due.")
        elif args.cmd == "check-in":
            print("\n".join(check_in(session)) or "Nobody is due.")
        elif args.cmd == "start":
            member = session.scalars(select(Member).where(Member.name == args.name)).one()
            try:
                thread = start_thread(session, member)
            except CannotStart as e:
                raise SystemExit(str(e))
            print(f"Started. gmail thread: {thread.gmail_thread_id}")
        else:
            results = tick(session, timeout_hours=args.timeout_hours)
            results += process_intro_replies(session, timeout_hours=args.timeout_hours)
            results += process_inbound(session)
            print("\n".join(results) or "Nothing to do.")


if __name__ == "__main__":
    main()
