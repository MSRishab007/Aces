"""Starts the Aces backend."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
import logging

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.accounts.routes import router as accounts
from app.chat.routes import router as chat
from app.database import Database
from app.groups.routes import invites, router as groups
from app.live.hub import run_hub
from app.live.routes import router as live
from app.money.routes import router as money
from app.nicknames.routes import router as nicknames

log = logging.getLogger("uvicorn.error")


@asynccontextmanager
async def while_running(app: FastAPI) -> AsyncIterator[None]:
    """Starts live chat with the server, and stops it at the end."""
    ready = asyncio.get_running_loop().create_future()
    running = asyncio.create_task(run_hub(ready))
    app.state.hub = await ready
    yield
    running.cancel()
    with suppress(asyncio.CancelledError):
        await running


app = FastAPI(title="Aces", lifespan=while_running)
# Every module's addresses start with /v1, so a later version can exist beside it.
app.include_router(accounts, prefix="/v1")
app.include_router(groups, prefix="/v1")
app.include_router(invites, prefix="/v1")
app.include_router(chat, prefix="/v1")
app.include_router(live, prefix="/v1")
app.include_router(nicknames, prefix="/v1")
app.include_router(money, prefix="/v1")


@app.exception_handler(RequestValidationError)
def explain_invalid_request(request: Request, error: RequestValidationError) -> JSONResponse:
    """Says which field is wrong, but never repeats what was sent, as it may be a password."""
    problems = [{"field": e["loc"][-1], "message": e["msg"]} for e in error.errors()]
    return JSONResponse({"detail": "Some details are not valid", "problems": problems}, 422)


@app.get("/health")
def health(db: Database) -> dict[str, str]:
    """Answers "ok" only if the backend is running and can reach the database."""
    try:
        db.execute(text("select 1"))
    except SQLAlchemyError as error:
        # The details go to the terminal. The app only learns that something is wrong.
        log.error("The database check failed: %s", error)
        raise HTTPException(503, "The database is not available") from error
    return {"status": "ok"}
