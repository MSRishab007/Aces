"""The API addresses for accounts."""

from uuid import UUID

from fastapi import APIRouter, BackgroundTasks

from app import mail
from app.accounts import service
from app.accounts.schemas import (
    ChangePassword,
    ChangeProfile,
    CodeSent,
    ConfirmEmail,
    Device,
    ForgotPassword,
    Me,
    ResendCode,
    ResetPassword,
    SignedIn,
    SignIn,
    SignUp,
)
from app.accounts.signed_in import CurrentSession, CurrentUser
from app.database import Database

router = APIRouter(tags=["Accounts"])


def send(after: BackgroundTasks, letter: service.Letter) -> None:
    """Sends an email after the reply, so a slow email service doesn't keep the person waiting."""
    after.add_task(mail.send, letter.to, letter.subject, letter.body)


@router.post("/auth/signup", status_code=202)
def sign_up(details: SignUp, db: Database, after: BackgroundTasks) -> CodeSent:
    """Sends a code. The account is created only when the code is confirmed."""
    code_id, letter = service.sign_up(db, details)
    send(after, letter)
    return CodeSent(code_id=code_id)


@router.post("/auth/resend-code", status_code=202)
def resend_code(details: ResendCode, db: Database, after: BackgroundTasks) -> CodeSent:
    """Sends a new code and stops the old one. The app must use the new `code_id`."""
    code_id, letter = service.resend_code(db, details.code_id)
    send(after, letter)
    return CodeSent(code_id=code_id)


@router.post("/auth/confirm-email", status_code=201)
def confirm_email(details: ConfirmEmail, db: Database) -> SignedIn:
    """Creates the account and signs the person in."""
    token, user = service.confirm_email(db, details)
    return SignedIn(token=token, user=Me.model_validate(user))


@router.post("/auth/login")
def sign_in(details: SignIn, db: Database) -> SignedIn:
    """Signs in with an email and password."""
    token, user = service.sign_in(db, details)
    return SignedIn(token=token, user=Me.model_validate(user))


@router.post("/auth/logout", status_code=204)
def sign_out(session: CurrentSession, db: Database) -> None:
    """Signs this device out. Other devices stay signed in."""
    service.sign_out(db, session)


@router.post("/auth/forgot-password", status_code=202)
def forgot_password(details: ForgotPassword, db: Database, after: BackgroundTasks) -> CodeSent:
    """Sends a code for choosing a new password."""
    code_id, letter = service.forgot_password(db, details.email)
    send(after, letter)
    return CodeSent(code_id=code_id)


@router.post("/auth/reset-password")
def reset_password(details: ResetPassword, db: Database, after: BackgroundTasks) -> SignedIn:
    """Sets a new password, signs out every other device, and signs this one in."""
    token, user, letter = service.reset_password(db, details)
    send(after, letter)
    return SignedIn(token=token, user=Me.model_validate(user))


@router.get("/me")
def me(user: CurrentUser) -> Me:
    return Me.model_validate(user)


@router.patch("/me")
def change_profile(details: ChangeProfile, user: CurrentUser, db: Database) -> Me:
    return Me.model_validate(service.change_name(db, user, details.name))


@router.put("/me/password", status_code=204)
def change_password(
    details: ChangePassword,
    user: CurrentUser,
    session: CurrentSession,
    db: Database,
    after: BackgroundTasks,
) -> None:
    """Changes the password and signs out the person's other devices."""
    send(after, service.change_password(db, user, session, details))


@router.get("/me/sessions")
def my_devices(user: CurrentUser, session: CurrentSession, db: Database) -> list[Device]:
    return [
        Device(
            id=s.id,
            device_name=s.device_name,
            created_at=s.created_at,
            last_used_at=s.last_used_at,
            this_device=s.id == session.id,
        )
        for s in service.list_sessions(db, user)
    ]


@router.delete("/me/sessions/{session_id}", status_code=204)
def sign_out_device(session_id: UUID, user: CurrentUser, db: Database) -> None:
    service.end_session(db, user, session_id)
