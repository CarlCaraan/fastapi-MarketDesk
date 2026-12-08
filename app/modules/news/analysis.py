"""Check narrowly defined claims in actual public passages, not feed snippets."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from decimal import Decimal
from itertools import chain, combinations, islice
import os
import re
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET

from . import acquisition_verification as acquisitions, event_verification as events
from .evidence_sources import article_origin, load_public, parse_article
from .local_review import ask_qwen
from .market_reaction import published_in_premarket, published_outside_regular_hours
from .service import _story_key, parse_feed

COMPANIES = {
    'AAPL': ('Apple', 'Apple Inc.'), 'MSFT': ('Microsoft',), 'NVDA': ('Nvidia', 'NVIDIA Corporation'),
    'GOOGL': ('Alphabet', 'Google'), 'META': ('Meta Platforms', 'Meta'), 'AMZN': ('Amazon',),
    'TSLA': ('Tesla',), 'TTWO': ('Take-Two Interactive', 'Take-Two'),
    'AMD': ('Advanced Micro Devices', 'AMD'),
    'ANT': ('Anthropic, PBC', 'Anthropic'),
}
MAX_CANDIDATES = 5
AMOUNT = r'\$\s*(?P<amount>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d{1,7}(?:\.\d+)?)\s*(?P<unit>billion|million|trillion)\b'
REVENUE = r'(?P<period>quarterly|first-quarter|second-quarter|third-quarter|fourth-quarter|annual|full-year) revenue'
TAIL = r'(?: (?:in its earnings release|for the (?:period|reporting period)))?[.!]?$'
BYLINE_INVALID = re.compile(r'\b(?:staff|editorial|team|desk|newsroom|press|reuters|cnbc|associated press|finance|news|wire|agency|bloomberg)\b', re.I)
SYNDICATED = re.compile(r'\(Reuters\)|\(AP\)|\b(?:reporting by|provided by|originally (?:appeared|published)|republished from|syndicated|according to (?:Reuters|CNBC|the Associated Press))\b', re.I)


def company_pattern(ticker):
    names = sorted(COMPANIES[ticker], key=len, reverse=True)
    return r'(?:' + '|'.join(map(re.escape, names)) + r')'


def claim(text, ticker):
    # Affirmative issuer-level results only, not guidance, estimates, segments or historical comparisons.
    match = re.fullmatch(company_pattern(ticker) + r' (?:reports?|reported|posts?|posted|announces?|announced) '
                         + REVENUE + r' (?:of )?' + AMOUNT + TAIL, text, re.I)
    if match:
        return match['period'].lower(), _amount(match)
    return None


def _amount(match):
    unit = {'million': 6, 'billion': 9, 'trillion': 12}[match['unit'].lower()]
    return Decimal(match['amount'].replace(',', '')).scaleb(unit)


def _microsoft_release(day, period):
    schedule = {10: (1, 'first-quarter'), 1: (2, 'second-quarter'), 4: (3, 'third-quarter'), 7: (4, 'fourth-quarter')}
    quarter, label = schedule.get(day.month, (None, None))
    if quarter and period in (label, 'quarterly'):
        fy = day.year + (quarter == 1)
        return f'https://www.microsoft.com/en-us/Investor/earnings/FY-{fy}-Q{quarter}/press-release-webcast'
    return None


def _ticker_mention(ticker, title):
    symbol = re.escape(ticker)
    return re.search(rf'^{symbol}\s*:\s|(?<![\w$])\${symbol}(?![\w.-])|\({symbol}\)|\b(?:NASDAQ|NYSE|AMEX):\s*{symbol}(?![\w.-])', title)


def companies_in(title):
    return [ticker for ticker in COMPANIES if (
        re.search(r'(?<![\w-])' + company_pattern(ticker) + r'(?![\w-])', title, re.I)
        or _ticker_mention(ticker, title)
    )]


def evidence_item(title, publisher, url, quote, published_at, kind):
    return dict(title=title, publisher=publisher, url=url, quote=quote, published_at=published_at, kind=kind)


def _publisher_discovery(ticker):
    url = f'https://feeds.finance.yahoo.com/rss/2.0/headline?s={ticker}&region=US&lang=en-US'
    raw = load_public(url, 'discovery')
    if not raw:
        return []
    try:
        return list(islice(parse_feed(raw, 'Yahoo Finance', 'watch'), 80))
    except (ValueError, ET.ParseError):
        return []


def _candidate_articles(selected, rows, ticker, target):
    day = selected['published_at'].date()
    is_event = isinstance(target, events.Event)
    candidates = {}
    related = []
    for row in chain((selected,), islice(rows, 1200), _publisher_discovery(ticker)):
        origin = article_origin(row['url'])
        if not origin or row['published_at'].date() != day or origin[2] not in (None, ticker):
            continue
        related_event = is_event and target.comparable(events.parse(row['title'], ticker, company_pattern(ticker), day))
        apple_release = (is_event and target.category == 'valuation' and origin[2] == ticker == 'AAPL'
                         and events.APPLE_RESULTS.fullmatch(row['title']))
        related_revenue = not is_event and claim(row['title'], ticker) == target
        if related_event or apple_release or related_revenue or _story_key(row['title']) == _story_key(selected['title']):
            candidates.setdefault(origin[0], origin)
        elif not is_event and ticker in companies_in(row['title']) and len(related) < 80:
            related.append({'ticker': ticker, 'event_date': day.isoformat(), 'text': row['title'] + ' ' + row['summary'],
                            'origin': origin})
    if related and len(candidates) < MAX_CANDIDATES:
        try:
            from . import semantic_retrieval
            query = selected['title']
            scoped = related
            if os.environ.get('MARKETDESK_NEWS_SEMANTIC') == '1':
                # The experimental embedding mode is not approved for the Qwen-only API.
                # Exact phrases can go through the helper without entering its embedding branch.
                phrase = re.compile(r'(?<!\w)' + re.escape(query.casefold()) + r'(?!\w)')
                scoped = [row for row in related if phrase.search(' '.join(row['text'].split()).casefold())]
            ranked = semantic_retrieval.rank_semantic(query, scoped, ticker=ticker, event_date=day.isoformat())
        except (ImportError, OSError, RuntimeError, ValueError):
            ranked = []
        # The helper only prioritizes these caller-verified candidates; it cannot supply URLs or evidence.
        allowed = {id(row): row['origin'] for row in related}
        for row in ranked or ():
            if (origin := allowed.get(id(row))):
                candidates.setdefault(origin[0], origin)
    if not is_event and ticker == 'MSFT' and (release := _microsoft_release(day, target[0])) and release not in candidates:
        return [article_origin(release), *islice(candidates.values(), MAX_CANDIDATES - 1)]
    return list(islice(candidates.values(), MAX_CANDIDATES))


def _read_passage(origin, selected, ticker, target):
    url, publisher, issuer = origin
    raw = load_public(url, 'article')
    if not raw or not (document := parse_article(raw, issuer=issuer)):
        return False, []
    published = document['published']
    day = published.date() if isinstance(published, datetime) else published
    if day != selected['published_at'].date():
        return True, []
    if isinstance(target, events.Event):
        matching = _event_passages(document, issuer, ticker, target, day)
    else:
        matching = _revenue_passages(url, document, issuer, ticker, target, selected, day)
    byline = ' '.join((document['byline'] or '').casefold().split())
    if not re.fullmatch(r"[\w'’.-]+(?: [\w'’.-]+){1,5}", byline) or BYLINE_INVALID.search(byline) or any(
        SYNDICATED.search(text) for text in document['paragraphs']
    ):
        byline = ''
    return True, [(value, byline, evidence_item(document['title'], publisher, url, quote, published,
                                                'primary_source' if issuer else 'publisher_excerpt'))
                  for value, quote in matching.items()]


def _event_passages(document, issuer, ticker, target, day):
    # An issuer's account of a third party's actions/results is not primary evidence.
    if issuer and target.category in ('regulation', 'competition'):
        return {}
    pattern = company_pattern(ticker)
    heading = events.parse(document['title'], ticker, pattern, day)
    if not target.comparable(heading):
        if issuer == 'AAPL' and target.category == 'valuation' and not isinstance(document['published'], datetime):
            return {value: quote for value, quote in events.apple_board_passages(document) if target.comparable(value)}
        return {}
    matching = {}
    for paragraph in document['paragraphs']:
        # Require a standalone affirmative statement; don't detach a sentence
        # from a paragraph that could be describing a rumor or a denial.
        if len(paragraph) <= 400 and target.comparable(value := events.parse(paragraph, ticker, pattern, day, body=True)):
            matching[value] = paragraph
    return matching


def _revenue_passages(url, document, issuer, ticker, target, selected, day):
    heading = claim(document['title'], ticker)
    microsoft_release = (issuer == 'MSFT' and not isinstance(document['published'], datetime)
                         and url == _microsoft_release(day, target[0]))
    if not microsoft_release and heading != target and _story_key(document['title']) != _story_key(selected['title']):
        return {}
    matching = {}
    for paragraph in document['paragraphs']:
        for sentence in re.split(r'(?<=[.!?])\s+', paragraph):
            if len(sentence) > 400:
                continue
            value = claim(sentence, ticker)
            if microsoft_release and not value:
                bullet = re.fullmatch(r'[·•] Revenue was ' + AMOUNT + r'(?: and (?:increased|decreased) \d+(?:\.\d+)?%)?\.?', sentence)
                if bullet:
                    value = target[0], _amount(bullet)
            if value and value[0] == target[0]:
                matching[value] = sentence
    return matching


VERIFIED = {'primary_source', 'corroborated'}


def _observation(companies, selected, status):
    direct = [issuer['ticker'] for issuer in companies if issuer['relevance'] == 'direct']
    if status not in VERIFIED or len(direct) != 1:
        return None, 'No single supported issuer was verified as the direct subject of this story.'
    try:
        from .market_reaction import measure_observed
    except ModuleNotFoundError as exc:
        if exc.name != f'{__package__}.market_reaction':
            raise
        return None, 'Market observation service is unavailable.'
    return measure_observed(direct[0], selected['published_at'])


def _independent_pair(supporting, is_event):
    key = events.independence_key if is_event else _story_key
    return next(((i, j) for (a, x, i), (b, y, j) in combinations(supporting, 2)
                 if a and b and a != b and x['publisher'] != y['publisher'] and x['url'] != y['url']
                 and key(x['quote']) != key(y['quote'])), None)


def _verified_acquisition(deal, selected, evidence):
    release, status, price = deal.release, deal.status, deal.price
    evidence.append(dict(deal.source, quote=deal.quote))
    source_index = len(evidence)
    reference = f'[{source_index}]'
    buyer, target = release.buyer, release.target
    action = 'has acquired' if status == 'completed' else 'signed a definitive agreement to acquire'
    terms = (f'The release gives a deal value of {price}.' if price else
             'The cited release does not provide a verified deal price.')
    interpretation = f'{buyer} {action} {target}. {terms} {reference}'
    companies = [{'ticker': release.buyer_ticker, 'relevance': 'direct',
                  'reason': f'The issuer release identifies {buyer} as the buyer. Observation covers only the buyer. {reference}'}]
    target_ticker = None
    if deal.listing:
        target_ticker, listing = deal.listing
        evidence.append(dict(deal.source, quote=listing))
        companies.append({'ticker': target_ticker, 'relevance': 'direct',
                          'reason': f'The issuer release identifies {target} as the publicly listed target. '
                                    f'{reference}[{len(evidence)}]'})
    if deal.rationale:
        rationale, scenario = deal.rationale
        evidence.append(dict(deal.source, quote=rationale))
        possible = f'{scenario} {reference}[{len(evidence)}]'
    elif status == 'agreed':
        possible = (f'If the deal closes, integration and costs could affect {buyer}’s operations. '
                    f'The agreement alone does not establish a closing or a price move. {reference}')
    else:
        possible = (f'If {buyer} integrates {target} successfully, its operations could change. '
                    f'Completion alone does not establish the financial effect or a price move. {reference}')
    when = selected['published_at']
    if published_in_premarket(when):
        observation, reason = None, 'Pre-market · Not measured.'
    elif published_outside_regular_hours(when):
        observation, reason = None, 'Published outside U.S. regular trading hours.'
    else:
        observation, reason = _observation(companies[:1], selected, 'primary_source')
        if target_ticker and reason:
            reason = f'{reason} Observation covers {buyer}, not {target}.'
    return {'evidence_status': 'primary_source', 'evidence': evidence, 'companies': companies, 'horizons': [],
            'interpretation': interpretation, 'analysis_status': 'available',
            'reaction': {'observed': None, 'possible': possible, 'observed_reason': reason,
                         'possible_reason': None, 'observation': observation},
            'acquisition': dict(buyer=buyer, buyer_ticker=release.buyer_ticker, target=target,
                                target_ticker=target_ticker, status=status, deal_price=price, source_index=source_index)}


def analyze(selected, rows):
    host = urlsplit(selected['url']).hostname
    aggregator = host in {'news.google.com', 'news.yahoo.com', 'www.msn.com'}
    kind = 'aggregator_headline' if aggregator else 'publisher_headline'
    origin = article_origin(selected['url'])
    publisher = origin[1] if origin else selected['source']
    evidence = [evidence_item(selected['title'], publisher, selected['url'], selected['title'], selected['published_at'], kind)]
    if deal := acquisitions.verify(selected['title'], selected['published_at'], load_public):
        return _verified_acquisition(deal, selected, evidence)
    tickers = companies_in(selected['title'])
    day = selected['published_at'].date()
    target = None
    if len(tickers) == 1:
        ticker = tickers[0]
        target = claim(selected['title'], ticker) or events.parse(selected['title'], ticker, company_pattern(ticker), day)
    is_event = isinstance(target, events.Event)
    status = 'insufficient'
    interpretation = 'Headline only; the claim is unverified. [1]'
    if not tickers:
        possible_reason = 'No issuer in the analysis coverage list matched the headline.'
    elif len(tickers) > 1:
        possible_reason = 'Multiple companies match the headline; no single issuer could be isolated.'
    elif not target and re.search(r'\b(?:acquisition|acquisitions|acquire|acquires|acquired)\b', selected['title'], re.I):
        possible_reason = 'No official issuer release verified the buyer, exact target and deal status for this headline.'
    elif not target and not selected.get('summary') and re.search(r'\bCEO (?:calls?|called|says?|said|urges?|urged)\b', selected['title'], re.I):
        possible_reason = 'Headline only; CEO remarks not independently verified.'
    else:
        possible_reason = 'Unsupported event: the headline does not state a supported issuer claim.'
    supporting, opposing = [], []
    references = None
    if target:
        possible_reason = 'Could not verify the exact claim in an allowlisted article body.'
        candidates = _candidate_articles(selected, rows, ticker, target)
        results = []
        if candidates:
            with ThreadPoolExecutor(max_workers=MAX_CANDIDATES) as pool:
                results = list(pool.map(lambda candidate: _read_passage(candidate, selected, ticker, target), candidates))
        if results and not any(readable for readable, _ in results):
            possible_reason = 'Allowlisted article bodies were unavailable or could not be read.'
        for _, passages in results:
            for value, byline, item in passages:
                evidence.append(item)
                (supporting if value == target else opposing).append((byline, item, len(evidence)))
        if opposing:
            status = 'conflicting'
            cite = (supporting[0][2] if supporting else 1, opposing[0][2])
            disagreement = 'Checked passages disagree' if supporting else 'The selected headline and a checked passage disagree'
            interpretation = f'{disagreement} on material facts for this claim. [{cite[0]}][{cite[1]}]'
            possible_reason = 'Conflicting evidence on the stated facts.'
        elif supporting:
            primary = next((index for _, item, index in supporting if item['kind'] == 'primary_source'), None)
            independent = _independent_pair(supporting, is_event)
            if primary:
                status, references = 'primary_source', f'[{primary}]'
                interpretation = f'The issuer release states the facts in the headline. {references}'
            elif independent:
                status, references = 'corroborated', f'[{independent[0]}][{independent[1]}]'
                interpretation = f'Separately bylined publisher passages state the same material facts. {references}'
            else:
                status = 'single_report'
                interpretation = f'A publisher passage supports the claim; independent confirmation was not established. [{supporting[0][2]}]'
                possible_reason = 'Independent confirmation was not established for the article passage.'
    direct = status in VERIFIED
    companies = [{'ticker': named, 'relevance': 'direct' if direct else 'mentioned',
                  'reason': f'Verified evidence identifies the issuer as the direct subject. {references}' if direct else
                            'Named in the selected headline; direct relevance was not independently verified. [1]'} for named in tickers]
    horizons, possible = [], None
    if is_event and references:
        horizon, possible = events.scenario(target, references)
        horizons.append(horizon)
    elif target and not is_event and supporting and not opposing:
        citations = {index: item['quote'] for _, item, index in supporting}
        choice = ask_qwen([{'citation': index, 'quote': quote} for index, quote in citations.items()])
        if isinstance(choice, dict) and choice.keys() == {'citation', 'lens'} and choice['lens'] == 'expectations' \
                and type(choice['citation']) is int and choice['citation'] in citations:
            ref = choice['citation']
            horizons.append({'term': 'short', 'reason': f'Compare the reported revenue with expectations for the same period. [{ref}]'})
            possible = (f'If the reported revenue differs materially from prior expectations, it may prompt a near-term repricing. '
                        f'The scenario assumes nothing about expectations or the direction of the move. [{ref}]')
        else:
            possible_reason = ('The local revenue reviewer was unavailable or did not supply a valid evidence citation.'
                               if choice is None else 'The local revenue reviewer returned an invalid evidence citation or lens.')
    if not target and len(tickers) == 1 and published_outside_regular_hours(selected['published_at']):
        observation, observed_reason = None, 'Published outside U.S. regular trading hours.'
    else:
        observation, observed_reason = _observation(companies, selected, status)
    return {'evidence_status': status, 'evidence': evidence, 'companies': companies, 'horizons': horizons,
            'interpretation': interpretation, 'reaction': {'observed': None, 'possible': possible,
                                                           'observed_reason': observed_reason,
                                                           'possible_reason': None if possible else possible_reason,
                                                           'observation': observation},
            'analysis_status': 'available' if possible or observation else 'limited', 'acquisition': None}
