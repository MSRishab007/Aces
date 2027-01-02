"""The rules for chat.

Other modules use `post`, `card_changed`, `change_card`, `post_notice`, `start_reading` and
`summaries`.
"""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.accounts.models import User
from app.chat.access import MessageAccess
from app.chat.models import (
    NOTICE,
    TEXT,
    ChatMember,
    ChatState,
    Mention,
    Message,
    MessageTag,
    Reaction,
)
from app.chat.schemas import (
    Changes,
    ChatSummary,
    MessageOut,
    MessagePage,
    NewMessage,
    Notifications,
    Seen,
    TaggedMessages,
)
from app.chat.show import show
from app.chat.tags import find_tag, save_tags
from app.chat.words import mentions_in, tags_in
from app.groups.access import Access
from app.groups.models import ADMIN, Group, Membership
from app.live import news as live

CAN_EDIT_FOR = timedelta(minutes=15)
CHANGES_AT_ONCE = 200
MOST_UNREAD = 100
MOST_REACTIONS = 10


# ---------- for other modules ----------


def post(
    db: Session,
    group_id: UUID,
    kind: str,
    sender_id: UUID | None = None,
    text: str | None = None,
    linked_id: UUID | None = None,
    data: dict | None = None,
    tags: list[str] | None = None,
    for_people: set[UUID] | None = None,
) -> Message:
    """Adds a message of any kind. The caller saves it, together with its own changes.

    It counts as a mention for `for_people`, such as those whose balance changed.
    """
    message = Message(
        group_id=group_id,
        kind=kind,
        sender_id=sender_id,
        text=text,
        linked_id=linked_id,
        data=data or {},
        change_number=_next_change(db, group_id),
        created_at=datetime.now(UTC),
    )
    db.add(message)
    db.flush()
    if tags:
        save_tags(db, message, tags)
    if for_people:
        _alert(db, message, for_people)
    return message


def card_changed(
    db: Session,
    group_id: UUID,
    linked_id: UUID,
    data: dict | None = None,
    tags: list[str] | None = None,
) -> None:
    """Sends a card to everyone again, for example when its expense was edited.

    Give `data` or `tags` only if they changed too. The caller saves it.
    """
    cards = db.scalars(
        select(Message.id).where(Message.group_id == group_id, Message.linked_id == linked_id)
    )
    for card_id in cards.all():
        change_card(db, card_id, data, tags)


def change_card(
    db: Session, card_id: int, data: dict | None = None, tags: list[str] | None = None
) -> None:
    """The same for a single card, when a record has several."""
    card = db.get(Message, card_id)
    card.change_number = _next_change(db, card.group_id)
    if data is not None:
        card.data = data
    if tags is not None:
        save_tags(db, card, tags)
    db.flush()


def post_notice(db: Session, group_id: UUID, event: str, **details: object) -> Message:
    """Adds a notice, such as post_notice(db, group.id, "joined", user_id=user.id)."""
    data = {key: str(value) for key, value in details.items()}
    return post(db, group_id, NOTICE, data={"event": event, **data})


def start_reading(db: Session, group_id: UUID, user_id: UUID) -> None:
    """Called when someone joins, so that older messages don't all count as unread."""
    newest = db.scalar(
        select(func.coalesce(func.max(Message.id), 0)).where(Message.group_id == group_id)
    )
    _update_member(db, group_id, user_id, last_read_id=newest, joined_after_id=newest)


def summaries(db: Session, user: User, group_ids: list[UUID]) -> dict[UUID, ChatSummary]:
    """The last message and unread count of each group, for the group list."""
    last_id = (
        select(func.max(Message.id)).where(Message.group_id == Group.id).correlate(Group)
    ).scalar_subquery()
    last_read = (
        select(ChatMember.last_read_id)
        .where(ChatMember.group_id == Group.id, ChatMember.user_id == user.id)
        .correlate(Group)
    ).scalar_subquery()
    # Stop looking after 100, so a group with thousands of unread messages is still quick.
    # Notices have no sender, so they never match and are not counted.
    unread = (
        select(Message.id)
        .where(
            Message.group_id == Group.id,
            Message.id > func.coalesce(last_read, 0),
            Message.sender_id != user.id,
            Message.deleted_at.is_(None),
        )
        .limit(MOST_UNREAD)
        .correlate(Group)
        .lateral()
    )
    count = select(func.count()).select_from(unread).correlate(Group).scalar_subquery()
    mentions = (
        select(Mention.message_id)
        .join(Message, Message.id == Mention.message_id)
        .where(
            Mention.user_id == user.id,
            Mention.message_id > func.coalesce(last_read, 0),
            Message.group_id == Group.id,
        )
        .limit(MOST_UNREAD)
        .correlate(Group)
        .lateral()
    )
    for_me = select(func.count()).select_from(mentions).correlate(Group).scalar_subquery()

    rows = db.execute(
        select(Group.id, last_id, count, for_me, ChatMember.notifications)
        .outerjoin(
            ChatMember, (ChatMember.group_id == Group.id) & (ChatMember.user_id == user.id)
        )
        .where(Group.id.in_(group_ids))
    ).all()
    last = db.scalars(select(Message).where(Message.id.in_([row[1] for row in rows]))).all()
    shown = {message.id: message for message in show(db, last)}
    return {
        group_id: ChatSummary(
            last_message=shown.get(message_id),
            unread=unread,
            unread_mentions=mine,
            notifications=notifications or Notifications.ALL,
        )
        for group_id, message_id, unread, mine, notifications in rows
    }


