"""Starts the Aces backend."""

import logging

from fastapi import FastAPI, HTTPException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.database import Database

log = logging.getLogger("uvicorn.error")

app = FastAPI(title="Aces")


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
