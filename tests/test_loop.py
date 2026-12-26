"""Loop 1 behaviour, with a fake Gmail and a fake model. Free and instant.

Run:  uv run pytest
"""

import itertools
from datetime import UTC, datetime, timedelta

import pytest

from app import loop, threads
from app.agent import Analysis
from app.gmail import EmailMsg, Sent
from app.knowledge import own_entries, public_entries_about, search_knowledge
from app.models import CloseReason, Member, Need, Offer, Thread, ThreadStatus

READY = Analysis(focus="building X", needs=["a cofounder"], offers=["intros"], enough=True)
PARTIAL = Analysis(focus="building X", needs=["a cofounder"])


class FakeWorld:
    """Stands in for Gmail and for the model."""

    def __init__(self):
        self.messages: list[EmailMsg] = []
        self.analysis = Analysis()
        self.analyze_calls = 0
        self.analyze_fails = False
        self.contexts: list = []
        self._ids = itertools.count(1)

    def _add(self, text: str, from_me: bool) -> None:
        self.messages.append(
            EmailMsg(
                id=f"m{next(self._ids)}", thread_id="g1", rfc_id="r", subject="s",
                sender="agent@x.com" if from_me else "member@x.com",
                sent_at=datetime.now(UTC), text=text, from_me=from_me,
            )
        )

    def member_replies(self, text: str = "a reply") -> None:
        self._add(text, from_me=False)

    def agent_emails(self) -> list[str]:
        return [m.text for m in self.messages if m.from_me]

    # the functions loop.py calls
    def send_new(self, to, subject, body):
        self._add(body, True)
        return Sent("x", "g1")

    def send_reply(self, thread_id, body):
        self._add(body, True)
        return Sent("x", thread_id)

    def get_thread(self, thread_id):
        return list(self.messages)

    def analyze(self, member, history):
        self.analyze_calls += 1
        if self.analyze_fails:
            raise RuntimeError("model down")
        return self.analysis

    def write_email(self, member, history, kind, missing=None, context=None):
        self.contexts.append((kind, context))
        return f"<{kind}>"


@pytest.fixture
def world(monkeypatch):
    w = FakeWorld()
    for name in ("send_new", "send_reply", "get_thread", "analyze", "write_email"):
        monkeypatch.setattr(loop, name, getattr(w, name))
    return w


@pytest.fixture
def member(session):
    m = Member(name="Tola", email="t@x.com", headline="h", bio="b")
    session.add(m)
    session.commit()
    return m


def test_start_sends_opening_and_records_it(session, member, world):
    t = loop.start_thread(session, member)
    assert world.agent_emails() == ["<opening>"]
    assert (t.status, t.agent_turns, t.gmail_thread_id) == ("awaiting_reply", 1, "g1")


def test_cannot_start_a_second_open_thread(session, member, world):
    loop.start_thread(session, member)
    with pytest.raises(loop.CannotStart):
        loop.start_thread(session, member)


def test_complete_closes_signs_off_and_saves(session, member, world):
    t = loop.start_thread(session, member)
    world.member_replies()
    world.analysis = READY
    assert loop.process_thread(session, t) == "complete"
    assert world.agent_emails()[-1] == "<closing>"
    assert (t.status, t.close_reason) == ("closed", "complete")
    assert [n.description for n in member.needs] == ["a cofounder"]
    assert [o.description for o in member.offers] == ["intros"]
    assert member.needs[0].status == "open"


def test_followup_and_a_reply_is_never_handled_twice(session, member, world):
    t = loop.start_thread(session, member)
    world.member_replies()
    world.analysis = PARTIAL
    assert loop.process_thread(session, t) == "replied"
    assert world.agent_emails()[-1] == "<followup>" and t.agent_turns == 2
    assert loop.process_thread(session, t) == "no_new_reply"
    assert len(world.agent_emails()) == 2


def test_model_saying_enough_with_nothing_extracted_does_not_close(session, member, world):
    t = loop.start_thread(session, member)
    world.member_replies()
    world.analysis = Analysis(enough=True)  # claims victory, found nothing
    assert loop.process_thread(session, t) == "replied"
    assert t.status == "awaiting_reply"


