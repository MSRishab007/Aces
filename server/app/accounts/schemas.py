"""What the app sends for accounts, and what it gets back."""

from datetime import datetime
from typing import Annotated
import unicodedata
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, EmailStr, Field, StringConstraints

from app.accounts.security import is_too_common


def _plain_lowercase(email: str) -> str:
    if not email.isascii():
        raise ValueError("Use an email address with only English letters")
    return email.lower()


def _no_control_characters(text: str) -> str:
    # Only true control characters are refused. Hindi names may need invisible joining marks.
    if any(unicodedata.category(letter) == "Cc" for letter in text):
        raise ValueError("Remove the special characters")
    return text


def _not_too_common(password: str) -> str:
    if is_too_common(password):
        raise ValueError("This password is too easy to guess")
    return password


Email = Annotated[EmailStr, Field(max_length=254), AfterValidator(_plain_lowercase)]
Name = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=50),
    AfterValidator(_no_control_characters),
]
# The upper limit stops someone keeping the server busy with an enormous password.
NewPassword = Annotated[str, Field(min_length=8, max_length=128), AfterValidator(_not_too_common)]
Code = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[0-9]{6}$")]
DeviceName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, max_length=100),
    AfterValidator(_no_control_characters),
]


class SignUp(BaseModel):
    name: Name
    email: Email
    password: NewPassword


class CodeSent(BaseModel):
    """The app keeps `code_id` and sends it back with the code."""

    code_id: UUID


class SignIn(BaseModel):
    email: Email
    # Not checked against the rules for new passwords, only kept to a sensible length.
    password: Annotated[str, Field(min_length=1, max_length=128)]
    device_name: DeviceName | None = None


class ConfirmEmail(BaseModel):
    code_id: UUID
    code: Code
    device_name: DeviceName | None = None


class ResendCode(BaseModel):
    code_id: UUID


class ForgotPassword(BaseModel):
    email: Email


class ResetPassword(BaseModel):
    code_id: UUID
    code: Code
    new_password: NewPassword
    device_name: DeviceName | None = None


class ChangePassword(BaseModel):
    # Left out only by people who use Google and are adding their first password.
    current_password: Annotated[str, Field(max_length=128)] | None = None
    new_password: NewPassword


class ChangeProfile(BaseModel):
    name: Name


class Device(BaseModel):
    id: UUID
    device_name: str | None
    created_at: datetime
    last_used_at: datetime
    this_device: bool


class Me(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    email: str


class SignedIn(BaseModel):
    """The token is shown only once. The app must store it safely on the device."""

    token: str
    user: Me
