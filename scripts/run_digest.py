"""Digests from the command line.

  uv run python -m scripts.run_digest plan              # who would get what; no model calls
  uv run python -m scripts.run_digest preview Tola      # write it, send nothing (1 model call)
  uv run python -m scripts.run_digest send [Tola]       # send to one member, or everyone
  uv run python -m scripts.run_digest replies           # read answers
  uv run python -m scripts.run_digest status
"""

import argparse
import logging
import sys

from sqlalchemy import select

from app.db import SessionLocal
from app.digest import compose, plan, process_digest_replies, send_digests
from app.intro_threads import process_intro_threads
from app.models import Digest, Member, MemberNote


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.WARNING)
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["plan", "preview", "send", "replies", "status"])
    parser.add_argument("name", nargs="?")
    args = parser.parse_args()

    with SessionLocal() as session:
        member = None
        if args.name:
            found = session.scalars(select(Member).where(Member.name.ilike(f"%{args.name}%"))).all()
            if len(found) != 1:
                raise SystemExit(f"'{args.name}' matches {len(found)} members.")
            member = found[0]

        if args.command == "plan":
            for person, matches, resources in plan(session, member):
                print(person.name)
                for m in matches:
                    other = m.member_b if m.member_a_id == person.id else m.member_a
                    print(f"   meet: {other.name} ({m.score})")
                for r in resources:
                    print(f"   resource ({r.distance:.2f}): {r.text[:80]}")
        elif args.command == "preview":
            if not member:
                raise SystemExit("preview needs a name.")
            for person, matches, resources in plan(session, member):
                print(compose(person, matches, resources))
        elif args.command == "send":
            sent = send_digests(session, member)
            for d in sent:
                print(f"Sent to {d.member.name}: {', '.join(i.title for i in d.items)}")
            print(f"{len(sent)} digests sent.")
        elif args.command == "replies":
            print("\n".join(process_digest_replies(session) + process_intro_threads(session)) or "Nothing new.")
        else:
            for d in session.scalars(select(Digest).order_by(Digest.id)):
                print(f"{d.member.name}: {'closed' if d.closed else 'open'}")
                for i in d.items:
                    print(f"   {i.position}. {i.title}: {i.response or '-'}")
                for n in session.scalars(select(MemberNote).where(MemberNote.digest_id == d.id)):
                    print(f"   note ({n.kind}): {n.text}")


if __name__ == "__main__":
    main()
