"""The rules for accounts."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.accounts import security
from app.accounts.models import EmailCode, FailedSignIn, SignInSession, User
from app.accounts.schemas import ChangePassword, ConfirmEmail, ResetPassword, SignIn, SignUp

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
RESET_PASSWORD = "reset_password"


@dataclass
class Letter:
    """An email that is ready to send."""

    to: str
    subject: str
    body: str


# ---------- signing up ----------


def sign_up(db: Session, details: SignUp) -> tuple[UUID, Letter]:
    # Hash first, so this takes about as long whether or not the email has an account.
    password_hash = security.make_hash(details.password)
    _one_at_a_time(db, details.email)
    return _create_code(db, SIGN_UP, details.email, details.name, password_hash)


def confirm_email(db: Session, details: ConfirmEmail) -> tuple[str, User]:
    """Creates the account and signs the person in."""
    row = _use_code(db, SIGN_UP, details.code_id, details.code)
    if _find_user(db, row.email):
        # Someone finished creating this account a moment ago.
        raise HTTPException(400, "Please start again")
    user = User(name=row.name, email=row.email, password_hash=row.new_password_hash)
    db.add(user)
    db.flush()
    token = _start_session(db, user, details.device_name)
    db.commit()
    return token, user


def resend_code(db: Session, code_id: UUID) -> tuple[UUID, Letter]:
    """Works for both signing up and resetting a password."""
    old = db.get(EmailCode, code_id)
    if not old:
        raise HTTPException(400, "Please start again")
    _one_at_a_time(db, old.email)
    db.refresh(old)
    if old.used_at:
        raise HTTPException(400, "Please start again")
    return _create_code(db, old.purpose, old.email, old.name, old.new_password_hash, replaces=old)


# ---------- signing in and out ----------


def sign_in(db: Session, details: SignIn) -> tuple[str, User]:
    # Count this try before checking the password, and take it back if the password is right.
    # Many guesses at the same moment then can't all slip in before the first one is counted.
    _count_attempt(db, details.email)

    user = db.scalar(select(User).where(User.email == details.email))
    if not security.password_is_right(details.password, user.password_hash if user else None):
        raise HTTPException(401, "Email or password is not correct")

    # Checking took a moment. If the password was changed meanwhile, the old one must not get in.
    checked = user.password_hash
    db.refresh(user, with_for_update=True)
    if user.password_hash != checked:
        raise HTTPException(401, "Email or password is not correct")

    _forget_wrong_passwords(db, details.email)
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


def list_sessions(db: Session, user: User) -> list[SignInSession]:
    """The person's signed-in devices, most recently used first."""
    return db.scalars(
        select(SignInSession)
        .where(SignInSession.user_id == user.id, SignInSession.expires_at > datetime.now(UTC))
        .order_by(SignInSession.last_used_at.desc())
    ).all()


def end_session(db: Session, user: User, session_id: UUID) -> None:
    # Checking the owner here is what stops one person signing out another.
    mine = (SignInSession.id == session_id, SignInSession.user_id == user.id)
    if not db.execute(delete(SignInSession).where(*mine)).rowcount:
        raise HTTPException(404, "Device not found")
    db.commit()


# ---------- passwords and profile ----------


def forgot_password(db: Session, email: str) -> tuple[UUID, Letter]:
    _one_at_a_time(db, email)
    return _create_code(db, RESET_PASSWORD, email)


def reset_password(db: Session, details: ResetPassword) -> tuple[str, User, Letter]:
    """Sets a new password, signs out every device, and signs this one in."""
    row = _use_code(db, RESET_PASSWORD, details.code_id, details.code)
    user = _find_user(db, row.email, lock=True)
    if not user:
        raise HTTPException(400, "Please start again")
    letter = _set_password(db, user, details.new_password)
    token = _start_session(db, user, details.device_name)
    db.commit()
    return token, user, letter


def change_password(
    db: Session, user: User, session: SignInSession, details: ChangePassword
) -> Letter:
    """Sets a new password and signs out the person's other devices."""
    if user.password_hash:
        # Limited like signing in, in case someone else is holding the person's phone.
        _count_attempt(db, user.email)
    _one_at_a_time(db, user.email)
    # Lock the account until this is saved, so two changes can't mix.
    db.refresh(user, with_for_update=True)
    # People who only use Google have no current password to give.
    if user.password_hash and not security.password_is_right(
        details.current_password or "", user.password_hash
    ):
        raise HTTPException(400, "Your current password is not correct")
    letter = _set_password(db, user, details.new_password, keep=session)
    db.commit()
    return letter


