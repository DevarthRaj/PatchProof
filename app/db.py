import sqlite3
from contextlib import contextmanager

from app.config import DATA_DIR


@contextmanager
def db():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DATA_DIR / "patchproof.sqlite3", timeout=10)
    connection.row_factory = sqlite3.Row
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def initialize():
    with db() as connection:
        connection.executescript("""
            PRAGMA journal_mode = WAL;
            CREATE TABLE IF NOT EXISTS demo_pages (
                page TEXT PRIMARY KEY,
                state TEXT NOT NULL CHECK (state IN ('broken', 'fixed')),
                attributes TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS scans (
                id TEXT PRIMARY KEY,
                url TEXT NOT NULL,
                note TEXT NOT NULL,
                state TEXT NOT NULL,
                summary TEXT,
                error TEXT
            );
            CREATE TABLE IF NOT EXISTS websites (
                id TEXT PRIMARY KEY,
                origin TEXT UNIQUE NOT NULL,
                hidden INTEGER NOT NULL DEFAULT 0 CHECK (hidden IN (0, 1))
            );
            CREATE TABLE IF NOT EXISTS website_sublinks (
                website_id TEXT NOT NULL REFERENCES websites(id),
                url TEXT NOT NULL,
                path TEXT NOT NULL,
                label TEXT NOT NULL,
                scan_id TEXT REFERENCES scans(id),
                PRIMARY KEY (website_id, url)
            );
            CREATE TABLE IF NOT EXISTS tickets (
                id TEXT PRIMARY KEY,
                fingerprint TEXT UNIQUE NOT NULL,
                url TEXT NOT NULL,
                final_url TEXT NOT NULL,
                state TEXT NOT NULL,
                payload TEXT NOT NULL,
                live_message TEXT,
                due REAL,
                checking INTEGER NOT NULL DEFAULT 0,
                website_id TEXT REFERENCES websites(id)
            );
            CREATE TABLE IF NOT EXISTS ticket_reports (
                ticket_id TEXT NOT NULL REFERENCES tickets(id),
                scan_id TEXT NOT NULL REFERENCES scans(id),
                rule_id TEXT NOT NULL,
                target TEXT NOT NULL,
                PRIMARY KEY (ticket_id, scan_id, rule_id, target)
            );
            CREATE TABLE IF NOT EXISTS ticket_events (
                id INTEGER PRIMARY KEY,
                ticket_id TEXT NOT NULL REFERENCES tickets(id),
                state TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
        """)
        connection.execute("BEGIN IMMEDIATE")
        scan_columns = {row["name"] for row in connection.execute("PRAGMA table_info(scans)")}
        if "scope" not in scan_columns:
            connection.execute("ALTER TABLE scans ADD COLUMN scope TEXT")
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(tickets)")}
        if "website_id" not in columns:
            connection.execute("ALTER TABLE tickets ADD COLUMN website_id TEXT REFERENCES websites(id)")
        connection.execute("CREATE INDEX IF NOT EXISTS tickets_website ON tickets(website_id)")
        from app.sites import backfill_sites

        backfill_sites(connection)
        connection.execute("UPDATE tickets SET checking = 0 WHERE checking = 1")
        connection.execute("""
            UPDATE scans SET state = 'Failed', error = 'The app restarted. Submit the URL to scan again.'
            WHERE state IN ('Reported', 'Scanning', 'Scanned', 'Fix drafted', 'Sorting', 'Drafting', 'Verifying') AND summary IS NULL
        """)
