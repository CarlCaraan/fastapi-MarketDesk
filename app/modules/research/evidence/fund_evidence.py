"""Dated issuer and EDGAR evidence for explicitly registered ETF share classes.

Refresh the entire paired return observation from one issuer date, never a
market-price ETF or a proxy index. Refresh the SEC findings separately.
"""
import csv
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from http.client import HTTPException
from math import isfinite
from urllib.request import urlopen

from ..market.candles import NY
from ..market.daily_calendar import last_settled_calendar_day, require_consecutive_sessions


@dataclass(frozen=True)
class DisclosureFinding:
    series_id: str
    class_id: str
    filed_on: date
    source: str
    summary: str
    detail: str


@dataclass(frozen=True)
class FundSnapshot:
    names: tuple[str, ...]
    benchmark: str
    expense_ratio_pct: float
    nav_return_pct: float
    benchmark_return_pct: float
    expense_source: str
    performance_source: str
    disclosure: DisclosureFinding


_VERIFIED_ON = date(2026, 12, 13)
_PERIOD_END = date(2026, 9, 30)
# Recheck after the next quarterly report cycle; never score old values silently.
_PERFORMANCE_VALID_THROUGH = date(2027, 1, 31)
_DISCLOSURE_VALID_THROUGH = date(2027, 2, 28)
_INVESCO_FACT_SHEET = (
    'https://invesco.com/us-rest/contentdetail?contentId=5b4d8e58e0737710VgnVCM1000006e36b50aRCRD&dnsName=us'
)
_VANGUARD_FACT_SHEET = 'https://workplace.vanguard.com/iippdf/pdfs/FS970R.pdf'
_NASDAQ_INDEX_SOURCE = 'https://fred.stlouisfed.org/series/NASDAQXNDX'
_FUNDS = {
    'QQQM': FundSnapshot(
        names=('Invesco Nasdaq 100 ETF', 'Invesco Nasdaq-100 ETF'),
        benchmark='Nasdaq-100 Index', expense_ratio_pct=0.15, nav_return_pct=23.79, benchmark_return_pct=24.00,
        expense_source=_INVESCO_FACT_SHEET, performance_source=_INVESCO_FACT_SHEET,
        disclosure=DisclosureFinding(
            series_id='S000069448', class_id='C000221604', filed_on=date(2026, 4, 30),
            source='https://www.sec.gov/Archives/edgar/data/1378872/000110465926052977/tm2612890d3_497k.htm',
            summary='Nasdaq-100 index methodology changed.',
            detail=('The April 30, 2026 prospectus supplement explicitly covers QQQM and revises its principal '
                    'strategy disclosure for Nasdaq-100 index eligibility and weighting methodology changes '
                    'effective May 1, 2026.'),
        ),
    ),
    'VTI': FundSnapshot(
        names=('Vanguard Morningstar Total Stock Market ETF', 'Vanguard Total Stock Market ETF'),
        benchmark='Morningstar US Total Market Index', expense_ratio_pct=0.03,
        nav_return_pct=15.33, benchmark_return_pct=15.33,
        # For this 1Y window the fact sheet's historical splice is entirely this index (since June 2013).
        expense_source=_VANGUARD_FACT_SHEET, performance_source=_VANGUARD_FACT_SHEET,
        disclosure=DisclosureFinding(
            series_id='S000002848', class_id='C000007808', filed_on=date(2026, 8, 27),
            source=('https://www.sec.gov/Archives/edgar/data/36405/000110465926102230/'
                    'tm2620528d1_ncsrs.htm#classnameab190b30-e681-4e75-b607-ccbac7321d31'),
            summary='Portfolio management moved to a wholly owned Vanguard subsidiary.',
            detail=('The VTI ETF-share section of the June 30, 2026 semiannual report discloses that Vanguard '
                    'began exercising portfolio-management responsibilities through its wholly owned subsidiary '
                    'Vanguard Capital Management, LLC on January 12, 2026.'),
        ),
    ),
}


