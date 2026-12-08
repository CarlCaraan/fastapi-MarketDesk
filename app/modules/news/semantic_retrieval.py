"""Precision-first second-pass retrieval over caller-verified news evidence."""

from datetime import date
from http.client import HTTPConnection, HTTPException
from itertools import islice
import json
import math
import os
import re

MAX_SCAN = 128
MAX_EMBED_CANDIDATES = 16
MAX_MATCHES = 5
MAX_QUERY_CHARS = 384
MAX_TEXT_CHARS = 1200
EVENT_WINDOW_DAYS = 1
MIN_COSINE = 0.72
ENABLE_ENV = 'MARKETDESK_NEWS_SEMANTIC'
MODEL = 'nomic-embed-text:v1.5'
MODEL_DIGEST = '0a109f422b47e3a30ba2b10eca18548e944e8a23073ee3f3e947efcf3c45e59f'

_OLLAMA_PORT = 11434
_IO_TIMEOUT = 4
_MAX_RESPONSE_BYTES = 512 * 1024
_MAX_DIMENSIONS = 1024

_TICKER = re.compile(r'[A-Z0-9][A-Z0-9.^=-]{0,15}', flags=re.ASCII)
_WORD = re.compile(r'\w+')


def _iso_date(value):
    if not isinstance(value, str) or len(value) != 10:
        return None
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.isoformat() == value else None


def _clean(value, limit):
    if not isinstance(value, str):
        return ''
    words = value[:limit].split()
    # Avoid treating the truncated prefix of a word as the whole word.
    if words and len(value) > limit and not value[limit - 1].isspace() and not value[limit].isspace():
        words.pop()
    return ' '.join(words)


def _ollama_json(method, path, payload=None):
    # A direct numeric-loopback socket: no URL parsing, proxy, auth, or redirects.
    conn = HTTPConnection('127.0.0.1', _OLLAMA_PORT, timeout=_IO_TIMEOUT)
    try:
        body = None if payload is None else json.dumps(payload, separators=(',', ':')).encode('ascii')
        conn.request(method, path, body=body, headers={'Content-Type': 'application/json'})
        with conn.getresponse() as response:
            if response.status != 200:
                return None
            raw = response.read(_MAX_RESPONSE_BYTES + 1)
        if len(raw) <= _MAX_RESPONSE_BYTES:
            data = json.loads(raw)
            return data if isinstance(data, dict) else None
    except (OSError, HTTPException, ValueError, RecursionError):
        pass
    finally:
        conn.close()
    return None


def _embed(inputs):
    # Check the exact official local artifact before submitting any news/query text.
    tags = (_ollama_json('GET', '/api/tags') or {}).get('models')
    if not isinstance(tags, list) or not any(
        isinstance(tag, dict) and tag.get('name') == MODEL and tag.get('digest') == MODEL_DIGEST
        and not tag.get('remote_model') and not tag.get('remote_host')
        for tag in tags
    ):
        return None

    result = (_ollama_json('POST', '/api/embed', {
        'model': MODEL + ':local', 'truncate': False, 'input': inputs,
    }) or {}).get('embeddings')
    if not isinstance(result, list) or len(result) != len(inputs):
        return None
    if not isinstance(result[0], list) or not 1 <= len(result[0]) <= _MAX_DIMENSIONS:
        return None

    dimensions = len(result[0])
    normalized = []
    for vector in result:
        if not isinstance(vector, list) or len(vector) != dimensions or any(
            type(value) not in (int, float) or not -1e6 <= value <= 1e6 for value in vector
        ):
            return None
        norm = math.hypot(*vector)
        if not norm:
            return None
        normalized.append([value / norm for value in vector])
    return normalized


def rank_semantic(query, candidates, *, ticker, event_date):
    """Return exact hits, optionally followed by similar passages; never attest to facts.

    Candidate ticker and event-date provenance must already be verified by the caller.
    The default and any model failure return only in-scope exact phrase hits.
    """
    event_day = _iso_date(event_date)
    if (not event_day or not isinstance(ticker, str) or not _TICKER.fullmatch(ticker)
            or not isinstance(query, str) or len(query) > MAX_QUERY_CHARS):
        return []
    query = _clean(query, MAX_QUERY_CHARS)
    if len(_WORD.findall(query)) < 3:
        return []

    phrase = re.compile(r'(?<!\w)' + re.escape(query.casefold()) + r'(?!\w)')
    matches = []
    remainder = []
    for row in islice(candidates, MAX_SCAN):
        if not isinstance(row, dict) or row.get('ticker') != ticker:
            continue
        day = _iso_date(row.get('event_date'))
        if not day or abs((event_day - day).days) > EVENT_WINDOW_DAYS:
            continue
        text = _clean(row.get('text'), MAX_TEXT_CHARS)
        if text and phrase.search(text.casefold()):
            matches.append(row)
            if len(matches) == MAX_MATCHES:
                return matches
        elif text and len(remainder) < MAX_EMBED_CANDIDATES:
            remainder.append((row, text))

    if os.getenv(ENABLE_ENV) != '1' or not remainder:
        return matches

    vectors = _embed(['search_query: ' + query, *('search_document: ' + text for _, text in remainder)])
    if vectors is None:
        return matches

    scored = []
    for (row, _), vector in zip(remainder, vectors[1:]):
        score = math.fsum(q * v for q, v in zip(vectors[0], vector))
        if score >= MIN_COSINE:
            scored.append((score, row))
    scored.sort(key=lambda item: item[0], reverse=True)
    matches.extend(row for _, row in scored[:MAX_MATCHES - len(matches)])
    return matches
