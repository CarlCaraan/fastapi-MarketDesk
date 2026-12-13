"""Annual US GAAP facts from SEC filings; no inference or trading signal."""

import json
import os
import re
from datetime import date
from functools import lru_cache
from http.client import HTTPException
from math import isfinite
from time import monotonic
from urllib.request import Request, build_opener

from .service import NoRedirect

TICKERS = 'https://www.sec.gov/include/ticker.txt'
FACTS = 'https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010}.json'
REVENUE = ('RevenueFromContractWithCustomerExcludingAssessedTax', 'Revenues', 'SalesRevenueNet')
EPS = 'EarningsPerShareDiluted'
OPERATING = 'NetCashProvidedByUsedInOperatingActivities'
CAPEX = 'PaymentsToAcquirePropertyPlantAndEquipment'
PRODUCTIVE_ASSETS = 'PaymentsToAcquireProductiveAssets'


@lru_cache(maxsize=48)
def _document(url, _window):
    agent = os.getenv('MARKETDESK_SEC_USER_AGENT') or 'MarketDesk local financial research'
    request = Request(url, headers={'User-Agent': agent, 'Accept': 'text/plain' if url == TICKERS else 'application/json'})
    with build_opener(NoRedirect()).open(request, timeout=4) as response:
        limit = 20 * 1024**2
        raw = response.read(limit + 1)
        if len(raw) > limit:
            raise ValueError('SEC response exceeds size limit')
        return raw.decode('utf-8') if url == TICKERS else json.loads(raw)


def _annual_rows(tags, tag, unit):
    for row in tags.get(tag, {}).get('units', {}).get(unit, []):
        if row.get('form') not in ('10-K', '10-K/A'):
            continue
        try:
            end, start, filed = (date.fromisoformat(row[key]) for key in ('end', 'start', 'filed'))
            accession, value = row['accn'], row['val']
            if (349 <= (end - start).days <= 379 and end <= filed <= date.today()
                    and re.fullmatch(r'\d{10}-\d{2}-\d{6}', accession)
                    and type(value) in (int, float) and isfinite(value)):
                yield end, start, filed, accession, value
        except (ValueError, KeyError, TypeError, OverflowError):
            continue


def annual_metrics(payload, cik):
    unavailable = {'status': 'unavailable'}
    if payload.get('cik') != cik:
        return unavailable
    tags = payload.get('facts', {}).get('us-gaap', {})
    revenue_rows = {tag: list(_annual_rows(tags, tag, 'USD')) for tag in REVENUE}
    if not (anchor := max((row for rows in revenue_rows.values() for row in rows), default=None)):
        return unavailable
    period = anchor[:2]
    filings = {(row[2], row[3]) for rows in revenue_rows.values() for row in rows if row[:2] == period}
    choices = [_filing_metrics(tags, cik, revenue_rows, (*period, filed, accession))
               for filed, accession in sorted(filings, reverse=True)]

    def coverage(result):
        return sum(value is not None for key in ('revenue', 'eps', 'net_income', 'free_cash_flow')
                   for value in ((result.get(key) or {}).get('current'), (result.get(key) or {}).get('prior')))

    # Prefer the most complete single filing for this period; recency breaks ties.
    return max(choices, key=coverage)


def _filing_metrics(tags, cik, revenue_rows, filing):
    end, start, filed, accession = filing
    current_period = (end, start)
    revenues = [rows for rows in revenue_rows.values() if any(row[:2] == current_period and row[3] == accession for row in rows)]
    prior_period = max((row[:2] for rows in revenues for row in rows
                        if row[3] == accession and 350 <= (end - row[0]).days <= 380
                        and (start - row[0]).days == 1), default=None)

    def value(rows, period):
        values = {row[4] for row in rows if row[:2] == period and row[3] == accession}
        return next(iter(values)) if len(values) == 1 else None

    revenue_options = [(value(rows, current_period), value(rows, prior_period)) for rows in revenues]
    revenue, prior_revenue = next((pair for pair in revenue_options if None not in pair), revenue_options[0])
    if revenue is None:
        return {'status': 'unavailable'}

    def pair(tag, unit):
        rows = list(_annual_rows(tags, tag, unit))
        return value(rows, current_period), value(rows, prior_period)

    def metric(current, prior):
        return {'current': current, 'prior': prior} if current is not None else None

    operating, prior_operating = pair(OPERATING, 'USD')
    capex, prior_capex = pair(CAPEX, 'USD')
    capex_basis = 'property_plant_equipment'
    if capex is None:
        capex, prior_capex = pair(PRODUCTIVE_ASSETS, 'USD')
        capex_basis = 'productive_assets'

    def cash(op, cap):
        return op - cap if op is not None and cap is not None and cap >= 0 else None

    free_cash_flow = metric(cash(operating, capex), cash(prior_operating, prior_capex))
    return {
        'status': 'available', 'period_end': end.isoformat(), 'filed': filed.isoformat(),
        'source_url': f'https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace("-", "")}/{accession}-index.htm',
        'revenue': {**metric(revenue, prior_revenue), 'yoy_pct': (revenue / prior_revenue - 1) * 100 if prior_revenue and prior_revenue > 0 else None},
        'eps': metric(*pair(EPS, 'USD/shares')),
        'net_income': metric(*pair('NetIncomeLoss', 'USD')),
        'free_cash_flow': free_cash_flow,
        'free_cash_flow_capex': capex_basis if free_cash_flow is not None else None,
    }


def resolve_cik(ticker):
    listings = _document(TICKERS, int(monotonic() // 3600))
    matches = {int(cik) for line in listings.splitlines() for symbol, _, cik in [line.partition('\t')]
               if symbol.upper() == ticker and re.fullmatch(r'[0-9]{1,10}', cik) and int(cik) > 0}
    return matches.pop() if len(matches) == 1 else None


def load_fundamentals(ticker):
    try:
        if (cik := resolve_cik(ticker)) is not None:
            return annual_metrics(_document(FACTS.format(cik=cik), int(monotonic() // 600)), cik)
    except (OSError, HTTPException, ValueError, KeyError, TypeError, AttributeError, OverflowError, IndexError):
        pass
    return {'status': 'unavailable'}