# ---------- sending and changing ----------


def send_message(db: Session, access: Access, details: NewMessage) -> MessageOut:
    # Taking a number first makes others wait, so two copies sent together can't both be saved.
    number = _next_change(db, access.group.id)
    sent = db.scalar(
        select(Message).where(
            Message.sender_id == access.user.id, Message.client_id == details.client_id
        )
    )
    if sent:
        if sent.group_id != access.group.id:
            raise HTTPException(409, "This client_id was already used in another group")
        db.rollback()  # it was saved the first time, so there is nothing to change
        return show(db, [sent])[0]
    if details.reply_to_id is not None:
        original = db.get(Message, details.reply_to_id)
        if not original or original.group_id != access.group.id:
            raise HTTPException(404, "The message you are replying to was not found")
    message = Message(
        group_id=access.group.id,
        kind=TEXT,
        sender_id=access.user.id,
        text=details.text,
        data={},
        reply_to_id=details.reply_to_id,
        client_id=details.client_id,
        change_number=number,
        created_at=datetime.now(UTC),
    )
    db.add(message)
    db.flush()
    _save_mentions(db, message)
    save_tags(db, message, tags_in(message.text))
    db.commit()
    return show(db, [message])[0]


def edit_message(db: Session, found: MessageAccess, text: str) -> MessageOut:
    message = found.message
    _start_change(db, message)
    if message.sender_id != found.access.user.id or message.kind != TEXT:
        raise HTTPException(403, "You can only edit your own messages")
    if message.deleted_at:
        raise HTTPException(409, "This message was deleted")
    now = datetime.now(UTC)
    if now >= message.created_at + CAN_EDIT_FOR:
        raise HTTPException(409, "Messages can be edited for only 15 minutes")
    if text != message.text:
        message.text = text
        message.edited_at = now
        _save_mentions(db, message)
        save_tags(db, message, tags_in(text))
        db.commit()
    else:
        db.rollback()
    return show(db, [message])[0]


def delete_message(db: Session, found: MessageAccess) -> None:
    message, access = found.message, found.access
    _start_change(db, message)
    if message.kind != TEXT:
        # An expense is deleted in Money, for example, and its card then changes by itself.
        raise HTTPException(403, "This can't be deleted here")
    if message.sender_id != access.user.id and access.membership.role != ADMIN:
        raise HTTPException(403, "You can only delete your own messages")
    if message.deleted_at:
        db.rollback()
        return
    message.text = None
    message.deleted_at = datetime.now(UTC)
    for table in (Mention, Reaction, MessageTag):
        db.execute(delete(table).where(table.message_id == message.id))
    db.commit()


def react(db: Session, found: MessageAccess, emoji: str) -> MessageOut:
    message, user = found.message, found.access.user
    _start_change(db, message)
    if message.deleted_at:
        raise HTTPException(409, "This message was deleted")
    mine = db.scalars(
        select(Reaction.emoji).where(
            Reaction.message_id == message.id, Reaction.user_id == user.id
        )
    ).all()
    if emoji in mine:
        db.rollback()
        return show(db, [message])[0]
    if len(mine) >= MOST_REACTIONS:
        raise HTTPException(409, f"You can add at most {MOST_REACTIONS} reactions to a message")
    now = datetime.now(UTC)
    db.add(Reaction(message_id=message.id, user_id=user.id, emoji=emoji, created_at=now))
    db.commit()
    return show(db, [message])[0]


def remove_reaction(db: Session, found: MessageAccess, emoji: str) -> MessageOut:
    message, user = found.message, found.access.user
    _start_change(db, message)
    mine = db.get(Reaction, (message.id, user.id, emoji))
    if mine:
        db.delete(mine)
        db.commit()
    else:
        db.rollback()
    return show(db, [message])[0]


# ---------- reading ----------


def load_messages(db: Session, access: Access, before: int | None, limit: int) -> MessagePage:
    """The newest messages, or the ones just before a message the app already has."""
    # Read the number first. A message saved in between is then sent twice, never missed.
    number = _last_change(db, access.group.id)
    find = select(Message).where(Message.group_id == access.group.id)
    if before is not None:
        find = find.where(Message.id < before)
    found = db.scalars(find.order_by(Message.id.desc()).limit(limit + 1)).all()
    page = found[:limit][::-1]
    return MessagePage(
        messages=show(db, page), has_more=len(found) > limit, change_number=number
    )


