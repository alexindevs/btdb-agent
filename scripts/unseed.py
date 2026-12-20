"""Delete the seed members and everything attached to them.

Run:  uv run python -m scripts.unseed

Only removes members whose email is one the seed script creates. Other
members are untouched. Needs and offers go with them (ORM cascade).
TODO: as threads and matches are added, make sure they cascade from Member
too, or delete them here. Remove this script once real data exists.
"""

from sqlalchemy import select

from app.db import SessionLocal
from app.models import Member
from scripts.seed import seed_emails


def main() -> None:
    with SessionLocal() as session:
        members = session.scalars(
            select(Member).where(Member.email.in_(seed_emails()))
        ).all()
        for member in members:
            session.delete(member)  # cascades to needs and offers
        session.commit()
    print(f"Deleted {len(members)} seed members.")


if __name__ == "__main__":
    main()
