import logging
import re
from collections import defaultdict

from playwright.sync_api import Error

from app.config import REPLAY
from app.report_images import capture_slides
from app.network import ScanError
from app.fix_log import append_attempt
from app.fixer import propose
from app.scanner import chromium, sandbox_copy, scan, scan_hosted_demo
from app.sublinks import discover_sublinks
from app.tickets import finish_recheck, get_scan, get_ticket, save_scan, scan_state, verified_records
from app.triage import classify
from app.verifier import HTMLCS_CODES, matching_codes, same_target, target_context, target_incomplete, verify, verify_batch
from demo_site.routes import demo_slug, origin

logger = logging.getLogger(__name__)
NOTE_SELECTORS = {
    "type": "input, textarea, select", "box": "input, textarea, select",
    "form": "input, textarea, select", "login": "input, textarea, select, button",
    "name": "input, textarea", "email": "input, textarea",
    "button": "button, [role=button], input[type=submit]",
    "link": "a[href], [role=link]", "select": "select", "dropdown": "select",
    "image": "img, input[type=image]", "captcha": '[id*="captcha" i], [class*="captcha" i]',
}


def match_note(page, note):
    tokens = set(re.findall(r"\w+", note.casefold()))
    selectors = sorted({NOTE_SELECTORS[word] for word in tokens & NOTE_SELECTORS.keys()})
    if not selectors:
        return []
    return page.evaluate("""selector => Array.from(document.querySelectorAll(selector))
        .filter(node => node.getClientRects().length && getComputedStyle(node).visibility === 'visible')
        .slice(0, 8).map(window.patchproofSelector)""", ", ".join(selectors))


def merge_sniffer_findings(page, result, items):
    messages = [m for m in result["htmlcs"] or [] if m["type"] == 1]
    selectors = list({m["selector"] for m in messages if m["selector"]})
    nodes = page.evaluate("""selectors => Object.fromEntries(selectors.map(selector => {
        const el = document.querySelector(selector);
        return [selector, el && {tag: el.localName, html: el.cloneNode(false).outerHTML,
            captcha: !!el.closest('[id*="captcha" i],[class*="captcha" i],[src*="captcha" i]')}];
    }))""", selectors)
    indexed = {(i["canonical"], i["rule_id"]): i for i in items}
    for message in messages:
        selector, code = message["selector"], message["code"]
        node = nodes.get(selector) or {}
        candidates = [rule for rule, codes in HTMLCS_CODES.items() if code in codes]
        rule = ("select-name" if node.get("tag") == "select" else "label") if len(candidates) > 1 else next(iter(candidates), code)
        key = selector, rule
        item = indexed.get(key) if selector else None
        if item is None:
            item = classify({"rule_id": rule, "selector": selector, "canonical": selector,
                             "target": [selector], "html": node.get("html", ""), "captcha": node.get("captcha", False),
                             "impact": "unknown", "description": message.get("message") or code,
                             "page_lang": result["page_lang"], "source_engine": "HTML_CodeSniffer"})
            if not candidates or not node:
                item.update(bucket=3, not_attempted=False, reason=message.get("message") or
                            "Review this HTML_CodeSniffer error. No automatic repair is available for this target.")
            items.append(item)
            indexed[key] = item
        elif item.get("source_engine") != "HTML_CodeSniffer":
            item["source_engine"] = "axe-core and HTML_CodeSniffer"
        codes = item.setdefault("source_codes", [])
        if code not in codes:
            codes.append(code)