def test_decline_closes_opts_out_and_keeps_what_was_said(session, member, world):
    t = loop.start_thread(session, member)
    world.member_replies("please stop")
    world.analysis = Analysis(declined=True, needs=["a cofounder"])
    assert loop.process_thread(session, t) == "declined"
    assert world.agent_emails()[-1] == "<decline>"
    assert (t.status, t.close_reason, member.opted_out) == ("closed", "declined", True)
    assert [n.description for n in member.needs] == ["a cofounder"]
    with pytest.raises(loop.CannotStart):
        loop.start_thread(session, member)


def test_turn_cap_ends_with_a_signoff_and_keeps_partial_info(session, member, world):
    t = loop.start_thread(session, member)
    world.analysis = PARTIAL
    outcomes = []
    for _ in range(5):
        world.member_replies()
        outcomes.append(loop.process_thread(session, t))
    assert outcomes == ["replied"] * 4 + ["turn_cap"]
    assert world.agent_emails()[-1] == "<closing>"
    assert t.agent_turns == 6 and t.close_reason == "turn_cap"
    assert [n.description for n in member.needs] == ["a cofounder"]


def test_silence_closes_with_no_email_and_no_model_call(session, member, world):
    t = loop.start_thread(session, member)
    assert loop.close_if_stale(session, t, timeout_hours=0) is True
    assert (t.status, t.close_reason) == ("closed", "timeout")
    assert world.agent_emails() == ["<opening>"]
    assert world.analyze_calls == 0


def test_silence_after_partial_info_keeps_what_was_said(session, member, world):
    t = loop.start_thread(session, member)
    world.member_replies()
    world.analysis = PARTIAL
    loop.process_thread(session, t)
    assert loop.close_if_stale(session, t, timeout_hours=0) is True
    assert t.close_reason == "timeout"
    assert [n.description for n in member.needs] == ["a cofounder"]


def test_thread_not_stale_within_the_window(session, member, world):
    t = loop.start_thread(session, member)
    assert loop.close_if_stale(session, t) is False  # default 12 hours
    assert t.status == "awaiting_reply"


def test_tick_answers_a_reply_before_applying_the_timeout(session, member, world):
    loop.start_thread(session, member)
    world.member_replies()
    world.analysis = READY
    assert loop.tick(session, timeout_hours=0) == ["Tola: complete"]


def test_one_failing_thread_is_isolated_and_left_unchanged(session, member, world):
    t = loop.start_thread(session, member)
    world.member_replies()
    world.analyze_fails = True
    assert loop.tick(session) == ["Tola: error"]
    assert t.status == "awaiting_reply" and t.last_processed_message_id is None


def test_known_needs_and_offers_are_passed_as_context(session, member, world):
    member.needs.append(Need(description="a cofounder"))
    member.offers.append(Offer(description="freight intros"))
    member.needs.append(Need(description="old thing", status="closed"))
    member.threads.append(Thread(status=ThreadStatus.CLOSED))  # we've written before
    session.commit()
    t = loop.start_thread(session, member)
    kind, context = world.contexts[0]
    assert kind == "opening"
    assert context == [
        "They told us earlier that they need: a cofounder",
        "They told us earlier that they can offer: freight intros",
        "They have since told us this is sorted, so don't raise it as open: old thing",
    ]
    world.member_replies()
    world.analysis = PARTIAL
    loop.process_thread(session, t)
    assert world.contexts[-1][0] == "followup" and world.contexts[-1][1] == context


def test_closing_emails_get_no_context(session, member, world):
    member.needs.append(Need(description="a cofounder"))
    session.commit()
    t = loop.start_thread(session, member)
    world.member_replies()
    world.analysis = READY
    loop.process_thread(session, t)
    assert world.contexts[-1] == ("closing", None)


def test_confirming_what_is_on_file_does_not_duplicate_it(session, member, world):
    member.needs.append(Need(description="A cofounder "))
    session.commit()
    t = loop.start_thread(session, member)
    world.member_replies("yes, still true")
    world.analysis = READY  # needs=["a cofounder"], offers=["intros"]
    loop.process_thread(session, t)
    assert len(member.needs) == 1
    assert [o.description for o in member.offers] == ["intros"]


def test_a_member_can_change_their_headline_and_the_old_one_is_kept_private(session, member, world):
    old = member.headline
    t = loop.start_thread(session, member)
    world.member_replies("I got promoted to CTO")
    world.analysis = READY.model_copy(update={"headline": "CTO at a payments company", "bio": "  "})
    loop.process_thread(session, t)
    assert member.headline == "CTO at a payments company"
    assert member.bio  # a blank bio changes nothing
    from app.knowledge import own_entries
    assert any(old in e.text for e in own_entries(member.id))


