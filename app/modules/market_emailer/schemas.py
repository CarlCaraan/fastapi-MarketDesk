import re
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints, field_validator

Email = Annotated[str, StringConstraints(strip_whitespace=True, max_length=254)]
ClockTime = Annotated[str, StringConstraints(pattern=r'^(?:[01][0-9]|2[0-3]):[0-5][0-9]$')]
EMAIL = re.compile(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)+", re.ASCII | re.IGNORECASE)
FACEBOOK_PAGE = re.compile(r'https://(?:www\.|m\.)?facebook\.com/(?:profile\.php\?id=([0-9]{1,24})(?:&[^\s]*)?|([a-z0-9][a-z0-9.]{0,99})/?(?:\?[^\s]*)?)', re.ASCII | re.IGNORECASE)


class FacebookPage(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)] | None
    url: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]

    @field_validator('url')
    @classmethod
    def normalize_url(cls, link: str) -> str:
        match = FACEBOOK_PAGE.fullmatch(link)
        if not match:
            raise ValueError('Use a public HTTPS Facebook Page link')
        page_id, slug = match.groups()
        slug = slug.lower() if slug else ''
        if slug in {'profile.php', 'groups', 'share', 'watch', 'reel', 'login', 'pages', 'events', 'marketplace'}:
            raise ValueError('Use a Facebook Page link, not a post or share link')
        return 'https://www.facebook.com/' + (f'profile.php?id={page_id}' if page_id else slug)


class EmailerSettings(BaseModel):
    model_config = ConfigDict(extra='forbid')
    to: Email
    cc: list[Email]
    schedules: list[ClockTime]
    alerts: StrictBool
    # Default para mabasa pa rin ang mga lumang JSONB settings nang walang migration.
    facebookPages: list[FacebookPage] = Field(default_factory=list, max_length=5)

    @field_validator('facebookPages', mode='before')
    @classmethod
    def read_legacy_pages(cls, value):
        if isinstance(value, list):
            return [{'name': None, 'url': page} if isinstance(page, str) else page for page in value]
        return value

    @field_validator('facebookPages')
    @classmethod
    def validate_facebook_pages(cls, value: list[FacebookPage]) -> list[FacebookPage]:
        pages: dict[str, FacebookPage] = {}
        for page in value:
            if page.url not in pages or (not pages[page.url].name and page.name):
                pages[page.url] = page
        return list(pages.values())

    @field_validator('to', 'cc')
    @classmethod
    def validate_emails(cls, value):
        emails = [value] if isinstance(value, str) else value
        if len(emails) > 12 or any(not EMAIL.fullmatch(email) for email in emails):
            raise ValueError('Enter a valid primary email and up to 12 valid CC addresses')
        return value

    @field_validator('schedules')
    @classmethod
    def validate_schedules(cls, value: list[str]):
        times = sorted(set(value))
        if not 1 <= len(times) <= 6 or len(value) > 6:
            raise ValueError('Choose 1 to 6 daily Philippine-time schedules')
        return times
