from typing import Annotated

from pydantic import BaseModel, StringConstraints


# String, not int: a PIN can start with zero. Both endpoints reuse this rule.
Pin = Annotated[str, StringConstraints(strict=True, min_length=6, max_length=6, pattern=r"^[0-9]{6}$")]


class UnlockRequest(BaseModel):
    pin: Pin


class ChangePinRequest(BaseModel):
    current_pin: Pin
    new_pin: Pin


class SessionResponse(BaseModel):
    display_name: str
