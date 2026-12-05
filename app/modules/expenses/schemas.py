import re
from datetime import date as CalendarDate
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator


Category = Literal['Food', 'Transport', 'Bills', 'Shopping', 'Loan', 'Rent', 'Other']
Repeat = Literal['none', 'daily', 'weekly', 'semimonthly', 'monthly', 'quarterly', 'yearly']


class ExpenseInput(BaseModel):
    date: CalendarDate
    description: str = Field(min_length=1, max_length=255)
    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    category: Category
    repeat: Repeat
    end_date: CalendarDate | None = None

    @field_validator('date', 'end_date', mode='before')
    @classmethod
    def check_calendar_date(cls, value):
        if value is None or type(value) is CalendarDate:
            return value
        if not isinstance(value, str) or not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', value):
            raise ValueError('Enter a calendar date as YYYY-MM-DD')
        return value

    @field_validator('description', mode='before')
    @classmethod
    def trim_description(cls, value):
        if isinstance(value, str):
            if '\x00' in value:
                raise ValueError('Description contains a null character')
            return value.strip()
        return value

    @model_validator(mode='after')
    def check_end_date(self):
        if self.end_date is not None and self.end_date < self.date:
            raise ValueError('End date must be on or after the expense date')
        return self


class Expense(ExpenseInput):
    id: UUID
    start_date: CalendarDate
