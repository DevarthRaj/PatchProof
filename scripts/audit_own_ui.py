"""Audit PatchProof screens using an isolated local server and replay data."""

import json
import os
import socket
from pathlib import Path
from tempfile import TemporaryDirectory


def audit_screens(listener):
    from playwright.sync_api import expect, sync_playwright

    from app.scanner import SELECTOR, audit
    from scripts.demo_smoke import demo_server

    results = []
    with demo_server(listener) as base, sync_playwright() as playwright:
        with playwright.chromium.launch() as browser:
            for mode in ("light", "dark"):
                page = browser.new_page(
                    color_scheme=mode, viewport={"width": 390 if mode == "dark" else 1200, "height": 800}
                )

                def record(name):
                    page.evaluate(SELECTOR)
                    finding = audit(page)
                    htmlcs = finding["htmlcs"]
                    results.append({
                        "page": name, "mode": mode, "axe": finding["violations"],
                        "htmlcs": None if htmlcs is None else [x for x in htmlcs if x["type"] == 1],
                    })

                page.goto(base)
                record("Report")
                for _ in range(8):
                    if page.get_by_label("Public page URL").evaluate("(node) => node === document.activeElement"):
                        break
                    page.keyboard.press("Tab")
                expect(page.get_by_label("Public page URL")).to_be_focused()
                page.get_by_label("Public page URL").fill(base + "/demo/registration")
                page.get_by_label("What happened?").fill("I cannot tell what to type in the box.")
                page.get_by_role("button", name="Scan page").focus()
                page.keyboard.press("Enter")
                expect(page.locator("#scan-steps")).to_be_visible()
                record("Scan progress")
                expect(page.get_by_role("heading", name="Website report")).to_be_visible(timeout=60000)
                record("Website report")
                page.get_by_role("link", name="View scan findings").click()
                expect(page.locator(".number-grid")).to_be_visible()
                record("Scan results")
                page.get_by_role("link", name="Open label ticket").first.click()
                page.get_by_role("button", name="Create email draft").click()
                record("Ticket and email draft")
                page.get_by_role("button", name="Explain the user impact").click()
                expect(page.get_by_role("heading", name="User impact")).to_be_visible()
                record("User impact")
                assert page.evaluate("document.documentElement.scrollWidth === window.innerWidth")
                page.get_by_role("link", name="Dashboard").click()
                record("Dashboard")
                page.get_by_role("link", name="Logs", exact=True).click()
                page.locator("details").first.evaluate("el => el.open = true")
                record("Finding logs")
                page.close()
    return results


def main():
    with TemporaryDirectory() as scratch, socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        os.environ.update(
            REPLAY="1",
            DEMO_BASE_URL=f"http://127.0.0.1:{listener.getsockname()[1]}",
            PATCHPROOF_DATA_DIR=str(Path(scratch) / "data"),
            PATCHPROOF_CACHE_DIR=str(Path(scratch) / "cache"),
        )
        results = audit_screens(listener)
    report = Path(__file__).resolve().parents[1] / "reports" / "own_ui_audit.json"
    report.parent.mkdir(exist_ok=True)
    report.write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n", encoding="utf8")
    for item in results:
        htmlcs = item["htmlcs"]
        count = "unavailable" if htmlcs is None else len(htmlcs)
        print(f"{item['mode']} / {item['page']}: axe {len(item['axe'])}, HTML_CodeSniffer {count}")
    return int(any(item["axe"] or item["htmlcs"] is None or item["htmlcs"] for item in results))


if __name__ == "__main__":
    raise SystemExit(main())
