"""Prepares messages for the app, with everything it needs to draw them.

It handles many messages at once, so 50 messages need the same few queries as one.
"""

from collections import defaultdict
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.accounts.models import User
from app.chat.kinds import sentence_for
from app.chat.models import Message, MessageTag, Reaction, Tag
from app.chat.schemas import MessageOut, Person, ReactionOut, RepliedTo
from app.chat.words import mentions_in
from app.groups.models import Membership

LONGEST_QUOTE = 200


def show(db: Session, messages: list[Message]) -> list[MessageOut]:
    if not messages:
        return []
    ids = [message.id for message in messages]
    originals = _originals(db, messages)
    reactions = _reactions(db, ids)
    tags = _tags(db, ids)
    names = _names(db, [*messages, *originals.values()], reactions)

    def show_one(message: Message) -> MessageOut:
        def name(user_id: UUID | str) -> str:
            return names.get((message.group_id, str(user_id)), "Someone")

        mentioned, _ = mentions_in(message.text or "")
        original = originals.get(message.reply_to_id)
        return MessageOut(
            id=message.id,
            kind=message.kind,
            sender_id=message.sender_id,
            sender_name=name(message.sender_id) if message.sender_id else None,
            text=message.text,
            linked_id=message.linked_id,
            data=message.data,
            sentence=sentence_for(message, name),
            reply_to=original
            and RepliedTo(
                id=original.id,
                sender_id=original.sender_id,
                sender_name=name(original.sender_id) if original.sender_id else None,
                sentence=sentence_for(original, name)[:LONGEST_QUOTE],
            ),
            mentions=[Person(user_id=one, name=name(one)) for one in sorted(mentioned)],
            tags=tags[message.id],
            reactions=[
                ReactionOut(emoji=emoji, people=[Person(user_id=p, name=name(p)) for p in people])
                for emoji, people in reactions[message.id].items()
            ],
            client_id=message.client_id,
            change_number=message.change_number,
            created_at=message.created_at,
            edited_at=message.edited_at,
            deleted_at=message.deleted_at,
        )

    return [show_one(message) for message in messages]


def _originals(db: Session, messages: list[Message]) -> dict[int, Message]:
    """The messages that these ones reply to."""
    ids = {message.reply_to_id for message in messages if message.reply_to_id}
    if not ids:
        return {}
    return {found.id: found for found in db.scalars(select(Message).where(Message.id.in_(ids)))}


def _reactions(db: Session, ids: list[int]) -> dict[int, dict[str, list[UUID]]]:
    """For each message, the people behind each emoji. The first ones used come first."""
    found = defaultdict(lambda: defaultdict(list))
    rows = db.scalars(
        select(Reaction)
        .where(Reaction.message_id.in_(ids))
        .order_by(Reaction.created_at, Reaction.user_id)
    )
    for row in rows:
        found[row.message_id][row.emoji].append(row.user_id)
    return found


def _tags(db: Session, ids: list[int]) -> dict[int, list[str]]:
    found = defaultdict(list)
    rows = db.execute(
        select(MessageTag.message_id, Tag.name)
        .join(Tag, Tag.id == MessageTag.tag_id)
        .where(MessageTag.message_id.in_(ids))
        .order_by(Tag.key)
    )
    for message_id, name in rows:
        found[message_id].append(name)
    return found


def _names(db: Session, messages: list[Message], reactions: dict) -> dict[tuple[UUID, str], str]:
    """Names of everyone these messages involve, by group and person.

    Only people who are or were in the group are found. Otherwise someone could learn a
    stranger's name by mentioning their ID.
    """
    wanted = {str(m.sender_id) for m in messages if m.sender_id}
    wanted |= {m.data[key] for m in messages for key in ("by", "user_id") if key in m.data}
    wanted |= {str(one) for m in messages for one in mentions_in(m.text or "")[0]}
    wanted |= {str(p) for emojis in reactions.values() for people in emojis.values() for p in people}
    rows = db.execute(
        select(Membership.group_id, User.id, User.name)
        .join(User, User.id == Membership.user_id)
        .where(Membership.group_id.in_({m.group_id for m in messages}), User.id.in_(wanted))
    )
    return {(group_id, str(user_id)): name for group_id, user_id, name in rows}
