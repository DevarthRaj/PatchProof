from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates

from app.config import DEMO_BASE_URL, PITCH, REPLAY, ROOT
from app.network import ScanError, validate_url
from app.tickets import TicketActionError, advance, claim_recheck, create_scan, get_scan, get_ticket, verified_records
from app.workflow import run_recheck, run_scan
from demo_site.routes import PAGES, demo_slug

router = APIRouter()
templates = Jinja2Templates(directory=ROOT / "templates")
templates.env.globals.update(
    pitch=PITCH,
    replay=REPLAY,
    verdict_names={
        "verified_two_engines": "Rule-verified by two engines",
        "verified_single_engine": "Verified by one engine · single-engine",
        "rejected": "Rejected",
    },
)


def _home(request, *, url="", note="", error=None):
    samples = [(title, f"{DEMO_BASE_URL.rstrip('/')}/demo/{slug}") for slug, title in PAGES.items()]
    return templates.TemplateResponse(request, "home.html", {"url": url, "note": note, "error": error,
                                                               "samples": samples}, status_code=422 if error else 200)


@router.get("/")
def home(request: Request):
    return _home(request)


@router.post("/scan")
def submit(request: Request, url: str = Form(), note: str = Form(default="")):
    url, note = url.strip(), note.strip()
    try:
        url = validate_url(url).geturl()
        if len(note) > 1000:
            raise ScanError("Keep the note to 1,000 characters.")
    except ScanError as exc:
        return _home(request, url=url, note=note, error=str(exc))
    identifier = create_scan(url, note)
    request.app.state.executor.submit(run_scan, identifier)
    return RedirectResponse(f"/scan/{identifier}", status_code=303)


def _scan(identifier):
    scan = get_scan(identifier)
    if scan is None:
        raise HTTPException(404, "Scan not found.")
    return scan


@router.get("/scan/{identifier}")
def show_scan(request: Request, identifier: str):
    return templates.TemplateResponse(request, "scan.html", {"scan": _scan(identifier)})


@router.get("/scan/{identifier}/status")
def scan_status(identifier: str):
    scan = _scan(identifier)
    return {"message": scan["state"], "done": scan["state"] in {"Complete", "Failed"}}


def _ticket(identifier):
    ticket = get_ticket(identifier)
    if ticket is None:
        raise HTTPException(404, "Ticket not found.")
    return ticket


def _ticket_view(request, ticket, error=None):
    return templates.TemplateResponse(request, "ticket.html", {
        "ticket": ticket, "error": error,
        "can_recheck": not REPLAY and bool(verified_records(ticket)),
        "staged": bool(demo_slug(ticket["url"])),
    }, status_code=409 if error else 200)


@router.get("/ticket/{identifier}")
def show_ticket(request: Request, identifier: str):
    return _ticket_view(request, _ticket(identifier))


@router.get("/ticket/{identifier}/status")
def ticket_status(identifier: str):
    ticket = _ticket(identifier)
    return {"message": "Live re-check in progress" if ticket["checking"] else ticket["state"],
            "done": not ticket["checking"]}


@router.post("/ticket/{identifier}")
def update_ticket(request: Request, identifier: str, action: str = Form()):
    ticket = _ticket(identifier)
    try:
        if action == "recheck":
            claim_recheck(identifier)
            request.app.state.executor.submit(run_recheck, identifier)
        else:
            advance(identifier, action)
    except TicketActionError as exc:
        return _ticket_view(request, ticket, str(exc))
    return RedirectResponse(f"/ticket/{identifier}", status_code=303)