def change_name(db: Session, user: User, name: str) -> User:
    user.name = name
    db.commit()
    return user


def _set_password(
    db: Session, user: User, password: str, keep: SignInSession | None = None
) -> Letter:
    user.password_hash = security.make_hash(password)
    others = delete(SignInSession).where(SignInSession.user_id == user.id)
    if keep:
        others = others.where(SignInSession.id != keep.id)
    db.execute(others)
    _forget_wrong_passwords(db, user.email)
    # Reset codes that were already sent must not be able to change it again.
    db.execute(
        update(EmailCode)
        .where(EmailCode.email == user.email, EmailCode.used_at.is_(None))
        .values(used_at=datetime.now(UTC))
    )
    return Letter(
        user.email,
        "Your Aces password was changed",
        "Your password was just changed, and your other devices were signed out.\n"
        "If this wasn't you, reset your password now from the sign-in screen.",
    )


# ---------- email codes ----------


def _create_code(
    db: Session,
    purpose: str,
    email: str,
    name: str | None = None,
    new_password_hash: str | None = None,
    replaces: EmailCode | None = None,
) -> tuple[UUID, Letter]:
    now = datetime.now(UTC)
    # Old rows hold password hashes, so don't keep them longer than necessary.
    _delete_old(db, EmailCode, now - OLD_CODES_KEPT, keep=replaces)
    _check_code_limits(db, email, now)

    code = security.new_code()
    row = EmailCode(
        email=email,
        purpose=purpose,
        name=name,
        new_password_hash=new_password_hash,
        code_hash=security.make_hash(code),
        created_at=now,
        expires_at=now + CODE_LASTS,
    )
    db.add(row)
    if replaces:
        replaces.used_at = now
    letter = _code_letter(purpose, email, code, has_account=_find_user(db, email) is not None)
    db.commit()
    return row.id, letter


def _code_letter(purpose: str, email: str, code: str, has_account: bool) -> Letter:
    """The app gets the same reply every time, so a stranger learns nothing about an email.

    Only the owner of the email is told when a code would be no use to them.
    """
    if purpose == SIGN_UP and has_account:
        return Letter(
            email,
            "You already have an Aces account",
            "Someone tried to sign up with this email address, but it already has an account.\n"
            "If it was you, sign in or reset your password. If not, you can ignore this email.",
        )
    if purpose == RESET_PASSWORD and not has_account:
        return Letter(
            email,
            "No Aces account with this email",
            "Someone asked to reset the Aces password for this email address, but it has no account.\n"
            "If it was you, try another email address or sign up. If not, you can ignore this email.",
        )
    reason = "sign up" if purpose == SIGN_UP else "reset your password"
    return Letter(
        email,
        "Your Aces code",
        f"Your code to {reason} is {code}\n\n"
        "It works for 10 minutes. Never share it with anyone.\n"
        f"If you didn't ask to {reason}, you can ignore this email.",
    )


def _use_code(db: Session, purpose: str, code_id: UUID, code: str) -> EmailCode:
    """Checks a code and marks it as used. The caller saves the change."""
    email = db.scalar(select(EmailCode.email).where(EmailCode.id == code_id))
    if not email:
        raise HTTPException(400, "Please start again")
    # Always wait for the email first and lock rows second. If two requests did this in a
    # different order, each could end up waiting for the other.
    _one_at_a_time(db, email)
    # Locking the row stops many guesses at the same moment from getting past the limit.
    row = db.scalar(select(EmailCode).where(EmailCode.id == code_id).with_for_update())
    now = datetime.now(UTC)
    if not row or row.purpose != purpose or row.used_at:
        raise HTTPException(400, "Please start again")
    if row.expires_at <= now or row.attempts >= CODE_ATTEMPTS:
        raise HTTPException(400, "This code no longer works. Ask for a new one")
    row.attempts += 1
    if not security.matches(code, row.code_hash):
        db.commit()  # keep the count, even though the request fails
        raise HTTPException(400, "This code is not correct")
    row.used_at = now
    return row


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


def _find_user(db: Session, email: str, lock: bool = False) -> User | None:
    find = select(User).where(User.email == email)
    return db.scalar(find.with_for_update() if lock else find)


def _forget_wrong_passwords(db: Session, email: str) -> None:
    db.execute(delete(FailedSignIn).where(FailedSignIn.email == email))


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