def run_scan(identifier):
    report = get_scan(identifier)
    scan_state(identifier, "Scanning")
    try:
        with chromium() as browser:
            scope = origin(report["scope"]) if report.get("scope") else None
            result = scan(report["url"], browser=browser, allowed_origin=scope)
            scan_state(identifier, "Sorting")
            items = [classify(item) for item in result["violations"]]
            summary = {"items": items, "llm": "Rule-based fixes", "engine_mode": result["engine_mode"],
                       "final_url": result["final_url"], "lang": result["page_lang"], "replay": REPLAY,
                       "sublinks": discover_sublinks(result["final_url"], result["rendered_html"])}
            scan_state(identifier, "Drafting")
            with sandbox_copy(browser, result) as page:
                merge_sniffer_findings(page, result, items)
                summary["note_matches"] = match_note(page, report["note"])
                for item in items:
                    if item["bucket"] != 3:
                        item["proposal"] = propose(item, **target_context(page, item))
            scan_state(identifier, "Verifying")
            verification_by_index = {}
            batches = defaultdict(list)
            for index, item in enumerate(items):
                if item.get("proposal", {}).get("operations"):
                    # Check each contrast draft once, independent of other targets.
                    group = (item["rule_id"], index if item["rule_id"] == "color-contrast" else None)
                    batches[group].append((index, item, item["proposal"]))
            for batch in batches.values():
                results = []
                if len(batch) > 1:
                    try:
                        results = verify_batch(browser, result, [(item, proposal) for _, item, proposal in batch])
                    except (Error, ValueError):
                        pass
                if not results or any(check["verdict"] == "rejected" for check in results):
                    results = [verify(browser, result, item, proposal) for _, item, proposal in batch]
                    for check in results:
                        check["scope"] = "Checked individually after the group check failed" if len(batch) > 1 else "Checked individually"
                else:
                    for check in results:
                        check["scope"] = "Checked together"
                verification_by_index.update((entry[0], check) for entry, check in zip(batch, results, strict=True))
            attempts = {}
            for index, item in enumerate(items):
                proposal = item.get("proposal")
                if not proposal or not proposal["operations"]:
                    continue
                verification = verification_by_index[index]
                append_attempt(item, proposal, verification)
                record = {"target": item, "proposal": proposal, "verification": verification, "constructed": []}
                if (demo_slug(result["final_url"]) == "registration"
                        and item["rule_id"] == "label" and item["selector"] == "#contact-email"):
                    naive = propose(item, mode="naive")
                    rejection = verify(browser, result, item, naive)
                    append_attempt(item, naive, rejection)
                    record["constructed"].append({"proposal": naive, "verification": rejection})
                attempts[index] = record
            for index, item in enumerate(items):
                if item["not_attempted"]:
                    item["result_state"] = "skipped"
                elif index not in attempts:
                    item["result_state"] = "person"
                else:
                    record = attempts[index]
                    verdict = record["verification"]["verdict"]
                    if not verdict.startswith("verified_"):
                        item["result_state"] = "rejected"
                        item["verification_reason"] = record["verification"]["reason"]
                    else:
                        item["result_state"] = "person" if record["proposal"]["needs_review"] else "checked"
                        item["verification_verdict"] = verdict
            summary["slides"] = capture_slides(browser, result, items, identifier)
            save_scan(report, summary, attempts)
    except ScanError as exc:
        scan_state(identifier, "Failed", error=str(exc))
    except Exception:
        logger.exception("PatchProof scan failed")
        scan_state(identifier, "Failed", error="The scan could not finish. See the server log for details.")


def _live_check(ticket):
    with chromium() as browser:
        result = (scan_hosted_demo(browser, ticket["url"], current=True) if REPLAY
                  else scan(ticket["url"], browser=browser, replay=False))
        if result["final_url"] != ticket["final_url"]:
            return None, "The URL now resolves to a different page. Submit a fresh report before confirming the fix."
        with sandbox_copy(browser, result) as page:
            for record in verified_records(ticket):
                target, verification = record["target"], record["verification"]
                if any(same_target(item, target) for item in result["violations"]):
                    return False, f"Axe still reports {target['rule_id']} at {target['selector']}."
                if page.locator(target["selector"]).count() != 1 or target_incomplete(result, target):
                    return None, f"The re-check could not confirm the original target at {target['selector']}."
                if verification["htmlcs_codes"]:
                    if result["htmlcs"] is None:
                        return None, "HTML_CodeSniffer was unavailable during the live re-check."
                    if matching_codes(result["htmlcs"], target, verification["htmlcs_codes"]):
                        return False, f"HTML_CodeSniffer still reports a matching finding at {target['selector']}."
    return True, "The live re-scan found that the targeted findings cleared."


def run_recheck(identifier):
    ticket = get_ticket(identifier)
    try:
        cleared, message = _live_check(ticket)
    except ScanError as exc:
        cleared, message = None, str(exc)
    except Exception:
        logger.exception("PatchProof live check failed")
        cleared, message = None, "The live re-check could not finish. See the server log for details."
    finish_recheck(identifier, cleared=cleared, message=message)
