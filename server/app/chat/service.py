"""The rules for chat.

Other modules use `post`, `post_notice`, `start_reading` and `summaries`.
"""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.accounts.models import User
from app.chat.access import MessageAccess
from app.chat.kinds import sentence_for
from app.chat.models import NOTICE, TEXT, ChatMember, ChatState, Message
from app.chat.schemas import Changes, ChatSummary, MessageOut, MessagePage, NewMessage
from app.groups.access import Access
from app.groups.models import ADMIN, Group

CAN_EDIT_FOR = timedelta(minutes=15)
CHANGES_AT_ONCE = 200
MOST_UNREAD = 100


# ---------- for other modules ----------


def post(
    db: Session,
    group_id: UUID,
    kind: str,
    sender_id: UUID | None = None,
    text: str | None = None,
    linked_id: UUID | None = None,
    data: dict | None = None,
    client_id: UUID | None = None,
) -> Message:
    """Adds a message of any kind. The caller saves it, together with its own changes."""
    message = Message(
        group_id=group_id,
        kind=kind,
        sender_id=sender_id,
        text=text,
        linked_id=linked_id,
        data=data or {},
        client_id=client_id,
        change_number=_next_change(db, group_id),
        created_at=datetime.now(UTC),
    )
    db.add(message)
    db.flush()
    return message


def post_notice(db: Session, group_id: UUID, event: str, **details: object) -> Message:
    """Adds a notice, such as post_notice(db, group.id, "joined", user_id=user.id)."""
    data = {key: str(value) for key, value in details.items()}
    return post(db, group_id, NOTICE, data={"event": event, **data})


def start_reading(db: Session, group_id: UUID, user_id: UUID) -> None:
    """Called when someone joins, so that older messages don't all count as unread."""
    newest = select(func.coalesce(func.max(Message.id), 0)).where(Message.group_id == group_id)
    _read_up_to(db, group_id, user_id, db.scalar(newest))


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

    rows = db.execute(select(Group.id, last_id, count).where(Group.id.in_(group_ids))).all()
    last = db.scalars(select(Message).where(Message.id.in_([row[1] for row in rows]))).all()
    shown = {message.id: message for message in _show(db, last)}
    return {
        group_id: ChatSummary(last_message=shown.get(message_id), unread=unread)
        for group_id, message_id, unread in rows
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
        return _show(db, [sent])[0]
    message = Message(
        group_id=access.group.id,
        kind=TEXT,
        sender_id=access.user.id,
        text=details.text,
        data={},
        client_id=details.client_id,
        change_number=number,
        created_at=datetime.now(UTC),
    )
    db.add(message)
    db.commit()
    return _show(db, [message])[0]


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
        db.commit()
    else:
        db.rollback()
    return _show(db, [message])[0]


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
    db.commit()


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
        messages=_show(db, page), has_more=len(found) > limit, change_number=number
    )


def load_changes(db: Session, access: Access, since: int) -> Changes:
    """Everything that is new or different since the app last looked."""
    found = db.scalars(
        select(Message)
        .where(Message.group_id == access.group.id, Message.change_number > since)
        .order_by(Message.change_number)
        .limit(CHANGES_AT_ONCE + 1)
    ).all()
    page = found[:CHANGES_AT_ONCE]
    return Changes(
        messages=_show(db, page),
        has_more=len(found) > CHANGES_AT_ONCE,
        change_number=page[-1].change_number if page else since,
    )


def mark_read(db: Session, access: Access, message_id: int) -> None:
    message = db.get(Message, message_id)
    if not message or message.group_id != access.group.id:
        raise HTTPException(404, "Message not found")
    _read_up_to(db, access.group.id, access.user.id, message_id)
    db.commit()


# ---------- helpers ----------


def _next_change(db: Session, group_id: UUID) -> int:
    """Takes the group's next number.

    Others who want one wait until this change is saved. Numbers therefore always appear
    in order, and a phone that has seen 41 can't later miss a slow 40.
    """
    add = insert(ChatState).values(group_id=group_id, last_change=1)
    return db.scalar(
        add.on_conflict_do_update(
            index_elements=[ChatState.group_id], set_={"last_change": ChatState.last_change + 1}
        ).returning(ChatState.last_change)
    )


def _last_change(db: Session, group_id: UUID) -> int:
    return db.scalar(select(ChatState.last_change).where(ChatState.group_id == group_id)) or 0


def _start_change(db: Session, message: Message) -> None:
    """Takes a number for this message, then reads it again in case it just changed."""
    number = _next_change(db, message.group_id)
    db.refresh(message)
    message.change_number = number


def _read_up_to(db: Session, group_id: UUID, user_id: UUID, message_id: int) -> None:
    add = insert(ChatMember).values(group_id=group_id, user_id=user_id, last_read_id=message_id)
    # Only ever moves forward, even if requests from two devices arrive in the wrong order.
    db.execute(
        add.on_conflict_do_update(
            index_elements=[ChatMember.group_id, ChatMember.user_id],
            set_={"last_read_id": func.greatest(ChatMember.last_read_id, message_id)},
        )
    )


def _show(db: Session, messages: list[Message]) -> list[MessageOut]:
    """Prepares messages for the app, looking up all the names at once."""
    wanted = {str(m.sender_id) for m in messages if m.sender_id}
    wanted |= {m.data[key] for m in messages for key in ("by", "user_id") if key in m.data}
    names = {}
    if wanted:
        people = db.execute(select(User.id, User.name).where(User.id.in_(wanted)))
        names = {str(user_id): name for user_id, name in people}

    def name(user_id: UUID | str) -> str:
        return names.get(str(user_id), "Someone")

    return [
        MessageOut(
            id=m.id,
            kind=m.kind,
            sender_id=m.sender_id,
            sender_name=name(m.sender_id) if m.sender_id else None,
            text=m.text,
            linked_id=m.linked_id,
            data=m.data,
            sentence=sentence_for(m, name),
            client_id=m.client_id,
            change_number=m.change_number,
            created_at=m.created_at,
            edited_at=m.edited_at,
            deleted_at=m.deleted_at,
        )
        for m in messages
    ]
