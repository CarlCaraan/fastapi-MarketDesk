import unittest
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from app.modules.portfolio.service import estimate_trade_value


def trade(side, symbol, day, quantity, net):
    return SimpleNamespace(side=side, symbol=symbol, trade_date=date(2026, 11, day),
                           quantity=Decimal(quantity), net=Decimal(net))


class TradeValueTests(unittest.TestCase):
    def test_full_sale_remains_cash_and_later_buy_reuses_it(self):
        rows = [trade('buy', 'XYZ', 1, '1', '-49.99'), trade('buy', 'ABC', 2, '1', '-365.13'),
                trade('sell', 'XYZ', 2, '1', '53.90')]
        self.assertEqual(estimate_trade_value(rows), Decimal('419.03'))
        self.assertEqual(estimate_trade_value(rows + [trade('buy', 'XYZ', 3, '1', '-50')]), Decimal('419.03'))

    def test_partial_sale_retains_remaining_cost(self):
        self.assertEqual(estimate_trade_value([trade('buy', 'XYZ', 1, '2', '-100'),
                         trade('sell', 'XYZ', 2, '0.5', '30')]), Decimal('105.00'))

    def test_incomplete_trade_coverage_cannot_estimate(self):
        self.assertIsNone(estimate_trade_value([trade('sell', 'XYZ', 2, '1', '30')]))
        self.assertIsNone(estimate_trade_value([]))
