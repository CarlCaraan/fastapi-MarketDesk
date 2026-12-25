from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from http.client import HTTPException
from html.parser import HTMLParser
import re
from threading import Lock
from time import monotonic
from urllib.parse import quote, urlsplit
from urllib.request import Request
import urllib.request
from xml.etree import ElementTree as ET

TTL_SECONDS = 25
# One search per ticker adds up; keep those longer so polling stays light on Google.
TICKER_TTL_SECONDS = 120
# The feed can show a recent result while its refresh runs. Anything older waits.
MAX_STALE_SECONDS = 300
MAX_CACHED_FEEDS = 128
WINDOW = timedelta(hours=48)
MAX_BYTES = 1_500_000
_cache = OrderedDict()
_pending = {}
_lock = Lock()
_pool = ThreadPoolExecutor(max_workers=16, thread_name_prefix='news')
_quote_title = re.compile(r'\bstock price,\s*news,\s*quote\s*(?:&|and)\s*history(?:\s*[-–—|]\s*Yahoo!? Finance(?:\s+Canada)?)?\s*$', re.I)
_quote_templates = re.compile(
    r'\bstock price\s*(?:today\s*)?[|:]\s*(?:[^|]{1,100}\s)?stock quote\b'
    r'|\bstock price today\s*[|:]\s*quotes?\s*(?:&|and)\s*news\b'
    r'|\bstock price\s*(?:&|and)\s*data(?:\s*[|–—-].*)?$'
    r'|\bstock quotes?,\s*company news\s*(?:&|and)\s*chart analysis(?:\s*[|–—-].*)?$'
    r'|\bstock quote\s*[,|:]?\s*price\s*(?:&|and)\s*forecast(?:\s*[|–—-].*)?$', re.I)

# Option contracts, ticker comparisons and tokenized-stock price pages, not reporting.
_price_pages = re.compile(
    r'(?:^|\()[A-Z][A-Z.]{0,5}\d{6}[CP]\d{4,8}(?:\)|\s)'
    r'|\binteractive stock chart\s*(?:$|\|)'
    r'|\|\s*quote comparison\b'
    r'|\blive price,\s*market\s?cap\s*(?:&|and)\s*chart\s*$', re.I)


def is_quote_page(title, host, path):
    host = host.removeprefix('www.')
    return bool(_quote_title.search(title) or _quote_templates.search(title) or _price_pages.search(title)
                or ((host == 'finance.yahoo.com' or host.endswith('.finance.yahoo.com'))
                    and (path == '/quote' or path.startswith('/quote/')))
                or (host == 'marketwatch.com' and path.startswith(('/investing/stock/', '/investing/fund/')))
                or (host == 'moomoo.com' and path.startswith('/stock/') and path.strip('/').count('/') == 1)
                or (host in {'markets.businessinsider.com', 'businessinsider.com'} and path.startswith('/stocks/'))
                or (host in {'cnn.com', 'money.cnn.com'} and path.startswith(('/markets/stocks/', '/quote/'))))


class PlainText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def clean_text(value):
    parser = PlainText()
    parser.feed(value or '')
    return ' '.join(' '.join(parser.parts).split())


def google_feed(query):
    return 'https://news.google.com/rss/search?q=' + quote(query + ' when:2d') + '&hl=en-US&gl=US&ceid=US:en'


def ticker_feed(ticker):
    return f'Google News ({ticker})', 'watch', google_feed(f'"{ticker}" (stock OR ETF OR earnings)')


def sources(symbols):
    # Match the briefing's news sources, but use the dashboard's shorter window.
    yield 'CNBC Markets', 'market', 'https://www.cnbc.com/id/10000664/device/rss/rss.html'
    yield 'Google News (markets)', 'market', google_feed('(Wall Street OR S&P 500 OR Nasdaq) (site:reuters.com OR site:apnews.com OR site:cnbc.com OR site:finance.yahoo.com OR site:marketwatch.com)')
    if symbols:
        yield 'Yahoo Finance (watchlist)', 'watch', 'https://feeds.finance.yahoo.com/rss/2.0/headline?s=' + quote(','.join(symbols)) + '&region=US&lang=en-US'
        # Google returns at most 100 items per search, so a shared one hides quieter tickers.
        yield from map(ticker_feed, symbols)


def parse_feed(markup, name, group):
    # Public RSS is untrusted; reject DTDs/entities and bound the response size.
    if len(markup) > MAX_BYTES or b'\x00' in markup or b'<!DOCTYPE' in markup.upper() or b'<!ENTITY' in markup.upper():
        raise ValueError('Unsupported RSS payload')
    channel = ET.fromstring(markup).find('channel')
    if channel is None:
        raise ValueError('Missing RSS channel')
    for item in channel.findall('item'):
        source = clean_text(item.findtext('source')) or name
        title = clean_text(item.findtext('title')).removesuffix(' - ' + source)
        link = (item.findtext('link') or '').strip()
        try:
            published = parsedate_to_datetime(item.findtext('pubDate') or '')
            url = urlsplit(link)
            if not published.tzinfo or url.scheme not in ('https', 'http') or not url.hostname or url.username or any(c.isspace() for c in link):
                continue
        except (ValueError, TypeError, OverflowError):
            continue
        # Aggregators sometimes index quote pages instead of articles. Their
        # redirect URLs hide the destination, so also check the page title.
        if not title or is_quote_page(title, url.hostname, url.path):
            continue
        if group == 'market' and not re.search(r'wall street|s\s*&\s*p|nasdaq|stocks?|markets?|dow|fed|treasur|inflation|earnings', title, re.I):
            continue
        # The Google aggregation feed often repeats just the headline as its description.
        summary = '' if name.startswith('Google News') else clean_text(item.findtext('description'))
        yield dict(title=title[:400], source=source[:100], url=link, published_at=published.astimezone(timezone.utc),
                   summary=summary[:650] if summary.casefold() != title.casefold() else '', group=group)


