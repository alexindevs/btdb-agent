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
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, object_session

from app import threads
from app.agent import Analysis, Kind, analyze, write_email
from app.config import settings
from app.gmail import EmailMsg, get_thread, send_new, send_reply
from app.knowledge import own_entries, remember_interests
from app.llm import report
from app.waiting import send_holding_note, unread
from app.intros import links_block
from app.models import CloseReason, Digest, Member, Need, Offer, Thread, ThreadStatus
from app.research import ASKED_TO_LOOK, findings, mentioned_members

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


def due_for_check_in(session: Session, now: datetime | None = None) -> list[Member]:
    """Who hasn't been asked lately: never asked first, then longest ago."""
    cutoff = (now or datetime.now(UTC)) - timedelta(hours=settings.check_in_every_hours)
    due = []
    for member in session.scalars(select(Member).where(Member.opted_out.is_(False)).order_by(Member.id)):
        if any(t.status != ThreadStatus.CLOSED for t in member.threads):
            continue  # we're already talking
        last = max((t.last_agent_email_at for t in member.threads if t.last_agent_email_at), default=None)
        if last is None or last <= cutoff:
            due.append((last or datetime.min.replace(tzinfo=UTC), member))
    return [member for _, member in sorted(due, key=lambda pair: pair[0])]


def check_in(session: Session, now: datetime | None = None) -> list[str]:
    """Open a conversation with the next few members due (one model call each)."""
    results = []
    for member in due_for_check_in(session, now)[: settings.check_ins_per_run]:
        name = member.name
        try:
            start_thread(session, member)
            results.append(f"{name}: checked in")
        except Exception:
            report(log, "Check-in failed for %s", name)
            session.rollback()
            results.append(f"{name}: error")
    return results


def has_heard_from_us(member: Member, besides: Thread | None = None) -> bool:
    """Have we sent them a conversation or a digest before? Deleted emails still count."""
    if any(t is not besides for t in member.threads):
        return True
    stmt = select(Digest.id).where(Digest.member_id == member.id).limit(1)
    return object_session(member).scalar(stmt) is not None


def member_context(member: Member, current: Thread | None = None) -> list[str]:
    """What an email may recall about the member, kept short on purpose.

    Only the newest few of each, so the prompt doesn't grow with their history.
    Private entries are about this member, so they may be quoted back to them.

    Nothing is recalled on first contact (`current` is the conversation in hand):
    what we hold by then did not come from talking to them.
    """
    if not has_heard_from_us(member, besides=current):
        return []
    needs = [n.description for n in member.needs if n.status == "open"][-2:]
    offers = [o.description for o in member.offers if o.status == "open"][-2:]
    entries = own_entries(member.id, limit=2)

    lines = [f"They told us earlier that they need: {d}" for d in needs]
    lines += [f"They told us earlier that they can offer: {d}" for d in offers]
    lines += [f"{e.attribution} ({e.recorded_at}): {e.text}" for e in entries]
    # Older notes may still mention these, so say plainly that they are over.
    done = [n.description for n in member.needs if n.status == "closed"][-2:]
    lines += [f"They have since told us this is sorted, so don't raise it as open: {d}" for d in done]
    return lines


def save_extraction(member: Member, analysis) -> None:
    """Write what we learned into the needs and offers tables (status=open).

    `analysis` is anything with `needs` and `offers` lists of strings.

    Closes the ones they say no longer apply. An id that isn't theirs does nothing.
    Skips exact repeats of what is open. A rephrased repeat still gets through;
    a smarter merge can come later.
    """
    for items, closed in ((member.needs, analysis.closed_needs), (member.offers, analysis.closed_offers)):
        for item in items:
            if item.id in closed:
                item.status = "closed"
    have_needs = {n.description.strip().lower() for n in member.needs if n.status == "open"}
    have_offers = {o.description.strip().lower() for o in member.offers if o.status == "open"}
    for description in analysis.needs:
        if description.strip().lower() not in have_needs:
            member.needs.append(Need(description=description))
    for description in analysis.offers:
        if description.strip().lower() not in have_offers:
            member.offers.append(Offer(description=description))
    remember_interests(member.id, analysis.interests)
    _update_profile(member, analysis)


def _update_profile(member: Member, analysis) -> None:
    """A member can change their own headline and bio. The old text is kept as a private note."""
    old = []
    for field, label in (("headline", "headline"), ("bio", "bio")):
        new = (getattr(analysis, field, None) or "").strip()
        if new and new != getattr(member, field):
            old.append(f"Their earlier {label} was: {getattr(member, field)}")
            setattr(member, field, new)
    if old:
        remember_interests(member.id, old)


def _answer(session: Session, thread: Thread, member: Member, history: list[EmailMsg]) -> None:
    """Look up what they asked for and reply with what is there, or say there's nothing."""
    said = [m.text for m in history if not m.from_me]
    needs = [n.description for n in member.needs if n.status == "open"][-2:]
    facts, _ = findings(session, [*said[-3:], *needs], said[-1], {member.id}, member.id)
    body = write_email(member, history, "answer", context=facts or ["Nothing was found."])
    named = mentioned_members(session, body, {member.id})
    body = "\n\n".join([body, *(block for m in named if (block := links_block(m)))])
    sent = send_reply(thread.gmail_thread_id, body)
    threads.record_agent_email(thread, sent.thread_id)


