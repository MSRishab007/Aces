"""The login check. Any address that needs a signed-in person asks for `user: CurrentUser`."""

from typing import Annotated

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.accounts import service
from app.accounts.models import SignInSession, User
from app.database import Database

# The app sends its token in a header: "Authorization: Bearer <token>".
_header = HTTPBearer(auto_error=False, description="The token you get when you sign in")


def current_session(
    db: Database, sent: Annotated[HTTPAuthorizationCredentials | None, Depends(_header)]
) -> SignInSession:
    session = service.find_session(db, sent.credentials) if sent else None
    if not session:
        raise HTTPException(401, "Please sign in", headers={"WWW-Authenticate": "Bearer"})
    return session


CurrentSession = Annotated[SignInSession, Depends(current_session)]


def current_user(db: Database, session: CurrentSession) -> User:
    return db.get_one(User, session.user_id)


CurrentUser = Annotated[User, Depends(current_user)]
