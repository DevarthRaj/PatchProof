import json

import httpx
from fastapi.testclient import TestClient

from app import explain, web
from app.main import app

ITEM = {
    "rule_id": "label", "html": '<input name="user" value="private-value">',
    "selector": "#personal", "impact": "critical",
}


def test_gemini_uses_only_finding_metadata(monkeypatch):
    monkeypatch.setattr(explain, "REPLAY", False)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-test")

    def post(url, **kwargs):
        assert url == "https://generativelanguage.googleapis.com/v1beta/models/gemini-test:generateContent"
        assert kwargs["headers"] == {"x-goog-api-key": "test-key"}
        assert kwargs["timeout"] == 12.0
        context = json.loads(kwargs["json"]["contents"][0]["parts"][0]["text"])
        assert context == {"rule": "label", "impact": "critical", "element": "input",
                           "rule_guidance": "The input needs a name."}
        return httpx.Response(200, request=httpx.Request("POST", url), json={
            "candidates": [{"finishReason": "STOP", "content": {"parts": [
                {"thought": True, "text": "internal"},
                {"text": "A blind person may hear an unnamed text field and not know what to type."},
            ]}}],
        })

    monkeypatch.setattr(explain.httpx, "post", post)
    assert explain.explain_with_gemini(ITEM, "The input needs a name.").startswith("A blind person")


def test_explanation_falls_back_in_replay_and_without_a_key(monkeypatch):
    def no_call(*args, **kwargs):
        raise AssertionError("Gemini request was unexpected")

    monkeypatch.setattr(explain.httpx, "post", no_call)
    monkeypatch.setattr(explain, "REPLAY", True)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    assert explain.explain_with_gemini(ITEM, "") is None

    monkeypatch.setattr(explain, "REPLAY", False)
    monkeypatch.delenv("GEMINI_API_KEY")
    monkeypatch.setattr(web, "get_scan", lambda identifier: {"summary": {"items": [ITEM]}})
    client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 5555))
    response = client.post("/scan/sample/explain", data={"finding": 0})
    assert response.status_code == 200
    assert "Built-in explanation" in response.text
    assert "cannot tell what to type" in response.text
