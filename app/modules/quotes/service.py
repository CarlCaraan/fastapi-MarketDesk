"""Load one public quote per kind and Philippine calendar day."""

import json
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from threading import Lock
from typing import Literal
from urllib.request import Request, urlopen

QuoteKind = Literal['bible', 'motivation']
MANILA = timezone(timedelta(hours=8))
QUOTE_LOCKS = {'bible': Lock(), 'motivation': Lock()}


def short_text(value: object, limit: int) -> str:
    normalized = ' '.join(value.split()) if isinstance(value, str) else ''
    if not normalized or len(normalized) > limit:
        raise ValueError('Invalid quote text')
    return normalized


def parse_quote(kind: QuoteKind, payload: object) -> dict[str, str]:
    # Plain text lang ang pinapasa sa React; hindi ginagamit ang HTML ng provider.
    if kind == 'motivation':
        if not isinstance(payload, list) or not payload or not isinstance(payload[0], dict):
            raise ValueError('Invalid ZenQuotes payload')
        item = payload[0]
        return {'text': short_text(item.get('q'), 420), 'source': short_text(item.get('a'), 120)}
    if not isinstance(payload, dict):
        raise ValueError('Invalid Bible API payload')
    translation = payload.get('translation')
    item = payload.get('random_verse')
    if not isinstance(translation, dict) or translation.get('identifier') != 'kjv' or not isinstance(item, dict):
        raise ValueError('Invalid Bible API payload')
    chapter, verse = item.get('chapter'), item.get('verse')
    if type(chapter) is not int or type(verse) is not int or not 1 <= chapter <= 150 or not 1 <= verse <= 200:
        raise ValueError('Invalid verse reference')
    book = short_text(item.get('book'), 60)
    return {'text': short_text(item.get('text'), 420), 'source': f'{book} {chapter}:{verse} · KJV'}


@lru_cache(maxsize=4)
def load_quote(kind: QuoteKind, day: date) -> dict[str, str]:
    # Fixed public URLs: walang session, account, o portfolio data na ipinapadala.
    if kind == 'bible':
        book = 'PSA' if day.toordinal() % 4 < 2 else 'PRO'
        url = f'https://bible-api.com/data/kjv/random/{book}'
    else:
        url = 'https://zenquotes.io/api/random'
    with urlopen(Request(url, headers={'Accept': 'application/json', 'User-Agent': 'MarketDesk'}), timeout=4) as response:
        return parse_quote(kind, json.loads(response.read(16_384)))


def get_daily_quote(kind: QuoteKind) -> dict[str, str]:
    # Kapag sabay ang dalawang request, hintayin ang cache ng unang fetch.
    with QUOTE_LOCKS[kind]:
        return load_quote(kind, datetime.now(MANILA).date())
