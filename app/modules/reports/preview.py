"""Read-only preview for the known Gotrade trade confirmation layout.

Flow: scan local PDFs → extract text → parse and validate trade rows →
flag duplicates → return a preview. Nothing is written to the database.
"""

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from typing import Literal

import pdfplumber
from pydantic import BaseModel, Field

# Accept signed amounts and fractional shares, with optional thousands separators.
NUMBER = r'[+-]?(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?'
# Match the known column order. Commission can wrap onto the next line.
TRADE = re.compile(
    rf'(buy|sell) ({NUMBER}) ([A-Z]{{3}}) ({NUMBER}) ({NUMBER}) '
    rf'commission:(?: ({NUMBER}))? ({NUMBER}) ([A-Za-z]{{3}} [0-9]{{1,2}}, [0-9]{{4}})', re.I
)
ORDER = re.compile(r'ORDER ID:\s*([a-zA-Z0-9-]{1,80})')
SYMBOL = re.compile(r'SYMBOL:\s*([A-Z0-9][A-Z0-9.\-]{0,14})')
# Bound how much is read and parsed per PDF.
MAX_BYTES = 5 * 1024 * 1024
MAX_PAGES = 35


class TradePreview(BaseModel):
    """One extracted trade with its source page and validation status."""

    # Keep the broker order ID for duplicate checks, but omit it from API output.
    order_id: str = Field(exclude=True)
    page: int
    symbol: str
    side: str
    trade_date: date
    currency: str
    quantity: Decimal
    price: Decimal
    fees: Decimal
    gross: Decimal
    net: Decimal
    status: Literal['ready', 'needs_review', 'possible_duplicate'] = 'ready'
    warnings: list[str] = Field(default_factory=list)


class ReportPreview(BaseModel):
    """Preview for one PDF, including warnings about rows we could not extract."""

    filename: str = ''
    trades: list[TradePreview] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class PreviewResult(BaseModel):
    """All report previews and warnings that apply to the entire scan."""

    reports: list[ReportPreview] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


def number(value: str) -> Decimal:
    """Convert PDF text to Decimal without losing cents or fractional shares."""
    if len(value) > 28:
        raise ValueError('Numeric limit exceeded')
    return Decimal(value.replace(',', ''))


