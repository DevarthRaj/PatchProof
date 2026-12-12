from types import SimpleNamespace

from fastapi.testclient import TestClient

from app import db, tickets, web
from app.main import app
from app.sites import get_website
from app.sublinks import discover_sublinks


def test_discovers_only_supported_same_site_pages():
    root = "https://example.org/"
    links = discover_sublinks(root, """
        <a href="/policy/contact-us">Contact <span>Us</span></a>
        <a href="https://example.org/policy/contact-us#top">duplicate</a>
        <a href="https://other.example/info">Outside</a>
        <a href="/profile?id=123">Profile</a>
        <a href="#main">Page anchor</a>
        <a href="/index/accused-challan">Pay Online</a>
        <a href="/logout">End session</a>
        <a href="/docs/report.pdf">Download</a>
        <template><a href="/hidden">Hidden</a></template>
        <a href="/service">Services</a>
    """)
    assert [(link["path"], link["label"]) for link in links] == [
        ("/policy/contact-us", "Contact Us"), ("/service", "Services"),
    ]


def test_sublink_uses_normal_scanning_and_adds_findings_to_parent_website(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "DATA_DIR", tmp_path)
    db.initialize()
    root = "https://example.org"
    url = root + "/policy/contact-us"
    scan_id = tickets.create_scan(root + "/", "")
    summary = {"final_url": root + "/", "items": [],
               "sublinks": [{"url": url, "path": "/policy/contact-us", "label": "Contact Us"}]}
    tickets.save_scan(tickets.get_scan(scan_id), summary, {})
    website = summary["website_id"]
    queued = []
    monkeypatch.setattr(app.state, "executor", SimpleNamespace(submit=lambda worker, identifier: queued.append(
        (worker, identifier))), raising=False)
    client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 5555))
    endpoint = f"/website/{website}/scan-link"
    assert client.post(endpoint, data={"url": root + "/not-discovered"}).status_code == 404
    response = client.post(endpoint, data={"url": url}, follow_redirects=False)
    assert response.status_code == 303
    worker, linked_id = queued[0]
    assert worker is web.run_scan
    linked = tickets.get_scan(linked_id)
    assert linked["scope"] == root and linked["url"] == url
    finding = {"rule_id": "label", "impact": "critical", "target": ["input"]}
    record = {"target": finding, "proposal": {"needs_review": False}, "verification": {"verdict": "rejected"}}
    manual = {"rule_id": "image-alt", "impact": "minor", "target": ["img"], "result_state": "person"}
    tickets.save_scan(linked, {"final_url": url, "items": [manual, finding]}, {1: record})
    report = get_website(website)
    assert [ticket["path"] for ticket in report["tickets"]] == ["/policy/contact-us"]
    assert report["sublinks"][0]["scan_id"] == linked_id
    destination = client.get(f"/scan/{linked_id}", follow_redirects=False).headers["location"]
    assert client.get(f"/scan/{linked_id}/status").json()["next_url"] == destination
    monkeypatch.setattr(web, "_can_contact", lambda site: True)
    monkeypatch.setattr(web, "_public_report_base", lambda: "https://reports.example")
    calls = []
    def contacts(page):
        calls.append(page["final_url"])
        return [("support@example.org", url)]
    monkeypatch.setattr(web, "find_contacts", contacts)
    other = root + "/other"
    other_id = tickets.create_scan(other, "")
    other_item = {"rule_id": "button-name", "impact": "critical", "target": ["button"]}
    tickets.save_scan(tickets.get_scan(other_id), {"final_url": other, "items": [other_item]},
                      {0: {**record, "target": other_item}})
    page = client.get(destination).text
    assert "Linked page report" in page and "button-name on /other" not in page
    assert page.index("label on /policy") < page.index("image-alt on /policy")
    assert f"/scan/{linked_id}?details=1" in page
    assert "https://reports.example" + destination in page
    lookup = f"/website/{website}/email/lookup?scan={linked_id}"
    assert lookup in page
    draft = client.post(lookup)
    assert calls == [url] and draft.status_code == 200
    assert url in draft.text and "2 findings" in draft.text and destination in draft.text
    assert "button-name on /other" not in draft.text
    parent = client.get(f"/website/{website}").text
    assert "View report for /policy/contact-us" in parent and "button-name on /other" in parent
