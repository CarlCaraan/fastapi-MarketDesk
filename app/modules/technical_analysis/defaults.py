from uuid import NAMESPACE_URL, UUID, uuid5


# Match the stable IDs from the original 15-pattern PDF import, not editable names or references.
_PDF_DEFAULT_IDS = frozenset(
    uuid5(NAMESPACE_URL, f'marketdesk:10-technical-patterns:pattern-{index:02}')
    for index in range(1, 16)
)


def is_system_default(pattern_id: UUID) -> bool:
    return pattern_id in _PDF_DEFAULT_IDS


class SystemDefaultPatternError(Exception):
    """An attempted edit or deletion of a system reference pattern."""