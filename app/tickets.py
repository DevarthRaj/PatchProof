import hashlib
import json
import time
import uuid

from app.config import REPLAY
from app.db import db
from app.sites import register_site, save_sublinks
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


def completed_scan_page(before=0, limit=5):
    with db() as connection:
        rows = connection.execute("""
            SELECT rowid AS sequence, id, url, summary FROM scans
            WHERE state = 'Complete' AND summary IS NOT NULL AND (? = 0 OR rowid < ?)
            ORDER BY rowid DESC LIMIT ?
        """, (before, before, limit + 1)).fetchall()
    scans = [{**dict(row), "summary": json.loads(row["summary"])} for row in rows[:limit]]
    return scans, scans[-1]["sequence"] if len(rows) > limit else None


def get_ticket(identifier):
    ticket = _row("tickets", identifier)
    if ticket:
        ticket["payload"] = json.loads(ticket["payload"])
        with db() as connection:
            ticket["events"] = connection.execute(
                "SELECT state, created_at FROM ticket_events WHERE ticket_id = ? ORDER BY id", (identifier,)
            ).fetchall()
    return ticket


def create_scan(url, note, *, scope=None):
    identifier = uuid.uuid4().hex
    with db() as connection:
        connection.execute("INSERT INTO scans (id, url, note, state, scope) VALUES (?, ?, ?, 'Reported', ?)",
                           (identifier, url, note, scope))
    return identifier


def scan_state(identifier, state, *, error=None):
    with db() as connection:
        connection.execute("UPDATE scans SET state = ?, error = ? WHERE id = ?", (state, error, identifier))


def _event(connection, identifier, state):
    connection.execute("INSERT INTO ticket_events (ticket_id, state) VALUES (?, ?)", (identifier, state))


def record_event(identifier, state):
    with db() as connection:
        _event(connection, identifier, state)


def _transition(connection, ticket, state, message=None):
    due = time.time() + RECHECK_SECONDS if state in WATCH_STATES and not REPLAY else None
    connection.execute("""
        UPDATE tickets SET state = ?, live_message = ?, due = ?, checking = 0 WHERE id = ?
    """, (state, message, due, ticket["id"]))
    if ticket["state"] != state:
        _event(connection, ticket["id"], state)


def _register(connection, scan, final_url, rule, records, website_id):
    fingerprint = hashlib.sha256(_json([final_url, rule]).encode()).hexdigest()
    existing = connection.execute("SELECT * FROM tickets WHERE fingerprint = ?", (fingerprint,)).fetchone()
    payload = {"records": records}
    state = "Verified in sandbox" if verified_records({"payload": payload}) else "Fix drafted"
    if existing:
        identifier = existing["id"]
        if not existing["checking"]:
            if existing["state"] in {"Verified live", "Closed"}:
                _transition(connection, existing, "Reopened", "A fresh report found the targeted issue again.")
            elif existing["state"] in {"Fix drafted", "Verified in sandbox"}:
                _transition(connection, existing, state)
            connection.execute("UPDATE tickets SET payload = ?, url = ? WHERE id = ?",
                               (_json(payload), scan["url"], identifier))
    else:
        identifier = uuid.uuid4().hex
        connection.execute("""
            INSERT INTO tickets (id, fingerprint, url, final_url, state, payload, website_id)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (identifier, fingerprint, scan["url"], final_url, state, _json(payload), website_id))
        for history_state in ["Created", "Scanned", "Fix drafted"]:
            _event(connection, identifier, history_state)
        if state == "Verified in sandbox":
            _event(connection, identifier, state)
    return identifier


def save_scan(scan, summary, attempts):
    groups = {}
    for index, record in attempts.items():
        rule = summary["items"][index]["rule_id"]
        groups.setdefault(rule, []).append((index, record))
    with db() as connection:
        connection.execute("BEGIN IMMEDIATE")
        website_id = register_site(connection, summary["final_url"], show=bool(groups))
        summary["website_id"] = website_id
        save_sublinks(connection, website_id, scan["id"], scan["url"], summary["final_url"], summary.get("sublinks", []))
        for rule, group in groups.items():
            identifier = _register(connection, scan, summary["final_url"], rule,
                                   [record for _, record in group], website_id)
            for index, _ in group:
                item = summary["items"][index]
                item["ticket_id"] = identifier
                connection.execute("INSERT OR IGNORE INTO ticket_reports VALUES (?, ?, ?, ?)",
                                   (identifier, scan["id"], rule, _json(item["target"])))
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
            slug = demo_slug(ticket["url"])
            if not slug or slug != demo_slug(ticket["final_url"]):
                raise TicketActionError("Staged deployment is available on demo pages only.")
            records = verified_records(ticket)
            if not records:
                raise TicketActionError("This ticket needs a verified draft before staging.")
            if len(records) > 1 and any(record["verification"].get("scope") != "Checked together" for record in records):
                raise TicketActionError("This group needs a passing group check before it can be applied together.")
            try:
                apply_staged(connection, slug, [op for record in records for op in record["proposal"]["operations"]])
            except ValueError as exc:
                raise TicketActionError(str(exc)) from exc
            _transition(connection, ticket, "Deployed (staged, demo pages only)",
                        "The selected patch was applied to the hosted staged demo page.")
            _event(connection, identifier, "Marked applied (staged)")
        elif action == "close" and state == "Verified live":
            _transition(connection, ticket, "Closed", ticket["live_message"])
        else:
            raise TicketActionError("This action is unavailable in the current ticket state.")


def claim_recheck(identifier):
    with db() as connection:
        connection.execute("BEGIN IMMEDIATE")
        ticket = connection.execute("SELECT * FROM tickets WHERE id = ?", (identifier,)).fetchone()
        if not ticket or not verified_records(ticket):
            raise TicketActionError("This ticket needs a verified draft before a live re-check.")
        if REPLAY and not demo_slug(ticket["url"]):
            raise TicketActionError("Public-site live re-checks require an internet connection.")
        if ticket["checking"]:
            raise TicketActionError("A live re-check is already running.")
        connection.execute("UPDATE tickets SET checking = 1 WHERE id = ?", (identifier,))


def finish_recheck(identifier, *, cleared=None, message):
    with db() as connection:
        connection.execute("BEGIN IMMEDIATE")
        ticket = connection.execute("SELECT * FROM tickets WHERE id = ?", (identifier,)).fetchone()
        _event(connection, identifier, "Re-checked")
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
