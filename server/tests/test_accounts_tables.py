"""Checks the rules that PostgreSQL itself enforces, whatever the Python code does."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.accounts.models import EmailCode, SignInSession, User

SOON = datetime.now(UTC) + timedelta(minutes=10)


def user(**changes):
    return User(**{"name": "Rahul", "email": "rahul@example.com", "password_hash": "hash", **changes})


def code(**changes):
    details = {
        "email": "rahul@example.com",
        "purpose": "sign_up",
        "name": "Rahul",
        "new_password_hash": "hash",
        "code_hash": "hash",
        "expires_at": SOON,
    }
    return EmailCode(**{**details, **changes})


def refused(db, row, rule):
    """Expects PostgreSQL to refuse the row because of this rule."""
    db.add(row)
    with pytest.raises(IntegrityError) as error:
        db.flush()
    assert error.value.orig.diag.constraint_name == rule
    db.rollback()


def test_new_user_gets_an_id_and_a_time(db):
    person = user()
    db.add(person)
    db.commit()
    assert person.id
    assert person.created_at.tzinfo is not None
    assert person.deleted_at is None


def test_google_only_user_is_allowed(db):
    db.add(user(password_hash=None, google_id="123"))
    db.commit()


def test_two_people_cannot_share_an_email(db):
    db.add(user())
    db.commit()
    refused(db, user(name="Someone else"), "uq_users_email")


def test_two_people_cannot_share_a_google_account(db):
    db.add(user(google_id="123"))
    db.commit()
    refused(db, user(email="other@example.com", google_id="123"), "uq_users_google_id")


def test_email_must_be_lowercase(db):
    refused(db, user(email="Rahul@example.com"), "ck_users_email_is_lowercase")
    refused(db, code(email="Rahul@example.com"), "ck_email_codes_email_is_lowercase")


def test_active_user_needs_an_email_and_a_way_to_sign_in(db):
    refused(db, user(password_hash=None), "ck_users_active_or_deleted")
    refused(db, user(email=None), "ck_users_active_or_deleted")


def test_deleted_user_keeps_only_the_name(db):
    now = datetime.now(UTC)
    refused(db, user(deleted_at=now), "ck_users_active_or_deleted")
    person = user()
    db.add(person)
    db.commit()
    person.email = person.password_hash = None
    person.deleted_at = now
    db.commit()
    # The same email can now be used for a new account.
    db.add(user())
    db.commit()
    assert db.scalar(select(func.count()).select_from(User)) == 2


def test_sessions_go_when_their_user_does(db):
    person = user()
    db.add(person)
    db.flush()
    db.add(SignInSession(user_id=person.id, token_hash="a" * 64, expires_at=SOON))
    db.commit()
    db.delete(person)
    db.commit()
    assert db.scalar(select(func.count()).select_from(SignInSession)) == 0


def test_two_sessions_cannot_share_a_token(db):
    person = user()
    db.add(person)
    db.flush()
    db.add(SignInSession(user_id=person.id, token_hash="a" * 64, expires_at=SOON))
    db.commit()
    refused(db, SignInSession(user_id=person.id, token_hash="a" * 64, expires_at=SOON), "uq_sessions_token_hash")


def test_code_starts_with_no_attempts(db):
    row = code()
    db.add(row)
    db.commit()
    assert row.attempts == 0
    assert row.used_at is None


def test_code_details_must_fit_its_purpose(db):
    rule = "ck_email_codes_purpose_and_details"
    refused(db, code(new_password_hash=None), rule)
    refused(db, code(purpose="reset_password"), rule)
    refused(db, code(purpose="something_else"), rule)
    db.add(code(purpose="reset_password", name=None, new_password_hash=None))
    db.commit()
