"""Both said yes: agree when and how to meet BEFORE sharing addresses.

One side proposes, the other accepts or suggests another time, back and forth,
until one accepts. Only then is the introduction sent. No model calls here: the
digest reply reader extracts the answer, and these messages are fixed text.
"""

import logging
from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.gmail import DELETED, send_new, send_reply
from app.intros import SIGNATURE, connection_email, meeting_line
from app.invites import create_invite, event_for
from app.models import Digest, DigestItem, Match, MatchStatus, Member


log = logging.getLogger(__name__)


class MeetingAnswer(BaseModel):
    number: int
    accepts: bool = False
    time: str | None = None
    start: str | None = None  # "YYYY-MM-DDTHH:MM", only for one exact day and hour
    mode: Literal["online", "in_person"] | None = None
    place: str | None = None
    cancel: bool = False


def exact_time(start: str | None) -> str | None:
    """A model-written start time, or None if it isn't a real one."""
    try:
        return datetime.strptime((start or "")[:16], "%Y-%m-%dT%H:%M").isoformat(timespec="minutes")
    except ValueError:
        return None


def _introduce(match: Match) -> None:
    """The invite first, so the email can carry the link. A failed invite doesn't block the intro."""
    link, invited = None, False
    if settings.calendar_invites:
        try:
            link, invited = create_invite(match), True
            match.calendar_event_id = event_for(match)["id"]
        except Exception:
            log.exception("Calendar invite for match %s failed; introducing without it", match.id)
    sent = send_new(*connection_email(match, link, invited))
    match.intro_thread_id, match.intro_active_at = sent.thread_id, datetime.now(UTC)


def calendar_days() -> str:
    """Small models get weekday arithmetic wrong, so they copy dates from this list."""
    return ", ".join(f"{datetime.now(UTC) + timedelta(days=n):%a %d %b = %Y-%m-%d}" for n in range(15))


# The format is never a reason to hold the times back. Online is assumed, as in the invite.
FORMAT_QUESTION = "Would you rather meet online or in person? I'll go with online unless you say otherwise."


def _other_side(side: str) -> str:
    return "b" if side == "a" else "a"


def _first(match: Match, side: str) -> str:
    return getattr(match, f"member_{side}").name.split()[0]


def write_to(session: Session, member: Member, match: Match, text: str) -> None:
    """Reply in the member's own thread where this person was suggested.

    If there is none (they asked for the introduction in another conversation) or it
    has been deleted, start a new one and keep reading it.
    """
    stmt = (
        select(Digest)
        .join(DigestItem)
        .where(Digest.member_id == member.id, DigestItem.match_id == match.id)
        .order_by(Digest.id.desc())
    )
    digest = session.scalars(stmt).first()
    if digest and not digest.gmail_thread_id.startswith(DELETED):
        send_reply(digest.gmail_thread_id, f"{text}\n\n{SIGNATURE}")
        return
    other = match.member_b if member.id == match.member_a_id else match.member_a
    sent = send_new(member.email, f"Meeting {other.name}", f"{text}\n\n{SIGNATURE}")
    fresh = Digest(member_id=member.id, gmail_thread_id=sent.thread_id, sent_at=datetime.now(UTC), closed=True)
    fresh.items = [DigestItem(position=1, match_id=match.id, title=other.name, response="yes")]
    session.add(fresh)


def describe(match: Match, side: str) -> str:
    """Where the arrangement stands, from one side's point of view (for the reply reader)."""
    if match.meeting_time and match.proposed_by != side:
        return f"proposed to them: {match.meeting_time}, {meeting_line(match.meeting_mode, match.meeting_place)}"
    return "waiting for their times and whether online or in person"


def _ask(session: Session, match: Match, side: str, text: str) -> None:
    match.waiting_on, match.asked_at, match.reminded = side, datetime.now(UTC), False
    write_to(session, getattr(match, f"member_{side}"), match, text)


def hold(match: Match, side: str, answer: MeetingAnswer) -> bool:
    """Keep times offered before both have said yes. The first to offer is kept."""
    if match.proposed_by not in (None, side):
        return False
    if answer.time:
        match.meeting_time, match.proposed_by = answer.time, side
        match.meeting_start = exact_time(answer.start)
    if match.proposed_by != side:
        return False
    match.meeting_mode = answer.mode or match.meeting_mode
    match.meeting_place = answer.place or match.meeting_place
    return True


