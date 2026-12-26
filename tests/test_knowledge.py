"""Privacy and retrieval in the knowledge base. Runs locally, no model calls."""

import pytest

from app import knowledge
from app.knowledge import add_entry
from app.loop import member_context
from app.models import Member, Need, Thread, ThreadStatus

ALICE, BOB = 1, 2


@pytest.fixture
def filled():
    add_entry("pub", "Alice asked about raising a seed round.", "meetup_question", "public", "meetup", "2026-12-01", ALICE)
    add_entry("secret", "Bob is running out of money for the startup.", "admin_note", "private", "conversation", "2026-12-02", BOB)
    add_entry("res", "Guide to preparing a pitch deck for investors.", "resource", "public", "library", "2026-11-01")


def ids(snippets):
    return {s.id for s in snippets}


def test_private_entries_never_reach_another_member(filled):
    for query in ("running out of money", "Bob is running out of money for the startup.", "anything"):
        assert "secret" not in ids(knowledge.search_knowledge(query, recipient_id=ALICE, n_results=10))
    assert "secret" not in ids(knowledge.own_entries(ALICE))
    assert knowledge.public_entries_about(BOB) == []


def test_private_entries_are_available_to_their_own_member(filled):
    assert "secret" in ids(knowledge.search_knowledge("money", recipient_id=BOB, n_results=10))
    assert ids(knowledge.own_entries(BOB)) == {"secret"}


def test_search_finds_by_meaning_and_filters_by_kind(filled):
    assert knowledge.search_knowledge("fundraising", recipient_id=ALICE, n_results=1)[0].id in {"pub", "res"}
    assert ids(knowledge.search_knowledge("fundraising", recipient_id=ALICE, kinds=["resource"])) == {"res"}


def test_a_private_entry_must_name_a_member():
    with pytest.raises(ValueError):
        add_entry("x", "t", "admin_note", "private", "conversation", "2026-12-01")


def test_deleting_a_member_removes_their_entries(filled):
    knowledge.delete_member_entries(BOB)
    assert knowledge.own_entries(BOB) == []
    assert ids(knowledge.own_entries(ALICE)) == {"pub"}


def test_email_background_is_short_and_keeps_the_newest(session):
    member = Member(name="Alice", email="a@x.com", headline="h", bio="b")
    member.needs = [Need(description=f"need {i}") for i in range(5)]
    member.threads = [Thread(status=ThreadStatus.CLOSED)]  # recalled only once we have written to them
    session.add(member)
    session.commit()
    add_entry("n", "Savings are running out.", "admin_note", "private", "conversation", "2026-12-09", member.id)
    for day in (1, 2, 3):
        add_entry(f"q{day}", f"question {day}", "meetup_question", "public", "meetup", f"2026-12-0{day}", member.id)

    background = "\n".join(member_context(member))
    assert "Savings" in background  # their own private note may be quoted to them
    assert "need 4" in background and "need 0" not in background
    assert "question 3" in background and "question 2" not in background
