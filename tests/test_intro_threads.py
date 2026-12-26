"""Lagrange in introduction threads: silent unless named. No model, no Gmail."""

from datetime import UTC, datetime, timedelta

import pytest

from app import intro_threads
from app.gmail import EmailMsg
from app.knowledge import add_entry
from app.models import Match, Member, Need, Offer
from app.research import findings


class Thread:
    def __init__(self, monkeypatch):
        self.messages, self.replies, self.prompts = [], [], []
        self.next = intro_threads.ThreadReply(reply="Happy to help.")
        self.calendar = []
        monkeypatch.setattr(intro_threads, "cancel_invite", lambda event_id: self.calendar.append(("cancel", event_id)))
        monkeypatch.setattr(intro_threads, "move_invite", lambda event_id, start: self.calendar.append(("move", start)))
        monkeypatch.setattr(intro_threads, "invite_minutes", lambda event_id: 45)
        monkeypatch.setattr(intro_threads, "resize_invite", lambda event_id, minutes: self.calendar.append(("length", minutes)))
        monkeypatch.setattr(intro_threads, "get_thread", lambda thread_id: self.messages)
        monkeypatch.setattr(intro_threads, "send_reply", lambda thread_id, body, to=None: self.replies.append((to, body)))
        monkeypatch.setattr(intro_threads, "complete", self.write)

    def write(self, messages, schema, **kwargs):
        self.prompts.append(messages[-1]["content"])
        return self.next

    def says(self, text, from_me=False, sender="a@x.com"):
        n = len(self.messages) + 1
        self.messages.append(EmailMsg(id=f"m{n}", thread_id="t", rfc_id="r", sender=sender, subject="s",
                                      sent_at=None, text=text, from_me=from_me))


@pytest.fixture
def thread(session, monkeypatch):
    a = Member(name="Tola X", email="a@x.com", headline="h", bio="b", needs=[Need(description="n")])
    b = Member(name="Chidi Y", email="b@x.com", headline="h", bio="b", offers=[Offer(description="o")])
    session.add_all([a, b])
    session.flush()
    session.add(Match(member_a_id=a.id, member_b_id=b.id, need_id=a.needs[0].id, offer_id=b.offers[0].id,
                      score=90, reason="r", status="sent", intro_thread_id="t", intro_active_at=datetime.now(UTC),
                      meeting_time="Tue 3pm", meeting_start="2026-12-22T15:00", calendar_event_id="ev1"))
    session.commit()
    return Thread(monkeypatch)


def test_silent_unless_named(session, thread):
    thread.says("Looking forward to Tuesday!")
    assert intro_threads.process_intro_threads(session) == []
    assert thread.replies == [] and thread.prompts == []


def test_answers_both_once_with_only_the_last_six_messages(session, thread):
    for i in range(1, 9):
        thread.says(f"message {i}.")
    thread.says("Lagrange, what does Chidi do?")
    intro_threads.process_intro_threads(session)
    intro_threads.process_intro_threads(session)
    (to, body), = thread.replies
    assert to == ["a@x.com", "b@x.com"] and body.startswith("Happy to help.")
    assert "message 4." in thread.prompts[0] and "message 3." not in thread.prompts[0]


def test_stops_reading_three_days_after_it_goes_quiet(session, thread):
    thread.says("lagrange?")
    assert intro_threads.process_intro_threads(session, now=datetime.now(UTC) + timedelta(days=4)) == []
    assert thread.replies == []


def the_match(session):
    return session.query(Match).one()


def wants(**kwargs):
    return intro_threads.ThreadReply(**kwargs)


def test_either_person_can_cancel(session, thread):
    thread.next = wants(action="cancel")
    thread.says("Lagrange, please cancel.", sender="b@x.com")
    intro_threads.process_intro_threads(session)
    assert the_match(session).status == "cancelled" and thread.calendar == [("cancel", "ev1")]
    assert "cancelled the meeting at Chidi's request" in thread.replies[0][1]