def fetch_feed(feed):
    name, group, url = feed
    try:
        request = Request(url, headers={'User-Agent': 'MarketDesk/0.1 (RSS reader)', 'Accept': 'application/rss+xml, application/xml, text/xml'})
        with urllib.request.urlopen(request, timeout=6) as reply:
            return list(parse_feed(reply.read(MAX_BYTES + 1), name, group)), None
    except (OSError, HTTPException, ValueError, ET.ParseError):
        return [], name


def _story_key(title):
    # Keep numeric signs, units and punctuation inside numbers; they can change the event.
    words = tuple(re.findall(r'[+\-−€£$]{0,2}\d+(?:[.,]\d+)*%?|\w+', title.casefold()))
    # Require an ordered match on substantial wording; never use the requested ticker.
    if len(set(words) - {'a', 'an', 'the', 'as', 'after'}) < 6:
        return words
    return tuple('as' if word == 'after' else word for word in words if word not in {'a', 'an', 'the'})


def _cluster_articles(rows, prefer_excerpt=False):
    stories, seen_links, articles = {}, set(), []
    for row in sorted(rows, key=lambda article: (prefer_excerpt and bool(article.get('summary')), article['published_at']), reverse=True):
        link = row['url'].split('#', 1)[0]
        if link in seen_links:
            continue
        seen_links.add(link)
        key = _story_key(row['title'])
        source = row['source'].casefold()
        if key not in stories:
            story = {**row, 'also_covered_by': []}
            stories[key] = story, {source}
            articles.append(story)
            continue
        story, publishers = stories[key]
        if source not in publishers:
            publishers.add(source)
            story['also_covered_by'].append({field: row[field] for field in ('title', 'source', 'url')})
    return sorted(articles, key=lambda article: article['published_at'], reverse=True)


def _refresh(feed):
    try:
        rows, error = fetch_feed(feed)
        entry = monotonic(), datetime.now(timezone.utc), rows, error
        with _lock:
            _cache[feed[2]] = entry
            _cache.move_to_end(feed[2])
            while len(_cache) > MAX_CACHED_FEEDS:
                _cache.popitem(last=False)
        return entry
    finally:
        with _lock:
            _pending.pop(feed[2], None)


def _load(feeds, allow_stale):
    # Cache each feed by URL so tabs, views and ticker filters share the same fetch.
    # The lock only guards bookkeeping; no request waits for another one's network call.
    entries = []
    with _lock:
        for feed in feeds:
            url = feed[2]
            entry = _cache.get(url)
            age = monotonic() - entry[0] if entry else None
            ttl = TICKER_TTL_SECONDS if feed[0].startswith('Google News (') and feed[1] == 'watch' else TTL_SECONDS
            if entry and age < ttl:
                entries.append(entry)
                continue
            if url not in _pending:
                _pending[url] = _pool.submit(_refresh, feed)
            entries.append(entry if entry and allow_stale and age < MAX_STALE_SECONDS else _pending[url])
    return [entry if isinstance(entry, tuple) else entry.result() for entry in entries]


def current_rows(symbols, ticker='', *, include_publisher_feed=False, allow_stale=False):
    # A broad watchlist feed can mix companies; search the selected ticker on its own.
    feeds = list(sources(symbols)) if not ticker else [ticker_feed(ticker)]
    if ticker and include_publisher_feed:
        feeds.append(('Yahoo Finance (ticker)', 'watch',
                      'https://feeds.finance.yahoo.com/rss/2.0/headline?s=' + quote(ticker, safe='') + '&region=US&lang=en-US'))
    entries = _load(feeds, allow_stale)
    now = datetime.now(timezone.utc)
    rows = [row for entry in entries for row in entry[2] if now - WINDOW <= row['published_at'] <= now]
    # Report the oldest check so the page never claims to be fresher than its feeds.
    return min(entry[1] for entry in entries), rows, [entry[3] for entry in entries if entry[3]]


def snapshot(symbols, ticker='', *, include_publisher_feed=False, allow_stale=False):
    checked_at, rows, failed = current_rows(symbols, ticker, include_publisher_feed=include_publisher_feed,
                                            allow_stale=allow_stale)
    articles = _cluster_articles(rows, prefer_excerpt=include_publisher_feed)
    return {'checked_at': checked_at, 'articles': articles, 'unavailable_sources': failed}
