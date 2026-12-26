"""The service: a FastAPI app that runs both loops on a timer.

  uv run fastapi run app/main.py

Run ONE process. A second process means a second scheduler and duplicate emails.
"""

import logging
from contextlib import asynccontextmanager

from apscheduler.executors.pool import ThreadPoolExecutor
from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import FastAPI

from app.config import settings
from app.db import SessionLocal
from app.digest import process_digest_replies, send_digests
from app.inbound import process_inbound
from app.intro_threads import process_intro_threads
from app.intros import process_intro_replies
from app.loop import check_in, tick
from app.matching import persist_matches, rank_all

logging.basicConfig(level=logging.INFO)
log = logging.getLogger(__name__)


def poll_job() -> None:
    """Loop 1: answer new replies and close silent threads."""
    with SessionLocal() as session:
        for line in tick(session):
            if not line.endswith("no_new_reply"):
                log.info("poll: %s", line)
        for line in process_intro_replies(session):
            log.info("intro: %s", line)
        for line in process_digest_replies(session):
            log.info("digest: %s", line)
        for line in process_intro_threads(session):
            log.info("introduction thread: %s", line)
        for line in process_inbound(session):
            log.info("inbound: %s", line)


def matching_job() -> None:
    """Loop 2: match, then send each member one digest."""
    with SessionLocal() as session:
        created = persist_matches(session, rank_all(session))
        sent = send_digests(session)
    log.info("matching: %d new matches, %d digests sent", len(created), len(sent))


def check_in_job() -> None:
    """Ask whoever is due what they need and can offer now."""
    with SessionLocal() as session:
        for line in check_in(session):
            log.info("check-in: %s", line)


def build_scheduler() -> BackgroundScheduler:
    # One worker thread: jobs never run at the same time, so SQLite isn't
    # written from two places and a thread is never processed twice at once.
    scheduler = BackgroundScheduler(executors={"default": ThreadPoolExecutor(1)})
    options = {"max_instances": 1, "coalesce": True, "misfire_grace_time": None}
    scheduler.add_job(poll_job, "interval", minutes=settings.poll_minutes, id="poll", **options)
    scheduler.add_job(matching_job, "interval", hours=settings.matching_hours, id="matching", **options)
    scheduler.add_job(check_in_job, "interval", hours=settings.check_in_job_hours, id="check_in", **options)
    return scheduler


@asynccontextmanager
async def lifespan(app: FastAPI):
    scheduler = build_scheduler()
    scheduler.start()
    app.state.scheduler = scheduler
    try:
        yield
    finally:
        scheduler.shutdown(wait=False)


app = FastAPI(title="Bartime Debrief agent", lifespan=lifespan)


@app.get("/health")
def health() -> dict:
    jobs = app.state.scheduler.get_jobs()
    return {"ok": True, "next_runs": {job.id: str(job.next_run_time) for job in jobs}}
