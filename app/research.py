"""Look things up before answering: the library, talks, posts, and any member named.

Local search only, no model calls. `recipient_id` decides what may be seen: a
member sees public entries plus their own private ones; None means public only.
"""

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.intros import links_block
from app.knowledge import Snippet, public_entries_about, search_knowledge
from app.models import Member


# Words that mean "go and look". Checked in code, so it costs nothing to decide.
ASKED_TO_LOOK = re.compile(
    r"\b(resources?|talks?|notes?|articles?|guides?|reading|research|templates?|recommend\w*|suggest\w*"
    r"|search|look (it |this )?up|find|anything (on|about)|know (anything )?about|tell (me|us) (more )?about|who is"
    r"|advice|tips|checklist|how (do|should|can) (i|we|you)|what (should|goes in)"
    r"|do you know (of )?any\w*|(is|are) there (any\w*|someone|people)|any(one|body) (who|that|you))\b",
    re.IGNORECASE,
)


GUEST_KINDS = ["resource", "document", "research"]  # the library: nothing about any member


def relevant_entries(queries: list[str], recipient_id: int | None = None, kinds: list[str] | None = None) -> list[Snippet]:
    """The closest entries to any of the queries, best first."""
    best: dict[str, Snippet] = {}
    for query in (q for q in queries if q.strip()):
        # No member has id 0, so None can't match anyone's private entries.
        for hit in search_knowledge(query, recipient_id or 0, kinds=kinds):
            if hit.distance <= settings.research_max_distance and (
                hit.id not in best or hit.distance < best[hit.id].distance
            ):
                best[hit.id] = hit
    return sorted(best.values(), key=lambda s: s.distance)[: settings.research_max_entries]


def mentioned_members(session: Session, text: str, excluding: set[int]) -> list[Member]:
    """Members named in the text, by first or full name."""
    return [
        m
        for m in session.scalars(select(Member).order_by(Member.id))
        if m.id not in excluding and re.search(rf"\b{re.escape(m.name.split()[0])}\b", text, re.IGNORECASE)
    ]


def directory(session: Session, excluding: set[int]) -> list[str]:
    """One short line per member, so the model can judge who fits what was asked.

    Similarity search was tried and matched on phrasing, not on the field. A few
    hundred tokens for a small community; production should shortlist first.
    """
    lines = []
    for m in session.scalars(select(Member).where(Member.opted_out.is_(False)).order_by(Member.id)):
        if m.id not in excluding:
            offers = " ".join(o.description for o in m.offers if o.status == "open")
            lines.append(f"  {m.described}. {m.headline}. Offers: {offers or 'nothing listed'}")
    return lines


def findings(
    session: Session,
    queries: list[str],
    text: str,
    excluding: set[int],
    recipient_id: int | None = None,
    guest: bool = False,
    force: bool = False,
) -> tuple[list[str], list[str]]:
    """(fact lines for the model, link blocks for the members that were named).

    Members who are named get their details; the rest get one line each.

    Nothing is looked up unless the text asks for it (or `force`). A guest, someone
    we can't place, gets the library only: nothing about any member.
    """
    if not (force or ASKED_TO_LOOK.search(text)):
        return [], []
    lines, links = [], []
    named = [] if guest else mentioned_members(session, text, excluding)
    for other in named:
        lines.append(f"Also a member: {other.described}. {other.headline}")
        lines += [f"  offers: {o.description}" for o in other.offers if o.status == "open"]
        lines += [f"  {e.attribution}: {e.text}" for e in public_entries_about(other.id)]
        if block := links_block(other):
            links.append(block)
    if others := [] if guest else directory(session, excluding | {m.id for m in named}):
        lines.append(
            "Other members. Name one only if their work really helps with what was asked. If nobody does "
            "exactly that, you may name the closest, saying plainly how it relates and how it differs:"
        )
        lines += others
    if entries := relevant_entries(queries, recipient_id, GUEST_KINDS if guest else None):
        lines.append("From our library, talks and members' posts (use only what is written here):")
        lines += [f"  {e.attribution}: {e.text}" for e in entries]
    return lines, links
