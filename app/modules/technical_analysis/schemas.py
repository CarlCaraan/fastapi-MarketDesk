from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, computed_field, field_validator

from .defaults import is_system_default
from .images import MAX_IMAGE_CHARS


class PatternInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    category: Literal['bullish', 'bearish']
    image: str = Field(max_length=MAX_IMAGE_CHARS)
    setup: str = Field(default='', max_length=1000)
    confirmation: str = Field(default='', max_length=1000)
    invalidation: str = Field(default='', max_length=1000)
    reference: str = Field(default='', max_length=300)

    @field_validator('name')
    @classmethod
    def require_nonblank_name(cls, value: str) -> str:
        if not value.strip():
            raise ValueError('Name is required')
        return value.strip()

    @field_validator('name', 'setup', 'confirmation', 'invalidation', 'reference')
    @classmethod
    def require_postgres_text(cls, value: str) -> str:
        if '\x00' in value:
            raise ValueError('Text cannot contain null characters')
        try:
            value.encode('utf-8')
        except UnicodeEncodeError:
            raise ValueError('Text must be valid Unicode') from None
        return value


class Pattern(PatternInput):
    id: UUID

    @computed_field
    @property
    def system_default(self) -> bool:
        return is_system_default(self.id)