def parse_pages(pages: list[str]) -> ReportPreview:
    """Parse and validate the text extracted from one Gotrade PDF."""
    report = ReportPreview()
    # Ayusin ang spaces pero itabi ang page number para sa preview.
    # Pagsamahin ang pages para mabasa ang order na tumawid sa next page.
    entries = [(page, ' '.join(line.split())) for page, text in enumerate(pages, 1)
               for line in text.splitlines() if line.strip()]
    markers = [i for i, (_, line) in enumerate(entries) if line.startswith('ORDER ID:')]
    for start, end in zip(markers, markers[1:] + [len(entries)]):
        # Start at ORDER ID, stop at the next one, and ignore the BUY/SELL header.
        block = entries[start:end]
        order = ORDER.fullmatch(block[0][1])
        symbols = [match[1] for _, line in block if (match := SYMBOL.fullmatch(line))]
        candidates = [(i, page, line) for i, (page, line) in enumerate(block)
                      if re.match(r'^(buy|sell)\b', line, re.I) and not line.upper().startswith('BUY/SELL')]
        if not order or len(symbols) != 1 or len(candidates) != 1:
            report.warnings.append(f'Page {block[0][0]}: trade block needs review; expected one symbol and one trade row.')
            continue
        i, page, line = candidates[0]
        match = TRADE.fullmatch(line)
        if not match:
            report.warnings.append(f'Page {page}: trade row format not recognized; no values inferred.')
            continue
        side, quantity, currency, price, gross, fee, net, traded = match.groups()
        # Read a wrapped fee only if the next line in this block is a number.
        if fee is None and i + 1 < len(block) and re.fullmatch(NUMBER, block[i + 1][1]):
            fee = block[i + 1][1]
        if fee is None:
            report.warnings.append(f'Page {page}: commission could not be read.')
            continue
        try:
            fee_amount = number(fee)
            side = side.lower()
            shares = number(quantity)
            # Gotrade can print negative shares for sells. Store the magnitude;
            # the side determines whether the portfolio adds or subtracts it.
            if side == 'sell':
                shares = abs(shares)
            row = TradePreview(order_id=order[1], page=page, symbol=symbols[0], side=side,
                               trade_date=datetime.strptime(traded, '%b %d, %Y').date(), currency=currency.upper(),
                               quantity=shares, price=number(price), fees=abs(fee_amount),
                               gross=number(gross), net=number(net))
            # A buy is a cash outflow (negative); a sell is an inflow (positive).
            # Allow one cent of rounding on gross; commission reduces net cash.
            sign = -1 if row.side == 'buy' else 1
            if row.currency != 'USD' or row.quantity <= 0 or row.price <= 0:
                row.warnings.append('Unexpected currency, quantity, or price.')
            if abs(row.gross * sign - row.quantity * row.price) > Decimal('0.01'):
                row.warnings.append('Gross amount does not match quantity × price.')
            if row.net != row.gross - row.fees or fee_amount > 0 or row.net * sign <= 0:
                row.warnings.append('Net amount or commission sign did not reconcile.')
            if not any(re.search(r'\bEquity executed\b', text, re.I) for _, text in block[i+1:]):
                row.warnings.append('Executed equity status was not confirmed.')
            if row.warnings:
                # Parsed rows remain visible, but uncertain ones are not Ready.
                row.status = 'needs_review'
            report.trades.append(row)
        except (ValueError, InvalidOperation):
            report.warnings.append(f'Page {page}: date or amount could not be validated.')
    if not markers:
        report.warnings.append('No supported trade confirmation blocks found. Scanned or other statement layouts need manual review.')
    return report


def read_pages(data: bytes) -> list[str]:
    """Extract the PDF's text layer in memory; no OCR or AI is used."""
    with pdfplumber.open(BytesIO(data)) as document:
        if len(document.pages) > MAX_PAGES:
            raise ValueError('Page limit exceeded')
        return [page.extract_text(x_tolerance=1) or '' for page in document.pages]


def scan_reports(folder: Path) -> PreviewResult:
    """Scan local PDF files and check for duplicates within this scan only."""
    result = PreviewResult()
    if not folder.exists():
        return result
    files = sorted(
        (p for p in folder.iterdir() if p.name.casefold().endswith('.pdf') and not p.is_symlink() and p.is_file()),
        key=lambda p: (p.name.casefold(), p.name),
    )
    seen: set[bytes] = set()
    orders: dict[str, list[TradePreview]] = {}
    for path in files:
        report = ReportPreview(filename=path.name)
        try:
            # Read one byte past the limit to detect oversized files.
            with path.open('rb') as file:
                data = file.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                report.warnings.append('PDF exceeds the 5 MB preview limit.')
            else:
                # A byte-for-byte copy has the same hash even if renamed.
                digest = sha256(data).digest()
                if digest in seen:
                    report.warnings.append('Duplicate file skipped (identical PDF bytes).')
                else:
                    seen.add(digest)
                    report = parse_pages(read_pages(data))
                    report.filename = path.name
                    for trade in report.trades:
                        orders.setdefault(trade.order_id.lower(), []).append(trade)
        except Exception:
            # PDF decoder errors can contain document data; do not return or log them here.
            report.warnings.append('PDF could not be read (invalid, locked, or over the page limit).')
        result.reports.append(report)
    # Different PDFs may still contain the same order. Keep both rows visible,
    # and do not replace an existing Needs review status with a duplicate flag.
    for trades in orders.values():
        if len(trades) > 1:
            for trade in trades:
                if trade.status == 'ready':
                    trade.status = 'possible_duplicate'
                trade.warnings.append('The same broker order ID appears more than once in this scan.')
    return result
