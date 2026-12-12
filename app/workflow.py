import logging
import re

from app.config import REPLAY
from app.llm import configured_llm
from app.network import ScanError
from app.fix_log import append_attempt
from app.fixer import propose
from app.scanner import chromium, sandbox_copy, scan
from app.tickets import finish_recheck, get_scan, get_ticket, save_scan, scan_state, verified_records
from app.triage import classify
from app.verifier import HTMLCS_CODES, matching_codes, same_target, target_context, verify
from demo_site.routes import demo_slug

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


def extra_htmlcs(result, items):
    if result["htmlcs"] is None:
        return []
    overlap = {(item["canonical"], code) for item in items for code in HTMLCS_CODES.get(item["rule_id"], ())}
    return [message for message in result["htmlcs"] if message["type"] == 1
            and (message["selector"], message["code"]) not in overlap]


def run_scan(identifier):
    report = get_scan(identifier)
    llm = configured_llm()
    scan_state(identifier, "Scanning")
    try:
        with chromium() as browser:
            result = scan(report["url"], browser=browser)
            scan_state(identifier, "Scanned")
            items = [classify(item) for item in result["violations"]]
            summary = {"items": items, "llm": llm.status, "engine_mode": result["engine_mode"],
                       "final_url": result["final_url"], "lang": result["page_lang"], "replay": REPLAY,
                       "htmlcs_extra": extra_htmlcs(result, items)}
            with sandbox_copy(browser, result) as page:
                summary["note_matches"] = match_note(page, report["note"])
                for item in items:
                    if item["bucket"] != 3:
                        item["proposal"] = propose(item, llm=llm, **target_context(page, item))
            scan_state(identifier, "Fix drafted")
            attempts = {}
            for index, item in enumerate(items):
                proposal = item.get("proposal")
                if not proposal or not proposal["operations"]:
                    continue
                verification = verify(browser, result, item, proposal)
                append_attempt(item, proposal, verification)
                record = {"target": item, "proposal": proposal, "verification": verification, "constructed": []}
                if (demo_slug(result["final_url"]) == "registration"
                        and item["rule_id"] == "label" and item["selector"] == "#contact-email"):
                    naive = propose(item, mode="naive")
                    rejection = verify(browser, result, item, naive)
                    append_attempt(item, naive, rejection)
                    record["constructed"].append({"proposal": naive, "verification": rejection})
                attempts[index] = record
            summary["llm"] = llm.status
            save_scan(report, summary, attempts)
    except ScanError as exc:
        scan_state(identifier, "Failed", error=str(exc))
    except Exception:
        logger.exception("PatchProof scan failed")
        scan_state(identifier, "Failed", error="The scan could not finish. See the server log for details.")


def _live_check(ticket):
    with chromium() as browser:
        result = scan(ticket["url"], browser=browser, replay=False)
        if result["final_url"] != ticket["final_url"]:
            return None, "The URL now resolves to a different page. Submit a fresh report before confirming the fix."
        with sandbox_copy(browser, result) as page:
            for record in verified_records(ticket):
                target, verification = record["target"], record["verification"]
                if any(same_target(item, target) for item in result["violations"]):
                    return False, f"Axe still reports {target['rule_id']} at {target['selector']}."
                if page.locator(target["selector"]).count() != 1 or target["rule_id"] in result["incomplete"]:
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