def load_changes(db: Session, access: Access, since: int) -> Changes:
    """Everything that is new or different since the app last looked."""
    return changes_since(db, access.group.id, since)


def changes_since(db: Session, group_id: UUID, since: int) -> Changes:
    found = db.scalars(
        select(Message)
        .where(Message.group_id == group_id, Message.change_number > since)
        .order_by(Message.change_number)
        .limit(CHANGES_AT_ONCE + 1)
    ).all()
    page = found[:CHANGES_AT_ONCE]
    return Changes(
        messages=show(db, page),
        has_more=len(found) > CHANGES_AT_ONCE,
        change_number=page[-1].change_number if page else since,
    )


def load_tagged(
    db: Session, access: Access, name: str, before: int | None, limit: int
) -> TaggedMessages:
    tag = find_tag(db, access.group.id, name)
    find = select(Message).join(MessageTag).where(MessageTag.tag_id == tag.id)
    if before is not None:
        find = find.where(Message.id < before)
    found = db.scalars(find.order_by(Message.id.desc()).limit(limit + 1)).all()
    return TaggedMessages(messages=show(db, found[:limit][::-1]), has_more=len(found) > limit)


def mark_read(db: Session, access: Access, message_id: int) -> None:
    message = db.get(Message, message_id)
    if not message or message.group_id != access.group.id:
        raise HTTPException(404, "Message not found")
    _update_member(db, access.group.id, access.user.id, last_read_id=message_id)
    live.has_read(db, access.group.id, access.user.id, message_id)
    db.commit()


def list_seen(db: Session, access: Access) -> list[Seen]:
    rows = db.execute(
        select(Membership.user_id, ChatMember.joined_after_id, ChatMember.last_read_id)
        .outerjoin(
            ChatMember,
            (ChatMember.group_id == Membership.group_id)
            & (ChatMember.user_id == Membership.user_id),
        )
        .where(Membership.group_id == access.group.id, Membership.left_at.is_(None))
    )
    return [Seen(user_id=who, after_id=start or 0, up_to_id=end or 0) for who, start, end in rows]


def choose_notifications(db: Session, access: Access, choice: Notifications) -> None:
    _update_member(db, access.group.id, access.user.id, notifications=choice)
    db.commit()


# ---------- helpers ----------


def _next_change(db: Session, group_id: UUID) -> int:
    """Takes the group's next number.

    Others who want one wait until this change is saved. Numbers therefore always appear
    in order, and a phone that has seen 41 can't later miss a slow 40.
    """
    add = insert(ChatState).values(group_id=group_id, last_change=1)
    number = db.scalar(
        add.on_conflict_do_update(
            index_elements=[ChatState.group_id], set_={"last_change": ChatState.last_change + 1}
        ).returning(ChatState.last_change)
    )
    live.chat_changed(db, group_id, number)
    return number


def _last_change(db: Session, group_id: UUID) -> int:
    return db.scalar(select(ChatState.last_change).where(ChatState.group_id == group_id)) or 0


def _start_change(db: Session, message: Message) -> None:
    """Takes a number for this message, then reads it again in case it just changed."""
    number = _next_change(db, message.group_id)
    db.refresh(message)
    message.change_number = number


def _update_member(db: Session, group_id: UUID, user_id: UUID, **values: int | str) -> None:
    """Saves something about one person in one chat, whether or not they have a row yet."""
    change = dict(values)
    if "last_read_id" in change:
        # Only ever moves forward, even if requests from two devices arrive in the wrong order.
        change["last_read_id"] = func.greatest(ChatMember.last_read_id, change["last_read_id"])
    add = insert(ChatMember).values(group_id=group_id, user_id=user_id, **values)
    db.execute(
        add.on_conflict_do_update(
            index_elements=[ChatMember.group_id, ChatMember.user_id], set_=change
        )
    )


def _save_mentions(db: Session, message: Message) -> None:
    """Saves who the message is meant for: people mentioned, and the person it replies to."""
    people, everyone = mentions_in(message.text or "")
    if message.reply_to_id:
        people.add(db.scalar(select(Message.sender_id).where(Message.id == message.reply_to_id)))
    db.execute(delete(Mention).where(Mention.message_id == message.id))
    _alert(db, message, people, everyone)


def _alert(db: Session, message: Message, people: set[UUID], everyone: bool = False) -> None:
    if not people and not everyone:
        return
    # Only people who are in the group now, and never the sender.
    members = select(Membership.user_id).where(
        Membership.group_id == message.group_id,
        Membership.left_at.is_(None),
        Membership.user_id != message.sender_id,
    )
    if not everyone:
        members = members.where(Membership.user_id.in_(people))
    db.add_all(Mention(message_id=message.id, user_id=one) for one in db.scalars(members).all())
    db.flush()
