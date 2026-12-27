"""Knows which phones are connected, and sends them news.

Everything here runs in one thread, one step at a time, so it needs no locks. Work with
the database happens in other threads, and only for a moment: a connected phone does not
keep a database connection.
"""

import asyncio
from collections import defaultdict
from datetime import UTC, datetime
import logging
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.accounts.models import SignInSession
from app.chat import service as chat
from app.database import use_database
from app.groups.models import Group, Membership
from app.live import news
from app.live.news import News
from app.live.schemas import LiveGroup, LiveMessages, LiveRead, LiveTyping

log = logging.getLogger("uvicorn.error")

# Reasons for closing a connection. The app shows the sign-in screen after the first.
SIGNED_OUT = 4401
TOO_SLOW = 4408
TOO_MANY = 4429

MOST_WAITING = 200  # updates that a slow phone may fall behind
MOST_PER_DEVICE = 10  # a browser can have several tabs open
MOST_DELIVERIES = 5  # groups being handled at once, so ordinary requests keep most turns
TRIES = 3
CHECK_EVERY = 15 * 60  # seconds. Rare enough to let the Neon database sleep in between.


class Connection:
    """One open connection from a signed-in device."""

    def __init__(self, user_id: UUID, session_id: UUID):
        self.user_id = user_id
        self.session_id = session_id
        self.waiting: asyncio.Queue[str] = asyncio.Queue(MOST_WAITING)
        # Gets the reason when the server wants to close it.
        self.closing: asyncio.Future[int] = asyncio.get_running_loop().create_future()
        self.last_typed = 0.0

    def send(self, text: str) -> None:
        """Never waits, so one slow phone can't delay the others."""
        try:
            self.waiting.put_nowait(text)
        except asyncio.QueueFull:
            # The phone will connect again and catch up with /changes.
            self.close(TOO_SLOW)

    def close(self, reason: int) -> None:
        if not self.closing.done():
            self.closing.set_result(reason)


class Hub:
    def __init__(self) -> None:
        self._connections: dict[UUID, list[Connection]] = defaultdict(list)  # by device
        self._news: dict[UUID, News] = {}  # by group
        self._busy: dict[UUID, asyncio.Task] = {}  # by group
        # The last change number sent to each group that has someone connected.
        self._sent: dict[UUID, int] = {}
        self._turns = asyncio.Semaphore(MOST_DELIVERIES)

    # ---------- connections ----------

    def add(self, connection: Connection) -> None:
        mine = self._connections[connection.session_id]
        mine.append(connection)
        if len(mine) > MOST_PER_DEVICE:
            mine[0].close(TOO_MANY)

    def remove(self, connection: Connection) -> None:
        mine = self._connections[connection.session_id]
        if connection in mine:
            mine.remove(connection)
        if not mine:
            del self._connections[connection.session_id]

    async def close_signed_out(self) -> None:
        """Closes connections of devices that were signed out. Runs every 15 minutes.

        They already get nothing, because every delivery checks who is still signed in.
        """
        while True:
            await asyncio.sleep(CHECK_EVERY)
            devices = list(self._connections)
            try:
                valid = await use_database(_still_signed_in, devices) if devices else set()
            except Exception:
                log.exception("Could not check the live connections")
                continue
            for session_id in devices:
                if session_id not in valid:
                    for connection in list(self._connections.get(session_id, [])):
                        connection.close(SIGNED_OUT)

    # ---------- news from other modules ----------

    def receive(self, item: News) -> None:
        """Handles one group's news in order, and different groups side by side."""
        if not self._connections:
            self._sent.clear()
            return
        self._news.setdefault(item.group_id, News(item.group_id)).add(item)
        if item.group_id not in self._busy:
            self._busy[item.group_id] = asyncio.create_task(self._deliver(item.group_id))

    async def _deliver(self, group_id: UUID) -> None:
        # More news can arrive while some is being sent. It is then sent together.
        while item := self._news.pop(group_id, None):
            for attempt in range(1, TRIES + 1):
                try:
                    async with self._turns:
                        await self._deliver_once(item)
                    break
                except Exception:
                    log.exception("Could not send live news, try %s", attempt)
                    await asyncio.sleep(attempt)
            else:
                # Phones will notice the gap with the next message, and ask for the rest.
                self._sent.pop(group_id, None)
        del self._busy[group_id]

    async def _deliver_once(self, item: News) -> None:
        since = self._sent.get(item.group_id)
        if item.last_change is None or (since is not None and since >= item.last_change):
            since = None  # there are no messages to send
        elif since is None:
            since = item.first_change - 1

        members, others, messages = await use_database(_load, item, since, self._connections)
        if not members:
            self._sent.pop(item.group_id, None)
        for batch in messages:
            self._send(members, batch)
            self._sent[item.group_id] = batch.change_number
        for user_id, message_id in item.read.items():
            self._send(
                members, LiveRead(group_id=item.group_id, user_id=user_id, message_id=message_id)
            )
        if item.details:
            self._send(members | others, LiveGroup(group_id=item.group_id))

    def _send(self, devices: dict[UUID, UUID] | set[UUID], message: BaseModel) -> None:
        text = message.model_dump_json()
        for session_id in devices:
            for connection in list(self._connections.get(session_id, [])):
                connection.send(text)

    # ---------- typing ----------

    async def typing(self, connection: Connection, group_id: UUID) -> None:
        """Tells the others in the group. This is never saved."""
        devices = await use_database(_devices_in, group_id)
        if connection.session_id not in devices:
            return  # they were removed, signed out, or never in the group
        others = {device for device, user_id in devices.items() if user_id != connection.user_id}
        self._send(others, LiveTyping(group_id=group_id, user_id=connection.user_id))


