from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.engine import RowMapping

from app.core.database import get_engine
from .defaults import SystemDefaultPatternError, is_system_default
from .schemas import PatternInput


def list_patterns() -> list[RowMapping]:
    with get_engine().connect() as connection:
        return list(connection.execute(text('''
            SELECT * FROM technical_analysis.patterns ORDER BY name, id
        ''')).mappings())


def create_pattern(body: PatternInput) -> RowMapping:
    with get_engine().begin() as connection:
        return connection.execute(text('''
            INSERT INTO technical_analysis.patterns
                (id, name, category, image, setup, confirmation, invalidation, reference)
            VALUES (:id, :name, :category, :image, :setup, :confirmation, :invalidation, :reference)
            RETURNING *
        '''), dict(body.model_dump(), id=uuid4())).mappings().one()


def update_pattern(pattern_id: UUID, body: PatternInput) -> RowMapping | None:
    if is_system_default(pattern_id):
        raise SystemDefaultPatternError
    with get_engine().begin() as connection:
        return connection.execute(text('''
            UPDATE technical_analysis.patterns
            SET name = :name, category = :category, image = :image, setup = :setup,
                confirmation = :confirmation, invalidation = :invalidation, reference = :reference
            WHERE id = :id
            RETURNING *
        '''), dict(body.model_dump(), id=pattern_id)).mappings().one_or_none()


def delete_pattern(pattern_id: UUID) -> bool:
    if is_system_default(pattern_id):
        raise SystemDefaultPatternError
    with get_engine().begin() as connection:
        return connection.execute(text('''
            DELETE FROM technical_analysis.patterns WHERE id = :id RETURNING id
        '''), {'id': pattern_id}).scalar_one_or_none() is not None
