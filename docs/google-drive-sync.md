# Google Drive sync, backup and restore

Optional. MarketDesk on the PC and MarketMind on the phone keep the same records through the owner's own Google Drive. There is no server in between.

## What it does

| Part | How it works |
| --- | --- |
| Sync | By itself while MarketDesk is open, or with **Sync now**. Each app writes its own file in the folder `MarketMind Sync` and merges the other one, record by record |
| Backup | Once a day when something changed, or with **Back up now**, in the folder `MarketDesk Backups`. The newest 10 of each PC stay |
| Restore | From a backup of MarketDesk, a backup of MarketMind, or a copy that was kept on this PC before a change |

It includes trades, deposits, withdrawals, account value, target, expenses, watchlist, own chart patterns, saved news and the Market Emailer settings. It never includes the PIN, Alpaca keys, the SEC contact or PDF files.

## Protection

- Every file is encrypted on the PC before the upload, with the sync password. **Nobody can recover a forgotten one.**
- MarketDesk asks Google for the `drive.file` permission only. It can reach the files of MarketDesk and MarketMind, and nothing else in the Drive.
- The Google sign-in and the key are saved encrypted by Windows, as the Alpaca keys are.
- The first sync, and one that deletes many records, shows the changes and waits for a yes.
- If both sides changed the same record, the owner picks one. Nothing is guessed, and no clock is used.
- Trades are only added, never changed or deleted.
- Before a change or a delete, and before a restore, an encrypted copy of all records goes to `local_backups`. The newest 10 stay.

## Set up

1. Back up the database first: `pg_dump -U postgres -Fc -f before-sync.dump marketdesk`.
2. Install the new package: `python -m pip install -r requirements.txt`.
3. As the database owner, run `sql/017_drive_sync.sql`.
4. In [Google Cloud](https://console.cloud.google.com/auth/clients), in **the same project as MarketMind**, choose **Create client**, then **Desktop app**. This is free.
5. Type the client ID and client secret in `.env`, as `.env.example` shows. Never commit them or send them to anyone.
6. Restart MarketDesk, open **Settings**, then **Google Drive**, and choose **Connect Google Drive**.
7. Choose a sync password. In MarketMind, open **Backup**, turn on the sync and type the same one.

To test with made-up records, use another database, and set `MARKETDESK_SYNC_FOLDER=MarketMind Dev Sync`.

## Code

`app/modules/sync/`: `merge.py` has the rules, `records.py` reads and writes the database, `sealed.py` is the encrypted file, `google.py` is the sign-in and the Drive, `backup.py` is the backup file, and `service.py` puts them together. MarketMind has the same rules, and `tests/fixtures/sync-cases.json` is the same in both.

The tests of the database need a throwaway one and `MARKETDESK_TEST_SYNC=1`.
