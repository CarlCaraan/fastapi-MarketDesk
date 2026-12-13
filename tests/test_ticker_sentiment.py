import unittest


class TickerSentimentTests(unittest.TestCase):
    def test_pdf_band_boundaries(self):
        from app.modules.research.chart.ticker_sentiment import sentiment_band
        for low, high, label in [(0, 24, 'extreme_fear'), (25, 44, 'fear'), (45, 55, 'neutral'),
                                 (56, 74, 'greed'), (75, 100, 'extreme_greed')]:
            for score in (low, high):
                self.assertEqual(sentiment_band(score), label)

    def test_bounded_repeatable_components_and_direction(self):
        from app.modules.research.chart.ticker_sentiment import ticker_sentiment
        for closes, expected, band in [([100] * 21, 50, 'neutral'), (list(range(80, 122, 2)), 100, 'extreme_greed'),
                                      (list(range(120, 78, -2)), 0, 'extreme_fear')]:
            with self.subTest(band=band):
                result = ticker_sentiment(closes, prior_low=min(closes[:-1]), prior_high=max(closes[:-1]))
                self.assertEqual((result['score'], result['band']), (expected, band))
                self.assertEqual(set(result['components']), {'range_position', 'momentum', 'rsi14'})
                self.assertTrue(all(0 <= value <= 100 for value in result['components'].values()))

    def test_components_use_preceding_range_and_five_session_close(self):
        from app.modules.research.chart.ticker_sentiment import ticker_sentiment
        result = ticker_sentiment([100] * 20 + [101], prior_low=90, prior_high=110)
        self.assertEqual(result, {'score': 72, 'band': 'greed',
                                  'components': {'range_position': 55, 'momentum': 60, 'rsi14': 100}})
