"""How many model requests were sent on a day (UTC, when Groq's daily limit resets).

Shows today, or the most recent day with any requests if today has none.

  uv run python -m scripts.usage                 # today, else the last day there was a run
  uv run python -m scripts.usage --date 2026-12-22
"""

import argparse
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import case, func, select

from app.db import SessionLocal
from app.models import LlmCall

DAILY_LIMIT = 100  # Groq free tier, per model


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--date", type=date.fromisoformat, default=None)
    args = parser.parse_args()
    today = datetime.now(UTC).date()
    with SessionLocal() as session:
        day = args.date
        if day is None:
            latest = session.scalar(select(func.max(LlmCall.created_at)))
            if latest is None:
                print("No requests have been recorded yet.")
                return
            day = min(today, latest.astimezone(UTC).date())
        start = datetime(day.year, day.month, day.day, tzinfo=UTC)
        rows = session.execute(
            select(
                LlmCall.model,
                func.count(),
                func.sum(case((LlmCall.outcome == "ok", 1), else_=0)),
                func.sum(case((LlmCall.outcome == "rate_limited", 1), else_=0)),
                func.coalesce(func.sum(LlmCall.prompt_tokens + LlmCall.completion_tokens), 0),
            )
            .where(LlmCall.created_at >= start, LlmCall.created_at < start + timedelta(days=1))
            .group_by(LlmCall.model)
        ).all()
    if day != today and args.date is None:
        print(f"Nothing recorded today ({today}). Last run: {day}.")
    else:
        print(day)
    if not rows:
        print("No requests recorded that day.")
    for model, total, ok, limited, tokens in rows:
        flag = "  <-- close to the limit" if total >= DAILY_LIMIT * 0.8 else ""
        print(f"{model}: {total}/{DAILY_LIMIT} requests ({ok} ok, {limited} rate limited), {tokens} tokens{flag}")


if __name__ == "__main__":
    main()
