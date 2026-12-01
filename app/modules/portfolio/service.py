from collections import defaultdict, deque
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from pydantic import BaseModel
from sqlalchemy import text

from app.core.database import get_engine
from app.modules.reports.history import record_event
from app.modules.reports.preview import PreviewResult


# Ito lang ang trade fields na ibinabalik sa React; private ang broker order ID.
class Transaction(BaseModel):
    symbol: str
    side: str
    trade_date: date
    currency: str
    quantity: Decimal
    price: Decimal
    fees: Decimal
    gross: Decimal
    net: Decimal


class Holding(BaseModel):
    symbol: str
    shares: Decimal


class HistoryPoint(BaseModel):
    date: date
    net_invested: Decimal


class Snapshot(BaseModel):
    trade_count: int
    net_invested: Decimal
    estimated_trade_value: Decimal | None
    fees: Decimal
    holdings: list[Holding]
    history: list[HistoryPoint]
    trades: list[Transaction]


# Kapag nasa DB na ang order ID, laktawan ito imbes na mag-duplicate o mag-overwrite.
INSERT = text("""
    INSERT INTO portfolio.trades
        (broker_order_id, symbol, side, trade_date, currency, quantity, price, fees, gross, net)
    VALUES (:broker_order_id, :symbol, :side, :trade_date, :currency, :quantity, :price, :fees, :gross, :net)
    ON CONFLICT (broker_order_id) DO NOTHING
""")


def save_preview(preview: PreviewResult) -> dict[str, int]:
    """Save validated trades and their import event in one transaction."""
    counts = dict(saved=0, already_saved=0, not_ready=0, report_warnings=len(preview.warnings))
    with get_engine().begin() as connection:
        # Fail clearly if the migration is missing, even when the scan is empty.
        connection.execute(text('SELECT 1 FROM portfolio.trades LIMIT 0'))
        for report in preview.reports:
            counts['report_warnings'] += len(report.warnings)
            for trade in report.trades:
                if trade.status != 'ready':
                    counts['not_ready'] += 1
                    continue
                fields = trade.model_dump(include=set(Transaction.model_fields))
                fields['broker_order_id'] = trade.order_id.lower()
                inserted = connection.execute(INSERT, fields).rowcount
                counts['saved' if inserted else 'already_saved'] += 1
        record_event(connection, 'import', files_scanned=len(preview.reports), imported=counts['saved'])
    return counts


def estimate_trade_value(trades: list[Transaction]) -> Decimal | None:
    """Estimate open positions at FIFO cost plus unused net sale proceeds."""
    if not trades:
        return None
    lots: dict[str, deque[tuple[Decimal, Decimal]]] = defaultdict(deque)
    proceeds = Decimal(0)
    # Reports only show the trade date: assume buys before sells on the same day,
    # and that later buys use available sale proceeds first.
    for trade in sorted(trades, key=lambda row: (row.trade_date, row.side != 'buy')):
        queue = lots[trade.symbol]
        if trade.side == 'buy':
            queue.append((trade.quantity, -trade.net))
            proceeds = max(Decimal(0), proceeds + trade.net)
            continue
        remaining = trade.quantity
        while remaining and queue:
            shares, cost = queue.popleft()
            if shares > remaining:
                queue.appendleft((shares - remaining, cost * (shares - remaining) / shares))
                remaining = Decimal(0)
            else:
                remaining -= shares
        if remaining:
            return None  # Missing buy confirmations: do not invent a cost basis.
        proceeds += trade.net
    open_cost = sum((cost for queue in lots.values() for _, cost in queue), Decimal(0))
    return (open_cost + proceeds).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def snapshot() -> Snapshot:
    """Buuin ang Overview at Portfolio mula sa stored trade confirmations."""
    with get_engine().connect() as connection:
        rows = connection.execute(text("""
            SELECT symbol, side, trade_date, currency, quantity, price, fees, gross, net
            FROM portfolio.trades ORDER BY trade_date DESC, broker_order_id
        """)).mappings().all()
    trades = [Transaction.model_validate(row) for row in rows]
    shares: dict[str, Decimal] = defaultdict(Decimal)
    daily: dict[date, Decimal] = defaultdict(Decimal)
    fees = Decimal(0)
    # I-total ang shares bawat ticker at signed cash bawat trade date.
    # Hindi market value ang cash history: wala itong live price feed.
    for trade in trades:
        shares[trade.symbol] += trade.quantity if trade.side == 'buy' else -trade.quantity
        daily[trade.trade_date] -= trade.net
        fees += trade.fees
    balance = Decimal(0)
    history = []
    # Running total: idagdag ang net cash ng bawat araw sa naunang balance.
    for day, amount in sorted(daily.items()):
        balance += amount
        history.append(HistoryPoint(date=day, net_invested=balance))
    return Snapshot(trade_count=len(trades), net_invested=balance, estimated_trade_value=estimate_trade_value(trades),
                    fees=fees, history=history,
                    holdings=[Holding(symbol=s, shares=q) for s, q in sorted(shares.items()) if q],
                    trades=trades)
