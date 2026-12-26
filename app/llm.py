"""The model client, with fallback across models when one is rate limited."""

import json
import logging
import re
import sys
from datetime import UTC, datetime, timedelta

from openai import BadRequestError, NotFoundError, OpenAI, RateLimitError
from pydantic import BaseModel, ValidationError

from app.config import settings
from app.db import SessionLocal
from app.models import LlmCall

log = logging.getLogger(__name__)

# One shared client. The SDK retries a transient network error once; rate limits
# are handled below. The timeout stops one stuck call from freezing a demo.
client = OpenAI(
    base_url=settings.llm_base_url,
    api_key=settings.llm_api_key.get_secret_value(),
    max_retries=1,
    timeout=30.0,
)


class AllModelsLimited(Exception):
    """Every model is rate limited. Nothing more is sent until one frees up."""

    def __init__(self, until: datetime) -> None:
        self.until = until
        super().__init__(f"All models are rate limited until about {until.astimezone():%H:%M}.")


_limited: dict[str, datetime] = {}  # model -> not to be tried before


def _wait_seconds(error: Exception) -> float:
    """How long the provider says to wait; a minute if it doesn't say."""
    header = getattr(getattr(error, "response", None), "headers", {}).get("retry-after")
    if header and header.replace(".", "", 1).isdigit():
        return float(header)
    if told := re.search(r"try again in (?:(\d+)h)?(?:(\d+)m(?!s))?(?:([\d.]+)s)?", str(error)):
        hours, minutes, seconds = (float(part or 0) for part in told.groups())
        if total := hours * 3600 + minutes * 60 + seconds:
            return total
    return 60


def _record(model: str, outcome: str, usage=None) -> None:
    """Count one request. Never lets a bookkeeping failure stop an email."""
    try:
        with SessionLocal() as session:
            session.add(
                LlmCall(
                    model=model,
                    outcome=outcome,
                    prompt_tokens=getattr(usage, "prompt_tokens", None),
                    completion_tokens=getattr(usage, "completion_tokens", None),
                )
            )
            session.commit()
    except Exception:
        log.warning("Could not record a model request", exc_info=True)


def _create(**request):
    """One chat call on the first model that isn't limited: LLM_MODEL, then the fallbacks."""
    models = list(dict.fromkeys(m for m in [settings.llm_model, *settings.llm_fallback_models] if m))
    now = datetime.now(UTC)
    for model in models:
        if _limited.get(model, now) > now:
            continue  # still cooling down: don't spend a request finding out
        try:
            response = client.chat.completions.create(model=model, **request)
        except (RateLimitError, NotFoundError) as error:
            _record(model, "not_found" if isinstance(error, NotFoundError) else "rate_limited")
            wait = 3600 if isinstance(error, NotFoundError) else _wait_seconds(error)
            _limited[model] = datetime.now(UTC) + timedelta(seconds=wait)
            log.warning("%s is unavailable for %.0fs; trying the next model", model, wait)
            continue
        except BadRequestError:
            _record(model, "rejected")
            raise
        except Exception:
            _record(model, "error")
            raise
        _record(model, "ok", getattr(response, "usage", None))
        _strip_thinking(response)
        return response
    until = min((_limited[m] for m in models if m in _limited), default=now + timedelta(minutes=1))
    raise AllModelsLimited(until)


def _strip_thinking(response) -> None:
    """Some models (Qwen) put their reasoning in the reply between <think> tags."""
    message = response.choices[0].message
    if message.content and "</think>" in message.content:
        message.content = message.content.split("</think>")[-1]


def report(logger: logging.Logger, message: str, *args) -> None:
    """For an except block: one line for a rate limit, the traceback for anything else."""
    error = sys.exception()
    if isinstance(error, AllModelsLimited):
        logger.warning(message + ": %s", *args, error)
    else:
        logger.exception(message, *args)


def complete[T: BaseModel](
    messages: list[dict], schema: type[T], temperature: float | None = None
) -> T:
    """Send messages to the model and return a validated `schema` instance.

    This function adds a system message with the JSON Schema (which also
    satisfies JSON mode's "the word JSON must appear" rule), so callers
    don't need to describe the output format.
    If the reply fails validation, it retries once, showing the model its
    bad reply and the error. A second failure raises ValidationError.
    """
    schema_message = {
        "role": "system",
        "content": (
            "Reply with a single JSON object that matches this JSON Schema, "
            "and nothing else:\n" + json.dumps(schema.model_json_schema())
        ),
    }
    convo = [schema_message, *messages]

    for attempt in range(2):
        try:
            response = _create(
                messages=convo,
                response_format={"type": "json_object"},
                **({} if temperature is None else {"temperature": temperature}),
            )
        except BadRequestError as e:
            # The provider rejected the generation itself as invalid JSON, so
            # there is no reply to show the model. Any other 400 is our bug.
            if e.code != "json_validate_failed" or attempt == 1:
                raise
            convo = [
                *convo,
                {
                    "role": "user",
                    "content": "Your last reply was not valid JSON. "
                    "Return a single valid JSON object only.",
                },
            ]
            continue
        reply = response.choices[0].message.content or ""
        try:
            return schema.model_validate_json(reply)
        except ValidationError as e:
            if attempt == 1:
                raise
            convo = [
                *convo,
                {"role": "assistant", "content": reply},
                {
                    "role": "user",
                    "content": (
                        f"That reply failed validation:\n{e}\n"
                        "Return corrected JSON only."
                    ),
                },
            ]


def complete_text(messages: list[dict], temperature: float = 0.9) -> str:
    """Plain-prose reply, for writing emails. No JSON mode and no schema.

    A higher temperature gives more varied phrasing across emails.
    """
    for _ in range(2):  # small reasoning models sometimes return nothing
        response = _create(messages=messages, temperature=temperature)
        if text := (response.choices[0].message.content or "").strip():
            return text
    raise ValueError("The model returned an empty reply twice.")
