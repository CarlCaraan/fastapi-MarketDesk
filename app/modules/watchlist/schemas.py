import re

from pydantic import BaseModel, Field, field_validator


class Watchlist(BaseModel):
    # Keep existing lists readable even if saved before the three-ticker limit.
    symbols: list[str] = Field(max_length=25)

    @field_validator('symbols')
    @classmethod
    def normalize(cls, symbols: list[str]) -> list[str]:
        normalized = [symbol.strip().upper() for symbol in symbols]
        if any(not re.fullmatch(r'[A-Z0-9][A-Z0-9.-]{0,14}', symbol) for symbol in normalized):
            raise ValueError('Enter valid ticker symbols, for example NVDA or BRK-B.')
        return sorted(set(normalized))


class WatchlistUpdate(Watchlist):
    @field_validator('symbols')
    @classmethod
    def enforce_limit(cls, symbols: list[str]) -> list[str]:
        if len(symbols) > 3:
            raise ValueError('Save up to 3 unique watchlist tickers.')
        return symbols