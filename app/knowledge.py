"""The community knowledge base: a local vector store (Chroma).

Every entry is 'public' or 'private'. A private entry is about one member and can
only ever be retrieved for that member. The rule lives here, in the queries, so
no caller and no prompt can get around it.
"""

import hashlib
import math
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache

import chromadb
from chromadb.config import Settings as ChromaSettings

from app.config import settings

ATTRIBUTION = {
    "meetup": "At a Bartime Debrief meetup",
    "linkedin": "On LinkedIn",
    "conversation": "In an earlier conversation with us",
    "library": "From the Bartime Debrief library",
    "research": "From our research",
}


@dataclass
class Snippet:
    id: str
    text: str
    kind: str  # meetup_question, linkedin_post, admin_note, resource, research
    visibility: str  # public or private
    source: str  # a key of ATTRIBUTION
    recorded_at: str  # YYYY-MM-DD
    member_id: int | None  # who it is about, if anyone
    distance: float | None = None  # set by search: smaller is closer

    @property
    def attribution(self) -> str:
        return ATTRIBUTION[self.source]


@lru_cache
def _open(path: str):
    client = chromadb.PersistentClient(path=path, settings=ChromaSettings(anonymized_telemetry=False))
    return client.get_or_create_collection("knowledge", metadata={"hnsw:space": "cosine"})


def _collection():
    return _open(settings.knowledge_path)


def add_entry(
    id: str,
    text: str,
    kind: str,
    visibility: str,
    source: str,
    recorded_at: str,
    member_id: int | None = None,
) -> None:
    """Add or replace one entry."""
    if visibility not in ("public", "private"):
        raise ValueError(f"Unknown visibility: {visibility}")
    if visibility == "private" and member_id is None:
        raise ValueError("A private entry must say which member it is about.")
    if source not in ATTRIBUTION:
        raise ValueError(f"Unknown source: {source}")
    metadata = {"kind": kind, "visibility": visibility, "source": source, "recorded_at": recorded_at}
    if member_id is not None:
        metadata["member_id"] = member_id
    _collection().upsert(ids=[id], documents=[text], metadatas=[metadata])


def remember_interests(member_id: int, interests: list[str]) -> None:
    """Keep what came up in conversation, private to the person who said it.

    The id comes from the text, so saying the same thing again doesn't pile up.
    """
    for text in (i.strip() for i in interests):
        if text:
            digest = hashlib.sha1(text.lower().encode()).hexdigest()[:12]
            add_entry(f"interest-{member_id}-{digest}", text, "interest", "private", "conversation",
                      datetime.now(UTC).date().isoformat(), member_id)


def _snippet(id: str, text: str, metadata: dict) -> Snippet:
    return Snippet(
        id=id,
        text=text,
        kind=metadata["kind"],
        visibility=metadata["visibility"],
        source=metadata["source"],
        recorded_at=metadata["recorded_at"],
        member_id=metadata.get("member_id"),
    )


def _get(where: dict) -> list[Snippet]:
    """Fetch by metadata alone, newest first. No similarity search."""
    found = _collection().get(where=where)
    entries = [_snippet(*row) for row in zip(found["ids"], found["documents"], found["metadatas"])]
    return sorted(entries, key=lambda e: e.recorded_at, reverse=True)


def search_knowledge(
    query: str, recipient_id: int, kinds: list[str] | None = None, n_results: int = 5
) -> list[Snippet]:
    """Most relevant entries that may be shown to `recipient_id`."""
    where: dict = {
        "$or": [
            {"visibility": "public"},
            {"$and": [{"visibility": "private"}, {"member_id": recipient_id}]},
        ]
    }
    if kinds:
        where = {"$and": [where, {"kind": {"$in": kinds}}]}
    found = _collection().query(query_texts=[query], n_results=n_results, where=where)
    hits = []
    for *row, distance in zip(found["ids"][0], found["documents"][0], found["metadatas"][0], found["distances"][0]):
        snippet = _snippet(*row)
        snippet.distance = distance
        hits.append(snippet)
    return hits


def own_entries(recipient_id: int, limit: int | None = None) -> list[Snippet]:
    """Everything about a member, private included. ONLY for emailing that member."""
    return _get({"member_id": recipient_id})[:limit]


def public_entries_about(member_id: int) -> list[Snippet]:
    """What may be said about a member to someone else."""
    return _get({"$and": [{"member_id": member_id}, {"visibility": "public"}]})


def closest_pair(needs: list[str], offers: list[str]) -> tuple[float, int, int]:
    """(closeness, need index, offer index) for the closest wording. Local, no model."""
    embed = _collection()._embedding_function

    def unit(texts: list[str]) -> list[list[float]]:
        return [[float(x) / math.hypot(*map(float, v)) for x in v] for v in embed(texts)]

    wanted, given = unit(needs), unit(offers)
    return max(
        (math.sumprod(wanted[i], given[j]), i, j) for i in range(len(needs)) for j in range(len(offers))
    )


def delete_member_entries(member_id: int) -> None:
    _collection().delete(where={"member_id": member_id})
