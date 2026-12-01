"""Import validated local Gotrade trade confirmations using the app database role."""
from sqlalchemy.exc import SQLAlchemyError

from app.modules.portfolio.service import save_preview, snapshot
from app.modules.reports.router import REPORTS_DIR
from app.modules.reports.preview import scan_reports


def main():
    try:
        counts = save_preview(scan_reports(REPORTS_DIR))
        total = snapshot().trade_count
    except (SQLAlchemyError, OSError, ValueError):
        raise SystemExit('Import unavailable: check DB connectivity and apply sql/002_portfolio.sql and sql/009_report_history.sql as admin.') from None
    print(*(f'{key}={value}' for key, value in counts.items()), f'verified_total={total}')


if __name__ == '__main__':
    main()
