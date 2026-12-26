"""The rules for accounts."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.accounts import security
from app.accounts.models import EmailCode, FailedSignIn, SignInSession, User
from app.accounts.schemas import ConfirmEmail, SignIn, SignUp

CODE_LASTS = timedelta(minutes=10)
CODE_ATTEMPTS = 5
WAIT_BETWEEN_CODES = timedelta(seconds=60)
CODES_PER_HOUR = 5
OLD_CODES_KEPT = timedelta(days=1)
SESSION_LASTS = timedelta(days=60)
# Saving "last used" on every request would be wasteful, so do it at most this often.
SESSION_REFRESH = timedelta(hours=1)
WRONG_PASSWORDS = 5
WRONG_PASSWORD_WINDOW = timedelta(minutes=15)

SIGN_UP = "sign_up"


@dataclass
class Letter:
    """An email that is ready to send."""

    to: str
    subject: str
    body: str


def sign_up(db: Session, details: SignUp) -> tuple[UUID, Letter]:
    # Hash first, so this takes about as long whether or not the email has an account.
    password_hash = security.make_hash(details.password)
    _one_at_a_time(db, details.email)
    return _create_code(db, details.email, details.name, password_hash)


def resend_code(db: Session, code_id: UUID) -> tuple[UUID, Letter]:
    old = db.get(EmailCode, code_id)
    if not old or old.purpose != SIGN_UP:
        raise HTTPException(400, "Please sign up again")
    _one_at_a_time(db, old.email)
    db.refresh(old)
    if old.used_at:
        raise HTTPException(400, "Please sign up again")
    return _create_code(db, old.email, old.name, old.new_password_hash, replaces=old)


def confirm_email(db: Session, details: ConfirmEmail) -> tuple[str, User]:
    """Creates the account and signs the person in."""
    # Locking the row stops many guesses at the same moment from getting past the limit.
    row = db.scalar(select(EmailCode).where(EmailCode.id == details.code_id).with_for_update())
    now = datetime.now(UTC)
    if not row or row.purpose != SIGN_UP or row.used_at:
        raise HTTPException(400, "Please sign up again")
    if row.expires_at <= now or row.attempts >= CODE_ATTEMPTS:
        raise HTTPException(400, "This code no longer works. Ask for a new one")

    row.attempts += 1
    if not security.matches(details.code, row.code_hash):
        db.commit()  # keep the count, even though the request fails
        raise HTTPException(400, "This code is not correct")

    _one_at_a_time(db, row.email)
    if _account_exists(db, row.email):
        # Someone finished creating this account a moment ago.
        raise HTTPException(400, "Please sign up again")
    user = User(name=row.name, email=row.email, password_hash=row.new_password_hash)
    row.used_at = now
    db.add(user)
    db.flush()
    token = _start_session(db, user, details.device_name)
    db.commit()
    return token, user


def sign_in(db: Session, details: SignIn) -> tuple[str, User]:
    # Count this try before checking the password, and take it back if the password is right.
    # Many guesses at the same moment then can't all slip in before the first one is counted.
    _count_attempt(db, details.email)

    user = db.scalar(select(User).where(User.email == details.email))
    if not security.password_is_right(details.password, user.password_hash if user else None):
        raise HTTPException(401, "Email or password is not correct")

    db.execute(delete(FailedSignIn).where(FailedSignIn.email == details.email))
    token = _start_session(db, user, details.device_name)
    db.commit()
    return token, user


def find_session(db: Session, token: str) -> SignInSession | None:
    """The session for this token, if the person is still signed in."""
    now = datetime.now(UTC)
    find = select(SignInSession).where(
        SignInSession.token_hash == security.hash_token(token), SignInSession.expires_at > now
    )
    session = db.scalar(find)
    if session and session.last_used_at < now - SESSION_REFRESH:
        # Using Aces keeps the person signed in for another 60 days.
        db.execute(
            update(SignInSession)
            .where(SignInSession.id == session.id)
            .values(last_used_at=now, expires_at=now + SESSION_LASTS)
        )
        db.commit()
        # Look again, in case the device was signed out at this very moment.
        session = db.scalar(find)
    return session


def sign_out(db: Session, session: SignInSession) -> None:
    db.execute(delete(SignInSession).where(SignInSession.id == session.id))
    db.commit()


def _create_code(
    db: Session, email: str, name: str, password_hash: str, replaces: EmailCode | None = None
) -> tuple[UUID, Letter]:
    now = datetime.now(UTC)
    # Old rows hold password hashes, so don't keep them longer than necessary.
    _delete_old(db, EmailCode, now - OLD_CODES_KEPT, keep=replaces)
    _check_code_limits(db, email, now)

    code = security.new_code()
    row = EmailCode(
        email=email,
        purpose=SIGN_UP,
        name=name,
        new_password_hash=password_hash,
        code_hash=security.make_hash(code),
        created_at=now,
        expires_at=now + CODE_LASTS,
    )
    db.add(row)
    if replaces:
        replaces.used_at = now

    if _account_exists(db, email):
        # The app gets the same reply either way, so a stranger learns nothing.
        # Only the owner of the email finds out, and this code is never sent to anyone.
        letter = Letter(
            email,
            "You already have an Aces account",
            "Someone tried to sign up with this email address, but it already has an account.\n"
            "If it was you, sign in or reset your password. If not, you can ignore this email.",
        )
    else:
        letter = Letter(
            email,
            "Your Aces code",
            f"Your code is {code}\n\n"
            "It works for 10 minutes. Never share it with anyone.\n"
            "If you didn't try to sign up, you can ignore this email.",
        )
    db.commit()
    return row.id, letter


def _delete_old(db: Session, table: type[EmailCode | FailedSignIn], before: datetime, keep=None) -> None:
    """Removes rows that are no longer needed."""
    old = select(table.id).where(table.created_at <= before)
    if keep:
        old = old.where(table.id != keep.id)
    # Rows that another request is already deleting are skipped, so the two never block each other.
    db.execute(delete(table).where(table.id.in_(old.with_for_update(skip_locked=True))))


def _check_code_limits(db: Session, email: str, now: datetime) -> None:
    sent = db.scalars(
        select(EmailCode.created_at)
        .where(EmailCode.email == email, EmailCode.created_at > now - timedelta(hours=1))
        .order_by(EmailCode.created_at.desc())
    ).all()
    wait = timedelta(0)
    if sent:
        wait = sent[0] + WAIT_BETWEEN_CODES - now
    if len(sent) >= CODES_PER_HOUR:
        wait = max(wait, sent[CODES_PER_HOUR - 1] + timedelta(hours=1) - now)
    if wait > timedelta(0):
        seconds = int(wait.total_seconds()) + 1
        raise HTTPException(
            429, "Please wait before asking for another code", headers={"Retry-After": str(seconds)}
        )


def _count_attempt(db: Session, email: str) -> None:
    """Refuses the sign-in if there were too many wrong passwords lately. Otherwise counts it."""
    now = datetime.now(UTC)
    _one_at_a_time(db, email)
    start = now - WRONG_PASSWORD_WINDOW
    recent = db.scalars(
        select(FailedSignIn.created_at)
        .where(FailedSignIn.email == email, FailedSignIn.created_at > start)
        .order_by(FailedSignIn.created_at.desc())
    ).all()
    if len(recent) >= WRONG_PASSWORDS:
        wait = recent[WRONG_PASSWORDS - 1] + WRONG_PASSWORD_WINDOW - now
        raise HTTPException(
            429,
            "Too many wrong passwords. Wait a few minutes or reset your password",
            headers={"Retry-After": str(int(wait.total_seconds()) + 1)},
        )
    _delete_old(db, FailedSignIn, start)
    db.add(FailedSignIn(email=email, created_at=now))
    db.commit()  # also lets the next request for this email continue


def _one_at_a_time(db: Session, email: str) -> None:
    """Makes other requests for the same email wait until this one has finished."""
    db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(email, 0))))


def _account_exists(db: Session, email: str) -> bool:
    return db.scalar(select(User.id).where(User.email == email)) is not None


def _start_session(db: Session, user: User, device_name: str | None) -> str:
    """Signs a device in and returns its token. The caller saves the change."""
    token, token_hash = security.new_token()
    now = datetime.now(UTC)
    expired = (SignInSession.user_id == user.id, SignInSession.expires_at <= now)
    db.execute(delete(SignInSession).where(*expired))
    db.add(
        SignInSession(
            user_id=user.id,
            token_hash=token_hash,
            device_name=device_name or None,
            created_at=now,
            last_used_at=now,
            expires_at=now + SESSION_LASTS,
        )
    )
    return token