# ---------- work in the database ----------


def _load(db: Session, item: News, since: int | None, connected: dict) -> tuple:
    """Finds who to tell, and the new messages if any of them are connected.

    Membership is checked every time, so someone who was removed gets nothing more.
    """
    members = {
        device: user_id
        for device, user_id in _devices_in(db, item.group_id, item.details).items()
        if device in connected
    }
    others = {}
    if item.also:
        rows = db.execute(
            select(SignInSession.id, SignInSession.user_id).where(
                SignInSession.user_id.in_(item.also), SignInSession.expires_at > datetime.now(UTC)
            )
        )
        others = {session_id: user_id for session_id, user_id in rows}
    messages = []
    while members and since is not None:
        found = chat.changes_since(db, item.group_id, since)
        messages.append(
            LiveMessages(
                group_id=item.group_id,
                since=since,
                change_number=found.change_number,
                messages=found.messages,
            )
        )
        since = found.change_number if found.has_more else None
    return members, others, messages


def _devices_in(db: Session, group_id: UUID, deleted_too: bool = False) -> dict[UUID, UUID]:
    """Signed-in devices of the people who are in the group now, and whose each one is."""
    find = (
        select(SignInSession.id, SignInSession.user_id)
        .join(Membership, Membership.user_id == SignInSession.user_id)
        .where(
            Membership.group_id == group_id,
            Membership.left_at.is_(None),
            SignInSession.expires_at > datetime.now(UTC),
        )
    )
    if not deleted_too:
        find = find.join(Group, Group.id == Membership.group_id).where(Group.deleted_at.is_(None))
    return {session_id: user_id for session_id, user_id in db.execute(find)}


def _still_signed_in(db: Session, devices: list[UUID]) -> set[UUID]:
    valid = set()
    for start in range(0, len(devices), 5000):
        some = devices[start : start + 5000]
        find = select(SignInSession.id).where(
            SignInSession.id.in_(some), SignInSession.expires_at > datetime.now(UTC)
        )
        valid.update(db.scalars(find))
    return valid


# ---------- starting and stopping ----------


async def run_hub(ready: asyncio.Future[Hub]) -> None:
    """Runs for as long as the server does."""
    hub, loop = Hub(), asyncio.get_running_loop()
    # Changes are saved in other threads, so hand the news over to this one.
    news.pass_on = lambda item: loop.call_soon_threadsafe(hub.receive, item)
    ready.set_result(hub)
    try:
        await hub.close_signed_out()
    finally:
        news.pass_on = None
