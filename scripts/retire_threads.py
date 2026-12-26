"""Call this after deleting the agent's emails from the mailbox. Keeps every row.

Run:  uv run python -m scripts.retire_threads

Old thread ids are kept, marked as deleted, so nothing reads or replies into
them. Conversations and digests are finished off. An introduction still waiting
on an answer keeps the answers given; whoever hasn't answered is offered it again
in their next digest. Safe to run again. Stop the app first.
"""

from datetime import UTC, datetime

from sqlalchemy import select

from app import threads
from app.db import SessionLocal
from app.gmail import DELETED
from app.models import CloseReason, Digest, Match, MatchStatus, Thread, ThreadStatus


def _mark(thread_id: str | None) -> str | None:
    if thread_id is None or thread_id.startswith(DELETED):
        return thread_id
    return DELETED + thread_id


def retire(session) -> tuple[int, int, int]:
    """Returns how many conversations, digests and waiting introductions changed."""
    now = datetime.now(UTC)
    conversations = digests = waiting = 0
    for thread in session.scalars(select(Thread)):
        if thread.gmail_thread_id and not thread.gmail_thread_id.startswith(DELETED):
            if thread.status != ThreadStatus.CLOSED:
                threads.close(thread, CloseReason.TIMEOUT)
            thread.gmail_thread_id = _mark(thread.gmail_thread_id)
            conversations += 1

    pending = (MatchStatus.ASKED, MatchStatus.SCHEDULING)
    for digest in session.scalars(select(Digest)):
        if digest.gmail_thread_id.startswith(DELETED):
            continue
        for item in digest.items:
            match = session.get(Match, item.match_id) if item.match_id else None
            if match and match.status == MatchStatus.ASKED and item.response is None:
                item.response = "lapsed"
        digest.gmail_thread_id = _mark(digest.gmail_thread_id)
        digest.closed, digest.settled_at = True, digest.settled_at or now
        digests += 1

    for match in session.scalars(select(Match)):
        match.intro_thread_id = _mark(match.intro_thread_id)
        match.a_gmail_thread_id = _mark(match.a_gmail_thread_id)
        match.b_gmail_thread_id = _mark(match.b_gmail_thread_id)
        if match.status in pending:
            match.asked_at, match.reminded = now, False  # the clock starts again
            waiting += 1
    session.commit()
    return conversations, digests, waiting


def main() -> None:
    with SessionLocal() as session:
        conversations, digests, waiting = retire(session)
    print(f"Retired {conversations} conversations and {digests} digests; {waiting} introductions still waiting.")


if __name__ == "__main__":
    main()
