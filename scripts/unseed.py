"""Delete the seed members and everything attached to them.

Run:  uv run python -m scripts.unseed

Only removes members whose email is one the seed script creates. Other
members are untouched. Needs and offers go with them (ORM cascade).
Threads cascade from Member. Matches don't (two foreign keys), so they are
deleted here first. Remove this script once real data exists.
"""

from sqlalchemy import delete, or_, select

from app.db import SessionLocal
from app.models import Match, Member
from scripts.seed import seed_emails


def main() -> None:
    with SessionLocal() as session:
        members = session.scalars(
            select(Member).where(Member.email.in_(seed_emails()))
        ).all()
        ids = [m.id for m in members]
        session.execute(
            delete(Match).where(or_(Match.member_a_id.in_(ids), Match.member_b_id.in_(ids)))
        )
        for member in members:
            session.delete(member)  # cascades to needs and offers
        session.commit()
    print(f"Deleted {len(members)} seed members.")


if __name__ == "__main__":
    main()
