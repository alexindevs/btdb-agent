from datetime import datetime
from enum import StrEnum

from sqlalchemy import ForeignKey, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base, TimestampMixin, UTCDateTime


class ThreadStatus(StrEnum):
    NEW = "new"  # row exists, opening email not sent yet
    AWAITING_REPLY = "awaiting_reply"  # we sent the last email
    CLOSED = "closed"  # finished; the agent sends nothing more


class CloseReason(StrEnum):
    COMPLETE = "complete"  # we have what we need
    DECLINED = "declined"  # the member said no
    TURN_CAP = "turn_cap"  # hit the email limit without enough
    TIMEOUT = "timeout"  # no reply in time


class Member(Base, TimestampMixin):
    __tablename__ = "members"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]
    email: Mapped[str] = mapped_column(unique=True)
    headline: Mapped[str]
    bio: Mapped[str] = mapped_column(Text)
    # Set when a member declines. start_thread refuses opted-out members.
    opted_out: Mapped[bool] = mapped_column(default=False, server_default="0")

    needs: Mapped[list["Need"]] = relationship(
        back_populates="member", cascade="all, delete-orphan"
    )
    offers: Mapped[list["Offer"]] = relationship(
        back_populates="member", cascade="all, delete-orphan"
    )
    threads: Mapped[list["Thread"]] = relationship(
        back_populates="member", cascade="all, delete-orphan"
    )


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
    """One email conversation with one member. Plain state machine, see app/threads.py."""

    __tablename__ = "threads"

    id: Mapped[int] = mapped_column(primary_key=True)
    member_id: Mapped[int] = mapped_column(ForeignKey("members.id"), index=True)
    # Null until the opening email is sent. Replies are matched to a thread by
    # this, because they arrive from your main address, not the plus-address.
    gmail_thread_id: Mapped[str | None] = mapped_column(unique=True)
    status: Mapped[str] = mapped_column(
        default=ThreadStatus.NEW, server_default=ThreadStatus.NEW
    )
    agent_turns: Mapped[int] = mapped_column(default=0, server_default="0")
    last_agent_email_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    close_reason: Mapped[str | None]
    # Newest member message already handled, so a reply is never answered twice.
    last_processed_message_id: Mapped[str | None]

    member: Mapped[Member] = relationship(back_populates="threads")
