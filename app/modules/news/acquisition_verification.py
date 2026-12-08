"""Verify dated acquisition claims against curated official issuer releases."""
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import re

from .evidence_sources import article_origin, parse_article


@dataclass(frozen=True)
class Release:
    buyer: str
    buyer_ticker: str
    target: str
    url: str
    day: date
    buyer_aliases: tuple[str, ...] = ()
    target_aliases: tuple[str, ...] = ()
    # A distinct, verified release passage can support a more specific scenario.
    rationale: tuple[str, str] | None = None


@dataclass(frozen=True)
class VerifiedAcquisition:
    release: Release
    status: str
    price: str | None
    source: dict
    quote: str
    listing: tuple[str, str] | None
    rationale: tuple[str, str] | None


RELEASES = (
    Release('AMD', 'AMD', 'Robotec.ai',
            'https://newsroom.amd.com/news/amd-deal-advances-physical-ai-robotics-simulation/', date(2026, 12, 7),
            buyer_aliases=('Advanced Micro Devices',),
            rationale=(r'Combining Robotec\.ai’s simulation expertise with AMD’s portfolio of high-performance compute '
                       r'and AI solutions can simplify simulation workflows, reduce integration complexity, and help '
                       r'customers bring robotic and autonomous systems to market faster\.',
                       'If AMD integrates Robotec.ai’s simulation tools with its computing portfolio, developers could '
                       'face less integration work when testing robotics systems. That benefit depends on execution.')),
    Release('NVIDIA', 'NVDA', 'Mellanox',
            'https://nvidianews.nvidia.com/news/nvidia-to-acquire-mellanox-for-6-9-billion', date(2019, 3, 11),
            target_aliases=('Mellanox Technologies', 'Mellanox Technologies, Ltd.')),
)

SYNDICATION = timedelta(hours=24)
AMOUNT = r'\$\d+(?:,\d{3})*(?:\.\d+)? (?:million|billion|trillion)'
RUMOR = re.compile(r'\b(?:rumou?rs?|rumou?red|reportedly|unconfirmed|speculation|in talks|denied|denies|considering)\b', re.I)
COMPLETION_QUALIFIER = re.compile(r'\b(?:subject to|pending|contingent on|if|would|will|previously|formerly|last year|(?:19|20)\d{2})\b', re.I)


def _names(name, aliases):
    return '(?:' + '|'.join(re.escape(value) for value in sorted((name, *aliases), key=len, reverse=True)) + ')'


def _headline_stage(title, buyer, target, *, official=False):
    if RUMOR.search(title):
        return None
    price = rf'(?: for {AMOUNT})?'
    purpose = r'(?: to (?:advance|expand|accelerate|strengthen|enhance) [\w -]{1,100})?' if official else ''
    for stage, form in (
        ('completed', rf'(?:acquires|acquired|buys|bought|has acquired|(?:completes|completed|closes|closed) (?:the )?acquisition of) {target}'),
        ('agreed', rf'(?:agrees to acquire|agreed to acquire|to acquire|signs (?:a )?(?:definitive )?agreement to acquire) {target}'),
        ('unspecified', rf'announces (?:the )?acquisition of {target}|stock (?:expands|extends|broadens) [\w -]{{1,60}} with {target} acquisition'),
    ):
        if re.fullmatch(rf'{buyer} (?:{form}){price}{purpose}[.!]?', title, re.I):
            return stage
    return None


def _release_facts(document, buyer, target):
    completed = (rf'{buyer} (?:today announced (?:that )?it )?(?:has acquired|acquired|(?:has )?(?:completed|closed) '
                 rf'(?:the|its) acquisition of) {target}')
    agreed = (rf'(?:{buyer} and {target} today announced that the companies have reached a definitive agreement '
              rf'under which {buyer} will acquire|{buyer} (?:today announced (?:that )?it )?(?:has )?'
              rf'(?:signed|entered into|reached) a definitive agreement to acquire) {target}')
    # Use the same affirmative lead paragraph for status and any price; no numbers
    # from the headline, surrounding deal stories, per-share terms or forecasts.
    for paragraph in document['paragraphs'][:4]:
        if RUMOR.search(paragraph) or len(paragraph) > 700:
            continue
        for status, pattern in (('completed', completed), ('agreed', agreed)):
            lead = re.match(rf'^{pattern}(?: for (?P<price>(?:approximately )?{AMOUNT}))?(?=[.,](?:\s|$)|$)', paragraph, re.I)
            if not lead:
                continue
            tail = paragraph[lead.end():]
            if status == 'completed' and (COMPLETION_QUALIFIER.search(tail) or not re.fullmatch(
                    r'(?:, (?:a|an|the) [^.!?]+)?\.?', tail, re.I)):
                continue
            price = lead['price']
            if not price and status == 'agreed':
                terms = re.match(rf'\. Pursuant to the agreement, {buyer} will acquire all of the issued and outstanding '
                                 rf'common shares of {target} for \$\d+(?:\.\d+)? per share in cash, representing a total '
                                 rf'enterprise value of (?P<price>(?:approximately )?{AMOUNT})(?=\.(?:\s|$))',
                                 tail, re.I)
                if terms:
                    price = terms['price']
            yield status, paragraph, price


def verify(title, publication, load):
    """Return one verified release, or None. URLs come only from RELEASES."""
    if publication.utcoffset() is None:
        return None
    publication = publication.astimezone(timezone.utc)
    matches = []
    for release in RELEASES:
        if not timedelta() <= publication.date() - release.day <= timedelta(days=1):
            continue
        buyer = _names(release.buyer, release.buyer_aliases)
        target = _names(release.target, release.target_aliases)
        stage = _headline_stage(title, buyer, target)
        if not stage or not (origin := article_origin(release.url)) or (origin[0], origin[2]) != (release.url, release.buyer_ticker):
            continue
        if not (raw := load(release.url, 'article')) or not (doc := parse_article(raw, origin[2], acquisition=True)):
            continue
        published = doc['published']
        if isinstance(published, datetime):
            if published.date() != release.day or not timedelta() <= publication - published <= SYNDICATION:
                continue
        elif published != release.day or publication.date() != release.day:
            continue
        facts = list(_release_facts(doc, buyer, target))
        if len(facts) != 1:
            continue
        status, lead, price = facts[0]
        heading_stage = _headline_stage(doc['title'], buyer, target, official=True)
        if stage not in ('unspecified', status) or heading_stage not in ('unspecified', status):
            continue
        source = dict(title=doc['title'], publisher=origin[1], url=release.url, published_at=published,
                      kind='primary_source')
        identity = re.compile(rf'(?:About {target} )?{target} \((?:NASDAQ|NYSE|AMEX): (?P<ticker>[A-Z][A-Z0-9.-]{{0,9}})\) is\b')
        # The feed badge and company names never supply a target ticker.
        listings = {m['ticker']: p for p in doc['paragraphs'] if (m := identity.match(p))}
        listing = next(iter(listings.items())) if len(listings) == 1 else None
        rationale = None
        if release.rationale and status == 'completed':
            pattern, scenario = release.rationale
            if quote := next((p for p in doc['paragraphs'] if re.fullmatch(pattern, p)), None):
                rationale = quote, scenario
        matches.append(VerifiedAcquisition(release, status, price, source, lead, listing, rationale))
    return matches[0] if len(matches) == 1 else None
