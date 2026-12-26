"""Loop 2: find pairs of members who should meet.

rank_all()        one model call per eligible member; returns every pair the
                  model considered, best first. Writes nothing.
persist_matches() keeps pairs at or above the score threshold, skips pairs that
                  already have a match row, and saves the rest.

Matches are built from needs and offers only, never from private notes.
"""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.llm import complete, report
from app.models import DigestItem, Match, MatchStatus, Member, Need, Offer

log = logging.getLogger(__name__)

MAX_CANDIDATES = 5


class Candidate(BaseModel):
    member_id: int
    need_id: int
    offer_id: int
    score: int = Field(ge=0, le=100)
    reason: str


class Ranking(BaseModel):
    candidates: list[Candidate] = Field(default_factory=list)


@dataclass
class ScoredPair:
    member_a_id: int  # always the lower id
    member_b_id: int
    need_id: int
    offer_id: int
    score: int
    reason: str


RANKER_PROMPT = """You help a community introduce people who should meet. You are given one member (ME) and everyone else (OTHERS). Each person lists open needs and offers, each with an id.

A good match is when what one person needs is something the other can actually offer. Check both directions: ME's needs against OTHERS' offers, and ME's offers against OTHERS' needs.

Score each candidate from 0 to 100:
- 90 to 100: the offer directly and specifically solves the need.
- 70 to 89: a strong fit with a small gap.
- 40 to 69: related topic but not a real fit.
- 0 to 39: no meaningful fit.

Respect every limit an offer states, such as "only X" or "not Y": a need outside that limit scores below 40, even if the topic sounds close. Do not reward shared keywords. Check the kind of help, the level, the sector and whether the person is actually available to give it. For example, someone who wants a full-time marketing hire is not a fit for someone offering weekend mentoring.

Return at most 5 candidates, best first, and only people you would genuinely consider. Use only the ids shown. Each candidate names one need and one offer, and they must belong to different people: ME and the candidate. The reason is one plain sentence on why these two should meet, using only their stated needs and offers. Refer to people by their names, never by member numbers or ids. Use the pronouns shown beside each name, and their name or "they" where none are shown. No flattery."""


@dataclass
class Pool:
    members: dict[int, Member]
    needs: dict[int, Need]
    offers: dict[int, Offer]


def build_pool(session: Session) -> Pool:
    """Everyone eligible: not opted out, and with at least one open need or offer."""
    members = {
        m.id: m for m in session.scalars(select(Member).where(Member.opted_out.is_(False)))
    }
    needs = {
        n.id: n
        for n in session.scalars(select(Need).where(Need.status == "open"))
        if n.member_id in members
    }
    offers = {
        o.id: o
        for o in session.scalars(select(Offer).where(Offer.status == "open"))
        if o.member_id in members
    }
    active = {n.member_id for n in needs.values()} | {o.member_id for o in offers.values()}
    return Pool({i: m for i, m in members.items() if i in active}, needs, offers)


def _describe(member: Member, pool: Pool) -> str:
    lines = [f"Member {member.id}: {member.described}, {member.headline}"]
    lines += [f"  need {n.id}: {n.description}" for n in pool.needs.values() if n.member_id == member.id]
    lines += [f"  offer {o.id}: {o.description}" for o in pool.offers.values() if o.member_id == member.id]
    return "\n".join(lines)