def _suggestion(match: Match, proposer: str) -> str:
    return (
        f"{_first(match, proposer)} suggests {match.meeting_time}, {meeting_line(match.meeting_mode, match.meeting_place)}. "
        "Does that work? If not, tell me what would."
    )


def _start_with_times_on_file(session: Session, match: Match) -> None:
    proposer = match.proposed_by
    other = _other_side(proposer)
    mine = getattr(match, f"member_{proposer}")
    asked = "" if match.meeting_mode else f" {FORMAT_QUESTION}"
    write_to(session, mine, match,
             f"Good news, {_first(match, other)} is in too. I've sent over the times you gave me.{asked}")
    _ask(session, match, other, f"Good news, {_first(match, proposer)} is in too. {_suggestion(match, proposer)}")


def start_scheduling(session: Session, match: Match, now: datetime) -> None:
    match.status = MatchStatus.SCHEDULING
    if match.meeting_time and match.proposed_by:
        _start_with_times_on_file(session, match)
        match.asked_at = now
        return
    other = _first(match, "b")
    _ask(
        session, match, "a",
        f"Good news, {other} is in too. Before I introduce you: when could you meet in the next couple of weeks, "
        "and would you rather meet online or in person? Two or three times is ideal.",
    )
    match.asked_at = now
    write_to(
        session, match.member_b, match,
        f"Good news, {_first(match, 'a')} is in too. I'm checking times and will come back to you before I introduce you.",
    )


def advance(session: Session, match: Match, side: str, answer: MeetingAnswer) -> str | None:
    """Apply one member's answer. Returns what happened, or None if nothing did."""
    if match.status != MatchStatus.SCHEDULING:
        return None
    if answer.cancel:
        match.status = MatchStatus.DECLINED
        setattr(match, f"{side}_answer", "no")
        return "cancelled"
    if side == match.proposed_by and match.waiting_on == _other_side(side) and not answer.time:
        # Their times are already with the other person; this can only be the format.
        if answer.mode or answer.place:
            match.meeting_mode = answer.mode or match.meeting_mode
            match.meeting_place = answer.place or match.meeting_place
            write_to(session, getattr(match, f"member_{side}"), match, "Thanks, I've noted that.")
            return "noted"
        return None
    # Out of turn only counts while nothing is on the table yet.
    if match.waiting_on != side and match.meeting_time:
        return None

    other = _other_side(side)
    mode = answer.mode or match.meeting_mode
    match.meeting_place = answer.place or match.meeting_place

    if answer.accepts and match.meeting_time and match.proposed_by != side:
        start = exact_time(answer.start) or match.meeting_start
        if not start:  # a range or several options: an invite needs one day and hour
            _ask(session, match, side, f"Great. Which exact day and time works best, from {match.meeting_time}?")
            return "asked_which"
        match.meeting_time, match.meeting_mode = answer.time or match.meeting_time, mode or "online"
        match.meeting_start = start
        _introduce(match)
        match.status, match.waiting_on = MatchStatus.SENT, None
        return "introduced"

    if answer.time:
        match.meeting_time, match.proposed_by = answer.time, side
        match.meeting_start = exact_time(answer.start)
    match.meeting_mode = mode
    if not (match.meeting_time and match.proposed_by == side):
        return None  # nothing new to pass on
    asked = "" if mode else f" {FORMAT_QUESTION}"
    write_to(session, getattr(match, f"member_{side}"), match,
             f"Thanks, I've passed that on to {_first(match, other)}.{asked}")
    _ask(session, match, other, _suggestion(match, side))
    return "proposed"


def remind_or_expire(session: Session, match: Match, now: datetime) -> str | None:
    silent = now - match.asked_at
    if silent > timedelta(hours=settings.ask_timeout_hours):
        match.status = MatchStatus.EXPIRED
        return "expired"
    if silent > timedelta(hours=settings.reminder_hours) and not match.reminded:
        other = _first(match, _other_side(match.waiting_on))
        write_to(session, getattr(match, f"member_{match.waiting_on}"), match,
                 f"A quick nudge about meeting {other}: what times work for you?")
        match.reminded = True
        return "reminded"
    return None