def _send(
    thread: Thread,
    member: Member,
    history: list[EmailMsg],
    kind: Kind,
    missing: list[str] | None = None,
    context: list[str] | None = None,
) -> None:
    context = context if kind == "followup" else None
    body = write_email(member, history, kind, missing=missing, context=context)
    sent = send_reply(thread.gmail_thread_id, body)
    threads.record_agent_email(thread, sent.thread_id)


def process_thread(session: Session, thread: Thread, reopened: bool = False) -> str:
    """Handle the newest member reply, if there is an unhandled one.

    Returns what happened: skipped, no_new_reply, replied, complete,
    turn_cap, declined or noted (reopened, but nothing that wants an answer).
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
    context = member_context(member, thread)  # before saving, so what they just said isn't "earlier"
    # Saved on every reply, not only at the end, so matching sees it straight away.
    save_extraction(member, analysis)
    session.flush()  # new rows get their status=open
    asked = bool(ASKED_TO_LOOK.search(from_member[-1].text))

    def reply(kind: Kind, missing: list[str] | None = None) -> None:
        if asked:
            _answer(session, thread, member, history)
        else:
            _send(thread, member, history, kind, missing=missing, context=context)

    if analysis.declined:
        # What they told us is kept. Matching must skip opted-out members.
        member.opted_out = True
        _send(thread, member, history, "decline")
        threads.close(thread, CloseReason.DECLINED)
        outcome = "declined"
    elif reopened and not analysis.needs_reply and not asked:
        threads.close(thread, CloseReason.COMPLETE)
        outcome = "noted"
    elif analysis.ready:
        reply("closing")
        threads.close(thread, CloseReason.COMPLETE)
        outcome = "complete"
    elif threads.next_email_is_final(thread):
        reply("closing")
        threads.close(thread, CloseReason.TURN_CAP)
        outcome = "turn_cap"
    else:
        reply("followup", missing=analysis.missing())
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
    if unread(history, thread.last_processed_message_id):
        return False  # they answered; we just haven't got to it
    if any(not m.from_me for m in history):
        analysis = analyze(thread.member, history)
        if not analysis.declined:
            save_extraction(thread.member, analysis)

    threads.close(thread, CloseReason.TIMEOUT)
    session.commit()
    return True


def _holding(thread: Thread) -> None:
    """Tell someone who is still waiting that we have their message."""
    try:
        history = get_thread(thread.gmail_thread_id)
        send_holding_note(history, thread.last_processed_message_id,
                          lambda body: send_reply(thread.gmail_thread_id, body))
    except Exception:
        log.warning("Couldn't send a holding note", exc_info=True)


def reopen_if_new(session: Session, thread: Thread) -> str | None:
    """Reopen a recently finished thread if the member has written since."""
    from_member = [m for m in get_thread(thread.gmail_thread_id) if not m.from_me]
    if not from_member or from_member[-1].id == thread.last_processed_message_id:
        return None
    threads.reopen(thread)
    session.commit()  # stays open if the model can't answer now, so it's retried
    return process_thread(session, thread, reopened=True)


def _recently_closed(session: Session, now: datetime) -> list[Thread]:
    """Finished within the window. Not those who asked us to stop."""
    stmt = select(Thread).join(Member).where(
        Thread.kind == "checkin",
        Thread.status == ThreadStatus.CLOSED,
        Thread.closed_at > now - timedelta(days=settings.reopen_days),
        Thread.close_reason != CloseReason.DECLINED,
        Member.opted_out.is_(False),
    )
    return list(session.scalars(stmt))


def _open_threads(session: Session) -> list[Thread]:
    stmt = select(Thread).where(Thread.kind == "checkin", Thread.status == ThreadStatus.AWAITING_REPLY)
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
    # Listed first, so a thread closed during this pass isn't read twice.
    finished = _recently_closed(session, now or datetime.now(UTC))
    for thread in _open_threads(session):
        label = thread.member.name
        try:
            results.append(f"{label}: {process_thread(session, thread)}")
        except Exception:
            report(log, "process_thread failed for %s", label)
            session.rollback()
            _holding(thread)
            results.append(f"{label}: error")

    for thread in finished:
        label = thread.member.name
        try:
            if outcome := reopen_if_new(session, thread):
                results.append(f"{label}: reopened, {outcome}")
        except Exception:
            report(log, "reopen_if_new failed for %s", label)
            session.rollback()
            _holding(thread)
            results.append(f"{label}: error")

    for thread in _open_threads(session):
        label = thread.member.name
        try:
            if close_if_stale(session, thread, now, timeout_hours):
                results.append(f"{label}: timeout")
        except Exception:
            report(log, "close_if_stale failed for %s", label)
            session.rollback()
            results.append(f"{label}: error")
    return results