def rank_member(me: Member, pool: Pool) -> list[Candidate]:
    """One model call. Drops anything the model made up or got backwards."""
    others = "\n\n".join(_describe(m, pool) for m in pool.members.values() if m.id != me.id)
    messages = [
        {"role": "system", "content": RANKER_PROMPT},
        {"role": "user", "content": f"ME:\n{_describe(me, pool)}\n\nOTHERS:\n{others}"},
    ]
    ranking = complete(messages, Ranking, temperature=0)

    valid = []
    for c in ranking.candidates[:MAX_CANDIDATES]:
        need, offer = pool.needs.get(c.need_id), pool.offers.get(c.offer_id)
        if need and offer and c.member_id == me.id:
            # Small models often put ME's id here. The need and offer already
            # say who the other person is, so read it from them.
            others = {need.member_id, offer.member_id} - {me.id}
            if len(others) == 1:
                c.member_id = others.pop()
        if (
            c.member_id == me.id
            or c.member_id not in pool.members
            or need is None
            or offer is None
            or {need.member_id, offer.member_id} != {me.id, c.member_id}
        ):
            log.warning("Dropped an invalid candidate for member %s: %s", me.id, c)
            continue
        valid.append(c)
    return valid


def rank_all(session: Session, only: set[int] | None = None) -> list[ScoredPair]:
    """Rank every eligible member, or just those in `only` (still against everyone).

    A pair seen from both sides keeps its higher score.
    """
    pool = build_pool(session)
    best: dict[tuple[int, int], ScoredPair] = {}
    for me in pool.members.values():
        if only is not None and me.id not in only:
            continue
        try:
            candidates = rank_member(me, pool)
        except Exception:
            report(log, "Ranking failed for member %s; skipping them this run", me.id)
            continue
        for c in candidates:
            a, b = sorted((me.id, c.member_id))
            pair = ScoredPair(a, b, c.need_id, c.offer_id, c.score, c.reason)
            if (a, b) not in best or pair.score > best[(a, b)].score:
                best[(a, b)] = pair
    return sorted(best.values(), key=lambda p: p.score, reverse=True)


def _may_return(old: Match, p: ScoredPair) -> bool:
    """A declined or expired pair, not ruled out, after a while, for a different need or offer."""
    return (
        old.status in (MatchStatus.DECLINED, MatchStatus.EXPIRED)
        and not old.never_again
        and (old.need_id, old.offer_id) != (p.need_id, p.offer_id)
        and datetime.now(UTC) - old.updated_at >= timedelta(days=settings.rematch_after_days)
    )


def _revive(session: Session, old: Match, p: ScoredPair, auto: bool) -> None:
    """Start the pair over on the new need. What was offered before no longer counts."""
    old.need_id, old.offer_id, old.score, old.reason = p.need_id, p.offer_id, p.score, p.reason
    old.status = MatchStatus.APPROVED if auto else MatchStatus.PENDING
    old.a_answer = old.b_answer = old.asked_at = old.waiting_on = old.proposed_by = None
    old.meeting_time = old.meeting_start = old.meeting_mode = old.meeting_place = None
    old.reminded = False
    for item in session.scalars(select(DigestItem).where(DigestItem.match_id == old.id)):
        item.response = "lapsed"  # so a new digest may offer them again


def persist_matches(
    session: Session,
    ranked: list[ScoredPair],
    threshold: int | None = None,
    auto_approve: bool | None = None,
) -> list[Match]:
    """Save pairs at or above the threshold that have no match row yet.

    A pair that said no, or never answered, may come back later (see _may_return)."""
    threshold = settings.match_score_threshold if threshold is None else threshold
    auto = settings.auto_approve if auto_approve is None else auto_approve
    existing = {(m.member_a_id, m.member_b_id): m for m in session.scalars(select(Match))}

    created = []
    for p in ranked:  # best first, so we can stop at the first one below the line
        if p.score < threshold:
            break
        if old := existing.get((p.member_a_id, p.member_b_id)):
            # One row per pair, ever. A no or an expiry may come back, for a different need.
            if _may_return(old, p):
                _revive(session, old, p, auto)
                created.append(old)
            continue
        match = Match(
            member_a_id=p.member_a_id,
            member_b_id=p.member_b_id,
            need_id=p.need_id,
            offer_id=p.offer_id,
            score=p.score,
            reason=p.reason,
            status=MatchStatus.APPROVED if auto else MatchStatus.PENDING,
        )
        session.add(match)
        created.append(match)
    session.commit()
    return created
