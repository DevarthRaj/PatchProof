import difflib
import json
import re
from uuid import uuid4

from playwright.sync_api import Error

from app.config import DATA_DIR
from app.scanner import audit, run_axe, sandbox_copy
from app.second_engine import run_htmlcs
from app.triage import classify

HTMLCS_CODES = {
    "html-has-lang": {"WCAG2AA.Principle3.Guideline3_1.3_1_1.H57.2"},
    "label": {
        *{f"WCAG2AA.Principle4.Guideline4_1.4_1_2.H91.{kind}.Name"
          for kind in ("InputText", "InputPassword", "InputEmail", "Textarea", "InputSearch", "InputTel", "InputUrl")},
        "WCAG2AA.Principle1.Guideline1_3.1_3_1.F68",
    },
    "link-name": {
        "WCAG2AA.Principle4.Guideline4_1.4_1_2.H91.A.NoContent",
        "WCAG2AA.Principle1.Guideline1_1.1_1_1.H30.2",
    },
    "select-name": {
        "WCAG2AA.Principle4.Guideline4_1.4_1_2.H91.Select.Name",
        "WCAG2AA.Principle1.Guideline1_3.1_3_1.F68",
    },
    "image-alt": {"WCAG2AA.Principle1.Guideline1_1.1_1_1.H37"},
    "color-contrast": {"WCAG2AA.Principle1.Guideline1_4.1_4_3.G18.Fail"},
}

