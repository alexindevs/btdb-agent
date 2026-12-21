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
    r"|advice|tips|checklist|how (do|should|can) (i|we|you)|what (should|goes in))\b",
    re.IGNORECASE,
)


def relevant_entries(queries: list[str], recipient_id: int | None = None) -> list[Snippet]:
    """The closest entries to any of the queries, best first."""
    best: dict[str, Snippet] = {}
    for query in (q for q in queries if q.strip()):
        # No member has id 0, so None can't match anyone's private entries.
        for hit in search_knowledge(query, recipient_id or 0):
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


def findings(
    session: Session, queries: list[str], text: str, excluding: set[int], recipient_id: int | None = None
) -> tuple[list[str], list[str]]:
    """(fact lines for the model, link blocks for the members that were named).

    Nothing is looked up unless the text asks for it.
    """
    if not ASKED_TO_LOOK.search(text):
        return [], []
    lines, links = [], []
    for other in mentioned_members(session, text, excluding):
        lines.append(f"Also a member: {other.described}. {other.headline}")
        lines += [f"  offers: {o.description}" for o in other.offers if o.status == "open"]
        lines += [f"  {e.attribution}: {e.text}" for e in public_entries_about(other.id)]
        if block := links_block(other):
            links.append(block)
    if entries := relevant_entries(queries, recipient_id):
        lines.append("From our library, talks and members' posts (use only what is written here):")
        lines += [f"  {e.attribution}: {e.text}" for e in entries]
    return lines, links
