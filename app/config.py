from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import SecretStr


class Settings(BaseSettings):
    llm_provider: str = "groq"
    llm_base_url: str
    llm_model: str
    llm_api_key: SecretStr
    database_url: str = "sqlite:///./btdb.db"
    # Inbox you control. Seed members get plus-addresses of it (you+ada@gmail.com).
    test_inbox: str | None = None
    # While True, gmail.py refuses to send to anything except test_inbox
    # (plus-addresses included). Set False only when William goes live.
    restrict_to_test_inbox: bool = True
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
