"""Deleted email threads: nothing is lost, and nothing writes into them."""

from datetime import UTC, datetime

import pytest

from app import digest, gmail, meetings
from app.config import settings
from app.gmail import DELETED, Sent
from app.models import Digest, DigestItem, Match, MatchStatus, Member, Need, Offer
from scripts.retire_threads import retire


@pytest.fixture
def pair(session):
    a = Member(name="Ada", email="a@x.com", headline="h", bio="b", needs=[Need(description="n")])
    b = Member(name="Bayo", email="b@x.com", headline="h", bio="b", offers=[Offer(description="o")])
    session.add_all([a, b])
    session.flush()
    match = Match(member_a_id=a.id, member_b_id=b.id, need_id=a.needs[0].id, offer_id=b.offers[0].id,
                  score=90, reason="r", status=MatchStatus.ASKED, a_answer="yes")
    session.add(match)
    session.flush()
    for member, answer in ((a, "yes"), (b, None)):
        d = Digest(member_id=member.id, gmail_thread_id=f"t{member.id}", sent_at=datetime.now(UTC))
        d.items = [DigestItem(position=1, match_id=match.id, title="x", response=answer)]
        session.add(d)
    session.commit()
    return a, b, match


def test_only_the_unanswered_side_is_offered_it_again(session, pair):
    a, b, match = pair
    assert retire(session) == (0, 2, 1)
    assert gmail.get_thread(DELETED + "t1") == []
    assert match.a_answer == "yes"
    assert digest.pick_intros(session) == {b.id: [match]}
    assert retire(session) == (0, 0, 1)  # safe to run again


def test_writing_to_someone_whose_thread_is_gone_starts_a_new_one(session, pair, monkeypatch):
    a, _, match = pair
    retire(session)
    sent = []
    monkeypatch.setattr(meetings, "send_new", lambda to, subject, body: sent.append(to) or Sent("m", "fresh"))
    monkeypatch.setattr(meetings, "send_reply", lambda *args: pytest.fail("replied into a deleted thread"))
    meetings.write_to(session, a, match, "What times work?")
    session.commit()
    assert sent == [a.email]
    assert session.query(Digest).filter_by(gmail_thread_id="fresh").one().items[0].match_id == match.id


def test_an_extra_recipient_is_allowed_only_exactly(monkeypatch):
    monkeypatch.setattr(settings, "restrict_to_test_inbox", True)
    monkeypatch.setattr(settings, "test_inbox", "me@x.com")
    monkeypatch.setattr(settings, "extra_recipients", ["Guest@y.com"])
    gmail._check_recipient("me+ada@x.com, guest@y.com")
    with pytest.raises(RuntimeError):
        gmail._check_recipient("guest+other@y.com")


def test_writing_to_someone_with_no_thread_for_the_match_starts_one(session, monkeypatch):
    a = Member(name="Ada", email="a@x.com", headline="h", bio="b", needs=[Need(description="n")])
    b = Member(name="Bayo", email="b@x.com", headline="h", bio="b", offers=[Offer(description="o")])
    session.add_all([a, b])
    session.flush()
    match = Match(member_a_id=a.id, member_b_id=b.id, need_id=a.needs[0].id, offer_id=b.offers[0].id,
                  score=90, reason="r", status=MatchStatus.SCHEDULING, a_answer="yes", b_answer="yes")
    session.add(match)
    session.commit()
    sent = []
    monkeypatch.setattr(meetings, "send_new", lambda to, subject, body: sent.append(to) or Sent("m", "fresh"))
    meetings.write_to(session, a, match, "What times work?")
    session.commit()
    assert sent == [a.email]
    assert session.query(Digest).filter_by(member_id=a.id).one().items[0].response == "yes"
