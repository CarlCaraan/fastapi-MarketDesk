import unittest
from datetime import datetime, timedelta, timezone
from io import BytesIO
from unittest.mock import patch

from fastapi.testclient import TestClient
from main import app


def item(title, date, url='https://example.com/story', source='Example'):
    return f'<item><title>{title} - {source}</title><source>{source}</source><link>{url}</link><pubDate>{date:%a, %d %b %Y %H:%M:%S GMT}</pubDate><description><![CDATA[<p>A short source excerpt.</p>]]></description></item>'


def ticker_articles(*items):
    from app.modules.news import service

    markup = ('<rss><channel>' + ''.join(items) + '</channel></rss>').encode()
    with patch.dict(service._cache, clear=True), patch('urllib.request.urlopen', return_value=BytesIO(markup)):
        return service.snapshot((), 'NVDA')['articles']


class NewsTests(unittest.TestCase):
    def test_quote_templates_are_not_news_even_behind_aggregator_links(self):
        now = datetime.now(timezone.utc)
        titles = [
            ('ANT Stock Price | Ant Group Stock Quote', 'MarketWatch'),
            ('Microsoft Stock Price Today | Quotes &amp; News', 'Moomoo'),
            ('Microsoft Stock Price and Data', 'Business Insider'),
            ('MSFT Stock Quote Price and Forecast', 'CNN'),
            ('Tesla Stock Quotes, Company News And Chart Analysis', 'Investor’s Business Daily'),
        ]
        actual = 'Why Microsoft stock price fell today | CNN Business'
        rows = ticker_articles(*(item(title, now, f'https://news.google.com/rss/articles/{i}', source)
                                  for i, (title, source) in enumerate(titles)),
                               item(actual, now, 'https://www.cnn.com/2026/12/08/investing/microsoft-stocks'))
        self.assertEqual([row['title'] for row in rows], [actual])

    def test_snapshot_excludes_quote_pages_but_keeps_options_reporting(self):
        now = datetime.now(timezone.utc)
        headline = 'Nvidia options traders brace for a big move after earnings'
        rows = ticker_articles(
            item('NVDA Dec 2026 114.000 put (NVDA261204P00114000) Stock Price, News, Quote &amp; History',
                 now, 'https://news.google.com/rss/articles/option', 'Yahoo! Finance Canada'),
            item('NVDA Dec 2026 146.000 call', now, 'https://ca.finance.yahoo.com/quote/NVDA261204C00146000/'),
            item('Invesco NASDAQ 100 ETF (QQQM) Stock Price, News, Quote &amp; History',
                 now, 'https://news.google.com/rss/articles/etf', 'Yahoo Finance'),
            item(headline, now, 'https://finance.yahoo.com/news/nvidia-options-traders.html', 'Yahoo Finance'),
        )
        self.assertEqual([row['title'] for row in rows], [headline])

    def test_snapshot_groups_near_duplicate_headlines_from_distinct_publishers(self):
        now = datetime.now(timezone.utc)
        primary = 'Nvidia shares surge after record quarterly revenue beats Wall Street estimates'
        alternate = 'Nvidia shares surge as record quarterly revenue beats Wall Street estimates'
        alternate_url = 'https://publisher-b.example/nvidia'
        rows = ticker_articles(
            item(alternate, now - timedelta(minutes=5), alternate_url, 'Publisher B'),
            item(primary, now - timedelta(minutes=1), 'https://publisher-a.example/nvidia', 'Publisher A'),
        )
        self.assertEqual([row['title'] for row in rows], [primary])
        self.assertEqual(rows[0]['also_covered_by'], [
            {'title': alternate, 'source': 'Publisher B', 'url': alternate_url},
        ])

    def test_snapshot_keeps_only_one_alternate_per_publisher(self):
        now = datetime.now(timezone.utc)
        title = 'Nvidia shares surge after record quarterly revenue beats Wall Street estimates'
        latest_alternate = 'https://publisher-b.example/latest'
        rows = ticker_articles(
            item(title, now - timedelta(minutes=3), 'https://publisher-b.example/older', 'Publisher B'),
            item(title, now - timedelta(minutes=1), 'https://publisher-a.example/nvidia', 'Publisher A'),
            item(title, now - timedelta(minutes=2), latest_alternate, 'Publisher B'),
            item(title, now - timedelta(minutes=4), latest_alternate + '#rss', 'Aggregator'),
        )
        self.assertEqual(rows[0]['also_covered_by'], [
            {'title': title, 'source': 'Publisher B', 'url': latest_alternate},
        ])

    def test_snapshot_keeps_distinct_earnings_events_for_the_same_ticker(self):
        now = datetime.now(timezone.utc)
        titles = [
            'Nvidia Q2 earnings: EPS of +$0.12 as quarterly revenue beats estimates',
            'Nvidia Q2 earnings: EPS of -$0.12 as quarterly revenue beats estimates',
            'Nvidia Q1 earnings: EPS of +$0.12 as quarterly revenue beats estimates',
            'Nvidia shares to move after earnings',
            'Nvidia shares move after earnings',
        ]
        rows = ticker_articles(*(
            item(title, now - timedelta(minutes=index + 1), f'https://publisher-{index}.example/story', f'Publisher {index}')
            for index, title in enumerate(titles)
        ))
        self.assertEqual([row['title'] for row in rows], titles)
        self.assertTrue(all(row['also_covered_by'] == [] for row in rows))

    def test_ticker_filter_uses_only_the_selected_ticker_search(self):
        from app.modules.news import service

        now = datetime.now(timezone.utc)
        markup = ('<rss><channel>' + item('NVDA earnings', now - timedelta(minutes=1))
                  + item('NVDA earnings', now - timedelta(minutes=2), 'https://publisher-b.example/earnings', 'Publisher B')
                  + item('NVDA earnings', now - timedelta(hours=49), 'https://publisher-c.example/earnings', 'Publisher C')
                  + item('NVDA earnings', now + timedelta(hours=1), 'https://publisher-d.example/earnings', 'Publisher D')
                  + '</channel></rss>').encode()
        origin = 'http://localhost:5173'
        with TestClient(app, base_url=origin, client=('127.0.0.1', 1234), headers={'Origin': origin, 'Sec-Fetch-Site': 'same-origin'}) as client, \
             patch('app.modules.auth.dependencies.get_session', return_value='Owner'), \
             patch.dict(service._cache, clear=True), \
             patch('urllib.request.urlopen', return_value=BytesIO(markup)) as fetch:
            reply = client.get('/api/v1/news', params={'symbols': 'ANT,NVDA,TTWO', 'ticker': 'NVDA'})
            self.assertEqual(reply.status_code, 200)
            articles = reply.json()['articles']
            self.assertEqual([row['group'] for row in articles], ['watch'])
            self.assertEqual(articles[0]['also_covered_by'], [
                {'title': 'NVDA earnings', 'source': 'Publisher B', 'url': 'https://publisher-b.example/earnings'},
            ])
            fetch.assert_called_once()
            self.assertIn('%22NVDA%22', fetch.call_args.args[0].full_url)
            self.assertNotIn('TTWO', fetch.call_args.args[0].full_url)
            self.assertEqual(client.get('/api/v1/news', params={'ticker': 'bad/ticker'}).status_code, 422)

    def test_signed_in_feed_excludes_old_future_duplicate_and_unsafe_items(self):
        now = datetime.now(timezone.utc)
        markup = ('<rss><channel>' + item('NVDA earnings', now - timedelta(minutes=4))
                  + item('NVDA earnings', now - timedelta(minutes=5), 'https://example.com/duplicate')
                  + item('Old headline', now - timedelta(hours=49))
                  + item('Future headline', now + timedelta(hours=1))
                  + item('Unsafe headline', now, 'javascript:alert(0)') + '</channel></rss>').encode()
        origin = 'http://localhost:5173'
        with TestClient(app, base_url=origin, client=('127.0.0.1', 1234), headers={'Origin': origin, 'Sec-Fetch-Site': 'same-origin'}) as client:
            url = '/api/v1/news?symbols=NVDA'
            self.assertEqual(client.get(url).status_code, 401)
            with patch('app.modules.auth.dependencies.get_session', return_value='Owner'), patch('urllib.request.urlopen', side_effect=lambda *args, **kwargs: BytesIO(markup)):
                reply = client.get(url)
            self.assertEqual(reply.status_code, 200)
            self.assertEqual([a['title'] for a in reply.json()['articles']], ['NVDA earnings'])
            self.assertEqual(reply.json()['articles'][0]['source'], 'Example')
