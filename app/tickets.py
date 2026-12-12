import hashlib
import json
import time
import uuid

from app.config import REPLAY
from app.db import db
from demo_site.routes import apply_staged, demo_slug

RECHECK_SECONDS = 60
WATCH_STATES = {"Sent to developer", "Deployed (staged, demo pages only)", "Reopened"}
VERIFIED = {"verified_two_engines", "verified_single_engine"}


class TicketActionError(Exception):
    pass


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _row(table, identifier):
    # Table names are internal constants at the call sites.
    with db() as connection:
        row = connection.execute(f"SELECT * FROM {table} WHERE id = ?", (identifier,)).fetchone()
    return dict(row) if row else None


def get_scan(identifier):
    scan = _row("scans", identifier)
    if scan and scan["summary"]:
        scan["summary"] = json.loads(scan["summary"])
    return scan


def get_ticket(identifier):
    ticket = _row("tickets", identifier)
    if ticket:
        ticket["payload"] = json.loads(ticket["payload"])
        with db() as connection:
            ticket["events"] = connection.execute(
                "SELECT state, created_at FROM ticket_events WHERE ticket_id = ? ORDER BY id", (identifier,)
            ).fetchall()
    return ticket


def create_scan(url, note):
    identifier = uuid.uuid4().hex
    with db() as connection:
        connection.execute("INSERT INTO scans (id, url, note, state) VALUES (?, ?, ?, 'Reported')",
                           (identifier, url, note))
    return identifier


def scan_state(identifier, state, *, error=None):
    with db() as connection:
        connection.execute("UPDATE scans SET state = ?, error = ? WHERE id = ?", (state, error, identifier))


def _event(connection, identifier, state):
    connection.execute("INSERT INTO ticket_events (ticket_id, state) VALUES (?, ?)", (identifier, state))


def _transition(connection, ticket, state, message=None):
    due = time.time() + RECHECK_SECONDS if state in WATCH_STATES and not REPLAY else None
    connection.execute("""
        UPDATE tickets SET state = ?, live_message = ?, due = ?, checking = 0 WHERE id = ?
    """, (state, message, due, ticket["id"]))
    if ticket["state"] != state:
        _event(connection, ticket["id"], state)


def _register(connection, scan, final_url, item, record):
    proposal = record["proposal"]
    fingerprint = hashlib.sha256(_json([scan["url"], final_url, proposal["operations"]]).encode()).hexdigest()
    existing = connection.execute("SELECT * FROM tickets WHERE fingerprint = ?", (fingerprint,)).fetchone()
    if existing:
        identifier = existing["id"]
        payload = json.loads(existing["payload"])
        if record not in payload["records"]:
            payload["records"].append(record)
        if (existing["state"] == "Fix drafted" and
                record["verification"]["verdict"] in VERIFIED and not proposal["needs_review"]):
            _transition(connection, existing, "Verified in sandbox")
        if not REPLAY and not existing["checking"] and existing["state"] in {"Verified live", "Closed"}:
            _transition(connection, existing, "Reopened", "A fresh report found the targeted issue again.")
        connection.execute("UPDATE tickets SET payload = ? WHERE id = ?", (_json(payload), identifier))
    else:
        identifier = uuid.uuid4().hex
        sandbox_passed = record["verification"]["verdict"] in VERIFIED and not proposal["needs_review"]
        state = "Verified in sandbox" if sandbox_passed else "Fix drafted"
        connection.execute("""
            INSERT INTO tickets (id, fingerprint, url, final_url, state, payload) VALUES (?, ?, ?, ?, ?, ?)
        """, (identifier, fingerprint, scan["url"], final_url, state, _json({"records": [record]})))
        for history_state in ["Reported", "Scanned", "Fix drafted"]:
            _event(connection, identifier, history_state)
        if sandbox_passed:
            _event(connection, identifier, state)

    connection.execute("INSERT OR IGNORE INTO ticket_reports VALUES (?, ?, ?, ?)",
                       (identifier, scan["id"], item["rule_id"], _json(item["target"])))
    return identifier


def save_scan(scan, summary, attempts):
    with db() as connection:
        connection.execute("BEGIN IMMEDIATE")
        for index, record in attempts.items():
            item = summary["items"][index]
            item["ticket_id"] = _register(connection, scan, summary["final_url"], item, record)
        connection.execute("UPDATE scans SET state = 'Complete', summary = ? WHERE id = ?",
                           (_json(summary), scan["id"]))


def verified_records(ticket):
    payload = ticket["payload"]
    if isinstance(payload, str):
        payload = json.loads(payload)
    return [record for record in payload["records"] if not record["proposal"]["needs_review"]
            and record["verification"]["verdict"] in VERIFIED]


def advance(identifier, action):
    with db() as connection:
        connection.execute("BEGIN IMMEDIATE")
        ticket = connection.execute("SELECT * FROM tickets WHERE id = ?", (identifier,)).fetchone()
        if ticket is None:
            raise TicketActionError("Ticket not found.")
        if ticket["checking"]:
            raise TicketActionError("A live re-check is already running.")
        state = ticket["state"]
        if action == "sent" and state == "Verified in sandbox":
            _transition(connection, ticket, "Sent to developer",
                        "The reporter marked the ticket as shared.")
        elif action == "deploy" and state in {"Verified in sandbox", "Sent to developer", "Reopened"}:
            if REPLAY:
                raise TicketActionError("Staged changes are disabled in replay mode.")
            slug = demo_slug(ticket["url"])
            if not slug or slug != demo_slug(ticket["final_url"]):
                raise TicketActionError("Staged deployment is available on demo pages only.")
            records = verified_records(ticket)
            if not records:
                raise TicketActionError("This ticket needs a verified draft before staging.")
            try:
                apply_staged(connection, slug, records[0]["proposal"]["operations"])
            except ValueError as exc:
                raise TicketActionError(str(exc)) from exc
            _transition(connection, ticket, "Deployed (staged, demo pages only)",
                        "The selected patch was applied to the hosted staged demo page.")
        elif action == "close" and state == "Verified live":
            _transition(connection, ticket, "Closed", ticket["live_message"])
        else:
            raise TicketActionError("This action is unavailable in the current ticket state.")


def claim_recheck(identifier):
    if REPLAY:
        raise TicketActionError("Live re-checks are disabled in replay mode.")
    with db() as connection:
        connection.execute("BEGIN IMMEDIATE")
        ticket = connection.execute("SELECT * FROM tickets WHERE id = ?", (identifier,)).fetchone()
        if not ticket or not verified_records(ticket):
            raise TicketActionError("This ticket needs a verified draft before a live re-check.")
        if ticket["checking"]:
            raise TicketActionError("A live re-check is already running.")
        connection.execute("UPDATE tickets SET checking = 1 WHERE id = ?", (identifier,))


def finish_recheck(identifier, *, cleared=None, message):
    with db() as connection:
        connection.execute("BEGIN IMMEDIATE")
        ticket = connection.execute("SELECT * FROM tickets WHERE id = ?", (identifier,)).fetchone()
        state = ticket["state"]
        if cleared is True and state != "Closed":
            state = "Verified live"
        elif cleared is False and state in {"Closed", "Verified live"}:
            state = "Reopened"
        _transition(connection, ticket, state, message)


def due_tickets():
    with db() as connection:
        return [row["id"] for row in connection.execute(
            "SELECT id FROM tickets WHERE checking = 0 AND due <= ? ORDER BY due LIMIT 4", (time.time(),)
        )]
