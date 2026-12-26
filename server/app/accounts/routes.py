"""The API addresses for accounts."""

from fastapi import APIRouter, BackgroundTasks

from app import mail
from app.accounts import service
from app.accounts.schemas import CodeSent, ConfirmEmail, Me, ResendCode, SignedIn, SignIn, SignUp
from app.accounts.signed_in import CurrentSession, CurrentUser
from app.database import Database

router = APIRouter(tags=["Accounts"])


@router.post("/auth/signup", status_code=202)
def sign_up(details: SignUp, db: Database, after: BackgroundTasks) -> CodeSent:
    """Sends a code. The account is created only when the code is confirmed."""
    code_id, letter = service.sign_up(db, details)
    # Sent after the reply, so a slow email service doesn't keep the person waiting.
    after.add_task(mail.send, letter.to, letter.subject, letter.body)
    return CodeSent(code_id=code_id)


@router.post("/auth/resend-code", status_code=202)
def resend_code(details: ResendCode, db: Database, after: BackgroundTasks) -> CodeSent:
    """Sends a new code and stops the old one. The app must use the new `code_id`."""
    code_id, letter = service.resend_code(db, details.code_id)
    after.add_task(mail.send, letter.to, letter.subject, letter.body)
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


@router.get("/me")
def me(user: CurrentUser) -> Me:
    return Me.model_validate(user)
