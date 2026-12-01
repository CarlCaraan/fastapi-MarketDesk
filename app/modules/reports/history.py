from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.core.database import get_engine

ReportAction = Literal['scan', 'import']


class ReportHistoryEvent(BaseModel):
    action: ReportAction
    occurred_at: datetime
    files_scanned: int
    imported: int


def record_event(connection: Connection, action: ReportAction, *, files_scanned: int, imported: int) -> None:
    connection.execute(text('''
        INSERT INTO portfolio.report_history (action, files_scanned, imported)
        VALUES (:action, :files_scanned, :imported)
    '''), dict(action=action, files_scanned=files_scanned, imported=imported))


def record_scan(files_scanned: int) -> None:
    with get_engine().begin() as connection:
        record_event(connection, 'scan', files_scanned=files_scanned, imported=0)


def list_events() -> list[ReportHistoryEvent]:
    with get_engine().connect() as connection:
        rows = connection.execute(text('''
            SELECT action, occurred_at, files_scanned, imported
            FROM portfolio.report_history ORDER BY occurred_at DESC, id DESC
        ''')).mappings()
        return [ReportHistoryEvent(**{**row, 'occurred_at': row['occurred_at'].astimezone(UTC)}) for row in rows]