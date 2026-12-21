"""Loop 1: the email conversations.

start_thread()   opens a conversation with one member.
process_thread() handles a new reply: answer, or close.
close_if_stale() closes a thread whose member has gone silent.
tick()           one polling pass over every open thread (what a scheduler runs).

State rules (turn cap, timeout, legal transitions) live in app/threads.py.
The model only decides what the member told us and whether that is enough.

KNOWN GAP (accepted for the demo): the email is sent first and the database is
committed second. A crash between the two leaves the thread unrecorded, so the
next run sends a duplicate. In production, use an outbox with idempotent sends:
  1. In ONE transaction, insert an outbox row (thread, body, a unique key we
     generate, status=pending) and commit. Nothing has been sent yet.
  2. Send it with our own Message-ID header set to that key.
  3. Mark the row sent, record the Gmail IDs, and update the thread.
  4. A recovery job picks up rows stuck in pending. Before resending it asks
     Gmail whether the message exists (search "rfc822msgid:<key>"). If it does,
     it only completes step 3. If not, it sends. Sends then happen at least
     once, and the Message-ID lookup stops duplicates.
Gmail has no native idempotency key, so the lookup is what makes it safe.
"""

import logging
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import threads
from app.agent import Analysis, Kind, analyze, write_email
from app.gmail import EmailMsg, get_thread, send_new, send_reply
from app.models import CloseReason, Member, Need, Offer, Thread, ThreadStatus

log = logging.getLogger(__name__)

SUBJECT = "Hello from Bartime Debrief"


class CannotStart(Exception):
    """The member can't be contacted right now."""


def start_thread(session: Session, member: Member) -> Thread:
    if member.opted_out:
        raise CannotStart(f"{member.name} has opted out.")
    if any(t.status != ThreadStatus.CLOSED for t in member.threads):
        raise CannotStart(f"{member.name} already has an open thread.")

    body = write_email(member, [], "opening", context=member_context(member))
    sent = send_new(member.email, SUBJECT, body)

    thread = Thread(member=member)
    session.add(thread)
    session.flush()  # applies the column defaults (status=new) before we use them
    threads.record_agent_email(thread, sent.thread_id)
    session.commit()
    return thread


def member_context(member: Member) -> list[str]:
    """What we already know about the member from earlier, worded as their own words."""
    lines = [f"They told us earlier that they need: {n.description}" for n in member.needs if n.status == "open"]
    lines += [f"They told us earlier that they can offer: {o.description}" for o in member.offers if o.status == "open"]
    return lines


def _save_extraction(member: Member, analysis: Analysis) -> None:
    """Write what we learned into the needs and offers tables (status=open).

    Skips exact repeats of what is already on file. A rephrased repeat still
    gets through; a smarter merge can come later.
    """
    have_needs = {n.description.strip().lower() for n in member.needs}
    have_offers = {o.description.strip().lower() for o in member.offers}
    for description in analysis.needs:
        if description.strip().lower() not in have_needs:
            member.needs.append(Need(description=description))
    for description in analysis.offers:
        if description.strip().lower() not in have_offers:
            member.offers.append(Offer(description=description))


def _send(
    thread: Thread,
    member: Member,
    history: list[EmailMsg],
    kind: Kind,
    missing: list[str] | None = None,
) -> None:
    context = member_context(member) if kind == "followup" else None
    body = write_email(member, history, kind, missing=missing, context=context)
    sent = send_reply(thread.gmail_thread_id, body)
    threads.record_agent_email(thread, sent.thread_id)


def process_thread(session: Session, thread: Thread) -> str:
    """Handle the newest member reply, if there is an unhandled one.

    Returns what happened: skipped, no_new_reply, replied, complete,
    turn_cap or declined.
    """
    if thread.status != ThreadStatus.AWAITING_REPLY or not thread.gmail_thread_id:
        return "skipped"

    history = get_thread(thread.gmail_thread_id)
    from_member = [m for m in history if not m.from_me]
    if not from_member or from_member[-1].id == thread.last_processed_message_id:
        return "no_new_reply"

    member = thread.member
    thread.last_processed_message_id = from_member[-1].id
    analysis = analyze(member, history)

    if analysis.declined:
        # Keep what they told us earlier. Matching must skip opted-out members.
        _save_extraction(member, analysis)
        member.opted_out = True
        _send(thread, member, history, "decline")
        threads.close(thread, CloseReason.DECLINED)
        outcome = "declined"
    elif analysis.ready:
        _save_extraction(member, analysis)
        _send(thread, member, history, "closing")
        threads.close(thread, CloseReason.COMPLETE)
        outcome = "complete"
    elif threads.next_email_is_final(thread):
        _save_extraction(member, analysis)  # keep whatever we did learn
        _send(thread, member, history, "closing")
        threads.close(thread, CloseReason.TURN_CAP)
        outcome = "turn_cap"
    else:
        _send(thread, member, history, "followup", missing=analysis.missing())
        outcome = "replied"

    session.commit()
    return outcome


def close_if_stale(
    session: Session,
    thread: Thread,
    now: datetime | None = None,
    timeout_hours: float | None = None,
) -> bool:
    """Close a silent thread. Sends no email. Returns True if it closed."""
    if not threads.is_timed_out(thread, now, timeout_hours):
        return False

    # If the member said something earlier, keep it. One model call, only then.
    history = get_thread(thread.gmail_thread_id)
    if any(not m.from_me for m in history):
        analysis = analyze(thread.member, history)
        if not analysis.declined:
            _save_extraction(thread.member, analysis)

    threads.close(thread, CloseReason.TIMEOUT)
    session.commit()
    return True


def _open_threads(session: Session) -> list[Thread]:
    stmt = select(Thread).where(Thread.status == ThreadStatus.AWAITING_REPLY)
    return list(session.scalars(stmt))


def tick(
    session: Session,
    now: datetime | None = None,
    timeout_hours: float | None = None,
) -> list[str]:
    """One pass: answer new replies first, then close threads that stayed silent.

    Replies go first so a member who answers just after the deadline still wins.
    One broken thread is logged and skipped, not allowed to stop the rest.
    """
    results = []
    for thread in _open_threads(session):
        label = thread.member.name
        try:
            results.append(f"{label}: {process_thread(session, thread)}")
        except Exception:
            log.exception("process_thread failed for %s", label)
            session.rollback()
            results.append(f"{label}: error")

    for thread in _open_threads(session):
        label = thread.member.name
        try:
            if close_if_stale(session, thread, now, timeout_hours):
                results.append(f"{label}: timeout")
        except Exception:
            log.exception("close_if_stale failed for %s", label)
            session.rollback()
            results.append(f"{label}: error")
    return results
