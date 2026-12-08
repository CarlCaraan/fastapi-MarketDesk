from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from threading import Thread
import unittest
from unittest.mock import patch

from app.modules.news import semantic_retrieval as retrieval


@contextmanager
def local_ollama(embeddings, *, status=200, installed=True, remote=False):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, code, value):
            self.send_response(code)
            if code == 307:
                self.send_header('Location', '/must-not-follow')
            self.end_headers()
            self.wfile.write(json.dumps(value).encode())

        def do_GET(self):
            requests.append((self.path, None))
            models = [{'name': 'nomic-embed-text:v1.5', 'digest':
                       '0a109f422b47e3a30ba2b10eca18548e944e8a23073ee3f3e947efcf3c45e59f'}] if installed else []
            if installed and remote:
                models[0]['remote_host'] = 'https://example.invalid'
            self.reply(200, {'models': models})

        def do_POST(self):
            requests.append((self.path, json.loads(self.rfile.read(int(self.headers['Content-Length'])))))
            self.reply(status, {'embeddings': embeddings})

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)
        thread.start()
        try:
            with patch.object(retrieval, '_OLLAMA_PORT', server.server_port, create=True), patch.dict(os.environ, {
                'MARKETDESK_NEWS_SEMANTIC': '1', 'OLLAMA_HOST': 'https://example.invalid',
                'HTTP_PROXY': 'http://127.0.0.1:1', 'NO_PROXY': '',
            }):
                yield requests
        finally:
            server.shutdown()
            thread.join()


def sample():
    query = 'Company cut its annual forecast by 10%'
    rows = [dict(ticker=ticker, event_date=day, text=text, id=label) for label, ticker, day, text in (
        ('wrong-company', 'ACMF', '2026-06-02', query),
        ('stale', 'ACME', '2026-05-31', query),
        ('paraphrase', 'ACME', '2026-06-03', 'Firm lowered its full-year guidance by ten percent'),
        ('unrelated', 'ACME', '2026-06-02', 'Firm appointed a new chief financial officer'),
        ('exact', 'ACME', '2026-06-02', query),
    )]
    return query, rows


class SemanticRetrievalTests(unittest.TestCase):
    def test_disabled_ranker_only_returns_exact_hits_within_metadata_scope(self):
        def row(ticker, event_date, text):
            return dict(ticker=ticker, event_date=event_date, text=text, id=ticker + event_date)

        text = 'Company cut its annual forecast by 10%'
        good = row('ACME', '2026-06-02', f'News: {text}.')
        rows = [row('OTHER', '2026-06-02', text), row('ACME', '2026-05-30', text),
                row('ACME', '2026-06-04', text), row('ACME', '20260602', text),
                row('ACME', '2026-06-02', 'Company raised the quarterly dividend'), good]
        with patch.dict(os.environ):
            os.environ.pop('MARKETDESK_NEWS_SEMANTIC', None)
            with patch.object(retrieval, 'HTTPConnection', side_effect=AssertionError('unexpected HTTP')):
                ranked = retrieval.rank_semantic(text, rows, ticker='ACME', event_date='2026-06-02')
        self.assertEqual(ranked, [good])
        self.assertEqual(rows[-1], good)
        self.assertEqual(retrieval.rank_semantic('', rows, ticker='ACME', event_date='2026-06-02'), [])

    def test_hybrid_keeps_exact_then_admits_high_scoring_paraphrase(self):
        query, rows = sample()
        with local_ollama([[1, 0], [0.9, 0.1], [0, 1]]) as requests:
            ranked = retrieval.rank_semantic(query, rows, ticker='ACME', event_date='2026-06-02')
        self.assertEqual(ranked, [rows[4], rows[2]])
        self.assertEqual([path for path, _ in requests], ['/api/tags', '/api/embed'])
        self.assertEqual(requests[1][1], {'model': 'nomic-embed-text:v1.5:local', 'truncate': False, 'input': [
            f'search_query: {query}', f'search_document: {rows[2]["text"]}', f'search_document: {rows[3]["text"]}',
        ]})

    def test_hybrid_does_not_follow_redirects(self):
        query, rows = sample()
        with local_ollama([], status=307) as requests:
            ranked = retrieval.rank_semantic(query, rows, ticker='ACME', event_date='2026-06-02')
        self.assertEqual(ranked, [rows[4]])
        self.assertEqual([path for path, _ in requests], ['/api/tags', '/api/embed'])

    def test_hybrid_with_missing_model_does_not_submit_any_text(self):
        query, rows = sample()
        with local_ollama([], installed=False) as requests:
            ranked = retrieval.rank_semantic(query, rows, ticker='ACME', event_date='2026-06-02')
        self.assertEqual(ranked, [rows[4]])
        self.assertEqual(requests, [('/api/tags', None)])

    def test_hybrid_rejects_remote_model_metadata(self):
        query, rows = sample()
        with local_ollama([[1, 0], [1, 0], [1, 0]], remote=True) as requests:
            ranked = retrieval.rank_semantic(query, rows, ticker='ACME', event_date='2026-06-02')
        self.assertEqual(ranked, [rows[4]])
        self.assertEqual(requests, [('/api/tags', None)])

    def test_hybrid_malformed_embeddings_fall_back_atomically(self):
        query, rows = sample()
        for bad in ([1], [True, 0], [0, 0], [float('nan'), 1], [float('inf'), 1]):
            with self.subTest(bad=bad), local_ollama([[1, 0], [1, 0], bad]) as requests:
                ranked = retrieval.rank_semantic(query, rows, ticker='ACME', event_date='2026-06-02')
                self.assertEqual(ranked, [rows[4]])
                self.assertEqual(len(requests), 2)

    def test_exact_search_does_not_match_a_word_truncated_into_the_query(self):
        query = 'wholesale sale was canceled'
        prefix = ' ' * (retrieval.MAX_TEXT_CHARS - len(query))
        candidate = dict(ticker='ACME', event_date='2026-06-02', text=prefix + query + 'ing')
        self.assertEqual(retrieval.rank_semantic(query, [candidate], ticker='ACME', event_date='2026-06-02'), [])

    def test_hybrid_bounds_input_batch_and_return_count(self):
        query, rows = sample()
        row = rows[2]
        count = retrieval.MAX_EMBED_CANDIDATES
        candidates = [{**row, 'id': i, 'text': row['text'] * 100} for i in range(count + 10)]
        with local_ollama([[1, 0]] * (count + 1)) as requests:
            ranked = retrieval.rank_semantic(query, candidates, ticker='ACME', event_date='2026-06-02')
        self.assertEqual(ranked, candidates[:retrieval.MAX_MATCHES])
        inputs = requests[1][1]['input']
        self.assertEqual(len(inputs), count + 1)
        self.assertLessEqual(max(len(text) for text in inputs), retrieval.MAX_TEXT_CHARS + len('search_document: '))
