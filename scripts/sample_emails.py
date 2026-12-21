"""Print opening emails for five seed members, to judge the voice by eye.

Run:  uv run python -m scripts.sample_emails
Calls the model, sends no email. Read-only on the database.
"""

import sys

from sqlalchemy import select

from app.agent import write_email
from app.db import SessionLocal
from app.loop import member_context
from app.models import Member

NAMES = ["Tola Adebayo", "Amaka Eze", "Ifeoma Nwosu", "Femi Oyelaran", "Rotimi Cole"]


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # Windows consoles default to cp1252
    with SessionLocal() as session:
        for name in NAMES:
            member = session.scalars(select(Member).where(Member.name == name)).one()
            body = write_email(member, history=[], kind="opening", context=member_context(member))
            print(f"--- {name} ({len(body.split())} words)\n{body}\n")


if __name__ == "__main__":
    main()
