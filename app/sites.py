import json
from uuid import uuid4
from urllib.parse import urlsplit

from app.db import db

PRIORITIES = ("critical", "serious", "moderate", "minor", "unknown")


def impact_rank(impact):
    return PRIORITIES.index(impact) if impact in PRIORITIES else len(PRIORITIES) - 1


def report_origin(url):
    parts = urlsplit(url)
    host = parts.hostname
    if ":" in host:
        host = f"[{host}]"
    port = parts.port
    standard = 443 if parts.scheme == "https" else 80
    return f"{parts.scheme}://{host}" + (f":{port}" if port and port != standard else "")


def register_site(connection, url, *, show=False):
    site = report_origin(url)
    connection.execute("INSERT OR IGNORE INTO websites (id, origin) VALUES (?, ?)", (uuid4().hex, site))
    if show:
        connection.execute("UPDATE websites SET hidden = 0 WHERE origin = ?", (site,))
    return connection.execute("SELECT id FROM websites WHERE origin = ?", (site,)).fetchone()["id"]


def backfill_sites(connection):
    tickets = connection.execute("SELECT id, final_url FROM tickets WHERE website_id IS NULL").fetchall()
    for ticket in tickets:
        identifier = register_site(connection, ticket["final_url"])
        connection.execute("UPDATE tickets SET website_id = ? WHERE id = ?", (identifier, ticket["id"]))


def site_for_url(url):
    with db() as connection:
        site = connection.execute("SELECT id FROM websites WHERE origin = ?", (report_origin(url),)).fetchone()
    return site["id"] if site else None


def _entries(rows):
    tickets = []
    for row in rows:
        ticket = dict(row)
        records = json.loads(ticket.pop("payload"))["records"]
        priority = min((impact_rank(item["target"].get("impact")) for item in records), default=4)
        rule = records[0]["target"]["rule_id"]
        ticket.update(rule=rule, priority=priority, impact=PRIORITIES[priority], count=len(records),
                      path=urlsplit(ticket["final_url"]).path or "/")
        tickets.append(ticket)
    return sorted(tickets, key=lambda ticket: (ticket["priority"], ticket["path"], ticket["rule"], ticket["id"]))


def save_sublinks(connection, identifier, scan_id, requested_url, final_url, links):
    connection.executemany("""
        INSERT INTO website_sublinks (website_id, url, path, label) VALUES (?, ?, ?, ?)
        ON CONFLICT(website_id, url) DO UPDATE SET label =
            CASE WHEN excluded.label = '' THEN website_sublinks.label ELSE excluded.label END
    """, ((identifier, link["url"], link["path"], link["label"]) for link in links))
    for url in {requested_url, final_url}:
        parts = urlsplit(url)
        if not parts.query:
            path_url = report_origin(url) + (parts.path or "/")
            connection.execute("""
                UPDATE website_sublinks SET scan_id = ? WHERE website_id = ? AND url = ?
            """, (scan_id, identifier, path_url))


def sublink_exists(identifier, url):
    with db() as connection:
        return connection.execute("SELECT 1 FROM website_sublinks WHERE website_id = ? AND url = ?",
                                  (identifier, url)).fetchone() is not None


def get_website(identifier):
    with db() as connection:
        row = connection.execute("SELECT * FROM websites WHERE id = ?", (identifier,)).fetchone()
        if row is None:
            return None
        tickets = connection.execute("SELECT id, url, final_url, state, payload FROM tickets WHERE website_id = ?",
                                     (identifier,)).fetchall()
        links = connection.execute("""
            SELECT url, path, label, scan_id FROM website_sublinks
            WHERE website_id = ? ORDER BY scan_id IS NOT NULL, length(path), path LIMIT 50
        """, (identifier,)).fetchall()
    return {**dict(row), "tickets": _entries(tickets), "sublinks": links}


def latest_report_images(identifier):
    with db() as connection:
        row = connection.execute("""
            SELECT id, json_extract(summary, '$.slides') AS slides FROM scans
            WHERE state = 'Complete' AND json_extract(summary, '$.website_id') = ?
            ORDER BY rowid DESC LIMIT 1
        """, (identifier,)).fetchone()
    return (row["id"], json.loads(row["slides"] or "[]")) if row else (None, [])


def websites():
    with db() as connection:
        rows = connection.execute("""
            SELECT w.id AS website_id, w.origin, t.id, t.url, t.final_url, t.state, t.payload
            FROM websites w JOIN tickets t ON t.website_id = w.id
            WHERE w.hidden = 0
        """).fetchall()
    index = {}
    for ticket in _entries(rows):
        site = index.setdefault(ticket["website_id"], {"id": ticket["website_id"], "origin": ticket["origin"],
                                                       "count": 0, "impact": ticket["impact"]})
        site["count"] += 1
    return list(index.values())


def remove_from_dashboard(identifier=None):
    with db() as connection:
        if identifier is None:
            connection.execute("UPDATE websites SET hidden = 1 WHERE hidden = 0")
        else:
            connection.execute("UPDATE websites SET hidden = 1 WHERE id = ?", (identifier,))
