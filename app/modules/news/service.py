from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
import re
from threading import Lock
from time import monotonic
from urllib.parse import quote, urlsplit
from urllib.request import Request
import urllib.request
from xml.etree import ElementTree as ET

TTL_SECONDS = 25
WINDOW = timedelta(hours=48)
MAX_BYTES = 1_500_000
_cache = OrderedDict()
_lock = Lock()
_quote_title = re.compile(r'\bstock price,\s*news,\s*quote\s*(?:&|and)\s*history(?:\s*[-–—|]\s*Yahoo!? Finance(?:\s+Canada)?)?\s*$', re.I)
_quote_templates = re.compile(
    r'\bstock price\s*(?:today\s*)?[|:]\s*(?:[^|]{1,100}\s)?stock quote\b'
    r'|\bstock price today\s*[|:]\s*quotes?\s*(?:&|and)\s*news\b'
    r'|\bstock price\s*(?:&|and)\s*data(?:\s*[|–—-].*)?$'
    r'|\bstock quotes?,\s*company news\s*(?:&|and)\s*chart analysis(?:\s*[|–—-].*)?$'
    r'|\bstock quote\s*[,|:]?\s*price\s*(?:&|and)\s*forecast(?:\s*[|–—-].*)?$', re.I)


def is_quote_page(title, host, path):
    host = host.removeprefix('www.')
    return bool(_quote_title.search(title) or _quote_templates.search(title)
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


def sources(symbols):
    # Match the briefing's news sources, but use the dashboard's shorter window.
    yield 'CNBC Markets', 'market', 'https://www.cnbc.com/id/10000664/device/rss/rss.html'
    yield 'Google News (markets)', 'market', google_feed('(Wall Street OR S&P 500 OR Nasdaq) (site:reuters.com OR site:apnews.com OR site:cnbc.com OR site:finance.yahoo.com OR site:marketwatch.com)')
    if symbols:
        yield 'Yahoo Finance (watchlist)', 'watch', 'https://feeds.finance.yahoo.com/rss/2.0/headline?s=' + quote(','.join(symbols)) + '&region=US&lang=en-US'
        yield 'Google News (watchlist)', 'watch', google_feed('(' + ' OR '.join('"' + symbol + '"' for symbol in symbols) + ') (stock OR ETF OR earnings)')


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
    except (OSError, ValueError, ET.ParseError):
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


def current_rows(symbols, ticker='', *, include_publisher_feed=False):
    # A broad watchlist feed can mix companies; search the selected ticker on its own.
    feeds = sources(symbols) if not ticker else (
        ('Google News (ticker)', 'watch', google_feed(f'"{ticker}" (stock OR ETF OR earnings)')),)
    if ticker and include_publisher_feed:
        feeds += (('Yahoo Finance (ticker)', 'watch',
                   'https://feeds.finance.yahoo.com/rss/2.0/headline?s=' + quote(ticker, safe='') + '&region=US&lang=en-US'),)
    cache_key = (ticker, () if ticker else symbols, include_publisher_feed)
    # Share each refresh across open browser tabs and bound the in-memory cache.
    with _lock:
        entry = _cache.get(cache_key)
        if entry is None or monotonic() - entry[0] >= TTL_SECONDS:
            with ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(fetch_feed, feeds))
            rows = [article for batch, _ in results for article in batch]
            failed = [error for _, error in results if error]
            entry = (monotonic(), datetime.now(timezone.utc), rows, failed)
            _cache[cache_key] = entry
            _cache.move_to_end(cache_key)
            if len(_cache) > 8:
                _cache.popitem(last=False)
    _, checked_at, rows, failed = entry
    now = datetime.now(timezone.utc)
    return checked_at, [row for row in rows if now - WINDOW <= row['published_at'] <= now], failed


def snapshot(symbols, ticker='', *, include_publisher_feed=False):
    checked_at, rows, failed = current_rows(symbols, ticker, include_publisher_feed=include_publisher_feed)
    articles = _cluster_articles(rows, prefer_excerpt=include_publisher_feed)
    return {'checked_at': checked_at, 'articles': articles, 'unavailable_sources': failed}
