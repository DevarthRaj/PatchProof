import difflib
import json

from playwright.sync_api import Error

from app.scanner import audit, run_axe, sandbox_copy
from app.triage import classify

HTMLCS_CODES = {
    "html-has-lang": {"WCAG2AA.Principle3.Guideline3_1.3_1_1.H57.2"},
    "label": {
        "WCAG2AA.Principle4.Guideline4_1.4_1_2.H91.InputText.Name",
        "WCAG2AA.Principle1.Guideline1_3.1_3_1.F68",
    },
    "select-name": {
        "WCAG2AA.Principle4.Guideline4_1.4_1_2.H91.Select.Name",
        "WCAG2AA.Principle1.Guideline1_3.1_3_1.F68",
    },
    "image-alt": {"WCAG2AA.Principle1.Guideline1_1.1_1_1.H37"},
}

COUNTS = """() => Object.fromEntries(
    Object.entries({
        inputs: 'input, textarea, select', links: 'a[href], [role="link"]',
        buttons: 'button, [role="button"], input[type="button"], input[type="submit"], input[type="reset"], input[type="image"]',
        headings: 'h1, h2, h3, h4, h5, h6, [role="heading"]'
    }).map(([name, selector]) => [name, document.querySelectorAll(selector).length])
)"""


def violation_key(item):
    return item["rule_id"], json.dumps(item["target"], ensure_ascii=False)


def same_target(item, target):
    return item["rule_id"] == target["rule_id"] and (
        item["target"] == target["target"]
        or (item.get("canonical") and item["canonical"] == target.get("canonical"))
    )


def matching_codes(messages, target, codes):
    return {message["code"] for message in messages
            if message["selector"] == target["canonical"] and message["code"] in codes}


def second_result(baseline, after, target):
    if baseline["htmlcs"] is None or after["htmlcs"] is None:
        return "unavailable", []
    codes = HTMLCS_CODES.get(target["rule_id"])
    if not codes:
        return "no mapping", []
    matched = matching_codes(baseline["htmlcs"], target, codes)
    if not matched:
        return "no matching baseline finding", []
    if matching_codes(after["htmlcs"], target, matched):
        return "matching finding remains", sorted(matched)
    return "matching finding cleared", sorted(matched)


def target_context(page, target):
    return page.evaluate("""(selector) => {
        const node = document.querySelector(selector);
        const nearby = [];
        for (const sibling of [node?.previousElementSibling, node?.nextElementSibling]) {
            if (sibling?.matches('label, span, legend') && sibling.getClientRects().length) {
                const text = sibling.innerText.trim();
                if (text.length <= 100) nearby.push(text);
            }
        }
        return {visible_text: document.body?.innerText || '', nearby: nearby.join(' ')};
    }""", target["selector"])


def _snippet(locator):
    return locator.evaluate("""node => {
        if (node === document.documentElement) return node.cloneNode(false).outerHTML.split('></html>')[0] + '>';
        return node.outerHTML.slice(0, 1600);
    }""")


def _apply(page, target, operations):
    page.evaluate("""({selector, operations}) => {
        const nodes = document.querySelectorAll(selector);
        if (nodes.length !== 1) throw new Error('The selector must match exactly one element.');
        const node = nodes[0];
        if (node.closest('[id*="captcha" i], [class*="captcha" i], [src*="captcha" i], [alt*="captcha" i]')) {
            throw new Error('CAPTCHA-like content requires a human decision.');
        }
        for (const operation of operations) {
            if (operation.op === 'set_text') node.textContent = operation.value;
            else node.setAttribute(operation.attr, operation.value);
        }
    }""", {"selector": target["selector"], "operations": operations})


def verify(browser, baseline, violation, proposal):
    result = {"verdict": "rejected", "reason": None, "axe": "not run", "htmlcs": "not run",
              "htmlcs_codes": [], "smoke": "not run", "before_tree": "", "after_tree": "", "diff": ""}
    target = classify(violation)
    operations = proposal["operations"]
    if target["bucket"] == 3 or not operations:
        return {**result, "reason": target["reason"] or "The draft contains no patch operations."}
    allowed = {"aria-label", "aria-labelledby", "alt", "lang"}
    if any(op["selector"] != target["selector"] or not isinstance(op["value"], str)
           or not (op["op"] == "set_text" or op["op"] == "set_attr" and op["attr"] in allowed)
           for op in operations):
        return {**result, "reason": "The sandbox only accepts text or naming attributes on the selected element."}

    try:
        with sandbox_copy(browser, baseline) as page:
            locator = page.locator(target["selector"])
            if locator.count() != 1:
                return {**result, "reason": "The selector must match exactly one element in the sandbox."}
            before = run_axe(page)
            if not any(same_target(item, target) for item in before["violations"]):
                return {**result, "reason": "The target finding could not be reproduced in the sandbox."}
            counts = page.evaluate(COUNTS)
            before_html = _snippet(locator)
            result["before_tree"] = locator.aria_snapshot(timeout=2500)
            _apply(page, target, operations)
            after_html = _snippet(locator)
            result["after_tree"] = locator.aria_snapshot(timeout=2500)
            result["diff"] = "\n".join(difflib.unified_diff(
                before_html.splitlines(), after_html.splitlines(),
                fromfile="before", tofile="sandbox draft", lineterm="",
            ))
            after = audit(page)
            after_counts = page.evaluate(COUNTS)
    except Error:
        return {**result, "reason": "Chromium could not apply or inspect the patch on this target."}

    remaining = any(same_target(item, target) for item in after["violations"])
    new_keys = ({violation_key(item) for item in after["violations"]}
                - {violation_key(item) for item in baseline["violations"]})
    second, codes = second_result(baseline, after, target)
    result.update(
        axe="target finding remains" if remaining else "target finding cleared",
        htmlcs=second, htmlcs_codes=codes,
        smoke="element counts unchanged" if counts == after_counts else "element counts changed",
    )
    reasons = []
    if remaining:
        reasons.append("Axe still reports the original finding at this target.")
    if target["rule_id"] in after["incomplete"]:
        reasons.append("Axe returned an incomplete result for the target rule.")
    if new_keys:
        reasons.append("New axe findings: " + ", ".join(f"{rule} at {selector}" for rule, selector in sorted(new_keys)))
    if second == "matching finding remains":
        reasons.append("HTML_CodeSniffer still reports a matching finding.")
    if counts != after_counts:
        reasons.append("Input, link, button, or heading counts changed.")
    if reasons:
        return {**result, "reason": " ".join(reasons)}
    return {**result, "verdict": ("verified_two_engines" if second == "matching finding cleared"
                                  else "verified_single_engine")}
