import base64
import hashlib
import json
import tempfile
import time
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

from playwright.sync_api import Error, sync_playwright

from app.config import CACHE_DIR, REPLAY, ROOT, USER_AGENT, UW_DEMO
from app.network import ScanError, fetch, validate_url
from app.second_engine import run_htmlcs
from app.db import db
from demo_site.routes import PAGES, demo_slug, origin, page_settings, templates as demo_templates

CACHE_VERSION = 1
SCANNABLE_ASSETS = {"stylesheet", "image", "font"}
SELECTOR = """() => {
    window.patchproofSelector = (element) => {
        if (!(element instanceof Element)) return null;
        const parts = [];
        for (let node = element; node; node = node.parentElement) {
            const id = node.id && '#' + CSS.escape(node.id);
            if (id && document.querySelectorAll(id).length === 1) {
                parts.unshift(id);
                break;
            }
            const tag = CSS.escape(node.localName);
            const siblings = node.parentElement
                ? Array.from(node.parentElement.children).filter(x => x.localName === node.localName)
                : [];
            parts.unshift(siblings.length > 1 ? tag + ':nth-of-type(' + (siblings.indexOf(node) + 1) + ')' : tag);
        }
        return parts.join(' > ');
    };
}"""


@lru_cache(maxsize=1)
def _axe_source():
    return (ROOT / "vendor" / "axe.min.js").read_text(encoding="utf-8")


@contextmanager
def chromium():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(args=[
            "--disable-background-networking",
            "--host-resolver-rules=MAP * ~NOTFOUND",
        ])
        try:
            yield browser
        finally:
            browser.close()


@contextmanager
def rendered_page(browser, url, *, document, assets, live=False, deadline=None):
    context = browser.new_context(bypass_csp=True, user_agent=USER_AGENT,
                                  service_workers="block")
    context.set_default_timeout(3500)
    attempted = set()

    def route_request(route):
        request = route.request
        if request.method != "GET":
            route.abort()
            return
        if request.is_navigation_request() and request.url == url:
            route.fulfill(
                content_type=document["type"],
                headers={"Content-Security-Policy": (
                    "default-src 'none'; style-src 'unsafe-inline' http: https:; "
                    "img-src data: http: https:; font-src data: http: https:; form-action 'none'"
                )},
                body=base64.b64decode(document["body"]),
            )
            return
        if request.resource_type not in SCANNABLE_ASSETS:
            route.abort()
            return
        asset = assets.get(request.url)
        if asset is None and live and request.url not in attempted and len(attempted) < 12:
            attempted.add(request.url)
            try:
                _, status, content_type, body = fetch(request.url, deadline)
                if (status == 200 and len(body) < 750_000
                        and sum(len(item["body"]) for item in assets.values()) < 4_000_000):
                    asset = assets[request.url] = encode_response(content_type, body)
            except ScanError:
                pass
        if asset is None:
            route.abort()
        else:
            route.fulfill(content_type=asset["type"], body=base64.b64decode(asset["body"]))

    try:
        context.route("**/*", route_request)
        context.route_web_socket("**/*", lambda route: route.close())
        page = context.new_page()
        # Override the context setting so Chromium enforces our own policy for untrusted pages.
        context.new_cdp_session(page).send("Page.setBypassCSP", {"enabled": False})
        page.goto(url, wait_until="load", timeout=35_000)
        page.evaluate(SELECTOR)
        yield page
    finally:
        context.close()


def encode_response(content_type, body):
    return {"type": content_type, "body": base64.b64encode(body).decode("ascii")}