def test_a_move_needs_the_other_person_to_agree(session, thread):
    thread.next = wants(action="move", time="Thu 5pm", start="2026-12-24T17:00")
    thread.says("Lagrange, can we do Thursday at 5?", sender="a@x.com")
    intro_threads.process_intro_threads(session)
    assert thread.calendar == [] and the_match(session).meeting_time == "Tue 3pm"

    thread.next = wants(action="accept_move")
    thread.says("yes please", sender="a@x.com")  # the asker can't agree for both
    intro_threads.process_intro_threads(session)
    assert thread.calendar == []

    thread.says("Works for me", sender="b@x.com")  # no need to name us while waiting
    intro_threads.process_intro_threads(session)
    assert thread.calendar == [("move", "2026-12-24T17:00")]
    assert the_match(session).meeting_time == "Thu 5pm" and the_match(session).move_start is None


def test_a_vague_new_time_is_asked_about(session, thread):
    thread.next = wants(action="move", time="next week")
    thread.says("Lagrange, can we do next week?")
    intro_threads.process_intro_threads(session)
    assert "exact day and time" in thread.replies[0][1] and the_match(session).move_start is None


def test_a_stranger_cannot_touch_the_meeting(session, thread, monkeypatch):
    monkeypatch.setattr(intro_threads.settings, "restrict_to_test_inbox", False)
    thread.next = wants(action="cancel")
    thread.says("Lagrange, cancel it", sender="stranger@x.com")
    intro_threads.process_intro_threads(session)
    assert the_match(session).status == "sent" and thread.calendar == [] and thread.replies == []


def test_it_looks_up_the_library_and_named_members_but_nothing_private(session, thread):
    femi = Member(name="Femi Z", email="f@x.com", headline="Hiring manager", bio="b")
    session.add(femi)
    session.commit()
    add_entry("talk", "Talk notes: Hiring engineers in Lagos.", "resource", "public", "library", "2026-09-05")
    add_entry("post", "Femi is hiring an engineer.", "linkedin_post", "public", "linkedin", "2026-12-01", femi.id)
    add_entry("secret", "Femi is about to resign.", "admin_note", "private", "conversation", "2026-12-02", femi.id)
    thread.says("Lagrange, any talks on hiring engineers, or notes on Femi?")
    intro_threads.process_intro_threads(session)
    seen = thread.prompts[0]
    assert "Hiring engineers in Lagos" in seen and "Femi is hiring" in seen and "resign" not in seen


@pytest.mark.parametrize("text,looks", [
    ("Lagrange, any talks on hiring?", True),
    ("Lagrange, can you tell me more about Femi?", True),
    ("Lagrange, what resources do you have?", True),
    ("Lagrange, what should a pilot agreement say about data?", True),
    ("Lagrange, can we move to Thursday at 5pm?", False),
    ("Thank you Lagrange, see you there!", False),
])
def test_it_only_looks_things_up_when_asked(session, text, looks):
    add_entry("talk", "Talk notes: Hiring engineers in Lagos.", "resource", "public", "library", "2026-09-05")
    lines, _ = findings(session, [text, "hiring engineers"], text, set())
    assert bool(lines) == looks


def test_the_length_can_be_changed_and_the_model_is_told_the_current_one(session, thread):
    thread.next = wants(action="length", minutes=60)
    thread.says("Lagrange, can the meeting be 4 to 5pm?")
    intro_threads.process_intro_threads(session)
    assert thread.calendar == [("length", 60)]
    assert "45 minutes long" in thread.prompts[0]
    assert "60 minutes" in thread.replies[0][1] and "updated the calendar invite" in thread.replies[0][1]


def test_a_length_without_a_sensible_number_is_asked_about(session, thread):
    thread.next = wants(action="length", minutes=600)
    thread.says("Lagrange, make it much longer")
    intro_threads.process_intro_threads(session)
    assert thread.calendar == [] and "How many minutes" in thread.replies[0][1]