@pytest.mark.parametrize("needs_reply,days,expected", [(True, 1, True), (False, 1, True), (True, 4, False)])
def test_a_finished_conversation_reopens_only_inside_the_window(session, member, world, needs_reply, days, expected):
    t = loop.start_thread(session, member)
    threads.close(t, CloseReason.COMPLETE)
    session.commit()
    world.member_replies()
    world.analysis = PARTIAL.model_copy(update={"needs_reply": needs_reply})
    sent_before = t.agent_turns
    results = loop.tick(session, now=datetime.now(UTC) + timedelta(days=days))
    assert bool(results) == expected
    assert (t.agent_turns > sent_before) == (expected and needs_reply)


def test_check_in_takes_one_member_at_a_time_and_again_after_two_days(session, member, world, monkeypatch):
    ids = itertools.count()
    monkeypatch.setattr(loop, "send_new", lambda to, subject, body: Sent(f"m{next(ids)}", f"g{next(ids)}"))
    other = Member(name="Other Person", email="o@x.com", headline="h", bio="b")
    session.add(other)
    session.commit()
    assert loop.check_in(session) == [f"{member.name}: checked in"]
    assert loop.check_in(session) == ["Other Person: checked in"]
    assert loop.check_in(session) == []  # both have an open conversation

    for t in session.query(threads.Thread):
        threads.close(t, CloseReason.TIMEOUT)
    session.commit()
    assert loop.check_in(session, now=datetime.now(UTC) + timedelta(hours=47)) == []
    assert len(loop.due_for_check_in(session, now=datetime.now(UTC) + timedelta(hours=49))) == 2


def test_a_thread_never_times_out_on_an_unhandled_reply(session, member, world):
    t = loop.start_thread(session, member)
    world.member_replies()
    assert loop.close_if_stale(session, t, timeout_hours=0) is False
    assert t.status == "awaiting_reply"


def test_interests_are_kept_private_to_the_person_who_said_them(session, member, world):
    loop.start_thread(session, member)
    world.member_replies("I've been getting into pottery")
    world.analysis = Analysis(interests=["Is getting into pottery.", "is getting into pottery."])
    loop.process_thread(session, member.threads[0])

    mine = [e for e in own_entries(member.id) if e.kind == "interest"]
    assert [e.visibility for e in mine] == ["private"]
    assert public_entries_about(member.id) == []
    assert search_knowledge("pottery", member.id + 1) == []
    assert search_knowledge("pottery", member.id)[0].id == mine[0].id


def test_asking_for_something_looks_up_members_who_do_it(session, member, world):
    zainab = Member(name="Zainab Lawal", email="z@example.com", headline="Talent partner", bio="Recruits engineers.")
    zainab.offers.append(Offer(description="Help finding and hiring first engineers."))
    session.add(zainab)
    session.commit()
    loop.start_thread(session, member)
    world.member_replies("Do you know anyone who can help with hiring my first engineers?")
    world.analysis = PARTIAL
    loop.process_thread(session, member.threads[0])

    assert world.contexts[-1][0] == "answer"
    assert any("Zainab Lawal" in line for line in world.contexts[-1][1])


def test_an_offer_is_saved_as_soon_as_it_is_said_and_only_once(session, member, world):
    loop.start_thread(session, member)
    world.member_replies("I'm open to speaking too")
    world.analysis = Analysis(offers=["Open to speaking about my product."])
    assert loop.process_thread(session, member.threads[0]) == "replied"
    assert [(o.description, o.status) for o in member.offers] == [("Open to speaking about my product.", "open")]

    world.member_replies("And that's everything")
    assert loop.process_thread(session, member.threads[0]) == "replied"
    assert len(member.offers) == 1


def test_first_contact_recalls_nothing_even_with_a_profile_on_file(session, member, world):
    member.needs.append(Need(description="a mentor"))
    session.commit()
    loop.start_thread(session, member)
    assert world.contexts[-1] == ("opening", [])

    world.member_replies()
    world.analysis = PARTIAL
    loop.process_thread(session, member.threads[0])
    assert world.contexts[-1] == ("followup", [])
