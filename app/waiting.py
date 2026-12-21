"""Messages we have received but not handled yet, usually because of rate limits.

A message only counts as handled once the model has read it and we've acted, so
anything newer than the last handled one is still waiting. No model calls here.
"""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from app.config import settings
from app.gmail import EmailMsg

HOLDING = "Got your message, I'll come back to you shortly.\n\nLagrange\nBartime Debrief"


def unread(thread: list[EmailMsg], last_handled_id: str | None) -> list[EmailMsg]:
    """The member messages after the last one we handled, oldest first."""
    ids = [m.id for m in thread]
    start = ids.index(last_handled_id) + 1 if last_handled_id in ids else 0
    return [m for m in thread[start:] if not m.from_me]


def send_holding_note(
    thread: list[EmailMsg],
    last_handled_id: str | None,
    send: Callable[[str], object],
    wanted: Callable[[EmailMsg], bool] = lambda message: True,
    now: datetime | None = None,
) -> bool:
    """Send the note once, if a message has waited too long. True if sent."""
    waiting = [m for m in unread(thread, last_handled_id) if wanted(m)]
    if not waiting:
        return False
    oldest = waiting[0]
    if (now or datetime.now(UTC)) - oldest.sent_at < timedelta(minutes=settings.holding_after_minutes):
        return False
    after = thread[[m.id for m in thread].index(oldest.id) + 1 :]
    if any(m.from_me and HOLDING.split("\n")[0] in m.text for m in after):
        return False  # already told them
    send(HOLDING)
    return True
