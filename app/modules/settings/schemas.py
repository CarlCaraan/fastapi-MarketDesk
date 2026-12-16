import re

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator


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


_ALPACA_HEADER_VALUE = re.compile(r'[!-~]{1,256}')


def is_alpaca_header_value(value: str) -> bool:
    return _ALPACA_HEADER_VALUE.fullmatch(value) is not None


class AlpacaCredentialsWrite(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, hide_input_in_errors=True)
    key_id: SecretStr = Field(min_length=1, max_length=256)
    secret_key: SecretStr = Field(min_length=1, max_length=256)

    @field_validator('key_id', 'secret_key')
    @classmethod
    def validate_header_value(cls, value: SecretStr) -> SecretStr:
        if not is_alpaca_header_value(value.get_secret_value()):
            raise ValueError('Expected a visible ASCII credential')
        return value


class AlpacaCredentialsStatus(BaseModel):
    configured: bool
