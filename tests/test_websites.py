from fastapi.testclient import TestClient

from app import db, tickets
from app.main import app


def save_ticket(url, rule, impact):
    scan_id = tickets.create_scan(url, "")
    item = {"rule_id": rule, "impact": impact, "target": ["#affected"]}
    record = {
        "target": item,
        "proposal": {"operations": [], "needs_review": False},
        "verification": {"verdict": "rejected"},
    }
    tickets.save_scan(tickets.get_scan(scan_id), {"final_url": url, "items": [item]}, {0: record})


def test_dashboard_lists_sites_with_prioritized_reports_and_clear(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "DATA_DIR", tmp_path)
    db.initialize()
    save_ticket("https://example.org/about", "button-name", "minor")
    save_ticket("https://example.org/register", "label", "critical")
    save_ticket("https://other.example/contact", "link-name", "serious")
    from app.sites import site_for_url

    report_id = site_for_url("https://example.org/home")
    report_path = f"/website/{report_id}"
    client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 5555))
    dashboard = client.get("/dashboard").text
    assert "https://example.org" in dashboard and "https://other.example" in dashboard
    report = client.get(report_path).text
    assert report.index("label on /register") < report.index("button-name on /about")
    assert client.post("/dashboard", data={"action": "clear"}, headers={"origin": "https://elsewhere.example"}).status_code == 403
    dashboard = client.post("/dashboard", data={"action": "remove", "website_id": report_id}).text
    assert "https://example.org" not in dashboard and "https://other.example" in dashboard
    assert client.get(report_path).status_code == 200
    assert "Websites appear here" in client.post("/dashboard", data={"action": "clear"}).text
    save_ticket("https://example.org/register", "label", "critical")
    assert report_path in client.get("/dashboard").text


def test_existing_tickets_are_linked_to_a_stable_website(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "DATA_DIR", tmp_path)
    with db.db() as connection:
        connection.execute("""
            CREATE TABLE tickets (
                id TEXT PRIMARY KEY, final_url TEXT, checking INTEGER
            )
        """)
        connection.execute("INSERT INTO tickets VALUES ('legacy', 'https://example.org/page', 0)")
    db.initialize()
    with db.db() as connection:
        first = connection.execute("SELECT website_id FROM tickets WHERE id = 'legacy'").fetchone()[0]
    db.initialize()
    with db.db() as connection:
        assert connection.execute("SELECT website_id FROM tickets WHERE id = 'legacy'").fetchone()[0] == first
    assert len(first) == 32


def test_completed_scan_opens_website_report_even_with_no_tickets(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "DATA_DIR", tmp_path)
    db.initialize()
    url = "https://example.org/clean"
    scan_id = tickets.create_scan(url, "")
    scan_path = f"/scan/{scan_id}"
    client = TestClient(app, base_url="http://127.0.0.1:8000")
    assert client.get(scan_path, follow_redirects=False).status_code == 200
    tickets.save_scan(tickets.get_scan(scan_id), {"final_url": url, "items": []}, {})
    response = client.get(scan_path, follow_redirects=False)
    assert response.status_code == 303
    destination = response.headers["location"]
    assert destination.startswith("/website/") and destination.endswith(f"?scan={scan_id}")
    assert client.get(scan_path + "/status").json()["next_url"] == destination
    report = client.get(destination)
    assert "No tickets have been created for this website." in report.text
    assert f"{scan_path}?details=1" in report.text
    assert client.get(scan_path + "?details=1").status_code == 200