STRUCTURAL_ATTRIBUTES = {
    "meta-viewport": {"content"},
    "tabindex": {"tabindex"},
    "landmark-one-main": {"role"},
    "page-has-heading-one": {"role", "aria-level"},
    "region": {"role", "aria-labelledby"},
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


def target_incomplete(result, target):
    checks = result.get("incomplete_targets")
    if checks is not None:
        return any(same_target(item, target) for item in checks)
    return target["rule_id"] in result["incomplete"]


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
    return page.evaluate(r"""({selector, rule}) => {
        const node = document.querySelector(selector);
        const nearby = [];
        for (const sibling of [node?.previousElementSibling, node?.nextElementSibling]) {
            if (sibling?.matches('label, span, legend') && sibling.getClientRects().length) {
                const text = sibling.innerText.trim();
                if (text.length <= 100) nearby.push(text);
            }
        }
        const info = {};
        const visible = element => element.getClientRects().length
            && getComputedStyle(element).visibility === 'visible'
            && !element.closest('[hidden], [aria-hidden="true"], [inert]');
        const single = query => {
            const candidates = Array.from(document.querySelectorAll(query)).filter(visible);
            return candidates.length === 1 ? window.patchproofSelector(candidates[0]) : null;
        };
        if (node && rule === 'color-contrast') {
            info.placeholder = node.matches('input:placeholder-shown, textarea:placeholder-shown');
            const ink = info.placeholder ? getComputedStyle(node, '::placeholder') : getComputedStyle(node);
            info.foreground = ink.color;
            let background = null;
            let simple = true;
            for (let el = node; el; el = el.parentElement) {
                const css = getComputedStyle(el);
                if (css.opacity !== '1' || css.mixBlendMode !== 'normal' || css.filter !== 'none'
                    || css.backdropFilter !== 'none') {
                    simple = false;
                    break;
                }
                if (background) continue;
                if (css.backgroundImage !== 'none') {
                    simple = false;
                    break;
                }
                if (css.backgroundColor.startsWith('rgb(')) background = css.backgroundColor;
                else if (css.backgroundColor !== 'rgba(0, 0, 0, 0)') {
                    simple = false;
                    break;
                }
            }
            if (simple && (background || !getComputedStyle(document.documentElement).colorScheme.includes('dark'))) {
                info.background = background || 'rgb(255, 255, 255)';
                if (info.placeholder) {
                    const channels = ink.color.match(/[0-9.]+/g)?.map(Number);
                    if (!channels || !ink.color.startsWith('rgb')) delete info.foreground;
                    else {
                        const alpha = (channels[3] ?? 1) * Number(ink.opacity);
                        const bg = info.background.match(/[0-9]+/g).map(Number);
                        info.foreground = 'rgb(' + bg.map((b,i) => Math.round(channels[i]*alpha + b*(1-alpha))).join(', ') + ')';
                    }
                }
            }
        } else if (node?.matches('a[href]') && rule === 'link-name') {
            const url = new URL(node.href);
            if (node.querySelector('img') && url.origin === location.origin && url.pathname === '/'
                && !url.search && !url.hash) info.link_name = 'Home';
            if (/^javascript:\s*refreshCaptcha\d*\(\s*\);?\s*$/i.test(node.getAttribute('href'))
                && node.querySelector('.fa-refresh, .fa-rotate-right')) info.link_name = 'Refresh CAPTCHA';
        } else if (node && rule === 'tabindex') {
            info.native_focus = node.tabIndex > 0 &&
                node.matches('a[href], button:enabled, input:enabled:not([type="hidden"]), select:enabled, textarea:enabled')
                && !node.closest('[role="tablist"], [role="menu"], [role="grid"], [role="listbox"], [role="tree"]');
        } else if (node && ['landmark-one-main', 'region'].includes(rule) && !document.querySelector('main, [role="main"]')) {
            const main = single(':is(div,section):is(#main,#main-content,#maincontent,.main-content):not([role])');
            const container = main && document.querySelector(main);
            if (container && !container.closest('nav, aside, header, footer, article, [role]')
                && (rule === 'landmark-one-main' || container.contains(node))) info.main = main;
        } else if (node && rule === 'page-has-heading-one') {
            const title = ':is(h2,h3,h4,h5,h6,[role="heading"]):is(#page-title, #main-heading, .page-title)';
            info.heading = single(title);
        }
        if (!info.main && node?.matches('section, article') && rule === 'region' && !node.hasAttribute('role')) {
            const title = node.querySelector(':scope > :is(h1,h2,h3,h4,h5,h6)[id]');
            if (title && visible(title) && title.textContent.trim() && !title.id.match(/\s/)
                && document.querySelectorAll('#' + CSS.escape(title.id)).length === 1) {
                info.region_title = title.id;
            }
        }
        return {visible_text: document.body?.innerText || '', nearby: nearby.join(' '), rule_context: info};
    }""", {"selector": target["selector"], "rule": target["rule_id"]})


def _snippet(locator):
    return locator.evaluate("""node => {
        if (node === document.documentElement) return node.cloneNode(false).outerHTML.split('></html>')[0] + '>';
        return node.outerHTML.slice(0, 1600);
    }""")


def _apply(page, target, operations):
    page.evaluate("""({selector, operations, rule}) => {
        const nodes = document.querySelectorAll(selector);
        if (nodes.length !== 1) throw new Error('The selector must match exactly one element.');
        const node = nodes[0];
        const placeholder = rule === 'color-contrast' && node.matches('input:placeholder-shown, textarea:placeholder-shown')
            && operations.every(op => op.op === 'placeholder_color');
        if (!placeholder && node.closest('[id*="captcha" i], [class*="captcha" i], [src*="captcha" i], [alt*="captcha" i]')) {
            throw new Error('CAPTCHA-like content requires a human decision.');
        }
        for (const operation of operations) {
            if (operation.op === 'set_text') node.textContent = operation.value;
            else if (operation.op === 'set_style') node.style.setProperty(operation.attr, operation.value, 'important');
            else if (operation.op === 'placeholder_color') {
                const style = document.createElement('style');
                document.head.append(style);
                style.sheet.insertRule(selector + '::placeholder {}');
                const declaration = style.sheet.cssRules[0].style;
                declaration.setProperty('color', operation.value, 'important');
                declaration.setProperty('opacity', '1', 'important');
            } else if (operation.op === 'static_banner') {
                if (!node.matches('marquee')) throw new Error('Expected a scrolling banner.');
                const contents = node.innerHTML;
                const banner = document.createElement('div');
                for (const attr of node.attributes) {
                    if (!['scrollamount','scrolldelay','behavior','direction','loop','truespeed'].includes(attr.name))
                        banner.setAttribute(attr.name, attr.value);
                }
                while (node.firstChild) banner.appendChild(node.firstChild);
                node.replaceWith(banner);
                if (banner.innerHTML !== contents) throw new Error('Banner content or link order changed.');
            } else node.setAttribute(operation.attr, operation.value);
        }
    }""", {"selector": operations[0]["selector"], "operations": operations, "rule": target["rule_id"]})


def verify_batch(browser, baseline, drafts):
    """Apply one rule's drafts to one sandbox copy and audit the combined result."""
    evidence = []
    with sandbox_copy(browser, baseline) as page:
        counts = page.evaluate(COUNTS)
        before = run_axe(page)
        has_sniffer = any(item.get("source_engine") == "HTML_CodeSniffer" for item, _ in drafts)
        before_messages = run_htmlcs(page) if has_sniffer else None
        for violation, proposal in drafts:
            target = classify(violation)
            operations = proposal["operations"]
            rule = target["rule_id"]
            selector = target["selector"]
            if rule in {"region", "landmark-one-main", "page-has-heading-one"}:
                context = target_context(page, target)["rule_context"]
                selector = context.get("heading") if rule == "page-has-heading-one" else context.get("main") or selector
            allowed = STRUCTURAL_ATTRIBUTES.get(rule, {"aria-label", "aria-labelledby", "alt", "lang"})
            if target["bucket"] == 3 or not operations or not selector or any(
                op["selector"] != selector or not isinstance(op["value"], str)
                or not (op["op"] == "set_text" and rule not in STRUCTURAL_ATTRIBUTES
                        or op["op"] == "set_attr" and op["attr"] in allowed
                        or rule == "marquee" and op["op"] == "static_banner" and op["value"] == "div"
                        or rule == "color-contrast" and op["op"] in {"set_style", "placeholder_color"} and op["attr"] == "color"
                           and re.fullmatch(r"#[0-9a-f]{6}", op["value"]))
                for op in operations
            ):
                raise ValueError("The sandbox only accepts supported changes at the verified target.")
            locator = page.locator(selector)
            if locator.count() != 1:
                raise ValueError("The selector must match exactly one element in the sandbox.")
            if target.get("source_engine") == "HTML_CodeSniffer":
                codes = set(target["source_codes"])
                if matching_codes(before_messages or [], target, codes) != codes:
                    raise ValueError("HTML_CodeSniffer could not reproduce all original errors at this target.")
            elif not any(same_target(item, target) for item in before["violations"]):
                raise ValueError("The target finding could not be reproduced in the sandbox.")
            if rule == "marquee":
                path = locator.evaluate("""node => {
                    const parts = [];
                    while (node.parentElement) {
                        parts.unshift(':nth-child(' + (Array.from(node.parentElement.children).indexOf(node)+1) + ')');
                        node = node.parentElement;
                    }
                    return 'html > ' + parts.join(' > ');
                }""")
                locator = page.locator(path)
            evidence.append((target, locator, _snippet(locator), locator.aria_snapshot(timeout=2500), operations))

        for target, _, _, _, operations in evidence:
            _apply(page, target, operations)
        after = audit(page)
        after_counts = page.evaluate(COUNTS)
        new_keys = ({violation_key(item) for item in after["violations"]}
                    - {violation_key(item) for item in before["violations"]})
        results = [_evaluate(baseline, after, target, locator, before_html, before_tree, counts, after_counts, new_keys)
                   for target, locator, before_html, before_tree, _ in evidence]
        for result, (_, locator, _, _, ops) in zip(results, evidence, strict=True):
            if ops[0]["op"] == "placeholder_color":
                css = ops[0]["selector"] + "::placeholder { color: " + ops[0]["value"] + " !important; opacity: 1 !important; }"
                result["diff"] = "\n".join(difflib.unified_diff([], [css], fromfile="before.css", tofile="sandbox.css", lineterm=""))
            result["screenshot"] = _screenshot(page, locator)
        return results


def _screenshot(page, locator):
    name = uuid4().hex + ".png"
    folder = DATA_DIR / "screenshots"
    shot = None
    try:
        if not locator.is_visible():
            return None
        shot = locator.evaluate_handle("""node => {
            node.scrollIntoView({block: 'center', inline: 'center', behavior: 'instant'});
            const bounds = node.getBoundingClientRect();
            const clamp = (value, limit) => Math.max(0, Math.min(value, limit));
            const left = clamp(Math.floor(bounds.left - 4), innerWidth - 2) + 1;
            const top = clamp(Math.floor(bounds.top - 4), innerHeight - 2) + 1;
            const right = clamp(Math.ceil(bounds.right + 4), innerWidth - 1);
            const bottom = clamp(Math.ceil(bounds.bottom + 4), innerHeight - 1);
            if (right <= left || bottom <= top) return null;
            const padX = Math.min(96, Math.max(24, (right - left) * .25));
            const padY = Math.min(96, Math.max(24, (bottom - top) * .25));
            const width = Math.min(innerWidth, Math.max(420, right - left + Math.max(96, 2 * padX + 24)));
            const height = Math.min(innerHeight, Math.max(250, bottom - top + Math.max(96, 2 * padY + 24)));
            const x = clamp(Math.round((left + right - width) / 2), innerWidth - width);
            const y = clamp(Math.round((top + bottom - height) / 2), innerHeight - height);
            const marker = document.createElement('div');
            marker.style.cssText = 'all:initial;position:fixed;z-index:2147483647;pointer-events:none;'
                + 'box-sizing:border-box;border:5px solid #d71c35;border-radius:50%;background:transparent;'
                + 'box-shadow:0 0 0 2px white,inset 0 0 0 1px white';
            Object.assign(marker.style, {left: (left - padX) + 'px', top: (top - padY) + 'px',
                width: (right - left + 2 * padX) + 'px', height: (bottom - top + 2 * padY) + 'px'});
            document.documentElement.append(marker);
            return {marker, clip: {x, y, width, height}};
        }""", timeout=2000)
        clip = shot.evaluate("shot => shot?.clip")
        if clip is None:
            return None
        folder.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=folder / name, clip=clip, timeout=2000, animations="disabled")
        return name
    except (Error, OSError):
        return None
    finally:
        if shot is not None:
            try:
                shot.evaluate("shot => shot?.marker.remove()")
                shot.dispose()
            except Error:
                pass


