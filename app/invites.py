"""The Google Calendar event for an agreed meeting. No model calls.

Both members are attendees and Google emails them the invite. Online meetings get
a Meet link; in-person ones get the place only if someone named it.
"""

from datetime import datetime, timedelta

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from app.config import settings
from app.gmail import _check_recipient, load_credentials
from app.intros import links_block
from app.models import Match


def get_calendar():
    return build("calendar", "v3", credentials=load_credentials(), cache_discovery=False)


def event_for(match: Match) -> dict:
    a, b = match.member_a, match.member_b
    start = datetime.fromisoformat(match.meeting_start)
    end = start + timedelta(minutes=settings.meeting_minutes)
    need, offer = match.need, match.offer
    description = [
        "What to talk about",
        f"{need.member.name.split()[0]} is looking for: {need.description}",
        f"{offer.member.name.split()[0]} can offer: {offer.description}",
        *(block for block in (links_block(a), links_block(b)) if block),
        "Set up by Lagrange, Bartime Debrief.",
    ]
    event = {
        # Our own id, so a retry finds this event instead of creating a second one.
        # Calendar allows only the letters a-v and digits.
        "id": f"btdmatch{match.id}s{start:%Y%m%d%H%M}",
        "summary": f"{a.name} and {b.name}: a Bartime Debrief introduction",
        "description": "\n\n".join(description),
        "start": {"dateTime": start.isoformat(), "timeZone": settings.timezone},
        "end": {"dateTime": end.isoformat(), "timeZone": settings.timezone},
        "attendees": [{"email": a.email}, {"email": b.email}],
    }
    if match.meeting_mode == "online":
        event["conferenceData"] = {
            "createRequest": {"requestId": event["id"], "conferenceSolutionKey": {"type": "hangoutsMeet"}}
        }
    elif match.meeting_place:
        event["location"] = match.meeting_place
    return event


def cancel_invite(event_id: str) -> None:
    """Delete the event; Google tells both people."""
    try:
        get_calendar().events().delete(calendarId="primary", eventId=event_id, sendUpdates="all").execute()
    except HttpError as error:
        if error.resp.status != 410:  # 410: already deleted
            raise


def _length(event: dict) -> timedelta:
    return datetime.fromisoformat(event["end"]["dateTime"]) - datetime.fromisoformat(event["start"]["dateTime"])


def invite_minutes(event_id: str) -> int:
    """How long the event is now, as Google has it."""
    event = get_calendar().events().get(calendarId="primary", eventId=event_id).execute()
    return int(_length(event).total_seconds() // 60)


def resize_invite(event_id: str, minutes: int) -> None:
    """Change how long the event runs, keeping its start, invite and Meet link."""
    events = get_calendar().events()
    event = events.get(calendarId="primary", eventId=event_id).execute()
    ends = datetime.fromisoformat(event["start"]["dateTime"]) + timedelta(minutes=minutes)
    body = {"end": {"dateTime": ends.isoformat(), "timeZone": settings.timezone}}
    events.patch(calendarId="primary", eventId=event_id, body=body, sendUpdates="all").execute()


def move_invite(event_id: str, start: str) -> None:
    """Change the time of the same event, so the invite and Meet link stay.

    It keeps whatever length the event has now, which may have been changed.
    """
    begins = datetime.fromisoformat(start)
    event = get_calendar().events().get(calendarId="primary", eventId=event_id).execute()
    ends = begins + _length(event)
    body = {
        "start": {"dateTime": begins.isoformat(), "timeZone": settings.timezone},
        "end": {"dateTime": ends.isoformat(), "timeZone": settings.timezone},
    }
    get_calendar().events().patch(calendarId="primary", eventId=event_id, body=body, sendUpdates="all").execute()


def create_invite(match: Match) -> str | None:
    """Create the event and send invites. Returns the Meet link, if there is one."""
    event = event_for(match)
    for attendee in event["attendees"]:
        _check_recipient(attendee["email"])  # an invite is an email too
    events = get_calendar().events()
    try:
        created = events.insert(
            calendarId="primary", body=event, sendUpdates="all", conferenceDataVersion=1
        ).execute()
    except HttpError as error:
        if error.resp.status != 409:  # 409: a previous attempt already made it
            raise
        created = events.get(calendarId="primary", eventId=event["id"]).execute()
    return created.get("hangoutLink")
