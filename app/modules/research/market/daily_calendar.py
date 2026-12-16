"""Scheduled NYSE regular sessions used to validate contiguous U.S. daily history."""

from datetime import date, timedelta

# Keep in sync with the published NYSE dates in FrontEnd's marketPhase.ts.
# December 2025 supports the January 2026 lookback; outside coverage, fail closed.
FIRST_DATE = date(2025, 12, 1)
LAST_DATE = date(2028, 12, 31)
HOLIDAYS = frozenset('''
2025-12-25
2026-01-01 2026-01-19 2026-02-16 2026-04-03 2026-05-25
2026-06-19 2026-07-03 2026-09-07 2026-11-26 2026-12-25
2027-01-01 2027-01-18 2027-02-15 2027-03-26 2027-05-31
2027-06-18 2027-07-05 2027-09-06 2027-11-25 2027-12-24
2028-01-17 2028-02-21 2028-04-14 2028-05-29 2028-06-19
2028-07-04 2028-09-04 2028-11-23 2028-12-25
'''.split())
EARLY_CLOSES = frozenset('2025-12-24 2026-11-27 2026-12-24 2027-11-26 2028-07-03 2028-11-24'.split())


def last_settled_calendar_day(eastern_now):
    today = eastern_now.date()
    if not FIRST_DATE <= today <= LAST_DATE:
        raise ValueError('U.S. market calendar coverage is unavailable.')
    close_hour = 13 if today.isoformat() in EARLY_CLOSES else 16
    settled = eastern_now.hour * 60 + eastern_now.minute >= close_hour * 60 + 15
    return today if settled else today - timedelta(days=1)


def last_scheduled_session(cutoff):
    while cutoff >= FIRST_DATE and (cutoff.weekday() >= 5 or cutoff.isoformat() in HOLIDAYS):
        cutoff -= timedelta(days=1)
    if not FIRST_DATE <= cutoff <= LAST_DATE:
        raise ValueError('U.S. market calendar coverage is unavailable.')
    return cutoff


def require_consecutive_sessions(days, cutoff):
    # Walk backward from the last expected session, not the last row the feed returned.
    for actual in reversed(days):
        if actual != last_scheduled_session(cutoff):
            raise ValueError('Scheduled daily session is missing or out of order.')
        cutoff = actual - timedelta(days=1)