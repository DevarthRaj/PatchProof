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
            CREATE TABLE IF NOT EXISTS tickets (
                id TEXT PRIMARY KEY,
                fingerprint TEXT UNIQUE NOT NULL,
                url TEXT NOT NULL,
                final_url TEXT NOT NULL,
                state TEXT NOT NULL,
                payload TEXT NOT NULL,
                live_message TEXT,
                due REAL,
                checking INTEGER NOT NULL DEFAULT 0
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
        connection.execute("UPDATE tickets SET checking = 0 WHERE checking = 1")
        connection.execute("""
            UPDATE scans SET state = 'Failed', error = 'The app restarted. Submit the URL to scan again.'
            WHERE state IN ('Reported', 'Scanning', 'Scanned', 'Fix drafted') AND summary IS NULL
        """)
