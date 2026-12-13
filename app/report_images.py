"""Capture finding previews from the same offline page used for verification."""
import logging
from itertools import zip_longest

from playwright.sync_api import Error

from app.config import DATA_DIR
from app.scanner import sandbox_copy


def capture_slides(browser, baseline, items, scan_id):
    checked = [item for item in items if item["result_state"] == "checked"]
    unresolved = [item for item in items if item["result_state"] != "checked"]
    slides = []
    seen = set()
    try:
        with sandbox_copy(browser, baseline) as page:
            for pair in zip_longest(checked, unresolved):
                for item in pair:
                    if not item or not item.get("selector"):
                        continue
                    selector = item["selector"]
                    key = (selector, item["result_state"])
                    if key in seen:
                        continue
                    seen.add(key)
                    node = page.locator(selector)
                    try:
                        if node.count() != 1 or not node.is_visible():
                            continue
                        checked_fix = item["result_state"] == "checked"
                        marker = node.evaluate_handle("""(el, checked) => {
                            if (el.matches('html, body')) return null;
                            el.scrollIntoView({block:'center', inline:'center', behavior:'instant'});
                            const rect = el.getBoundingClientRect();
                            const left = Math.max(2,rect.left-3), top = Math.max(2,rect.top-3);
                            const width = Math.min(innerWidth-2,rect.right+3)-left;
                            const height = Math.min(innerHeight-2,rect.bottom+3)-top;
                            if (width < 5 || height < 5) return null;
                            const box = document.createElement('div');
                            box.style.cssText = 'all:initial;position:fixed;pointer-events:none;z-index:2147483647;box-sizing:border-box;';
                            Object.assign(box.style,{left:left+'px',top:top+'px',width:width+'px',height:height+'px'});
                            const padX = Math.min(96, Math.max(24, width * .25));
                            const padY = Math.min(96, Math.max(24, height * .25));
                            const ring = document.createElement('div');
                            ring.style.cssText = 'all:initial;position:absolute;pointer-events:none;'
                                + 'box-sizing:border-box;border-radius:50%;background:transparent;';
                            Object.assign(ring.style,{left:-padX+'px',top:-padY+'px',
                                width:(width+2*padX)+'px',height:(height+2*padY)+'px',
                                border:'5px solid '+(checked?'#008447':'#d71c35'),
                                boxShadow:'0 0 0 2px white,inset 0 0 0 1px white'});
                            box.append(ring);
                            document.documentElement.append(box);
                            return box;
                        }""", checked_fix)
                        try:
                            if marker.as_element() is None:
                                continue
                            clip = marker.evaluate("""(box, padding) => {
                                const bounds = box.getBoundingClientRect();
                                const x = Math.max(0, Math.floor(bounds.left - padding));
                                const y = Math.max(0, Math.floor(bounds.top - padding));
                                const right = Math.min(innerWidth, Math.ceil(bounds.right + padding));
                                const bottom = Math.min(innerHeight, Math.ceil(bounds.bottom + padding));
                                return {x, y, width: right - x, height: bottom - y};
                            }""", 120)
                            folder = DATA_DIR / "report_images" / scan_id
                            folder.mkdir(parents=True, exist_ok=True)
                            index = len(slides)
                            page.screenshot(path=folder / f"{index}.jpg", type="jpeg", quality=82,
                                            animations="disabled", timeout=2500, clip=clip)
                            slides.append({"index": index, "rule": item["rule_id"], "selector": selector,
                                           "state": item["result_state"]})
                        finally:
                            marker.evaluate("el => el?.remove()")
                            marker.dispose()
                    except Error:
                        continue
                    if len(slides) >= 6:
                        return slides
    except (Error, OSError):
        logging.getLogger(__name__).warning("Report screenshot capture interrupted", exc_info=True)
    return slides
