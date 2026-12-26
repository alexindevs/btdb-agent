import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import settings
from app.db import Base


@pytest.fixture
def session():
    """A fresh in-memory database per test."""
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    with sessionmaker(engine, expire_on_commit=False)() as s:
        yield s


@pytest.fixture(autouse=True)
def no_usage_log(monkeypatch):
    """Tests never write to the real database."""
    from app import llm

    monkeypatch.setattr(llm, "_record", lambda *args, **kwargs: None)


@pytest.fixture(autouse=True)
def temporary_knowledge_base(tmp_path, monkeypatch):
    """Tests never touch the real knowledge base."""
    monkeypatch.setattr(settings, "knowledge_path", str(tmp_path / "chroma"))
