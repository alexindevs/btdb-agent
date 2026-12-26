from datetime import datetime
from enum import StrEnum

from sqlalchemy import CheckConstraint, ForeignKey, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base, TimestampMixin, UTCDateTime


class ThreadStatus(StrEnum):
    NEW = "new"  # row exists, opening email not sent yet
    AWAITING_REPLY = "awaiting_reply"  # we sent the last email
    CLOSED = "closed"  # finished; the agent sends nothing more


class MatchStatus(StrEnum):
    PENDING = "pending"  # waiting for William's approval
    APPROVED = "approved"  # cleared to send
    ASKED = "asked"  # each side was asked; waiting for both answers
    SCHEDULING = "scheduling"  # both said yes; agreeing a time before introducing them
    SENT = "sent"  # the two were introduced
    DECLINED = "declined"  # one of the two said no
    REJECTED = "rejected"  # William said no
    EXPIRED = "expired"  # asked, but not answered in time
    CANCELLED = "cancelled"  # introduced, then one of them called the meeting off


class CloseReason(StrEnum):
    COMPLETE = "complete"  # we have what we need
    DECLINED = "declined"  # the member said no
    TURN_CAP = "turn_cap"  # hit the email limit without enough
    TIMEOUT = "timeout"  # no reply in time
    ENDED = "ended"  # we ended it: unsafe, or they would not say who they were


class LlmCall(Base, TimestampMixin):
    """One request sent to a model provider, kept so we can see how much of a daily limit is used."""

    __tablename__ = "llm_calls"

    id: Mapped[int] = mapped_column(primary_key=True)
    model: Mapped[str]
    outcome: Mapped[str]  # ok, rate_limited, not_found, rejected, error
    prompt_tokens: Mapped[int | None]
    completion_tokens: Mapped[int | None]


class Member(Base, TimestampMixin):
    __tablename__ = "members"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]
    email: Mapped[str] = mapped_column(unique=True)
    headline: Mapped[str]
    pronouns: Mapped[str | None]  # "she/her", "he/him", ...; None when they haven't said
    bio: Mapped[str] = mapped_column(Text)
    # Set when a member declines. start_thread refuses opted-out members.
    opted_out: Mapped[bool] = mapped_column(default=False, server_default="0")
    # When they agreed to digests and check-ins, if they signed up by email. Seeded members: None.
    consented_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    @property
    def described(self) -> str:
        """Name with pronouns, for prompts, so the model never has to guess."""
        return f"{self.name} ({self.pronouns or 'pronouns unknown: use the name or they'})"

    needs: Mapped[list["Need"]] = relationship(
        back_populates="member", cascade="all, delete-orphan"
    )
    offers: Mapped[list["Offer"]] = relationship(
        back_populates="member", cascade="all, delete-orphan"
    )
    threads: Mapped[list["Thread"]] = relationship(
        back_populates="member", cascade="all, delete-orphan"
    )
    links: Mapped[list["MemberLink"]] = relationship(cascade="all, delete-orphan", order_by="MemberLink.id")


class MemberLink(Base, TimestampMixin):
    """A profile, portfolio or project of a member's."""

    __tablename__ = "member_links"

    id: Mapped[int] = mapped_column(primary_key=True)
    member_id: Mapped[int] = mapped_column(ForeignKey("members.id"), index=True)
    label: Mapped[str]  # "LinkedIn", "Portfolio", "Project: ..."
    url: Mapped[str]
    # Only links the member agreed to are ever shown to other members.
    shareable: Mapped[bool] = mapped_column(default=False, server_default="0")


class Need(Base, TimestampMixin):
    """One thing a member is looking for. Loop 2 only reads status='open'."""

    __tablename__ = "needs"

    id: Mapped[int] = mapped_column(primary_key=True)
    member_id: Mapped[int] = mapped_column(ForeignKey("members.id"), index=True)
    description: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(default="open", server_default="open")

    member: Mapped[Member] = relationship(back_populates="needs")


class Offer(Base, TimestampMixin):
    """One thing a member can give. Loop 2 only reads status='open'."""

    __tablename__ = "offers"

    id: Mapped[int] = mapped_column(primary_key=True)
    member_id: Mapped[int] = mapped_column(ForeignKey("members.id"), index=True)
    description: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(default="open", server_default="open")

    member: Mapped[Member] = relationship(back_populates="offers")


class Thread(Base, TimestampMixin):
    """One email conversation with one member. Plain state machine, see app/threads.py.

    kind "checkin": we wrote first. kind "inbound": they wrote to Lagrange. An
    inbound thread has no member until we know who is writing; then it is theirs
    like any other conversation.
    """

    __tablename__ = "threads"

    id: Mapped[int] = mapped_column(primary_key=True)
    member_id: Mapped[int | None] = mapped_column(ForeignKey("members.id"), index=True)
    kind: Mapped[str] = mapped_column(default="checkin", server_default="checkin")
    sender: Mapped[str | None]  # inbound only: the address that wrote
    # Null until the opening email is sent. Replies are matched to a thread by
    # this, because they arrive from your main address, not the plus-address.
    gmail_thread_id: Mapped[str | None] = mapped_column(unique=True)
    status: Mapped[str] = mapped_column(
        default=ThreadStatus.NEW, server_default=ThreadStatus.NEW
    )
    agent_turns: Mapped[int] = mapped_column(default=0, server_default="0")
    last_agent_email_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    close_reason: Mapped[str | None]
    closed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # Newest member message already handled, so a reply is never answered twice.
    last_processed_message_id: Mapped[str | None]

    member: Mapped[Member | None] = relationship(back_populates="threads")


