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
    
    model_config=SettingsConfigDict(env_file=".env", extra="ignore")

settings = Settings()
