from functools import lru_cache

from playwright.sync_api import Error

from app.config import ROOT


@lru_cache(maxsize=1)
def _source():
    return (ROOT / "vendor" / "HTMLCS.js").read_text(encoding="utf-8")


def run_htmlcs(page):
    try:
        if not page.evaluate("() => Boolean(window.HTMLCS)"):
            page.evaluate("(source) => { (0, eval)(source); }", _source())
        return page.evaluate("""() => new Promise((resolve, reject) => {
            const timeout = setTimeout(() => reject(new Error("HTMLCS timed out")), 5000);
            HTMLCS.process("WCAG2AA", document, () => {
                clearTimeout(timeout);
                resolve(HTMLCS.getMessages().map(item => ({
                    code: item.code, message: item.msg,
                    selector: window.patchproofSelector(item.element),
                    type: item.type
                })));
            });
        })""")
    except (OSError, Error):
        return None
