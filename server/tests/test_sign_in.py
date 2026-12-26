from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, update

from app.accounts import security
from app.accounts.models import FailedSignIn, SignInSession, User

EMAIL, PASSWORD = "rahul@example.com", "correct horse"
WRONG = "Email or password is not correct"


@pytest.fixture
def rahul(db):
    user = User(name="Rahul", email=EMAIL, password_hash=security.make_hash(PASSWORD))
    db.add(user)
    db.commit()
    return user


@pytest.fixture
def sign_in(client):
    def call(email=EMAIL, password=PASSWORD, **more):
        return client.post("/v1/auth/login", json={"email": email, "password": password, **more})

    return call


@pytest.fixture
def me(client):
    def call(token):
        return client.get("/v1/me", headers={"Authorization": f"Bearer {token}"})

    return call


def go_back(db, table, *columns, **time):
    """Makes rows look older, as if this much time had passed."""
    gap = timedelta(**time)
    db.execute(update(table).values({c: getattr(table, c) - gap for c in columns}))
    db.commit()
    db.expire_all()


# ---------- signing in ----------


def test_sign_in_and_see_my_profile(rahul, sign_in, me, db):
    reply = sign_in(email="Rahul@Example.com", device_name="Pixel 9")  # capital letters don't matter
    assert reply.status_code == 200
    body = reply.json()
    assert body["user"] == {"id": str(rahul.id), "name": "Rahul", "email": EMAIL}
    assert me(body["token"]).json() == body["user"]
    assert db.scalar(select(SignInSession.device_name)) == "Pixel 9"


def test_wrong_password_and_unknown_email_look_the_same(rahul, sign_in):
    wrong, unknown = sign_in(password="wrong password"), sign_in(email="nobody@example.com")
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json() == {"detail": WRONG}


def test_google_only_account_cannot_use_a_password(db, sign_in):
    db.add(User(name="Neha", email="neha@example.com", google_id="123"))
    db.commit()
    assert sign_in(email="neha@example.com").json() == {"detail": WRONG}


# ---------- guessing ----------


@pytest.mark.parametrize("email", [EMAIL, "nobody@example.com"])
def test_wait_after_five_wrong_passwords(rahul, sign_in, db, email):
    for _ in range(5):
        assert sign_in(email=email, password="wrong password").status_code == 401
    reply = sign_in(email=email)  # even the right password has to wait
    assert reply.status_code == 429
    assert 14 * 60 < int(reply.headers["Retry-After"]) <= 15 * 60 + 1
    assert db.scalar(select(func.count()).select_from(FailedSignIn)) == 5  # waiting isn't made longer


def test_can_try_again_after_fifteen_minutes(rahul, sign_in, db):
    for _ in range(5):
        sign_in(password="wrong password")
    go_back(db, FailedSignIn, "created_at", minutes=15)
    assert sign_in().status_code == 200


def test_right_password_clears_earlier_mistakes(rahul, sign_in, db):
    for _ in range(4):
        sign_in(password="wrong password")
    assert sign_in().status_code == 200
    assert db.scalar(select(func.count()).select_from(FailedSignIn)) == 0


def test_other_people_are_not_affected(rahul, sign_in):
    for _ in range(6):
        sign_in(email="someone@example.com", password="wrong password")
    assert sign_in().status_code == 200


def test_already_signed_in_devices_keep_working(rahul, sign_in, me):
    token = sign_in().json()["token"]
    for _ in range(6):
        sign_in(password="wrong password")
    assert me(token).status_code == 200


def test_old_mistakes_are_deleted_for_everyone(rahul, sign_in, db):
    sign_in(email="someone@example.com", password="wrong password")
    go_back(db, FailedSignIn, "created_at", minutes=15)
    sign_in(password="wrong password")
    assert db.scalars(select(FailedSignIn.email)).all() == [EMAIL]


# ---------- staying signed in ----------


@pytest.mark.parametrize("header", [None, "", "Bearer", "Bearer nonsense", "Basic abc"])
def test_signed_in_addresses_need_a_real_token(client, header):
    reply = client.get("/v1/me", headers={"Authorization": header} if header is not None else {})
    assert reply.status_code == 401
    assert reply.json() == {"detail": "Please sign in"}


def test_the_saved_hash_is_not_a_token(rahul, sign_in, me, db):
    """Someone who copies the database still can't sign in."""
    sign_in()
    assert me(db.scalar(select(SignInSession.token_hash))).status_code == 401


def test_signed_out_after_sixty_unused_days(rahul, sign_in, me, db):
    token = sign_in().json()["token"]
    go_back(db, SignInSession, "last_used_at", "expires_at", days=60)
    assert me(token).status_code == 401


def test_using_the_app_extends_the_sixty_days(rahul, sign_in, me, db):
    token = sign_in().json()["token"]
    go_back(db, SignInSession, "last_used_at", "expires_at", days=59)
    assert me(token).status_code == 200
    left = db.scalar(select(SignInSession.expires_at)) - datetime.now(UTC)
    assert left > timedelta(days=59)


def test_last_used_is_not_saved_on_every_request(rahul, sign_in, me, db):
    token = sign_in().json()["token"]
    before = db.scalar(select(SignInSession.last_used_at))
    me(token)
    assert db.scalar(select(SignInSession.last_used_at)) == before


# ---------- signing out ----------


def test_sign_out_only_this_device(client, rahul, sign_in, me):
    phone, laptop = sign_in().json()["token"], sign_in().json()["token"]
    assert phone != laptop
    reply = client.post("/v1/auth/logout", headers={"Authorization": f"Bearer {phone}"})
    assert reply.status_code == 204
    assert me(phone).status_code == 401
    assert me(laptop).status_code == 200


def test_signing_in_removes_expired_sessions(rahul, sign_in, db):
    sign_in()
    go_back(db, SignInSession, "last_used_at", "expires_at", days=61)
    sign_in()
    assert db.scalar(select(func.count()).select_from(SignInSession)) == 1
