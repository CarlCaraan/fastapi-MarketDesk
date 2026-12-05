from typing import Annotated
from unicodedata import category

from pydantic import BaseModel, StringConstraints, field_validator, model_validator


# String, not int: a PIN can start with zero. Both endpoints reuse this rule.
Pin = Annotated[str, StringConstraints(strict=True, min_length=6, max_length=6, pattern=r"^[0-9]{6}$")]


class UnlockRequest(BaseModel):
    pin: Pin


class ChangePinRequest(BaseModel):
    current_pin: Pin
    new_pin: Pin


class SessionResponse(BaseModel):
    display_name: str


DisplayName = Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=60)]


class ProfileRequest(BaseModel):
    display_name: DisplayName

    @field_validator('display_name')
    @classmethod
    def printable_name(cls, value: str) -> str:
        if any(category(char) in ('Cc', 'Cs') for char in value):
            raise ValueError('Enter a printable display name')
        return value


class SetupRequest(ProfileRequest):
    pin: Pin
    confirm_pin: Pin

    @model_validator(mode='after')
    def confirm(self):
        if self.pin != self.confirm_pin:
            raise ValueError('PINs do not match')
        return self


class SetupStatus(BaseModel):
    display_name: str | None
