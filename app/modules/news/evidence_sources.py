"""Allowlisted public origins and article extraction. No redirect resolution."""
from html.parser import HTMLParser
import json
import re
from datetime import datetime, timezone
from http.client import HTTPException
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .event_verification import event_date

MAX_DOCUMENT = 900_000
ORIGINS = {
    'www.cnbc.com': ('CNBC', r'/\d{4}/\d{2}/\d{2}/[A-Za-z0-9-]+\.html', None),
    'www.reuters.com': ('Reuters', r'/(?:[A-Za-z0-9-]+/){1,4}[A-Za-z0-9-]+-\d{4}-\d{2}-\d{2}/?', None),
    'apnews.com': ('Associated Press', r'/article/[A-Za-z0-9-]+', None),
    'finance.yahoo.com': ('Yahoo Finance', r'/news/[A-Za-z0-9-]+\.html', None),
    'www.microsoft.com': ('Microsoft', r'/en-us/Investor/earnings/FY-\d{4}-Q[1-4]/press-release-webcast/?', 'MSFT'),
    'nvidianews.nvidia.com': ('NVIDIA', r'/news/[A-Za-z0-9-]+/?', 'NVDA'),
    'newsroom.amd.com': ('AMD', r'/news/[A-Za-z0-9-]+/', 'AMD'),
    'www.apple.com': ('Apple', r'/newsroom/\d{4}/\d{2}/[A-Za-z0-9-]+/?', 'AAPL'),
}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def article_origin(url):
    try:
        parts = urlsplit(url)
        origin = ORIGINS.get(parts.netloc)
        if parts.scheme == 'https' and origin and re.fullmatch(origin[1], parts.path, re.I):
            return f'https://{parts.netloc}{parts.path}', origin[0], origin[2]
    except ValueError:
        pass
    return None


def load_public(url, kind):
    origin = article_origin(url)
    if kind == 'article':
        if not origin or origin[0] != url:
            return None
    elif kind == 'discovery':
        if not re.fullmatch(r'https://feeds\.finance\.yahoo\.com/rss/2\.0/headline\?s=[A-Z0-9.-]{1,15}&region=US&lang=en-US', url):
            return None
    else:
        return None
    try:
        request = Request(url, headers={'User-Agent': 'MarketDesk/1.1.5 (public news reader)',
                                        'Accept': 'text/html, application/atom+xml, application/rss+xml, application/xml, text/xml'})
        with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=3) as reply:
            if reply.geturl() != url or reply.headers.get_content_type() not in {
                'text/html', 'application/atom+xml', 'application/rss+xml', 'application/xml', 'text/xml',
            }:
                return None
            data = reply.read(MAX_DOCUMENT + 1)
            return data if len(data) <= MAX_DOCUMENT else None
    except (OSError, ValueError, HTTPException):
        return None


def parse_time(value):
    try:
        parsed = datetime.fromisoformat(value)
        return parsed.astimezone(timezone.utc) if parsed.tzinfo else None
    except (ValueError, TypeError, OverflowError):
        return None