def registered_fund_names(ticker: str) -> tuple[str, ...]:
    """Fund identity does not expire with its dated issuer observations."""
    fund = _FUNDS.get(ticker)
    return fund.names if fund else ()


def _nasdaq_benchmark_daily() -> dict | None:
    """Nasdaq's XNDX (USD total return), redistributed by FRED; not NDX price return."""
    try:
        cutoff = last_settled_calendar_day(datetime.now(timezone.utc).astimezone(NY))
        start = cutoff - timedelta(days=21)
        url = f'https://fred.stlouisfed.org/graph/fredgraph.csv?id=NASDAQXNDX&cosd={start}&coed={cutoff}'
        max_bytes = 16 * 1024
        with urlopen(url, timeout=10) as response:
            raw = response.read(max_bytes + 1)
        if len(raw) > max_bytes:
            return None
        rows = csv.DictReader(raw.decode('utf-8-sig').splitlines())
        if rows.fieldnames != ['observation_date', 'NASDAQXNDX']:
            return None
        closes = {}
        for row in rows:
            day = date.fromisoformat(row['observation_date'])
            if not start <= day <= cutoff:
                continue
            if day in closes or None in row:
                return None
            value = row['NASDAQXNDX']
            closes[day] = None if value in ('', '.') else float(value)
        days = sorted(day for day, close in closes.items() if close is not None)[-6:]
        if len(days) != 6 or any(not isfinite(closes[day]) or closes[day] <= 0 for day in days):
            return None
        require_consecutive_sessions(days, cutoff)
        change = (closes[days[-1]] / closes[days[0]] - 1) * 100
        if not isfinite(change):
            return None
        return {'session': days[-1].isoformat(), 'five_start': days[0].isoformat(),
                'five_pct': change, 'source': _NASDAQ_INDEX_SOURCE}
    except (OSError, HTTPException, ValueError, TypeError, csv.Error):
        return None


def load_fund_evidence(ticker: str) -> dict:
    today = date.today()
    fund = _FUNDS.get(ticker)
    available = fund is not None and _VERIFIED_ON <= today <= _PERFORMANCE_VALID_THROUGH
    disclosure = {
        'status': 'incomplete', 'examined': 0, 'source': None,
        'detail': 'No verified fund disclosure is registered for this ticker.',
    }
    if fund is not None:
        finding = fund.disclosure
        if _VERIFIED_ON <= today <= _DISCLOSURE_VALID_THROUGH:
            disclosure = {
                # These verified changes warrant review, not an adverse or blocking finding.
                'status': 'needs_review', 'examined': 1, 'source': finding.source, 'summary': finding.summary,
                'detail': f'{finding.detail} Dated filing review only; not a live or comprehensive EDGAR screen.',
                'series_id': finding.series_id, 'class_id': finding.class_id,
                'filed_on': finding.filed_on.isoformat(), 'reviewed_on': _VERIFIED_ON.isoformat(),
                'valid_through': _DISCLOSURE_VALID_THROUGH.isoformat(),
            }
        else:
            disclosure['detail'] = 'No in-date, verified SEC disclosure review; the curated finding needs rechecking.'
    daily = _nasdaq_benchmark_daily() if ticker == 'QQQM' and available else None
    return {
        'ticker': ticker,
        'status': 'available' if available else 'unavailable',
        'benchmark': fund.benchmark if available else None,
        'expense_ratio_pct': fund.expense_ratio_pct if available else None,
        'nav_return_pct': fund.nav_return_pct if available else None,
        'benchmark_return_pct': fund.benchmark_return_pct if available else None,
        'period_end': _PERIOD_END.isoformat() if available else None,
        'expense_source': fund.expense_source if available else None,
        'performance_source': fund.performance_source if available else None,
        'disclosure': disclosure,
        **({'benchmark_daily': daily} if daily is not None else {}),
        **({'verified_on': _VERIFIED_ON.isoformat(),
            'performance_valid_through': _PERFORMANCE_VALID_THROUGH.isoformat()} if available else {}),
    }
