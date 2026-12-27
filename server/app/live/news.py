"""Other modules use this to say that something changed.

    live.chat_changed(db, group_id, number)

Nothing is sent straight away. The news is kept until the change is saved, and forgotten
if it is undone, so nobody ever sees a message that wasn't really saved. After that, the
hub sends it to the phones that are connected.

If Aces ever runs on several servers, only `pass_on` changes: it would tell every server.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Self
from uuid import UUID

from sqlalchemy import event
from sqlalchemy.orm import Session


@dataclass
class News:
    """What changed in one group."""

    group_id: UUID
    # The chat's change numbers, from the first to the last.
    first_change: int | None = None
    last_change: int | None = None
    # The name, modules, people or roles are different.
    details: bool = False
    # People to tell who are no longer in the group.
    also: set[UUID] = field(default_factory=set)
    # The newest message each person has read.
    read: dict[UUID, int] = field(default_factory=dict)

    def add(self, other: Self) -> None:
        if other.last_change is not None:
            numbers = [n for n in (self.first_change, other.first_change) if n is not None]
            self.first_change = min(numbers)
            self.last_change = max(self.last_change or 0, other.last_change)
        self.details |= other.details
        self.also |= other.also
        for user_id, message_id in other.read.items():
            self.read[user_id] = max(self.read.get(user_id, 0), message_id)


# Set by the hub when the server starts. Until then, news is simply dropped.
pass_on: Callable[[News], None] | None = None


def chat_changed(db: Session, group_id: UUID, number: int) -> None:
    _keep(db, News(group_id, first_change=number, last_change=number))


def group_changed(db: Session, group_id: UUID, also: UUID | None = None) -> None:
    """`also` is someone who has just left, so their phone can close the group."""
    _keep(db, News(group_id, details=True, also={also} if also else set()))


def has_read(db: Session, group_id: UUID, user_id: UUID, message_id: int) -> None:
    _keep(db, News(group_id, read={user_id: message_id}))


def _keep(db: Session, news: News) -> None:
    waiting = db.info.setdefault("news", {})
    waiting.setdefault(news.group_id, News(news.group_id)).add(news)


@event.listens_for(Session, "after_commit")
def _saved(db: Session) -> None:
    # A step inside a larger change is not saved until the whole change is.
    if db.in_nested_transaction():
        return
    for news in db.info.pop("news", {}).values():
        if pass_on:
            pass_on(news)


@event.listens_for(Session, "after_rollback")
def _undone(db: Session) -> None:
    if not db.in_nested_transaction():
        db.info.pop("news", None)
