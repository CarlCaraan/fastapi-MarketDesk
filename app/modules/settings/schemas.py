import re

from pydantic import BaseModel, ConfigDict, field_validator


_ATOM = r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+"
_DOMAIN_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
_EMAIL = re.compile(rf"{_ATOM}(?:\.{_ATOM})*@{_DOMAIN_LABEL}(?:\.{_DOMAIN_LABEL})+")


def is_contact_email(value: str) -> bool:
    return len(value) <= 254 and len(value.partition('@')[0]) <= 64 and _EMAIL.fullmatch(value) is not None


class SecContact(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    email: str | None

    @field_validator('email')
    @classmethod
    def validate_email(cls, value: str | None) -> str | None:
        if value is not None and not is_contact_email(value):
            raise ValueError('Expected one ASCII email address')
        return value
