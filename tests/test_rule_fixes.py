from app import scanner, verifier
from app.fixer import propose
from app.rule_fixes import text_color, viewport_content


def test_zoom_keeps_unrelated_directives_and_contrast_declines_unknown_backgrounds():
    assert viewport_content("width=device-width, maximum-scale=1.0, user-scalable=no, viewport-fit=cover") == (
        "width=device-width, viewport-fit=cover"
    )
    assert viewport_content("width=device-width, maximum-scale=5") is None
    assert text_color("rgb(160, 160, 160)", "rgb(255, 255, 255)")
    assert text_color("rgb(160, 160, 160)", None) is None


def test_new_rules_clear_findings_in_the_browser(monkeypatch, tmp_path):
    monkeypatch.setattr(verifier, "DATA_DIR", tmp_path)
    fixture = {
        "final_url": "https://example.org/rules",
        "assets": {},
        "rendered_html": """<!doctype html><html lang="en"><head><title>Rules fixture</title>
          <meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1, user-scalable=no">
          </head><body style="background:white">
          <div id="main-content">
            <h2 id="page-title">Rules fixture</h2>
            <p id="dim" style="color:#aaa">Information for everyone</p>
            <button tabindex="3">Continue</button>
          </div></body></html>""",
    }
    expected = {"color-contrast", "meta-viewport", "tabindex", "landmark-one-main", "page-has-heading-one"}
    with scanner.chromium() as browser:
        with scanner.sandbox_copy(browser, fixture) as page:
            baseline = {**fixture, **scanner.audit(page)}
            findings = {f["rule_id"]: f for f in baseline["violations"] if f["rule_id"] in expected}
            assert set(findings) == expected
            proposals = {
                rule: propose(item, **verifier.target_context(page, item))
                for rule, item in findings.items()
            }
        for rule, proposal in proposals.items():
            assert proposal["source"] == "rule"
            assert proposal["operations"], (rule, proposal)
            result = verifier.verify(browser, baseline, findings[rule], proposal)
            assert result["verdict"].startswith("verified_"), (rule, result)
        assert proposals["tabindex"]["needs_review"]


def test_banner_links_landmark_and_placeholder(monkeypatch, tmp_path):
    monkeypatch.setattr(verifier, "DATA_DIR", tmp_path)
    fixture = {
        "final_url": "https://example.org/login",
        "assets": {},
        "rendered_html": """<!doctype html><html lang="en"><head><title>Login</title>
            <style>input::placeholder {color:#aaa} input {background:white}</style></head>
            <body><div id="main-content"><h1>Login</h1>
            <marquee>News <a href="/news">Read news</a></marquee>
            <a id="home" href="/"><img alt=""></a>
            <a id="refresh" href="javascript:refreshCaptcha3();"><i class="fa-refresh"></i></a>
            <input id="captcha" aria-label="Challenge" placeholder="Enter answer">
            </div></body></html>""",
    }
    with scanner.chromium() as browser:
        with scanner.sandbox_copy(browser, fixture) as page:
            baseline = {**fixture, **scanner.audit(page)}
            for selector, rule in [("#home", "link-name"), ("#refresh", "link-name"),
                                   ("#captcha", "color-contrast"), ("h1", "region")]:
                target = {"selector": selector, "canonical": selector, "rule_id": rule,
                          "html": page.locator(selector).evaluate("n => n.outerHTML")}
                proposal = propose(target, **verifier.target_context(page, target))
                operation, = proposal["operations"]
                if rule == "link-name":
                    assert operation["value"] == ("Home" if selector == "#home" else "Refresh CAPTCHA")
                elif rule == "region":
                    assert operation["selector"] == "#main-content"
                    assert not proposal["needs_review"]
                else:
                    assert operation["op"] == "placeholder_color"
                    verifier._apply(page, target, [operation])
                    assert page.locator(selector).evaluate("n => getComputedStyle(n,'::placeholder').opacity") == "1"
            target = next(v for v in baseline["violations"] if v["rule_id"] == "marquee")
            proposal = propose(target, **verifier.target_context(page, target))
        result = verifier.verify(browser, baseline, target, proposal)
        assert result["verdict"].startswith("verified_"), result["reason"]
        assert "Read news" in result["after_tree"]

def test_sniffer_only_label_is_grouped_and_verified_once(monkeypatch, tmp_path):
    from app.workflow import merge_sniffer_findings
    from app.triage import classify

    monkeypatch.setattr(verifier, "DATA_DIR", tmp_path)
    fixture = {"final_url": "https://example.org/form", "assets": {}, "rendered_html":
               '<html lang="en"><title>Form</title><main><h1>Form</h1><input id="email" placeholder="Email"></main></html>'}
    with scanner.chromium() as browser:
        with scanner.sandbox_copy(browser, fixture) as page:
            baseline = {**fixture, **scanner.audit(page)}
            items = [classify(item) for item in baseline["violations"]]
            merge_sniffer_findings(page, baseline, items)
            field, = [i for i in items if i["rule_id"] == "label" and i["canonical"] == "#email"]
            assert field["source_engine"] == "HTML_CodeSniffer"
            proposal = propose(field, **verifier.target_context(page, field))
        check = verifier.verify(browser, baseline, field, proposal)
        assert check["verdict"] == "verified_single_engine", check["reason"]
        assert check["htmlcs"] == "matching finding cleared"
