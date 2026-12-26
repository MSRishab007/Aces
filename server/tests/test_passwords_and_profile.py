import re

import pytest
from sqlalchemy import func, select, update

from app.accounts import security
from app.accounts.models import EmailCode, SignInSession, User

EMAIL, OLD, NEW = "rahul@example.com", "correct horse", "battery staple"


@pytest.fixture
def rahul(db):
    user = User(name="Rahul", email=EMAIL, password_hash=security.make_hash(OLD))
    db.add(user)
    db.commit()
    return user


@pytest.fixture
def call(client):
    """call("GET", "/me", token) or call("POST", "/auth/login", email=..., password=...)"""

    def send(method, address, token=None, **body):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        return client.request(method, "/v1" + address, headers=headers, json=body or None)

    return send


@pytest.fixture
def sign_in(call):
    def go(password=OLD, email=EMAIL, **more):
        return call("POST", "/auth/login", email=email, password=password, **more)

    return go


@pytest.fixture
def forgot(call, outbox):
    """Asks for a reset code. Returns its ID and, if one was sent, the code."""

    def go(email=EMAIL):
        reply = call("POST", "/auth/forgot-password", email=email)
        assert reply.status_code == 202
        found = re.search(r"\d{6}", outbox[-1][2])
        return reply.json()["code_id"], found and found[0]

    return go


# ---------- forgotten password ----------


def test_reset_password(rahul, call, forgot, sign_in, outbox):
    phone = sign_in().json()["token"]
    code_id, code = forgot()
    reply = call("POST", "/auth/reset-password", code_id=code_id, code=code, new_password=NEW)
    assert reply.status_code == 200
    assert reply.json()["user"]["email"] == EMAIL
    assert call("GET", "/me", reply.json()["token"]).status_code == 200  # signed in here
    assert call("GET", "/me", phone).status_code == 401  # and signed out elsewhere
    assert sign_in(OLD).status_code == 401
    assert sign_in(NEW).status_code == 200
    assert outbox[-1][:2] == (EMAIL, "Your Aces password was changed")


def test_reset_ends_the_wait_after_wrong_passwords(rahul, call, forgot, sign_in):
    for _ in range(6):
        reply = sign_in("wrong password")
    assert reply.status_code == 429
    code_id, code = forgot()
    call("POST", "/auth/reset-password", code_id=code_id, code=code, new_password=NEW)
    assert sign_in(NEW).status_code == 200


def test_unknown_email_gets_the_same_reply_but_a_different_email(rahul, call, forgot, outbox):
    known, unknown = forgot(), forgot("nobody@example.com")
    assert known[1] and unknown[0]
    assert unknown[1] is None
    assert outbox[-1][:2] == ("nobody@example.com", "No Aces account with this email")


def test_google_only_person_can_set_a_password_by_email(db, call, forgot, sign_in):
    db.add(User(name="Neha", email="neha@example.com", google_id="123"))
    db.commit()
    code_id, code = forgot("neha@example.com")
    call("POST", "/auth/reset-password", code_id=code_id, code=code, new_password=NEW)
    assert sign_in(NEW, "neha@example.com").status_code == 200


def test_reset_code_works_once_and_stops_after_five_tries(rahul, call, forgot):
    code_id, code = forgot()
    wrong = f"{(int(code) + 1) % 1_000_000:06}"

    def reset(code):
        return call("POST", "/auth/reset-password", code_id=code_id, code=code, new_password=NEW)

    for _ in range(5):
        assert reset(wrong).json()["detail"] == "This code is not correct"
    assert reset(code).status_code == 400


def test_codes_cannot_be_used_for_the_wrong_purpose(rahul, call, forgot, outbox, sign_in):
    code_id, code = forgot()
    assert call("POST", "/auth/confirm-email", code_id=code_id, code=code).status_code == 400
    reply = call("POST", "/auth/signup", name="New", email="new@example.com", password=OLD)
    code = re.search(r"\d{6}", outbox[-1][2])[0]
    body = {"code_id": reply.json()["code_id"], "code": code, "new_password": NEW}
    assert call("POST", "/auth/reset-password", **body).status_code == 400


def test_reset_code_can_be_sent_again(rahul, db, call, forgot, outbox):
    code_id, _ = forgot()
    assert call("POST", "/auth/resend-code", code_id=code_id).status_code == 429
    db.execute(update(EmailCode).values(created_at=EmailCode.created_at - func.make_interval(0, 0, 0, 0, 0, 2)))
    db.commit()
    reply = call("POST", "/auth/resend-code", code_id=code_id)
    code = re.search(r"\d{6}", outbox[-1][2])[0]
    body = {"code_id": reply.json()["code_id"], "code": code, "new_password": NEW}
    assert call("POST", "/auth/reset-password", **body).status_code == 200


# ---------- changing the password ----------


