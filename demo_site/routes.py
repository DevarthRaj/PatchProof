import json
from urllib.parse import urlsplit

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates

from app.config import DEMO_BASE_URL, ROOT
from app.db import db

PAGES = {"registration": "Registration", "services": "Service directory", "control": "Clean control"}
FIXED = {
    "registration": {
        "html": {"lang": "en"},
        "#full-name": {"aria-label": "Full name"},
        "#contact-email": {"aria-label": "Contact email"},
        "#submit-registration": {"aria-label": "Submit registration"},
    },
    "services": {
        "#service-type": {"aria-label": "Service type"},
        "#service-details": {"aria-label": "Service details"},
    },
    "control": {},
}
templates = Jinja2Templates(directory=ROOT / "demo_site")
router = APIRouter(prefix="/demo")


def origin(url):
    parts = urlsplit(url)
    return parts.scheme, parts.hostname, parts.port or (443 if parts.scheme == "https" else 80)


def demo_slug(url):
    if origin(url) == origin(DEMO_BASE_URL):
        path = urlsplit(url).path
        if path in {f"/demo/{slug}" for slug in PAGES}:
            return path.removeprefix("/demo/")
    return None


def page_settings(connection, slug):
    row = connection.execute("SELECT * FROM demo_pages WHERE page = ?", (slug,)).fetchone()
    if row:
        return row["state"], json.loads(row["attributes"])
    return ("fixed" if slug == "control" else "broken"), {}


def save_settings(connection, slug, state, attributes):
    connection.execute("""
        INSERT INTO demo_pages VALUES (?, ?, ?)
        ON CONFLICT(page) DO UPDATE SET state = excluded.state, attributes = excluded.attributes
    """, (slug, state, json.dumps(attributes)))


def apply_staged(connection, slug, operations):
    _, attributes = page_settings(connection, slug)
    for operation in operations:
        selector, attr = operation["selector"], operation["attr"]
        if operation["op"] != "set_attr" or attr not in FIXED[slug].get(selector, {}):
            raise ValueError(f"Staged demo has no binding for {selector} / {attr}.")
        attributes.setdefault(selector, {})[attr] = operation["value"]
    save_settings(connection, slug, "fixed", attributes)


@router.get("/{slug}")
def demo_page(request: Request, slug: str):
    if slug not in PAGES:
        raise HTTPException(404)
    with db() as connection:
        state, attributes = page_settings(connection, slug)
    return templates.TemplateResponse(request, "page.html", {
        "slug": slug,
        "title": PAGES[slug],
        "state": state,
        "attributes": attributes,
    })


@router.post("/{slug}/state")
def change_state(slug: str, state: str = Form()):
    if slug not in PAGES:
        raise HTTPException(404)
    if state not in {"broken", "fixed"}:
        raise HTTPException(422, "Use broken or fixed.")
    with db() as connection:
        connection.execute("BEGIN IMMEDIATE")
        save_settings(connection, slug, state, FIXED[slug] if state == "fixed" else {})
    return RedirectResponse(f"/demo/{slug}", status_code=303)