class Match(Base, TimestampMixin):
    """Two members who should meet. One row per pair, ever.

    The pair is stored with the lower member id first, and the unique
    constraint on it is what stops us introducing the same two people twice.
    """

    __tablename__ = "matches"
    __table_args__ = (
        UniqueConstraint("member_a_id", "member_b_id", name="uq_matches_pair"),
        CheckConstraint("member_a_id < member_b_id", name="ck_matches_pair_order"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    member_a_id: Mapped[int] = mapped_column(ForeignKey("members.id"), index=True)
    member_b_id: Mapped[int] = mapped_column(ForeignKey("members.id"), index=True)
    # The need and the offer the match rests on. They belong to different members.
    need_id: Mapped[int] = mapped_column(ForeignKey("needs.id"))
    offer_id: Mapped[int] = mapped_column(ForeignKey("offers.id"))
    score: Mapped[int]  # 0 to 100
    reason: Mapped[str] = mapped_column(Text)  # built from needs and offers only
    status: Mapped[str] = mapped_column(
        default=MatchStatus.PENDING, server_default=MatchStatus.PENDING
    )

    # Only used when intro_mode is "separate": one ask thread per side.
    asked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)  # the clock for expiry
    a_gmail_thread_id: Mapped[str | None]
    b_gmail_thread_id: Mapped[str | None]
    a_answer: Mapped[str | None]  # "yes" or "no"
    b_answer: Mapped[str | None]
    a_last_message_id: Mapped[str | None]  # so a reply is classified once
    b_last_message_id: Mapped[str | None]

    # Agreeing when and how to meet. See app/meetings.py.
    waiting_on: Mapped[str | None]  # "a" or "b": whose answer we need
    proposed_by: Mapped[str | None]  # whose time is on the table
    meeting_time: Mapped[str | None]  # in their words, e.g. "Tue 23 Dec, 3pm"
    meeting_mode: Mapped[str | None]  # "online" or "in_person"
    meeting_place: Mapped[str | None]
    meeting_start: Mapped[str | None]  # "2026-12-22T15:00", local time, once it is exact
    # The introduction email both are on. Read only so Lagrange can answer when named.
    intro_thread_id: Mapped[str | None]
    intro_last_message_id: Mapped[str | None]
    intro_active_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    calendar_event_id: Mapped[str | None]
    # A new time one of them asked for, waiting for the other to agree.
    move_time: Mapped[str | None]
    move_start: Mapped[str | None]
    move_side: Mapped[str | None]  # "a" or "b"; None if we couldn't tell who asked
    move_asked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # They said not to suggest this person again. Otherwise a no may come back later.
    never_again: Mapped[bool] = mapped_column(default=False, server_default="0")
    reminded: Mapped[bool] = mapped_column(default=False, server_default="0")

    member_a: Mapped[Member] = relationship(foreign_keys=[member_a_id])
    member_b: Mapped[Member] = relationship(foreign_keys=[member_b_id])
    need: Mapped["Need"] = relationship()
    offer: Mapped["Offer"] = relationship()


class Digest(Base, TimestampMixin):
    """One email to one member, listing people to meet and resources."""

    __tablename__ = "digests"

    id: Mapped[int] = mapped_column(primary_key=True)
    member_id: Mapped[int] = mapped_column(ForeignKey("members.id"), index=True)
    gmail_thread_id: Mapped[str] = mapped_column(unique=True)
    sent_at: Mapped[datetime] = mapped_column(UTCDateTime)
    closed: Mapped[bool] = mapped_column(default=False, server_default="0")  # no longer blocks a new digest
    settled_at: Mapped[datetime | None] = mapped_column(UTCDateTime)  # nothing left to decide
    clarified: Mapped[bool] = mapped_column(default=False, server_default="0")  # asked once already
    last_message_id: Mapped[str | None]  # so a reply is read once

    member: Mapped[Member] = relationship()
    items: Mapped[list["DigestItem"]] = relationship(
        back_populates="digest", cascade="all, delete-orphan", order_by="DigestItem.position"
    )


class DigestItem(Base, TimestampMixin):
    """One thing a digest offered: an introduction (match_id) or a resource (knowledge_id)."""

    __tablename__ = "digest_items"
    __table_args__ = (
        CheckConstraint("(match_id IS NULL) != (knowledge_id IS NULL)", name="ck_digest_items_one_kind"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    digest_id: Mapped[int] = mapped_column(ForeignKey("digests.id"), index=True)
    position: Mapped[int]  # order in the email, from 1
    match_id: Mapped[int | None] = mapped_column(ForeignKey("matches.id"))
    knowledge_id: Mapped[str | None]
    title: Mapped[str]  # the person's name or the resource's title
    response: Mapped[str | None]  # "yes"/"no": wants to meet them, or found it helpful

    digest: Mapped[Digest] = relationship(back_populates="items")


class MemberNote(Base, TimestampMixin):
    """Something a member told us in reply to a digest."""

    __tablename__ = "member_notes"

    id: Mapped[int] = mapped_column(primary_key=True)
    member_id: Mapped[int] = mapped_column(ForeignKey("members.id"), index=True)
    digest_id: Mapped[int] = mapped_column(ForeignKey("digests.id"))
    kind: Mapped[str]  # progress or wanted_resource
    text: Mapped[str] = mapped_column(Text)