def _evaluate(baseline, after, target, locator, before_html, before_tree, counts, after_counts, new_keys):
    after_html = _snippet(locator)
    result = {
        "verdict": "rejected", "reason": None, "before_tree": before_tree,
        "after_tree": locator.aria_snapshot(timeout=2500),
        "diff": "\n".join(difflib.unified_diff(before_html.splitlines(), after_html.splitlines(),
                                                fromfile="before", tofile="sandbox draft", lineterm="")),
    }
    remaining = any(same_target(item, target) for item in after["violations"])
    second, codes = second_result(baseline, after, target)
    result.update(
        axe="target finding remains" if remaining else "target finding cleared",
        htmlcs=second, htmlcs_codes=codes,
        smoke="element counts unchanged" if counts == after_counts else "element counts changed",
    )
    reasons = []
    sniffer_only = target.get("source_engine") == "HTML_CodeSniffer"
    if sniffer_only:
        result["axe"] = "target finding remains" if remaining else "checked for regressions"
        if second != "matching finding cleared" and second != "matching finding remains":
            reasons.append("HTML_CodeSniffer could not confirm the original errors cleared.")
    if remaining:
        reasons.append("Axe still reports the original finding at this target.")
    if target_incomplete(after, target):
        reasons.append("Axe returned an incomplete result for the target rule.")
    if new_keys:
        reasons.append("New axe findings: " + ", ".join(f"{rule} at {selector}" for rule, selector in sorted(new_keys)))
    if second == "matching finding remains":
        reasons.append("HTML_CodeSniffer still reports a matching finding.")
    if counts != after_counts:
        reasons.append("Input, link, button, or heading counts changed.")
    if reasons:
        return {**result, "reason": " ".join(reasons)}
    return {**result, "verdict": ("verified_two_engines" if second == "matching finding cleared" and not sniffer_only
                                  else "verified_single_engine")}


def verify(browser, baseline, violation, proposal):
    try:
        return verify_batch(browser, baseline, [(violation, proposal)])[0]
    except (Error, ValueError) as exc:
        return {"verdict": "rejected", "reason": str(exc) if isinstance(exc, ValueError)
                else "Chromium could not apply or inspect the patch on this target.",
                "axe": "not run", "htmlcs": "not run", "htmlcs_codes": [],
                "smoke": "not run", "before_tree": "", "after_tree": "", "diff": ""}
