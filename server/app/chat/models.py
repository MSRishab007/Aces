"""The database tables for chat."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Identity, Index, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base

Time = DateTime(timezone=True)

TEXT, NOTICE = "text", "notice"
ALL, MENTIONS, NONE = "all", "mentions", "none"


class Message(Base):
    """Anything shown in a chat: what people type, notices, and cards from other modules.

    New kinds need no change to this table. See kinds.py.
    """

    __tablename__ = "messages"

    # A rising number, not a random ID, so messages always sort in the order they were saved.
    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    group_id: Mapped[UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    # Empty for notices, which nobody sent.
    sender_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    kind: Mapped[str] = mapped_column(String(30))
    text: Mapped[str | None] = mapped_column(String(4000))
    # The expense, poll or other record that a card shows. The record itself holds the facts.
    linked_id: Mapped[UUID | None] = mapped_column()
    # Small extra details. Each kind decides what it keeps here.
    data: Mapped[dict] = mapped_column(JSONB, server_default="{}")
    # The message this one answers.
    reply_to_id: Mapped[int | None] = mapped_column(ForeignKey("messages.id"))
    # Made by the sender's app, so sending the same message again doesn't create a second one.
    client_id: Mapped[UUID | None] = mapped_column()
    # The group's counter when this message last changed. See ChatState.
    change_number: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(Time, server_default=func.now())
    edited_at: Mapped[datetime | None] = mapped_column(Time)
    deleted_at: Mapped[datetime | None] = mapped_column(Time)

    __table_args__ = (
        Index(None, "group_id", "id"),
        Index(None, "group_id", "change_number", unique=True),
        Index(None, "sender_id", "client_id", unique=True),
        Index(None, "linked_id", postgresql_where="linked_id is not null"),
        Index(None, "reply_to_id", postgresql_where="reply_to_id is not null"),
        # A typed message has text until it is deleted, and then the text is really gone.
        CheckConstraint(
            "kind <> 'text' or (text is null) = (deleted_at is not null)", name="text_until_deleted"
        ),
    )


class ChatState(Base):
    """Counts every change in a group's chat: 1, 2, 3 and so on.

    A phone that was offline says "I have seen up to 41" and gets everything after it,
    including edits and deletions of old messages.
    """

    __tablename__ = "chat_state"

    group_id: Mapped[UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"), primary_key=True)
    last_change: Mapped[int] = mapped_column(BigInteger)


class ChatMember(Base):
    """How far each person has read in each group, and when they want to be notified."""

    __tablename__ = "chat_members"

    group_id: Mapped[UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    last_read_id: Mapped[int] = mapped_column(BigInteger, server_default="0")
    # The newest message when they joined. They are not shown as having seen older ones.
    joined_after_id: Mapped[int] = mapped_column(BigInteger, server_default="0")
    # all, mentions (which includes replies to them) or none.
    notifications: Mapped[str] = mapped_column(String(10), server_default=ALL)

    __table_args__ = (
        CheckConstraint("notifications in ('all', 'mentions', 'none')", name="notifications"),
    )


class Mention(Base):
    """Someone a message is meant for: mentioned in it, the person it replies to, or
    those whose balance a money card changes.

    @everyone adds a row for each person in the group at that moment.
    """

    __tablename__ = "mentions"

    message_id: Mapped[int] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)

    __table_args__ = (Index(None, "user_id", "message_id"),)


class Reaction(Base):
    """One emoji from one person on one message."""

    __tablename__ = "reactions"

    message_id: Mapped[int] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    emoji: Mapped[str] = mapped_column(String(40), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(Time)


class Tag(Base):
    """A tag that a group has used, such as #GoaTrip. All modules share these."""

    __tablename__ = "tags"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    group_id: Mapped[UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    # As it was first written.
    name: Mapped[str] = mapped_column(String(30))
    # The name in small letters, so #GoaTrip and #goatrip are one tag.
    key: Mapped[str] = mapped_column(String(90))

    __table_args__ = (Index(None, "group_id", "key", unique=True),)


class MessageTag(Base):
    __tablename__ = "message_tags"

    tag_id: Mapped[UUID] = mapped_column(ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True)
    message_id: Mapped[int] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), primary_key=True, index=True
    )
