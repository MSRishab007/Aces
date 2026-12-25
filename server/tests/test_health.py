from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.config import Settings
from app.database import get_session
from app.main import app


def test_ok_when_the_database_answers(client):
    reply = client.get("/health")
    assert reply.status_code == 200
    assert reply.json() == {"status": "ok"}


def test_503_when_the_database_is_unreachable(caplog):
    # Nothing listens on port 1, so this fails straight away.
    broken = create_engine("postgresql+psycopg://someone:secret-password@127.0.0.1:1/none")
    app.dependency_overrides[get_session] = lambda: Session(broken)
    try:
        reply = TestClient(app).get("/health")
    finally:
        app.dependency_overrides.clear()
    assert reply.status_code == 503
    assert reply.json() == {"detail": "The database is not available"}
    assert "secret-password" not in caplog.text


def test_settings_hide_the_password():
    settings = Settings(database_url="postgresql://someone:secret-password@host/none")
    assert "secret-password" not in repr(settings)
