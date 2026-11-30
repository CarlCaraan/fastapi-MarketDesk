from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator


class WithdrawalInput(BaseModel):
    date: date
    # Decimal para eksakto ang cents; dapat positive at hanggang dalawang decimal places.
    amount_usd: Decimal = Field(gt=0, le=1_000_000_000, decimal_places=2)

    @field_validator('date')
    @classmethod
    def check_date(cls, value: date) -> date:
        # Completed withdrawals lang: bawal ang future date ayon sa oras sa Pilipinas.
        if not date(1999, 1, 1) <= value <= datetime.now(timezone(timedelta(hours=8))).date():
            raise ValueError('Enter a withdrawal date from 1999 through today in the Philippines')
        return value


class Withdrawal(WithdrawalInput):
    id: UUID
    applied: bool


Currency = Literal['USD', 'PHP']
MAX_VALUE = Decimal('9999999999.99')


class NewWithdrawal(WithdrawalInput):
    apply_currency: Currency | None = None
    apply_rate: Decimal | None = Field(default=None, ge=Decimal('0.00000001'), le=1_000_000, decimal_places=8)


class AccountValue(BaseModel):
    amount: Decimal = Field(ge=0, le=MAX_VALUE, decimal_places=2)
    currency: Currency
