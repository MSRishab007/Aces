"""Runs before any test."""

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

from alembic import command
from alembic.config import Config
from dotenv import dotenv_values
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import make_url
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

SERVER = Path(__file__).resolve().parent.parent
TEST_DATABASE = "aces_test"

# Tests must never touch your development data. They use TEST_DATABASE_URL if you have one,
# and otherwise the server and password from DATABASE_URL. Either way, this switches to the
# database called aces_test before the app loads.
saved = {**dotenv_values(SERVER / ".env"), **os.environ}
address = saved.get("TEST_DATABASE_URL") or saved.get("DATABASE_URL")
if not address:
    raise pytest.UsageError("Add DATABASE_URL to server/.env first.")
test_address = make_url(address).set(database=TEST_DATABASE)
os.environ["DATABASE_URL"] = test_address.render_as_string(hide_password=False)

from app import mail  # noqa: E402
from app.accounts import security  # noqa: E402
from app.accounts.models import SignInSession, User  # noqa: E402
from app.database import engine, get_session  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture(scope="session")
def alembic_config():
    return Config(SERVER / "alembic.ini")


@pytest.fixture(scope="session")
def database(alembic_config):
    """Brings aces_test up to date once, before the first test that needs it."""
    assert engine.url.database == TEST_DATABASE, "Tests may only use aces_test"
    try:
        command.upgrade(alembic_config, "head")
    except OperationalError as error:
        if f'database "{TEST_DATABASE}" does not exist' in str(error):
            pytest.exit(f"Create a database called {TEST_DATABASE} first.", returncode=1)
        raise
    yield engine
    engine.dispose()


@pytest.fixture
def db(database):
    """A session for one test. Everything it saves is undone afterwards."""
    with database.connect() as connection:
        outer = connection.begin()
        with Session(connection, join_transaction_mode="create_savepoint") as session:
            yield session
        outer.rollback()


@pytest.fixture
def client(db):
    """Calls the API using the same session as the test."""
    app.dependency_overrides[get_session] = lambda: db
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture
def outbox(monkeypatch):
    """Collects emails as (to, subject, body) instead of sending them."""
    letters = []
    monkeypatch.setattr(mail, "send", lambda *letter: letters.append(letter))
    return letters


@pytest.fixture
def person(client, db):
    """person("Rahul") is a signed-in user: rahul.id, rahul.name, rahul.call("GET", "/groups")"""

    class Person:
        def __init__(self, name):
            user = User(name=name, email=f"{name.lower()}@example.com", password_hash="unused")
            db.add(user)
            db.flush()
            token, token_hash = security.new_token()
            soon = datetime.now(UTC) + timedelta(days=1)
            db.add(SignInSession(user_id=user.id, token_hash=token_hash, expires_at=soon))
            db.commit()
            self.id, self.name = str(user.id), name
            self._headers = {"Authorization": f"Bearer {token}"}

        def call(self, method, address, **body):
            return client.request(method, "/v1" + address, headers=self._headers, json=body or None)

    return Person


@pytest.fixture
def rahul(person):
    return person("Rahul")


@pytest.fixture
def aman(person):
    return person("Aman")


@pytest.fixture
def group(rahul, aman):
    """Rahul's group, with Aman in it."""
    group = "/groups/" + rahul.call("POST", "/groups", name="Friends").json()["id"]
    code = rahul.call("POST", group + "/invites").json()["code"]
    aman.call("POST", f"/invites/{code}/join")
    return group
