"""Starts the Aces backend."""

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

log = logging.getLogger("uvicorn.error")

app = FastAPI(title="Aces")
# Every module's addresses start with /v1, so a later version can exist beside it.
app.include_router(accounts, prefix="/v1")
app.include_router(groups, prefix="/v1")
app.include_router(invites, prefix="/v1")
app.include_router(chat, prefix="/v1")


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
