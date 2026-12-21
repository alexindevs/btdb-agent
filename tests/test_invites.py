"""What goes into a calendar event. Nothing is sent."""

import pytest

from app import invites
from app.config import settings
from app.models import Match, Member, Need, Offer


def make(mode, place=None):
    a = Member(name="Tola X", email="me+tola@gmail.com", headline="h", bio="b")
    b = Member(name="Chidi Y", email="me+chidi@gmail.com", headline="h", bio="b")
    match = Match(id=7, meeting_start="2026-12-22T15:00", meeting_mode=mode, meeting_place=place)
    match.member_a, match.member_b = a, b
    match.need, match.offer = Need(description="an engineer", member=a), Offer(description="engineering", member=b)
    return match


def test_online_events_have_both_people_a_time_a_topic_and_a_meet_link():
    event = invites.event_for(make("online", "ignored"))
    assert [p["email"] for p in event["attendees"]] == ["me+tola@gmail.com", "me+chidi@gmail.com"]
    assert event["start"] == {"dateTime": "2026-12-22T15:00:00", "timeZone": "Africa/Lagos"}
    assert event["end"]["dateTime"] == "2026-12-22T15:45:00"
    assert "an engineer" in event["description"] and "engineering" in event["description"]
    assert "conferenceData" in event and "location" not in event
    assert set(event["id"]) <= set("abcdefghijklmnopqrstuv0123456789")


def test_in_person_has_the_place_only_if_named():
    assert invites.event_for(make("in_person", "Cafe in Yaba"))["location"] == "Cafe in Yaba"
    bare = invites.event_for(make("in_person"))
    assert "location" not in bare and "conferenceData" not in bare


def test_invites_obey_the_test_inbox_guard(monkeypatch):
    monkeypatch.setattr(settings, "test_inbox", "someone-else@gmail.com")
    monkeypatch.setattr(settings, "restrict_to_test_inbox", True)
    with pytest.raises(RuntimeError):
        invites.create_invite(make("online"))
