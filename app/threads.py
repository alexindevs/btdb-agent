"""The thread state machine. Plain functions, no model calls and no Gmail.

States:  new -> awaiting_reply -> (awaiting_reply ...) -> closed
The turn cap and the silence timeout are enforced here, in code.
"""

from datetime import UTC, datetime, timedelta

from app.config import settings
from app.models import CloseReason, Thread, ThreadStatus

_ALLOWED: dict[str, set[str]] = {
    ThreadStatus.NEW: {ThreadStatus.AWAITING_REPLY, ThreadStatus.CLOSED},
    ThreadStatus.AWAITING_REPLY: {ThreadStatus.AWAITING_REPLY, ThreadStatus.CLOSED},
    ThreadStatus.CLOSED: set(),
}


def _move(thread: Thread, to: ThreadStatus) -> None:
    if to not in _ALLOWED[thread.status]:
        raise ValueError(f"Illegal transition {thread.status} -> {to}")
    thread.status = to


def record_agent_email(
    thread: Thread, gmail_thread_id: str, now: datetime | None = None
) -> None:
    """Call right after the agent successfully sends an email in this thread."""
    _move(thread, ThreadStatus.AWAITING_REPLY)
    thread.gmail_thread_id = thread.gmail_thread_id or gmail_thread_id
    thread.agent_turns += 1
    thread.last_agent_email_at = now or datetime.now(UTC)


def next_email_is_final(thread: Thread, turn_cap: int | None = None) -> bool:
    """True if the next agent email must be the sign-off, not another question."""
    cap = settings.thread_turn_cap if turn_cap is None else turn_cap
    return thread.agent_turns + 1 >= cap


def is_timed_out(
    thread: Thread, now: datetime | None = None, timeout_hours: float | None = None
) -> bool:
    """True if we're waiting on the member and they have been silent too long."""
    if thread.status != ThreadStatus.AWAITING_REPLY or thread.last_agent_email_at is None:
        return False
    hours = settings.thread_timeout_hours if timeout_hours is None else timeout_hours
    return (now or datetime.now(UTC)) - thread.last_agent_email_at > timedelta(hours=hours)


def close(thread: Thread, reason: CloseReason) -> None:
    _move(thread, ThreadStatus.CLOSED)
    thread.close_reason = reason
    thread.closed_at = datetime.now(UTC)


def reopen(thread: Thread) -> None:
    """The one way out of closed: the member wrote again soon after."""
    if thread.status != ThreadStatus.CLOSED:
        raise ValueError(f"Only a closed thread can reopen, not {thread.status}")
    thread.status = ThreadStatus.AWAITING_REPLY
    thread.close_reason = thread.closed_at = None
