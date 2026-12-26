from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import SecretStr


class Settings(BaseSettings):
    llm_provider: str = "groq"
    llm_base_url: str
    llm_model: str = ""  # tried first; the fallbacks follow when it is unset or rate limited
    llm_fallback_models: list[str] = ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b"]
    llm_api_key: SecretStr
    database_url: str = "sqlite:///./btdb.db"
    # Inbox you control. Seed members get plus-addresses of it (you+ada@gmail.com).
    test_inbox: str | None = None
    # While True, gmail.py refuses to send to anything except test_inbox
    # (plus-addresses included). Set False only when William goes live.
    restrict_to_test_inbox: bool = True
    # Other addresses that may be emailed while restricted, such as an invited demo
    # member. Exact matches only. Set in .env as a JSON list.
    extra_recipients: list[str] = []
    # Shown as the sender's name in members' inboxes.
    sender_name: str = "Lagrange (Bartime Debrief)"
    # Loop 2. Matches below the threshold are never saved, so never emailed.
    match_score_threshold: int = 70
    # True: new matches are created already approved and go out without review.
    # False: they start pending, and William approves them.
    auto_approve: bool = True
    # shared: one intro email with both people on it.
    # separate: one note to each, no addresses, asking if they want the intro.
    intro_mode: Literal["shared", "separate"] = "shared"
    # How long an intro question (or digest) may go unanswered. Separate from
    # thread_timeout_hours: answering an intro can reasonably take days.
    ask_timeout_hours: float = 72
    # Most of each thing one digest may carry.
    digest_max_intros: int = 3
    digest_max_resources: int = 2
    # A resource is only suggested if it is this close to one of their needs
    # (cosine distance: 0 is identical, 1 is unrelated).
    resource_max_distance: float = 0.58
    # A no, or an unanswered ask, is not forever: the pair can be suggested again
    # after this many days, but only for a different need or offer, and never if
    # someone said not to. DEMO: set REMATCH_AFTER_DAYS=0 in .env to see it at once.
    rematch_after_days: float = 30
    # Silence while arranging a meeting before one reminder.
    reminder_hours: float = 24
    # A finished conversation or settled digest is still read for this long. A new
    # message in that time reopens it; after that it is never read again.
    reopen_days: float = 3
    # When answering a question: how close a knowledge entry must be, and how many.
    research_max_distance: float = 0.75
    research_max_entries: int = 5
    # Check-ins: asking members again what they need and can offer.
    # DEMO values. PRODUCTION: ask each member about monthly (720 hours), a few a
    # day, so needs stay current without emailing everyone or burning model quota.
    check_in_every_hours: float = 48
    check_in_job_hours: float = 1
    check_ins_per_run: int = 1
    # People who write to Lagrange first (app/inbound.py).
    inbound_turn_cap: int = 10  # our emails in one such conversation, the last being a goodbye
    inbound_quiet_hours: float = 48  # silence before one is closed
    # A reply still unhandled after this gets one "I'll come back to you" note.
    holding_after_minutes: float = 5
    # Calendar invites for agreed meetings.
    calendar_invites: bool = True
    meeting_minutes: int = 45
    timezone: str = "Africa/Lagos"
    # Folder holding the vector knowledge base.
    knowledge_path: str = "./chroma"
    # Scheduler (app/main.py): how often to check for replies, and to match + send intros.
    poll_minutes: float = 2
    matching_hours: float = 24
    # Max agent emails per thread, counting the opening email and the final
    # sign-off. 6 = five questions plus a goodbye.
    thread_turn_cap: int = 6
    # Close a thread if the member hasn't replied within this many hours.
    thread_timeout_hours: float = 12
    
    model_config=SettingsConfigDict(env_file=".env", extra="ignore")

settings = Settings()