def run_axe(page):
    if not page.evaluate("() => Boolean(window.axe)"):
        page.evaluate("(source) => { (0, eval)(source); }", _axe_source())
    return page.evaluate("""async () => {
        const results = await axe.run(document, {iframes: false});
        const language = document.documentElement.getAttribute('lang');
        const captcha = element => {
            for (let node = element; node; node = node.parentElement) {
                if (['id', 'class', 'src', 'alt'].some(name => /captcha/i.test(node.getAttribute(name) || ''))) {
                    return true;
                }
            }
            return false;
        };
        const violations = results.violations.flatMap(rule => rule.nodes.map(node => {
            const selector = node.target.length === 1 && typeof node.target[0] === 'string' ? node.target[0] : null;
            const element = selector && document.querySelector(selector);
            return {
                rule_id: rule.id, description: rule.description, impact: node.impact || rule.impact, target: node.target,
                selector, canonical: window.patchproofSelector(element), html: node.html,
                page_lang: language, captcha: captcha(element)
            };
        }));
        const incompleteTargets = results.incomplete.flatMap(rule =>
            rule.nodes.map(node => ({rule_id: rule.id, target: node.target}))
        );
        return {violations, page_lang: language, incomplete: results.incomplete.map(rule => rule.id),
                incomplete_targets: incompleteTargets};
    }""")


def audit(page):
    result = run_axe(page)
    result["htmlcs"] = run_htmlcs(page)
    result["engine_mode"] = "single-engine" if result["htmlcs"] is None else "two engines ran"
    return result


def _cache_path(url):
    return CACHE_DIR / f"{hashlib.sha256(url.encode()).hexdigest()}.json"


def _save_cache(path, result):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        json.dump(result, stream, ensure_ascii=False)
        temporary = Path(stream.name)
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def scan_hosted_demo(browser, url, *, current):
    slug = demo_slug(url)
    if not slug:
        raise ScanError("Offline re-checks are available for staged pages only.")
    state, attributes = ("fixed" if slug == "control" else "broken"), {}
    if current:
        with db() as connection:
            state, attributes = page_settings(connection, slug)
    html = demo_templates.get_template("page.html").render(
        slug=slug, title=PAGES[slug], state=state, attributes=attributes,
    )
    with rendered_page(browser, url, document=encode_response("text/html; charset=utf-8", html.encode()),
                       assets={}) as page:
        result = audit(page)
        result.update(url=url, final_url=url, rendered_html=page.content(), assets={}, cache_version=CACHE_VERSION)
        return result


def scan(url, *, browser=None, replay=REPLAY, allowed_origin=None):
    url = validate_url(url).geturl()
    path = _cache_path(url)
    if allowed_origin is not None and origin(url) != allowed_origin:
        raise ScanError("The linked page must be on the same site.")
    if replay:
        if demo_slug(url):
            path = path.with_name("staged-seed-" + path.name)
            if not path.exists():
                if browser is None:
                    with chromium() as browser:
                        return scan(url, browser=browser, replay=True)
                result = scan_hosted_demo(browser, url, current=False)
                _save_cache(path, result)
                return result
        elif url == UW_DEMO:
            path = ROOT / "cache" / "accessible-university.json"
        try:
            result = json.loads(path.read_text(encoding="utf-8"))
            if result["cache_version"] != CACHE_VERSION:
                raise ValueError("Cache version mismatch")
        except (OSError, ValueError, KeyError) as exc:
            raise ScanError("Replay has no usable cached scan for this exact URL.") from exc
        if allowed_origin is not None and origin(result["final_url"]) != allowed_origin:
            raise ScanError("The cached link redirects to a different site.")
        return result

    if browser is None:
        with chromium() as browser:
            return scan(url, browser=browser, replay=False, allowed_origin=allowed_origin)

    deadline = time.monotonic() + 30
    final_url, status, content_type, body = fetch(url, deadline, allowed_origin=allowed_origin)
    if status != 200 or content_type.split(";")[0].strip().lower() != "text/html":
        raise ScanError(f"Expected a public HTML page with HTTP 200, received HTTP {status}.")
    assets = {}
    try:
        with rendered_page(browser, final_url, document=encode_response(content_type, body),
                           assets=assets, live=True, deadline=deadline) as page:
            result = audit(page)
            result.update(url=url, final_url=final_url, rendered_html=page.content(), assets=assets,
                          cache_version=CACHE_VERSION)
    except Error as exc:
        raise ScanError("Chromium could not complete the page scan.") from exc
    _save_cache(path, result)
    return result


@contextmanager
def sandbox_copy(browser, result):
    document = encode_response("text/html; charset=utf-8", result["rendered_html"].encode())
    with rendered_page(browser, result["final_url"], document=document, assets=result["assets"]) as page:
        yield page
