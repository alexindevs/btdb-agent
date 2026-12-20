from sqlalchemy import ForeignKey, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base, TimestampMixin


class Member(Base, TimestampMixin):
    __tablename__ = "members"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]
    email: Mapped[str] = mapped_column(unique=True)
    headline: Mapped[str]
    bio: Mapped[str] = mapped_column(Text)

    needs: Mapped[list["Need"]] = relationship(
        back_populates="member", cascade="all, delete-orphan"
    )
    offers: Mapped[list["Offer"]] = relationship(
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
