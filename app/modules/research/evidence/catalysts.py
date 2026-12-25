"""Issuer-disclosed catalysts, based on official EDGAR submission metadata."""
from datetime import date, timedelta
from http.client import HTTPException
import re
from time import monotonic

from .fundamentals import SUBMISSIONS, _document, parse_cik, resolve_cik
from ..market.catalyst_data import load_context
from .fund_evidence import registered_fund_names

LOOKBACK_DAYS = 90
MAX_FILINGS = 12
RISK_ITEMS = frozenset(('1.03', '2.04', '4.02'))
# These need a person to read them. The category alone is not adverse.
REVIEW_ITEMS = frozenset(('2.06', '3.01', '4.01'))
RECENT_RESULTS_DAYS = 30  # Covers the 20-session dip window.
FOREIGN_FORMS = frozenset(('20-F', '40-F', '6-K'))
# https://www.sec.gov/files/form8-k.pdf — report the item, not an inference about the issuer.
ITEMS = {
    '1.01': ('Material agreement', 'Read the terms and conditions. An agreement is not necessarily a completed transaction.'),
    '1.02': ('Termination of a material agreement', 'Check what ended and whether the issuer disclosed a financial impact.'),
    '1.03': ('Bankruptcy or receivership disclosure', 'Read the filing for the actual proceeding and the implications for shareholders.'),
    '1.05': ('Material cybersecurity incident', 'Check the disclosed scope and impact. The filing category does not quantify losses.'),
    '2.01': ('Completed acquisition or disposition of assets', 'Check the actual assets and terms in the filing. This is not a measure of future returns.'),
    '2.02': ('Results of operations and financial condition', 'This item does not establish a beat or miss, a guidance cut, or the size of any surprise.'),
    '2.03': ('Financial obligation disclosure', 'Check the terms, amount, and maturities. A new obligation is not by itself a sign of distress.'),
    '2.04': ('Trigger affecting a financial obligation', 'Read what was triggered and whether it accelerated or increased the obligation.'),
    '2.05': ('Exit or disposal costs', 'Check whether costs are one-time and what changes to operations were disclosed.'),
    '2.06': ('Material impairment', 'Check which assets were affected. An impairment charge is not automatically a cash loss.'),
    '3.01': ('Listing or delisting disclosure', 'Read whether the filing concerns a notice, potential delisting, or a transfer; these are different outcomes.'),
    '4.01': ('Change in certifying accountant', 'Read the reasons and any disclosed disagreements. A change alone does not establish misconduct.'),
    '4.02': ('Non-reliance on statements or an audit/review', 'This item does not establish fraud. Read which statements or reports are affected and why.'),
    '5.01': ('Change in control', 'Read who gained control and on what terms.'),
    '5.02': ('Leadership or compensation disclosure', 'This category also covers compensation; it does not necessarily mean someone departed.'),
}


def _scan_filings(payload, ticker, cik, as_of):
    identity = parse_cik(payload['cik'])
    if identity is None or identity != cik or not isinstance(payload['tickers'], list) or ticker not in payload['tickers']:
        raise ValueError('SEC issuer identity mismatch')
    recent = payload['filings']['recent']
    columns = ('form', 'filingDate', 'accessionNumber', 'primaryDocument', 'items')
    if any(not isinstance(recent[key], list) for key in columns):
        raise ValueError('Invalid SEC filing metadata')
    groups = {}
    incomplete = False
    for form, filed, accession, document, items in zip(*(recent[key] for key in columns), strict=True):
        if form not in ('8-K', '8-K/A'):
            continue
        try:
            day = date.fromisoformat(filed)
        except (TypeError, ValueError):
            incomplete = True
            continue
        if not as_of - timedelta(days=LOOKBACK_DAYS - 1) <= day <= as_of:
            continue
        if (not all(isinstance(v, str) for v in (accession, document, items))
                or not re.fullmatch(r'[0-9]{10}-[0-9]{2}-[0-9]{6}', accession)
                or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*\.html?', document)):
            incomplete = True
            continue
        codes = tuple(dict.fromkeys(item.strip() for item in items.split(',')))
        if any(not re.fullmatch(r'[0-9]\.[0-9]{2}', code) for code in codes):
            incomplete = True
        record = (day, form, document, tuple(code for code in codes if code in ITEMS))
        if accession in groups and groups[accession] != record:
            incomplete = True  # Conflicting metadata cannot produce a clear screen.
            previous = groups[accession]
            record = (*previous[:3], tuple(dict.fromkeys((*previous[3], *record[3]))))
        groups[accession] = record
    events = []
    for accession, (day, form, document, codes) in sorted(groups.items(), key=lambda pair: pair[1][0], reverse=True):
        url = f'https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace("-", "")}/{document}'
        for code in codes:
            title, boundary = ITEMS[code]
            events.append(dict(item=code, title=title, boundary=boundary, form=form, filed=day.isoformat(), accession=accession, url=url))
    return events, len(groups), incomplete


def _display_events(events):
    # The UI cap is presentation only. Risk screening sees all parsed recent filings.
    accessions = set(list(dict.fromkeys(event['accession'] for event in events))[:MAX_FILINGS])
    return [event for event in events if event['accession'] in accessions]


def _risk_screen(events, examined, incomplete, as_of):
    flags = [event for event in events if event['item'] in RISK_ITEMS]
    results_since = (as_of - timedelta(days=RECENT_RESULTS_DAYS)).isoformat()
    review = [event for event in events if event['item'] in REVIEW_ITEMS
              or (event['item'] == '2.02' and event['filed'] >= results_since)]
    return {'status': 'flagged' if flags else 'incomplete' if incomplete or not examined else 'clear',
            'examined': examined, 'flags': flags[:MAX_FILINGS], 'review': review[:MAX_FILINGS]}


def filing_events(payload, ticker, cik, as_of):
    return _display_events(_scan_filings(payload, ticker, cik, as_of)[0])


def filing_risk_screen(payload, ticker, cik, as_of):
    return _risk_screen(*_scan_filings(payload, ticker, cik, as_of), as_of)


def _filings(ticker):
    try:
        cik = resolve_cik(ticker)
        if cik is not None:
            payload = _document(SUBMISSIONS.format(cik=cik), int(monotonic() // 600))
            today = date.today()
            events, examined, incomplete = _scan_filings(payload, ticker, cik, today)
            forms = set(payload['filings']['recent']['form'])
            return {'status': 'available', 'days': LOOKBACK_DAYS, 'filing_limit': MAX_FILINGS,
                    'metadata_url': SUBMISSIONS.format(cik=cik),
                    'events': _display_events(events), 'risk_screen': _risk_screen(events, examined, incomplete, today),
                    'foreign_filer': bool(forms & FOREIGN_FORMS) and not forms & {'10-K', '10-Q'}, 'sic': payload.get('sic')}
    except (OSError, HTTPException, ValueError, KeyError, TypeError, AttributeError):
        pass
    return {'status': 'unavailable'}


def load_catalysts(ticker):
    # Keep market context, but company 8-Ks and SIC are not ETF evidence.
    if registered_fund_names(ticker):
        return {'status': 'unavailable', 'context': load_context(ticker)}
    filings = _filings(ticker)
    sic = filings.pop('sic', None)
    return {**filings, 'context': load_context(ticker, sic)}
