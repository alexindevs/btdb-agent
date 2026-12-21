"""Intro emails, the send guard and the scheduler. Nothing is really sent."""

import pytest

from app import gmail, intros
from app.config import settings
from app.gmail import EmailMsg, Sent
from app.main import build_scheduler
from app.models import Match, Member, Need, Offer


@pytest.fixture(autouse=True)
def fake_writer(monkeypatch):
    """No test calls the model."""
    monkeypatch.setattr(intros, "complete_text", lambda messages, **kwargs: "PITCH")


@pytest.fixture
def outbox(monkeypatch):
    sent = []

    def fake_send(to, subject, body):
        sent.append((to, subject, body))
        return Sent(f"m{len(sent)}", f"t{len(sent)}")

    monkeypatch.setattr(intros, "send_new", fake_send)
    return sent


def make_match(session, name_a, name_b, status="approved"):
    a = Member(name=f"{name_a} X", email=f"{name_a}@x.com", headline="h", bio="b")
    b = Member(name=f"{name_b} Y", email=f"{name_b}@x.com", headline="h", bio="b")
    a.needs = [Need(description="need")]
    b.offers = [Offer(description="offer")]
    session.add_all([a, b])
    session.flush()
    m = Match(member_a_id=a.id, member_b_id=b.id, need_id=a.needs[0].id, offer_id=b.offers[0].id,
              score=90, reason="Because.", status=status)
    session.add(m)
    session.commit()
    return m


def test_one_shared_email_per_match_and_a_second_run_sends_nothing(session, outbox):
    for pair in (("a", "b"), ("c", "d"), ("e", "f")):
        make_match(session, *pair)
    assert len(intros.send_intros(session, "shared")) == 3
    assert [to for to, _, _ in outbox] == [["a@x.com", "b@x.com"], ["c@x.com", "d@x.com"], ["e@x.com", "f@x.com"]]
    assert intros.send_intros(session, "shared") == []
    assert len(outbox) == 3


def test_separate_mode_writes_to_each_without_sharing_addresses(session, outbox):
    m = make_match(session, "a", "b")
    intros.send_intros(session, "separate")
    assert [to for to, _, _ in outbox] == [["a@x.com"], ["b@x.com"]]
    assert all("@x.com" not in body for _, _, body in outbox)
    assert all("PITCH" in body and "Because." not in body for _, _, body in outbox)  # ranker's verdict not pasted
    assert m.status == "asked"
    assert (m.a_gmail_thread_id, m.b_gmail_thread_id) == ("t1", "t2")


def test_pending_and_rejected_are_not_sent(session, outbox):
    make_match(session, "a", "b", status="pending")
    make_match(session, "c", "d", status="rejected")
    assert intros.send_intros(session, "shared") == [] and outbox == []


def test_opted_out_after_matching_is_not_sent(session, outbox):
    m = make_match(session, "a", "b")
    m.member_b.opted_out = True
    session.commit()
    assert intros.send_intros(session, "shared") == [] and outbox == []


def test_a_failed_send_stays_approved_and_others_still_go(session, monkeypatch):
    first = make_match(session, "a", "b")
    make_match(session, "c", "d")

    def flaky(to, subject, body):
        if "a@x.com" in to:
            raise RuntimeError("gmail down")

    monkeypatch.setattr(intros, "send_new", flaky)
    assert len(intros.send_intros(session, "shared")) == 1
    assert session.get(Match, first.id).status == "approved"


def test_guard_checks_every_recipient(monkeypatch):
    monkeypatch.setattr(settings, "test_inbox", "me@gmail.com")
    monkeypatch.setattr(settings, "restrict_to_test_inbox", True)
    gmail._check_recipient("me+a@gmail.com, me+b@gmail.com")
    for bad in ("me+a@gmail.com, stranger@x.com", "stranger@x.com, me@gmail.com", ""):
        with pytest.raises(RuntimeError):
            gmail._check_recipient(bad)


def test_scheduler_has_both_jobs():
    assert {job.id for job in build_scheduler().get_jobs()} == {"poll", "matching"}


class Replies:
    """Fake inbox: thread id -> the member's reply, and a fake classifier."""

    def __init__(self, monkeypatch):
        self.by_thread: dict[str, str] = {}
        self.classified = 0
        self.notes: list[str] = []
        monkeypatch.setattr(intros, "get_thread", self.get_thread)
        monkeypatch.setattr(intros, "classify", self.classify)
        monkeypatch.setattr(intros, "send_reply", lambda thread_id, body: self.notes.append(thread_id))

    def get_thread(self, thread_id):
        text = self.by_thread.get(thread_id)
        if text is None:
            return []
        return [EmailMsg(id=f"r-{thread_id}", thread_id=thread_id, rfc_id="r", sender="m@x.com",
                         subject="s", sent_at=None, text=text, from_me=False)]

    def classify(self, text):
        self.classified += 1
        return text  # tests write the answer itself as the reply


