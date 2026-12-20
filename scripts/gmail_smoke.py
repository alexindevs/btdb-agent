"""Hand-driven check of Gmail send, reply and threading. No LLM involved.

  uv run python -m scripts.gmail_smoke send            # opens a thread to your test inbox
  uv run python -m scripts.gmail_smoke show THREAD_ID  # prints every message in it
  uv run python -m scripts.gmail_smoke reply THREAD_ID # agent replies in the same thread

Sends real email, but only to plus-addresses of TEST_INBOX (enforced in
app/gmail.py).
"""

import argparse

from app.config import settings
from app.gmail import get_thread, send_new, send_reply


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["send", "show", "reply"])
    parser.add_argument("thread_id", nargs="?")
    args = parser.parse_args()

    if args.action == "send":
        local, _, domain = (settings.test_inbox or "").partition("@")
        sent = send_new(
            to=f"{local}+smoke@{domain}",
            subject="Smoke test from the Bartime agent",
            body="Hi! This is a plumbing test. Reply to this email with anything.",
        )
        print("Sent. thread_id =", sent.thread_id)
        return

    if not args.thread_id:
        parser.error(f"'{args.action}' needs a THREAD_ID")

    if args.action == "reply":
        sent = send_reply(args.thread_id, "Got your reply. Threading works if you see this under it.")
        print("Replied in thread", sent.thread_id)
        return

    for m in get_thread(args.thread_id):
        who = "AGENT" if m.from_me else "THEM "
        print(f"[{m.sent_at:%H:%M:%S}] {who} {m.sender} | {m.subject}\n    {m.text!r}")


if __name__ == "__main__":
    main()
