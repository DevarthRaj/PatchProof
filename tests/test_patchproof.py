import re
import socket
import struct
from concurrent.futures import ThreadPoolExecutor

import pytest

from app import db, scanner, verifier
from app.config import ROOT
from app.fixer import propose
from app.triage import classify
from app.verifier import verify
from demo_site import routes
from scripts import demo_smoke


def test_captcha_produces_zero_operations():
    for attr, value in {"id": "captcha", "class": "hCaptcha", "src": "/reCAPTCHA.png",
                        "alt": "CAPTCHA challenge"}.items():
        item = {"rule_id": "image-alt", "selector": "#challenge", "canonical": "#challenge",
                "html": f'<img {attr}="{value}">'}
        assert classify(item)["bucket"] == 3
        assert classify(item)["reason"]
        assert not propose(item)["operations"]
        assert not propose(item, mode="naive")["operations"]
    inside_challenge = {**item, "html": "<img>", "captcha": True}
    assert not propose(inside_challenge)["operations"]


@pytest.fixture
def label_verifications(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(scanner, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(verifier, "DATA_DIR", tmp_path / "data")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        monkeypatch.setattr(routes, "DEMO_BASE_URL", origin)
        monkeypatch.setattr(demo_smoke, "DEMO_BASE_URL", origin)

        def exercise():
            with scanner.chromium() as browser:
                baseline = scanner.scan(origin + "/demo/registration", browser=browser, replay=False)
                item = next(finding for finding in baseline["violations"] if finding["rule_id"] == "label")
                return {
                    mode: verify(browser, baseline, item, propose(item, mode=mode))
                    for mode in ("rules", "naive")
                }

        with demo_smoke.demo_server(listener), ThreadPoolExecutor(max_workers=1) as executor:
            return executor.submit(exercise).result()


def test_constructed_fix_is_rejected(label_verifications):
    result = label_verifications["naive"]
    assert result["verdict"] == "rejected"
    assert "original finding" in result["reason"]
    assert "aria-labelledby" in result["diff"]
    assert result["before_tree"] == result["after_tree"]


def test_rule_based_label_is_verified(label_verifications, tmp_path):
    result = label_verifications["rules"]
    assert result["verdict"] == "verified_two_engines"
    assert result["axe"] == "target finding cleared"
    assert result["htmlcs"] == "matching finding cleared"
    assert 'aria-label="Contact email"' in result["diff"]
    assert "Contact email" not in result["before_tree"]
    assert "Contact email" in result["after_tree"]
    screenshot = (tmp_path / "data" / "screenshots" / result["screenshot"]).read_bytes()
    width, height = struct.unpack_from(">II", screenshot, 16)
    assert width >= 420 and height >= 250


def test_banned_wording():
    banned = re.compile(r"\b(?:proven|fully\s+accessible|nothing\s+exists|screen\s+reader\s+test)\b", re.I)
    files = [ROOT / "README.md", *ROOT.joinpath("templates").rglob("*.html"),
             *ROOT.joinpath("demo_site").rglob("*.html"),
             *ROOT.joinpath("app").glob("*.py"), *ROOT.joinpath("static").glob("*.js")]
    assert not [str(path.relative_to(ROOT)) for path in files if banned.search(path.read_text(encoding="utf-8"))]