def test_change_password_keeps_only_this_device(rahul, call, sign_in, outbox):
    here, other = sign_in().json()["token"], sign_in().json()["token"]
    reply = call("PUT", "/me/password", here, current_password=OLD, new_password=NEW)
    assert reply.status_code == 204
    assert call("GET", "/me", here).status_code == 200
    assert call("GET", "/me", other).status_code == 401
    assert sign_in(OLD).status_code == 401
    assert sign_in(NEW).status_code == 200
    assert outbox[-1][1] == "Your Aces password was changed"


@pytest.mark.parametrize("current", [{}, {"current_password": ""}, {"current_password": "wrong password"}])
def test_change_needs_the_current_password(rahul, call, sign_in, outbox, current):
    token = sign_in().json()["token"]
    assert call("PUT", "/me/password", token, new_password=NEW, **current).status_code == 400
    assert sign_in(OLD).status_code == 200
    assert not outbox


def test_current_password_cannot_be_guessed_without_limit(rahul, call, sign_in):
    token = sign_in().json()["token"]
    codes = [
        call("PUT", "/me/password", token, current_password="wrong password", new_password=NEW).status_code
        for _ in range(6)
    ]
    assert codes == [400] * 5 + [429]


def test_google_only_person_can_add_a_password(db, call, sign_in):
    user = User(name="Neha", email="neha@example.com", google_id="123")
    db.add(user)
    db.flush()
    token, token_hash = security.new_token()
    db.add(SignInSession(user_id=user.id, token_hash=token_hash, expires_at=func.now() + func.make_interval(1)))
    db.commit()
    assert call("PUT", "/me/password", token, new_password=NEW).status_code == 204
    assert sign_in(NEW, "neha@example.com").status_code == 200


def test_changing_the_password_stops_unused_reset_codes(rahul, call, sign_in, forgot):
    token = sign_in().json()["token"]
    code_id, code = forgot()
    call("PUT", "/me/password", token, current_password=OLD, new_password=NEW)
    body = {"code_id": code_id, "code": code, "new_password": "another one"}
    assert call("POST", "/auth/reset-password", **body).status_code == 400


def test_old_password_cannot_slip_in_during_a_change(rahul, db, sign_in, monkeypatch):
    """The password changes after it was checked, but before the session is created."""
    check = security.password_is_right

    def slow_check(*args):
        right = check(*args)
        db.execute(update(User).values(password_hash="changed").execution_options(synchronize_session=False))
        return right

    monkeypatch.setattr(security, "password_is_right", slow_check)
    assert sign_in(OLD).status_code == 401
    assert db.scalar(select(func.count()).select_from(SignInSession)) == 0


# ---------- profile and devices ----------


def test_change_name(rahul, call, sign_in):
    token = sign_in().json()["token"]
    assert call("PATCH", "/me", token, name="  राहुल ").json()["name"] == "राहुल"
    assert call("GET", "/me", token).json()["name"] == "राहुल"
    assert call("PATCH", "/me", token, name=" ").status_code == 422


def test_devices(rahul, call, sign_in):
    phone = sign_in(device_name="Pixel 9").json()["token"]
    laptop = sign_in(device_name="Chrome on Windows").json()["token"]
    devices = call("GET", "/me/sessions", laptop).json()
    assert {d["device_name"]: d["this_device"] for d in devices} == {
        "Pixel 9": False,
        "Chrome on Windows": True,
    }
    assert "token" not in str(devices)
    pixel = next(d["id"] for d in devices if d["device_name"] == "Pixel 9")
    assert call("DELETE", f"/me/sessions/{pixel}", laptop).status_code == 204
    assert call("GET", "/me", phone).status_code == 401
    assert call("GET", "/me", laptop).status_code == 200
    assert call("DELETE", f"/me/sessions/{pixel}", laptop).status_code == 404


def test_cannot_see_or_sign_out_someone_elses_device(rahul, db, call, sign_in):
    db.add(User(name="Aman", email="aman@example.com", password_hash=security.make_hash(OLD)))
    db.commit()
    mine, theirs = sign_in().json()["token"], sign_in(email="aman@example.com").json()["token"]
    their_id = call("GET", "/me/sessions", theirs).json()[0]["id"]
    assert len(call("GET", "/me/sessions", mine).json()) == 1
    assert call("DELETE", f"/me/sessions/{their_id}", mine).status_code == 404
    assert call("GET", "/me", theirs).status_code == 200


@pytest.mark.parametrize(
    ("method", "address"),
    [
        ("GET", "/me"),
        ("PATCH", "/me"),
        ("PUT", "/me/password"),
        ("GET", "/me/sessions"),
        ("DELETE", "/me/sessions/00000000-0000-4000-8000-000000000000"),
        ("POST", "/auth/logout"),
    ],
)
def test_all_of_these_need_a_signed_in_person(call, method, address):
    assert call(method, address, name="X", new_password=NEW).status_code == 401