@pytest.fixture
def asked(session, outbox, monkeypatch):
    m = make_match(session, "a", "b")
    intros.send_intros(session, "separate")
    outbox.clear()
    return m, Replies(monkeypatch)


def test_one_yes_shares_nothing(session, outbox, asked):
    m, replies = asked
    replies.by_thread["t1"] = "yes"
    assert intros.process_intro_replies(session) == []
    assert outbox == [] and m.status == "asked"


def test_both_yes_sends_both_addresses_once(session, outbox, asked):
    m, replies = asked
    replies.by_thread.update(t1="yes", t2="yes")
    assert intros.process_intro_replies(session) == ["a X + b Y: introduced"]
    (to, _, body), = outbox
    assert to == ["a@x.com", "b@x.com"] and "a@x.com" in body and "b@x.com" in body
    assert m.status == "sent"
    assert intros.process_intro_replies(session) == [] and len(outbox) == 1


def test_a_no_shares_nothing_and_tells_the_one_who_said_yes(session, outbox, asked):
    m, replies = asked
    replies.by_thread.update(t1="yes", t2="no")
    intros.process_intro_replies(session)
    assert outbox == [] and replies.notes == ["t1"] and m.status == "declined"


def test_stop_opts_the_member_out(session, outbox, asked):
    m, replies = asked
    replies.by_thread["t2"] = "stop"
    intros.process_intro_replies(session)
    assert m.member_b.opted_out and m.b_answer == "no" and outbox == []


def test_an_unclear_reply_is_read_only_once(session, outbox, asked):
    m, replies = asked
    replies.by_thread["t1"] = "unclear"
    intros.process_intro_replies(session)
    intros.process_intro_replies(session)
    assert replies.classified == 1 and m.a_answer is None and outbox == []


def test_a_gendered_pronoun_is_rewritten_or_the_email_is_held(session, outbox, monkeypatch):
    m = make_match(session, "a", "b")
    drafts = iter(["b can use his network.", "b can use their network."])
    monkeypatch.setattr(intros, "complete_text", lambda messages, **kwargs: next(drafts))
    assert intros.write_pitch(m, m.member_a) == "b can use their network."

    monkeypatch.setattr(intros, "complete_text", lambda messages, **kwargs: "Ask her.")
    assert intros.send_intros(session, "shared") == []
    assert outbox == [] and m.status == "approved"


def test_one_answer_is_kept_when_reading_the_other_fails(session, outbox, asked, monkeypatch):
    m, replies = asked
    replies.by_thread.update(t1="yes", t2="yes")

    def rate_limited_on_second(text):
        replies.classified += 1
        if replies.classified == 2:
            raise RuntimeError("429")
        return text

    monkeypatch.setattr(intros, "classify", rate_limited_on_second)
    assert intros.process_intro_replies(session) == ["a X + b Y: error"]
    assert m.a_answer == "yes" and outbox == []
    assert intros.process_intro_replies(session) == ["a X + b Y: introduced"]
    assert replies.classified == 3  # the first side was not paid for twice


def test_an_unclear_reply_gets_exactly_one_nudge(session, outbox, asked, monkeypatch):
    m, replies = asked
    replies.by_thread["t1"] = "unclear"
    intros.process_intro_replies(session)
    assert replies.notes == ["t1"]

    def thread_with_earlier_nudge(thread_id):
        if thread_id != "t1":
            return []
        mk = lambda i, text, me: EmailMsg(id=i, thread_id="t1", rfc_id="r", sender="s", subject="s",
                                          sent_at=None, text=text, from_me=me)
        return [mk("n", intros.NUDGE, True), mk("r2", "unclear", False)]

    monkeypatch.setattr(intros, "get_thread", thread_with_earlier_nudge)
    intros.process_intro_replies(session)
    assert replies.notes == ["t1"] and m.a_answer is None


def test_an_unanswered_ask_expires_and_the_yes_side_is_told(session, outbox, asked):
    m, replies = asked
    replies.by_thread["t1"] = "yes"
    assert intros.process_intro_replies(session) == []  # still inside the window
    assert intros.process_intro_replies(session, timeout_hours=0) == ["a X + b Y: expired"]
    assert m.status == "expired" and replies.notes == ["t1"] and outbox == []


def test_replies_are_read_before_expiring(session, outbox, asked):
    m, replies = asked
    replies.by_thread.update(t1="yes", t2="yes")
    assert intros.process_intro_replies(session, timeout_hours=0) == ["a X + b Y: introduced"]