class ArticleHTML(HTMLParser):
    def __init__(self, issuer=None, acquisition=False):
        super().__init__()
        self.issuer = issuer
        self.containers = []
        self.ignored = []
        self.paragraph = None
        self.paragraphs = []
        self.meta = {}
        self.json_script = None
        self.objects = []
        self.apple_copy = []
        self.apple_div_depth = 0
        self.apple_dates = []
        self.apple_date = None
        self.acquisition = acquisition
        self.release_body_depth = 0
        self.release_date = None
        self.release_dates = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'meta':
            self.meta[attrs.get('property') or attrs.get('name') or attrs.get('itemprop')] = attrs.get('content') or ''

        if tag == 'script' and attrs.get('type') == 'application/ld+json':
            self.json_script = []
        if tag in ('script', 'style', 'nav', 'aside', 'footer', 'noscript', 'template'):
            self.ignored.append(tag)
        if tag == 'article' or self.issuer and tag == 'main':
            self.containers.append(tag)
        if self.acquisition and tag == 'div' and not self.ignored:
            classes = (attrs.get('class') or '').split()
            if (self.release_body_depth or 'article-body' in classes
                    and (self.issuer == 'NVDA' or 'article' in self.containers)):
                self.release_body_depth += 1
            if self.issuer == 'NVDA' and 'article-date' in classes:
                self.release_date = []
        if self.issuer == 'AAPL' and 'main' in self.containers and not self.ignored:
            classes = (attrs.get('class') or '').split()
            if tag == 'div' and (self.apple_div_depth or 'pagebody-copy' in classes):
                self.apple_div_depth += 1
            if tag == 'span' and 'category-eyebrow__date' in classes:
                self.apple_date = []
        if (self.release_body_depth if self.acquisition else self.containers) and not self.ignored and tag == 'p':
            self.paragraph = []

    def handle_data(self, value):
        if self.json_script is not None:
            self.json_script.append(value)
        if self.paragraph is not None and not self.ignored:
            self.paragraph.append(value)
        if not self.ignored:
            if self.release_date is not None:
                self.release_date.append(value)
            if self.apple_div_depth:
                self.apple_copy.append(value)
            if self.apple_date is not None:
                self.apple_date.append(value)

    def handle_endtag(self, tag):
        if self.acquisition and tag == 'div' and not self.ignored:
            if self.release_body_depth:
                self.release_body_depth -= 1
            if self.release_date is not None:
                self.release_dates.append(event_date(' '.join(''.join(self.release_date).split())))
                self.release_date = None
        if not self.ignored and tag == 'div' and self.apple_div_depth:
            self.apple_div_depth -= 1
            if not self.apple_div_depth:
                if len(self.paragraphs) < 160:
                    self.paragraphs.append(' '.join(''.join(self.apple_copy).split()))
                self.apple_copy.clear()
        if not self.ignored and tag == 'span' and self.apple_date is not None:
            self.apple_dates.append(event_date(' '.join(''.join(self.apple_date).split())))
            self.apple_date = None
        if tag == 'script' and self.json_script is not None:
            try:
                data = json.loads(''.join(self.json_script))
                if isinstance(data, dict) and isinstance(data.get('@graph'), list):
                    data = data['@graph']
                self.objects.extend(data if isinstance(data, list) else [data])
            except (ValueError, RecursionError):
                pass
            self.json_script = None
        if self.ignored and self.ignored[-1] == tag:
            self.ignored.pop()
        if self.containers and self.containers[-1] == tag:
            self.containers.pop()
        if tag == 'p' and self.paragraph is not None:
            if len(self.paragraphs) < 160:
                self.paragraphs.append(' '.join(''.join(self.paragraph).split()))
            self.paragraph = None


def parse_article(raw, issuer=None, *, acquisition=False):
    parser = ArticleHTML(issuer, acquisition=acquisition)
    parser.feed(raw.decode('utf-8', errors='replace'))
    allowed_types = {'Article', 'NewsArticle', 'ReportageNewsArticle', 'PressRelease'}
    item = next((obj for obj in parser.objects if isinstance(obj, dict) and (
        any(isinstance(entry, str) and entry in allowed_types for entry in obj['@type'])
        if isinstance(obj.get('@type'), list) else isinstance(obj.get('@type'), str) and obj['@type'] in allowed_types
    )), {})
    title = item.get('headline') or parser.meta.get('og:title')
    raw_date = item.get('datePublished') or parser.meta.get('article:published_time') or parser.meta.get('datePublished')
    published = parse_time(raw_date)
    if acquisition and issuer == 'NVDA':
        # This newsroom marks the press release's date visibly, without a timestamp.
        release_day = parser.release_dates[0] if len(parser.release_dates) == 1 else None
        if not release_day or published and published.date() != release_day:
            return None
        published = published or release_day
    # Apple Newsroom uses a visible dateline and sometimes an ISO day followed by Z.
    if issuer == 'AAPL' and not published and isinstance(raw_date, str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}Z?', raw_date):
        if (day := event_date(raw_date.removesuffix('Z'))) and parser.apple_dates == [day]:
            published = day
    author = item.get('author')
    # Multiple bylines and organization-only bylines do not establish independence.
    if isinstance(author, list) and len(author) == 1:
        author = author[0]
    byline = author.get('name') if isinstance(author, dict) and author.get('@type') == 'Person' else None
    body = item.get('articleBody')
    paragraphs = parser.paragraphs or (body.splitlines()[:160] if not acquisition and isinstance(body, str) and '<' not in body else [])
    # Microsoft IR's dated results are not marked up as articles. Require its visible
    # issuer dateline and press-release heading before accepting this special format.
    if issuer == 'MSFT' and not published:
        heading = next((text for text in paragraphs[:8] if re.fullmatch(
            r'Microsoft Announces (?:First|Second|Third|Fourth) Quarter Results', text, re.I)), None)
        for paragraph in paragraphs[:8] if heading else ():
            match = re.match(r'REDMOND, Wash\.\s*[—–-]\s*([A-Z][a-z]+ \d{1,2}, \d{4})\s*[—–-]\s*Microsoft Corp\. today announced\b', paragraph)
            if match:
                try:
                    day = datetime.strptime(match[1], '%B %d, %Y').date()
                except ValueError:
                    return None
                return dict(title=heading, published=day, paragraphs=paragraphs, byline=None)
    if isinstance(title, str) and published and paragraphs:
        return {'title': ' '.join(title.split())[:400], 'published': published,
                'paragraphs': paragraphs, 'byline': byline if isinstance(byline, str) else None}
    return None
