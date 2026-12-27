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
TRADE_WITHOUT_FEE = re.compile(
    rf'(buy|sell) ({NUMBER}) ([A-Z]{{3}}) ({NUMBER}) ({NUMBER}) '
    rf'({NUMBER}) ([A-Za-z]{{3}} [0-9]{{1,2}}, [0-9]{{4}})', re.I
)
TRADE_HEADER = ['GROSS NET', 'BUY/SELL QTY CURRENCY PRICE FEES TRADE DATE', 'AMOUNT AMOUNT']
ORDER = re.compile(r'ORDER ID:\s*([a-zA-Z0-9-]{1,80})')
SYMBOL = re.compile(r'SYMBOL:\s*([A-Z0-9][A-Z0-9.\-]{0,14})')
# Bound how much is read and parsed per PDF.
MAX_BYTES = 5 * 1024 * 1024
MAX_PAGES = 35
# Page text from the last scan, by file hash, so Import does not extract it again.
# In memory only: it holds private trade data and resets when the API restarts.
_page_texts: dict[bytes, list[str]] = {}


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
    fill_count: int = 1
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
        if not order or len(symbols) != 1 or not candidates or sum(
            line.startswith('SYMBOL:') for _, line in block
        ) != 1:
            report.warnings.append(f'Page {block[0][0]}: trade block needs review; expected one order, one symbol, and at least one fill.')
            continue
        lines = [line.upper() for _, line in block]
        candidate_indexes = {i for i, _, _ in candidates}
        header_rows = {i + len(TRADE_HEADER) for i in range(len(lines))
                       if lines[i:i + len(TRADE_HEADER)] == TRADE_HEADER}
        if not header_rows <= candidate_indexes:
            report.warnings.append(f'Page {block[0][0]}: expected a fill after the trade header; no partial order imported.')
            continue
        fills = []
        limits = [idx for idx, _, _ in candidates[1:]] + [len(block)]
        for (i, page, line), limit in zip(candidates, limits):
            try:
                fills.append(parse_fill(order[1], symbols[0], page, line, block[i + 1:limit], i in header_rows))
            except FillFormatError as error:
                report.warnings.append(f'Page {page}: {error} No partial order imported.')
                break
            except (ValueError, InvalidOperation):
                report.warnings.append(f'Page {page}: date or amount could not be validated. No partial order imported.')
                break
        if len(fills) != len(candidates):
            continue
        first = fills[0]
        if len(fills) == 1:
            report.trades.append(first)
        elif any(fill.warnings for fill in fills) or len({(fill.side, fill.currency, fill.trade_date) for fill in fills}) != 1:
            report.warnings.append(f'Page {first.page}: split order needs review; fills are inconsistent or failed validation. No partial order imported.')
        else:
            # Sum signed cash as printed; weight execution prices by shares.
            total = sum(fill.quantity for fill in fills)
            report.trades.append(first.model_copy(update=dict(
                fill_count=len(fills), quantity=total,
                price=sum(fill.quantity * fill.price for fill in fills) / total,
                gross=sum(fill.gross for fill in fills), fees=sum(fill.fees for fill in fills),
                net=sum(fill.net for fill in fills),
            )))
    if not markers:
        report.warnings.append('No supported trade confirmation blocks found. Scanned or other statement layouts need manual review.')
    return report


class FillFormatError(ValueError):
    """Safe preview warning for a fill we could not parse."""


def parse_fill(order_id: str, symbol: str, page: int, line: str,
               following: list[tuple[int, str]], known_header: bool) -> TradePreview:
    match = TRADE.fullmatch(line)
    if match:
        side, quantity, currency, price, gross, fee, net, traded = match.groups()
        # The caller passes only lines belonging to this fill, not the next fill.
        if fee is None and following and re.fullmatch(NUMBER, following[0][1]):
            fee = following[0][1]
        if fee is None:
            raise FillFormatError('Commission could not be read.')
    elif known_header and (match := TRADE_WITHOUT_FEE.fullmatch(line)):
        side, quantity, currency, price, gross, net, traded = match.groups()
        if number(gross) != number(net) or (following and re.fullmatch(NUMBER, following[0][1])):
            raise FillFormatError('Blank fee column did not reconcile.')
        fee = '0'
    else:
        raise FillFormatError('Trade row format not recognized.')

    fee_amount = number(fee)
    side = side.lower()
    shares = number(quantity)
    # Gotrade prints negative sell shares; the side controls the portfolio sign.
    row = TradePreview(order_id=order_id, page=page, symbol=symbol, side=side,
                       trade_date=datetime.strptime(traded, '%b %d, %Y').date(), currency=currency.upper(),
                       quantity=abs(shares) if side == 'sell' else shares, price=number(price),
                       fees=abs(fee_amount), gross=number(gross), net=number(net))
    sign = -1 if side == 'buy' else 1
    if row.currency != 'USD' or row.quantity <= 0 or row.price <= 0:
        row.warnings.append('Unexpected currency, quantity, or price.')
    if abs(row.gross * sign - row.quantity * row.price) > Decimal('0.01'):
        row.warnings.append('Gross amount does not match quantity × price.')
    if row.net != row.gross - row.fees or fee_amount > 0 or row.net * sign <= 0:
        row.warnings.append('Net amount or commission sign did not reconcile.')
    if sum(bool(re.search(r'\bEquity executed\b', text, re.I)) for _, text in following) != 1:
        row.warnings.append('Executed equity status was not confirmed.')
    if row.warnings:
        row.status = 'needs_review'
    return row


def read_pages(data: bytes) -> list[str]:
    """Extract the PDF's text layer in memory; no OCR or AI is used."""
    with pdfplumber.open(BytesIO(data)) as document:
        if len(document.pages) > MAX_PAGES:
            raise ValueError('Page limit exceeded')
        return [page.extract_text(x_tolerance=1) or '' for page in document.pages]


def scan_reports(folder: Path) -> PreviewResult:
    """Scan local PDF files and check for duplicates within this scan only."""
    global _page_texts
    result = PreviewResult()
    if not folder.exists():
        return result
    files = sorted(
        (p for p in folder.iterdir() if p.name.casefold().endswith('.pdf') and not p.is_symlink() and p.is_file()),
        key=lambda p: (p.name.casefold(), p.name),
    )
    seen: set[bytes] = set()
    texts: dict[bytes, list[str]] = {}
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
                    pages = _page_texts.get(digest)
                    if pages is None:
                        pages = read_pages(data)
                    texts[digest] = pages
                    report = parse_pages(pages)
                    report.filename = path.name
                    for trade in report.trades:
                        orders.setdefault(trade.order_id.lower(), []).append(trade)
        except Exception:
            # PDF decoder errors can contain document data; do not return or log them here.
            report.warnings.append('PDF could not be read (invalid, locked, or over the page limit).')
        result.reports.append(report)
    _page_texts = texts  # Drop text for files no longer in the folder.
    # Different PDFs may still contain the same order. Keep both rows visible,
    # and do not replace an existing Needs review status with a duplicate flag.
    for trades in orders.values():
        if len(trades) > 1:
            for trade in trades:
                if trade.status == 'ready':
                    trade.status = 'possible_duplicate'
                trade.warnings.append('The same broker order ID appears more than once in this scan.')
    return result
