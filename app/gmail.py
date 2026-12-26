import base64
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from email.message import EmailMessage
from email.utils import formataddr, getaddresses, parseaddr
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

from app.config import settings

# gmail.modify covers read, send and labels; calendar.events creates the invites.
# Adding a scope means signing in again: uv run python -m scripts.gmail_auth
SCOPES = [
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/calendar.events",
]
CREDENTIALS_PATH = Path("credentials.json")  # downloaded from Google Cloud
TOKEN_PATH = Path("token.json")  # written by authorize(); holds the refresh token


def authorize() -> Credentials:
    """One-time browser sign-in. Saves the result to token.json."""
    flow = InstalledAppFlow.from_client_secrets_file(str(CREDENTIALS_PATH), SCOPES)
    creds = flow.run_local_server(port=0)
    TOKEN_PATH.write_text(creds.to_json())
    return creds


def load_credentials() -> Credentials:
    """Load token.json, refreshing the access token if it has expired."""
    # No scopes passed: use the ones the token was granted. Asking for more on
    # refresh fails, which would stop email too until someone signed in again.
    creds = Credentials.from_authorized_user_file(str(TOKEN_PATH))
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
        TOKEN_PATH.write_text(creds.to_json())
    return creds


def get_service():
    """A Gmail API client. Call authorize() once first to create token.json."""
    return build("gmail", "v1", credentials=load_credentials(), cache_discovery=False)


# ---------------------------------------------------------------------------
# Reading and sending
# ---------------------------------------------------------------------------


@dataclass
class EmailMsg:
    id: str  # Gmail's id
    thread_id: str
    rfc_id: str  # the Message-ID header, used for threading
    sender: str  # bare address
    subject: str
    sent_at: datetime  # UTC
    text: str  # plain text, quoted history stripped
    from_me: bool


class Sent(NamedTuple):
    message_id: str
    thread_id: str


@lru_cache
def my_address() -> str:
    profile = get_service().users().getProfile(userId="me").execute()
    return profile["emailAddress"].lower()


def _base_address(address: str) -> str:
    """you+tola@gmail.com -> you@gmail.com"""
    local, _, domain = parseaddr(address)[1].lower().partition("@")
    return f"{local.partition('+')[0]}@{domain}"


# A thread the user has deleted from the mailbox keeps its id, with this in front.
DELETED = "deleted:"


def _check_recipient(to: str) -> None:
    if not settings.restrict_to_test_inbox:
        return
    if not settings.test_inbox:
        raise RuntimeError("TEST_INBOX is not set; refusing to send.")
    addresses = [address for _, address in getaddresses([to])]
    allowed = _base_address(settings.test_inbox)
    extra = {a.lower() for a in settings.extra_recipients}
    if not addresses or any(_base_address(a) != allowed and a.lower() not in extra for a in addresses):
        raise RuntimeError(f"Refusing to send to {to}: not the test inbox.")


def may_email(address: str) -> bool:
    """Would the send guard let us write to this address?"""
    try:
        _check_recipient(address)
        return True
    except RuntimeError:
        return False


def search_threads(query: str, limit: int = 25) -> list[str]:
    """Ids of the threads holding messages that match a Gmail search. No model."""
    found = get_service().users().messages().list(userId="me", q=query, maxResults=limit).execute()
    return list(dict.fromkeys(m["threadId"] for m in found.get("messages", [])))


def strip_quoted(text: str) -> str:
    """Keep only what the person wrote, dropping the quoted thread below it."""
    text = re.split(r"\n\s*On .{0,200}?wrote:\s*\n", "\n" + text, maxsplit=1, flags=re.S)[0]
    lines = [line for line in text.splitlines() if not line.startswith(">")]
    return "\n".join(lines).strip()


def _plain_text(payload: dict) -> str:
    data = payload.get("body", {}).get("data")
    if payload.get("mimeType") == "text/plain" and data:
        return base64.urlsafe_b64decode(data).decode("utf-8", errors="replace")
    for part in payload.get("parts", []):
        text = _plain_text(part)
        if text:
            return text
    return ""


def _header(payload: dict, name: str) -> str:
    for h in payload.get("headers", []):
        if h["name"].lower() == name.lower():
            return h["value"]
    return ""


def _parse(raw: dict) -> EmailMsg:
    payload = raw["payload"]
    sender = parseaddr(_header(payload, "From"))[1].lower()
    return EmailMsg(
        id=raw["id"],
        thread_id=raw["threadId"],
        rfc_id=_header(payload, "Message-ID"),
        sender=sender,
        subject=_header(payload, "Subject"),
        sent_at=datetime.fromtimestamp(int(raw["internalDate"]) / 1000, UTC),
        text=strip_quoted(_plain_text(payload)),
        from_me=sender == my_address(),
    )


def get_thread(thread_id: str) -> list[EmailMsg]:
    """All messages in a thread, oldest first. A deleted thread has none."""
    if thread_id.startswith(DELETED):
        return []
    raw = get_service().users().threads().get(userId="me", id=thread_id, format="full").execute()
    return sorted((_parse(m) for m in raw["messages"]), key=lambda m: m.sent_at)


def _send(msg: EmailMessage, thread_id: str | None) -> Sent:
    body: dict = {"raw": base64.urlsafe_b64encode(msg.as_bytes()).decode()}
    if thread_id:
        body["threadId"] = thread_id
    sent = get_service().users().messages().send(userId="me", body=body).execute()
    return Sent(message_id=sent["id"], thread_id=sent["threadId"])


def send_new(to: str | list[str], subject: str, body: str) -> Sent:
    """Start a new thread. A list of addresses puts them all on one email."""
    to = to if isinstance(to, str) else ", ".join(to)
    _check_recipient(to)
    msg = EmailMessage()
    msg["From"] = formataddr((settings.sender_name, my_address()))
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    return _send(msg, thread_id=None)


def send_reply(thread_id: str, body: str, to: list[str] | None = None) -> Sent:
    """Reply inside an existing thread: to whoever last wrote to us, or to `to`."""
    thread = get_thread(thread_id)
    incoming = [m for m in thread if not m.from_me]
    if not incoming:
        raise ValueError("Nobody has written in this thread yet; nothing to reply to.")
    to = ", ".join(to) if to else incoming[-1].sender
    _check_recipient(to)

    subject = thread[0].subject
    msg = EmailMessage()
    msg["From"] = formataddr((settings.sender_name, my_address()))
    msg["To"] = to
    msg["Subject"] = subject if subject.lower().startswith("re:") else f"Re: {subject}"
    msg["In-Reply-To"] = thread[-1].rfc_id
    msg["References"] = " ".join(m.rfc_id for m in thread if m.rfc_id)
    msg.set_content(body)
    return _send(msg, thread_id=thread_id)
