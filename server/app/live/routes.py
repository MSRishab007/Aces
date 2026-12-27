"""The address for live connections."""

import asyncio
from contextlib import suppress
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import ValidationError

from app.accounts import service as accounts
from app.accounts.models import SignInSession
from app.database import use_database
from app.live.hub import SIGNED_OUT, TOO_SLOW, Connection, Hub
from app.live.schemas import Ready, SignIn, Typing

router = APIRouter()
log = logging.getLogger("uvicorn.error")

NORMAL = 1000
SIGN_IN_WITHIN = 10  # seconds
SEND_WITHIN = 20
TYPING_EVERY = 2


@router.websocket("/live")
async def live(socket: WebSocket) -> None:
    """Stays open while the app is open. See schemas.py for what travels over it."""
    await socket.accept()
    session = await _sign_in(socket)
    if not session:
        with suppress(RuntimeError, WebSocketDisconnect):
            await socket.close(SIGNED_OUT)
        return

    hub: Hub = socket.app.state.hub
    connection = Connection(*session)
    hub.add(connection)
    connection.send(Ready().model_dump_json())
    # Listen and send at the same time, until either one ends or the server closes it.
    jobs = [
        asyncio.create_task(_listen(socket, hub, connection)),
        asyncio.create_task(_send(socket, connection)),
    ]
    try:
        await asyncio.wait([*jobs, connection.closing], return_when=asyncio.FIRST_COMPLETED)
    finally:
        hub.remove(connection)
        for job in jobs:
            job.cancel()
        await asyncio.wait(jobs)
        for job in jobs:
            if not job.cancelled() and job.exception():
                log.error("A live connection failed", exc_info=job.exception())
        reason = connection.closing.result() if connection.closing.done() else NORMAL
        with suppress(Exception):  # the phone may already be gone
            await asyncio.wait_for(socket.close(reason), 5)


async def _sign_in(socket: WebSocket) -> tuple | None:
    """Waits for the token. It isn't part of the address, because addresses end up in logs."""
    try:
        first = await asyncio.wait_for(socket.receive_text(), SIGN_IN_WITHIN)
        token = SignIn.model_validate_json(first).token
    except (TimeoutError, WebSocketDisconnect, ValidationError, KeyError):
        return None
    return await use_database(_find, token)


def _find(db, token: str) -> tuple | None:
    session: SignInSession | None = accounts.find_session(db, token)
    return (session.user_id, session.id) if session else None


async def _listen(socket: WebSocket, hub: Hub, connection: Connection) -> None:
    clock = asyncio.get_running_loop().time
    with suppress(WebSocketDisconnect, KeyError):
        while True:
            text = await socket.receive_text()
            if clock() - connection.last_typed < TYPING_EVERY:
                continue
            try:
                typing = Typing.model_validate_json(text)
            except ValidationError:
                continue  # perhaps something from a newer app
            connection.last_typed = clock()
            await hub.typing(connection, typing.group_id)


async def _send(socket: WebSocket, connection: Connection) -> None:
    try:
        while True:
            text = await connection.waiting.get()
            await asyncio.wait_for(socket.send_text(text), SEND_WITHIN)
    except TimeoutError:
        connection.close(TOO_SLOW)
    except (WebSocketDisconnect, RuntimeError):
        pass  # the phone went away
