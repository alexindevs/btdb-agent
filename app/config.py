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
    
    model_config=SettingsConfigDict(env_file=".env", extra="ignore")

settings = Settings()
