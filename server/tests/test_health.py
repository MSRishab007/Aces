from fastapi.testclient import TestClient

from app.config import settings
from app.database import get_session
from app.main import app

client = TestClient(app)


class WorkingDatabase:
    def execute(self, query):
        return None


def test_ok_when_the_database_answers():
    app.dependency_overrides[get_session] = WorkingDatabase
    try:
        reply = client.get("/health")
    finally:
        app.dependency_overrides.clear()
    assert reply.status_code == 200
    assert reply.json() == {"status": "ok"}


def test_503_when_the_database_is_unreachable(caplog):
    reply = client.get("/health")
    assert reply.status_code == 503
    assert reply.json() == {"detail": "The database is not available"}
    assert "secret-password" not in caplog.text


def test_settings_hide_the_password():
    assert "secret-password" not in repr(settings)
