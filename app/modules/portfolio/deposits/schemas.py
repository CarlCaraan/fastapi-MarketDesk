from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator


# Date at PHP amount lang ang galing sa form; backend ang nagko-convert sa USD.
class DepositInput(BaseModel):
    date: date
    amount_php: Decimal = Field(gt=0, le=1_000_000_000, decimal_places=2)

    @field_validator('date')
    @classmethod
    def check_date(cls, value: date) -> date:
        # Philippine date ang basehan para hindi makapag-record ng future deposit.
        if not date(1999, 1, 1) <= value <= datetime.now(timezone(timedelta(hours=8))).date():
            raise ValueError('Enter a deposit date from 1999 through today in the Philippines')
        return value


# Ito ang ibinabalik sa React: original input, record ID, at FX breakdown.
class Deposit(DepositInput):
    id: UUID
    usd_php: Decimal
    fx_date: date
    amount_usd: Decimal
