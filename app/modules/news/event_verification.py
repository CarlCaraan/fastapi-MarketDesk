"""Conservative, affirmative event claims. A parsed headline is only a search lead."""
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
import re


@dataclass(frozen=True)
class Event:
    category: str
    scope: tuple[str, ...] = ()
    facts: tuple[Decimal | int, ...] = ()

    def comparable(self, other):
        return other is not None and (self.category, self.scope) == (other.category, other.scope)


# Small explicit vocabularies keep speculation and changing objects out of the
# same event key. A ban on a different product is not corroboration or conflict.
AUTHORITIES = r'European Commission|U\.S\. Commerce Department|UK Competition and Markets Authority'
PRODUCTS = {'MSFT': ('Windows', 'Microsoft 365', 'Xbox'), 'AAPL': ('iPhone', 'iPad'),
            'NVDA': ('H100 chips', 'H200 chips', 'H20 chips')}
MARKETS = r'(?:US|UK|EU|global) (?:cloud infrastructure|smartphone|desktop operating systems|discrete GPU)'
COUNT = r'(?P<count>[1-9]\d{0,2}(?:,\d{3}){1,2}|[1-9]\d{0,8})'
PCT = r'\d{1,3}(?:\.\d{1,4})?'
MONEY = r'\$\s*(?P<amount>\d{1,4}(?:\.\d{1,4})?) (?P<unit>million|billion|trillion)'
DATE = r'\d{4}-\d{2}-\d{2}|[A-Z][a-z]+ \d{1,2}, \d{4}'
PREFIX = re.compile(rf'^On (?P<date>{DATE}), ', re.I)
SUFFIX = re.compile(rf' on (?P<date>{DATE})$', re.I)
APPLE_RESULTS = re.compile(r'Apple reports (?:first|second|third|fourth) quarter results', re.I)
APPLE_BOARD = re.compile(r'Apple[’\']s board of directors has declared a cash dividend of \$\d+(?:\.\d+)? '
                         r'per share of the Company[’\']s common stock(?:, an increase of \d+ percent)?\.', re.I)
APPLE_BUYBACK = re.compile(r'The board of directors has also authorized an additional program to repurchase up to '
                           + MONEY + r' of the Company[’\']s common stock\.', re.I)
# Split complete sentences without splitting a decimal or U.S./Inc. in the subject.
SENTENCE_BREAK = re.compile(r'(?<!\bU\.S\.)(?<!\bInc\.)(?<=[.!?])\s+', re.I)


def event_date(value):
    try:
        return date.fromisoformat(value)
    except ValueError:
        try:
            return datetime.strptime(value, '%B %d, %Y').date()
        except ValueError:
            return None


def _money(match):
    return Decimal(match['amount']).scaleb({'million': 6, 'billion': 9, 'trillion': 12}[match['unit'].lower()])


def parse(text, ticker, issuer_pattern, day, *, body=False):
    # Body requires a dated action, not just an article publication date. The
    # explicitly issuer-bound Apple board format below is a separate exception.
    text = text.rstrip('.!')
    before, after = PREFIX.search(text), SUFFIX.search(text)
    if before and after or body and not (before or after):
        return None
    if marker := before or after:
        if event_date(marker['date']) != day:
            return None
        text = text[before.end():] if before else text[:after.start()]
    products = PRODUCTS.get(ticker, ())
    if products and (m := re.fullmatch(rf'(?:the )?(?P<authority>{AUTHORITIES}) '
                                         rf'(?:bans|banned|prohibits|prohibited) {issuer_pattern} from selling '
                                         rf'(?P<product>{"|".join(map(re.escape, products))})', text, re.I)):
        return Event('regulation', (m['authority'].lower(), m['product'].lower()))
    if m := re.fullmatch(issuer_pattern + r' (?:announces|announced|discloses|disclosed) layoffs of '
                         + COUNT + r' employees', text, re.I):
        return Event('cost', facts=(int(m['count'].replace(',', '')),))
    if m := re.fullmatch(issuer_pattern + r"(?:[’']s)? market share (?P<verb>rose|increased|fell|decreased) "
                         rf'from (?P<old>{PCT})% to (?P<new>{PCT})% in (?P<market>{MARKETS})', text, re.I):
        old, new = Decimal(m['old']), Decimal(m['new'])
        increases = m['verb'].lower() in ('rose', 'increased')
        if 0 <= old <= 100 and 0 <= new <= 100 and old != new and (new > old) == increases:
            return Event('competition', (m['market'].lower(),), (old, new))
    if m := re.fullmatch(issuer_pattern + r' (?:authorizes|authorized|approves|approved) '
                         r'(?:(?:an )?(?P<additional>additional) |a )share (?:buyback|repurchase) of '
                         r'(?:(?P<cap>up to) )?' + MONEY, text, re.I):
        amount = _money(m)
        if amount > 0:
            return Event('valuation', ('additional' if m['additional'] else 'new', 'cap' if m['cap'] else 'amount'), (amount,))
    return None


def independence_key(quote):
    quote = PREFIX.sub('', quote.rstrip('.!'))
    quote = SUFFIX.sub('', quote)
    return re.sub(r'[^\w]', '', quote.casefold().removeprefix('the '))


def apple_board_passages(document):
    """Match the issuer's dated, same-paragraph additional-authorization wording."""
    if not APPLE_RESULTS.fullmatch(document['title']):
        return
    for paragraph in document['paragraphs']:
        sentences = SENTENCE_BREAK.split(paragraph)
        if not sentences or not APPLE_BOARD.fullmatch(sentences[0]):
            continue
        # Only accept the next sentence or an intervening dividend-payment sentence.
        rest = sentences[2:] if len(sentences) >= 3 and sentences[1].startswith('The dividend is payable on ') else sentences[1:]
        if len(rest) == 1 and (m := APPLE_BUYBACK.fullmatch(rest[0])) and (amount := _money(m)) > 0:
            yield Event('valuation', ('additional', 'cap'), (amount,)), rest[0]


def scenario(event, reference):
    term, lens, text = {
        'regulation': ('short', 'Watch the order’s effective scope and the issuer’s response.',
                       'If the restriction takes effect and interrupts covered sales, investors may reassess revenue exposure. '
                       'An appeal, exemption or limited scope could change the impact.'),
        'cost': ('medium', 'Compare severance costs with recurring savings and execution risks.',
                 'If the announced layoffs go ahead, severance may affect near-term costs while recurring savings depend on timing and execution.'),
        'competition': ('medium', 'Check whether the market share change persists and how it relates to pricing and margins.',
                        'If the reported market share change persists in the same market, investors may revise growth assumptions. '
                        'The share change alone does not establish a profit effect.'),
        'valuation': ('medium', 'Check actual repurchases, funding and share-count changes against the authorization.',
                      'If the issuer uses the buyback authorization, actual spending, purchase prices and funding may affect per-share results. '
                      'Authorization does not establish execution.'),
    }[event.category]
    return {'term': term, 'reason': f'{lens} {reference}'}, f'{text} {reference}'
