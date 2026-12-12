import base64
from html import unescape
import re
from email import policy
from email.parser import BytesParser
from urllib.parse import parse_qs, urlsplit

import httpx
from fastapi.testclient import TestClient

from app import contact, gmail, web
from app.main import app


def test_contacts_checks_only_public_support_pages(monkeypatch):
    site = "https://example.org"
    monkeypatch.setattr(contact, "scan", lambda *args, **kwargs: {
        "final_url": site + "/finding",
        "rendered_html": '<a href="/contact">Contact</a><a href="https://elsewhere.example/support">Other support</a>'
                         '<a href="mailto:someone@example.org">A person</a><script>support@ignored.example</script>',
    })
    visited = []

    def fetch(url, deadline, *, allowed_origin):
        assert allowed_origin == ("https", "example.org", 443)
        visited.append(url)
        return url, 200, "text/html", b'<a href="mailto:accessibility@example.org?subject=Hi">Accessibility</a>'

    monkeypatch.setattr(contact, "fetch", fetch)
    assert contact.find_contacts({"url": site + "/finding", "final_url": site + "/finding"}) == [
        ("accessibility@example.org", site + "/contact"),
    ]
    assert visited == [site + "/contact", site + "/accessibility"]


def test_contacts_normalizes_obfuscated_helpdesk_addresses(monkeypatch):
    url = "https://example.org"
    monkeypatch.setattr(contact, "scan", lambda *args, **kwargs: {
        "final_url": url,
        "rendered_html": (
            "<footer>Email: <span>helpdesk-echallan</span><span>[at]</span>gov[dot]in "
            '<a href="mailto:accessibility-team%5Bat%5Dexample%5Bdot%5Dorg">Accessibility</a></footer>'
        ),
    })
    def unexpected_fetch(*args, **kwargs):
        raise AssertionError("Published helpdesk contacts should use the saved page.")
    monkeypatch.setattr(contact, "fetch", unexpected_fetch)
    assert contact.find_contacts({"url": url, "final_url": url}) == [
        ("accessibility-team@example.org", url), ("helpdesk-echallan@gov.in", url),
    ]


def test_gmail_requires_confirm_and_sends_website_report_once(monkeypatch):
    app_url = "http://127.0.0.1:8000"
    ticket = {"id": "sample", "url": "https://example.org/page?private=1",
              "final_url": "https://example.org/page?private=1",
              "payload": {"records": [{"target": {"rule_id": "label"}}]}}
    site = {"id": "whole-site", "origin": "https://example.org", "tickets": [ticket]}
    monkeypatch.setattr(web, "get_website", lambda identifier: site if identifier == "whole-site" else None)
    monkeypatch.setattr(web, "REPLAY", False)
    monkeypatch.setattr(web, "record_event", lambda *args: None)
    monkeypatch.setenv("GMAIL_CLIENT_ID", "example-client")
    monkeypatch.setenv("GMAIL_CLIENT_SECRET", "example-secret")
    monkeypatch.setenv("GMAIL_REDIRECT_URI", app_url + "/gmail/callback")
    monkeypatch.setenv("PATCHPROOF_PUBLIC_URL", "https://patchproof.example")
    path = "/website/whole-site/email"
    sent = []
    calls = []

    def google_post(url, **kwargs):
        calls.append(url)
        if url.endswith("/token"):
            assert kwargs["data"]["code_verifier"]
            data = {"scope": gmail.SEND_SCOPE, "access_token": "mock-token", "expires_in": 600}
        else:
            assert url == "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"
            assert kwargs["headers"] == {"Authorization": "Bearer mock-token"}
            raw = kwargs["json"]["raw"]
            sent.append(BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(raw + "===")))
            data = {"id": "message-id"}
        return httpx.Response(200, json=data, request=httpx.Request("POST", url))

    def google_get(url, **kwargs):
        return httpx.Response(200, json={"email": "sender@example.com", "email_verified": True},
                              request=httpx.Request("GET", url))

    monkeypatch.setattr(gmail.httpx, "post", google_post)
    monkeypatch.setattr(gmail.httpx, "get", google_get)
    client = TestClient(app, base_url=app_url)
    connected = client.post(path + "/connect", data={"recipient": "support@example.org",
                            "account": "hint@example.com"}, follow_redirects=False)
    assert connected.status_code == 303
    params = parse_qs(urlsplit(connected.headers["location"]).query)
    assert params["login_hint"] == ["hint@example.com"]
    assert not calls
    callback = client.get("/gmail/callback", params={"code": "mock-code", "state": params["state"][0]},
                          follow_redirects=False)
    assert callback.status_code == 303
    assert not sent
    review = callback.headers["location"]
    response = client.get(review)
    assert "sender@example.com" in response.text and "support@example.org" in response.text
    payload = {"review": parse_qs(urlsplit(review).query)["review"][0]}
    assert "Gmail accepted your email" in client.post(path + "/send", data=payload).text
    assert sent[0]["From"] == "sender@example.com"
    assert sent[0]["To"] == "support@example.org"
    assert "https://patchproof.example/website/whole-site" in sent[0].get_content()
    assert "/ticket/sample" not in sent[0].get_content()
    assert "private=1" not in sent[0].get_content()
    client.post(path + "/send", data=payload)
    assert len(sent) == 1


def test_single_lookup_prepares_gmail_compose_or_marks_address_unavailable(monkeypatch):
    site = {"id": "whole-site", "origin": "https://example.org",
            "tickets": [{"id": "label-ticket", "impact": "critical", "rule": "label", "path": "/form"}]}
    monkeypatch.setattr(web, "get_website", lambda identifier: site)
    monkeypatch.setattr(web, "REPLAY", False)
    monkeypatch.setattr(gmail, "settings", lambda: None)
    monkeypatch.delenv("PATCHPROOF_PUBLIC_URL", raising=False)
    client = TestClient(app, base_url="http://127.0.0.1:8000")
    path = "/website/whole-site"
    report = client.get(path)
    assert "Find support email and draft an email" in report.text
    calls = []

    def lookup(ticket):
        calls.append(ticket["id"])
        return [("helpdesk@example.org", "https://example.org/contact")]

    monkeypatch.setattr(web, "find_contacts", lookup)
    draft = client.post(path + "/email/lookup")
    assert calls == ["label-ticket"]
    href = re.search(r'href="(https://mail.google.com/mail/[^"]+)"', draft.text)
    params = parse_qs(urlsplit(unescape(href[1])).query)
    assert params["to"] == ["helpdesk@example.org"]
    assert params["su"] == ["Accessibility findings for review"]
    assert "http://127.0.0.1:8000/website/whole-site" in params["body"][0]
    assert "Critical: label on /form" in params["body"][0]
    assert "label-ticket" not in params["body"][0]
    assert "Find support email" not in draft.text
    monkeypatch.setattr(web, "find_contacts", lambda ticket: [])
    missing = client.post(path + "/email/lookup")
    assert "Support email not available." in missing.text
    assert "Send with Gmail" not in missing.text
