"""Rate limits must not cost anyone an answer. No model, no Gmail."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from openai import RateLimitError

from app import llm
from app.config import settings
from app.gmail import EmailMsg
from app.waiting import HOLDING, send_holding_note, unread


def message(id, text="hi", from_me=False, minutes_ago=10):
    return EmailMsg(id=id, thread_id="t", rfc_id="r", sender="a@x.com", subject="s",
                    sent_at=datetime.now(UTC) - timedelta(minutes=minutes_ago), text=text, from_me=from_me)


def test_unread_is_whatever_came_after_the_last_handled_message():
    thread = [message("1"), message("2", from_me=True), message("3")]
    assert [m.id for m in unread(thread, "1")] == ["3"]
    assert [m.id for m in unread(thread, None)] == ["1", "3"]
    assert unread(thread, "3") == []


def test_one_holding_note_and_only_after_a_wait():
    sent = []
    assert not send_holding_note([message("1", minutes_ago=1)], None, sent.append)
    assert send_holding_note([message("1")], None, sent.append)
    assert not send_holding_note([message("1"), message("2", HOLDING, from_me=True)], None, sent.append)
    assert sent == [HOLDING]


class FakeModels:
    def __init__(self, limited):
        self.limited, self.tried = limited, []
        self.chat = SimpleNamespace(completions=self)

    def create(self, model, **request):
        self.tried.append(model)
        if model in self.limited:
            response = httpx.Response(429, request=httpx.Request("POST", "http://x"))
            raise RateLimitError("Please try again in 14m24s.", response=response, body=None)
        choice = SimpleNamespace(message=SimpleNamespace(content="<think>hm</think>hello"))
        return SimpleNamespace(choices=[choice])


@pytest.fixture
def models(monkeypatch):
    llm._limited.clear()
    monkeypatch.setattr(settings, "llm_model", "mine")
    monkeypatch.setattr(settings, "llm_fallback_models", ["second", "mine", "third"])

    def use(limited):
        fake = FakeModels(limited)
        monkeypatch.setattr(llm, "client", fake)
        return fake

    yield use
    llm._limited.clear()


def test_falls_back_in_order_and_remembers_who_is_limited(models):
    fake = models({"mine"})
    assert llm.complete_text([]) == "hello"
    assert llm.complete_text([]) == "hello"
    assert fake.tried == ["mine", "second", "second"]


def test_when_all_are_limited_it_says_so_and_stops_trying(models):
    fake = models({"mine", "second", "third"})
    with pytest.raises(llm.AllModelsLimited) as limited:
        llm.complete_text([])
    with pytest.raises(llm.AllModelsLimited):
        llm.complete_text([])
    assert fake.tried == ["mine", "second", "third"]
    assert timedelta(minutes=14) < limited.value.until - datetime.now(UTC) <= timedelta(minutes=15)


def test_an_unset_model_goes_straight_to_the_fallbacks(models, monkeypatch):
    fake = models(set())
    monkeypatch.setattr(settings, "llm_model", "")
    llm.complete_text([])
    assert fake.tried == ["second"]
