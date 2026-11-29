from typing import Annotated

from pydantic import BaseModel, StringConstraints


class UnlockRequest(BaseModel):
    pin: Annotated[str, StringConstraints(strict=True, min_length=6, max_length=6, pattern=r"^[0-9]{6}$")]


class SessionResponse(BaseModel):
    display_name: str
