import json
import os
import re
from collections import Counter
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse, StreamingResponse
from fastapi.templating import Jinja2Templates

from app import gmail
from app.contact import find_contacts, valid_email
from app.explain import explain_with_gemini
from app.config import DATA_DIR, DEMO_BASE_URL, PITCH, REPLAY, ROOT, UW_DEMO
from app.network import ScanError, validate_url
from app.sites import latest_report_images, get_website, impact_rank, remove_from_dashboard, report_origin, site_for_url, sublink_exists, websites
from app.tickets import TicketActionError, advance, claim_recheck, completed_scan_page, create_scan, get_scan, get_ticket, record_event, verified_records
from app.workflow import run_recheck, run_scan
from demo_site.routes import PAGES, demo_slug, origin

EXPERIENCE = {
    "label": ("A screen reader may say only ?edit text?. The person cannot tell what to type.", "3.3.2 Labels or Instructions"),
    "button-name": ("A person hears a button announced without knowing what it does.", "4.1.2 Name, Role, Value"),
    "link-name": ("A person navigating by links cannot tell where this link goes.", "2.4.4 Link Purpose"),
    "select-name": ("A person can hear the choices without knowing what they are choosing.", "4.1.2 Name, Role, Value"),
    "html-has-lang": ("A screen reader may pronounce the page in the wrong language.", "3.1.1 Language of Page"),
    "image-alt": ("A person who cannot see the image may miss the information it carries.", "1.1.1 Non-text Content"),
    "color-contrast": ("People with low vision may struggle to read text against its background.", "1.4.3 Contrast"),
    "link-in-text-block": ("A person who cannot distinguish the link colour may miss the link in the paragraph.", "1.4.1 Use of Color"),
    "region": ("A person navigating by page regions may miss content outside those regions.", ""),
    "page-has-heading-one": ("A person navigating by headings may have trouble locating the page?s main topic.", ""),
    "tabindex": ("Someone using a keyboard may jump between controls in an unexpected order.", ""),
    "meta-viewport": ("Someone with low vision may be unable to zoom in to read the page on a phone.", "1.4.4 Resize Text"),
    "landmark-one-main": ("A person navigating by landmarks may have trouble jumping to the main content.", ""),
    "captcha": ("A person who cannot read the challenge may be unable to submit the form.", "1.1.1 Non-text Content"),
}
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
    samples = [("Accessible University (fictional)", UW_DEMO)] + [(title, f"{DEMO_BASE_URL.rstrip('/')}/demo/{slug}") for slug, title in PAGES.items()]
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


def _completed_report_path(scan):
    if scan["state"] != "Complete" or not scan["summary"]:
        return None
    summary = scan["summary"]
    website_id = summary.get("website_id") or site_for_url(summary["final_url"])
    return f"/website/{website_id}?scan={scan['id']}" if website_id else None


def _finding_state(item, ticket_lookup):
    key = item.get("result_state")
    if key is None:
        key = "skipped" if item["not_attempted"] else "person"
        if item.get("ticket_id") and item["bucket"] == 1:
            ticket = ticket_lookup(item["ticket_id"])
            if ticket:
                record = next((r for r in ticket["payload"]["records"] if r["target"]["target"] == item["target"]), None)
                if record:
                    key = "checked" if record["verification"]["verdict"].startswith("verified_") else "rejected"
    if key == "rejected" and not item.get("verification_reason") and item.get("ticket_id"):
        ticket = ticket_lookup(item["ticket_id"])
        if ticket:
            for record in ticket["payload"]["records"]:
                target = record["target"]
                check = record["verification"]
                if (target["target"] == item["target"] and target["html"] == item["html"]
                        and record["proposal"] == item.get("proposal") and check["verdict"] == "rejected"):
                    item["verification_reason"] = "Linked ticket: " + check["reason"]
                    break
    return key


@router.get("/scan/{identifier}")
def show_scan(request: Request, identifier: str, details: bool = False):
    report = _scan(identifier)
    destination = _completed_report_path(report)
    if destination and not details:
        return RedirectResponse(destination, status_code=303)
    groups = {key: [] for key in ("checked", "rejected", "person", "skipped")}
    for index, item in enumerate((report["summary"] or {}).get("items", [])):
        item["explain_index"] = index
        key = _finding_state(item, get_ticket)
        groups[key].append(item)
    for items in groups.values():
        items.sort(key=lambda item: impact_rank(item.get("impact")))
    skipped_examples = {}
    for item in groups["skipped"]:
        skipped_examples.setdefault(item["rule_id"], item["explain_index"])
    summary = report["summary"]
    return templates.TemplateResponse(request, "scan.html", {
        "scan": report, "groups": groups, "experience": EXPERIENCE,
        "website_id": site_for_url(summary["final_url"]) if summary else None,
        "skipped_rules": sorted(Counter(item["rule_id"] for item in groups["skipped"]).items()),
        "skipped_examples": skipped_examples,
    })


@router.get("/scan/{identifier}/status")
def scan_status(identifier: str):
    scan = _scan(identifier)
    return {"message": scan["state"], "done": scan["state"] in {"Complete", "Failed"},
            "next_url": _completed_report_path(scan)}


def _ticket(identifier):
    ticket = get_ticket(identifier)
    if ticket is None:
        raise HTTPException(404, "Ticket not found.")
    return ticket


def _ticket_view(request, ticket, error=None):
    records = verified_records(ticket)
    rule = ticket["payload"]["records"][0]["target"]["rule_id"]
    lines_changed = sum(
        line.startswith(("+", "-")) and not line.startswith(("+++", "---"))
        for record in records for line in record["verification"]["diff"].splitlines()
    )
    site_id = ticket.get("website_id")
    impacts = [record["target"].get("impact") or "unknown" for record in ticket["payload"]["records"]]
    return templates.TemplateResponse(request, "ticket.html", {
        "ticket": ticket, "error": error, "fix_count": len(records), "lines_changed": lines_changed,
        "ticket_name": "Form labels" if rule == "label" else rule.replace("-", " ").capitalize(),
        "targets": len(ticket["payload"]["records"]),
        "website_id": site_id, "priority": min(impacts, key=impact_rank),
        "can_recheck": (not REPLAY or bool(demo_slug(ticket["url"]))) and bool(verified_records(ticket)),
        "staged": bool(demo_slug(ticket["url"])),
    }, status_code=409 if error else 200)


@router.get("/ticket/{identifier}")
def show_ticket(request: Request, identifier: str):
    _ticket(identifier)
    record_event(identifier, "Opened")
    return _ticket_view(request, _ticket(identifier))


def _explanation_view(request, item, back):
    key = "captcha" if "CAPTCHA" in (item.get("reason") or "") else item["rule_id"]
    guidance = EXPERIENCE.get(key, ("", ""))[0] or item.get("description", "")
    generated = explain_with_gemini(item, guidance) if _dashboard_allowed(request) else None
    text = generated or guidance or "The automated check flagged this element. Review the result to determine who it affects."
    return templates.TemplateResponse(request, "explanation.html", {
        "item": item, "text": text, "generated": bool(generated), "back": back,
    })


@router.post("/ticket/{identifier}/explain")
def explain_ticket(request: Request, identifier: str):
    ticket = _ticket(identifier)
    item = min((record["target"] for record in ticket["payload"]["records"]),
               key=lambda target: impact_rank(target.get("impact")))
    return _explanation_view(request, item, f"/ticket/{identifier}")


@router.post("/scan/{identifier}/explain")
def explain_finding(request: Request, identifier: str, finding: int = Form()):
    scan = _scan(identifier)
    items = (scan["summary"] or {}).get("items", [])
    if finding < 0 or finding >= len(items):
        raise HTTPException(404, "Finding not found.")
    return _explanation_view(request, items[finding], f"/scan/{identifier}?details=1")


@router.get("/ticket/{identifier}/image/{name}")
def ticket_image(identifier: str, name: str):
    ticket = _ticket(identifier)
    if not re.fullmatch(r"[0-9a-f]{32}\.png", name):
        raise HTTPException(404)
    checks = [result["verification"] for record in ticket["payload"]["records"]
              for result in [record, *record["constructed"]]]
    path = DATA_DIR / "screenshots" / name
    if not any(check.get("screenshot") == name for check in checks) or not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, media_type="image/png")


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


def _website(identifier):
    site = get_website(identifier)
    if site is None:
        raise HTTPException(404, "Website report not found.")
    return site


def _dashboard_allowed(request):
    local = {"localhost", "127.0.0.1", "::1"}
    return bool(request.client and request.url.hostname in local and request.client.host in local)


templates.env.globals["dashboard_allowed"] = _dashboard_allowed


@router.get("/dashboard")
def dashboard(request: Request):
    if not _dashboard_allowed(request):
        raise HTTPException(404)
    return templates.TemplateResponse(request, "dashboard.html", {"websites": websites()})


def _group_log_findings(scans):
    tickets = {}

    def ticket_lookup(identifier):
        if identifier not in tickets:
            tickets[identifier] = get_ticket(identifier)
        return tickets[identifier]

    for scan in scans:
        groups = {"Accepted": [], "Rejected": [], "Human decision needed": []}
        for item in scan.pop("summary").get("items", []):
            state = _finding_state(item, ticket_lookup)
            if state == "skipped":
                continue
            if state == "checked":
                label = "Accepted"
                reason = "The sandbox check cleared this finding."
                if item.get("verification_verdict") == "verified_two_engines":
                    reason = "Rule-verified by two engines. Both checks cleared the finding in the sandbox."
                elif item.get("verification_verdict") == "verified_single_engine":
                    reason = f"{item.get('source_engine') or 'axe-core'} reported the original finding. One engine confirmed the sandbox fix."
            elif state == "rejected":
                label = "Rejected"
                reason = item.get("verification_reason") or "The reason was not saved with this scan."
            else:
                label = "Human decision needed"
                reason = (item.get("proposal") or {}).get("reason") or item.get("reason")
                if not reason:
                    reason = "The reason was not saved with this scan."
            groups[label].append({"rule": item["rule_id"], "selector": item.get("selector"),
                                  "ticket": item.get("ticket_id"), "reason": reason,
                                  "problem": item.get("description"),
                                  "operations": (item.get("proposal") or {}).get("operations", [])})
        scan["groups"] = groups


@router.get("/logs")
def scan_logs(request: Request, before: int = 0):
    if not _dashboard_allowed(request):
        raise HTTPException(404)
    if before < 0 or before > 2**63 - 1:
        raise HTTPException(422, "Invalid log page.")
    scans, next_page = completed_scan_page(before)
    _group_log_findings(scans)
    return templates.TemplateResponse(request, "logs.html", {"scans": scans, "next_page": next_page})


def _log_text():
    yield "PatchProof finding logs\n"
    before = 0
    while True:
        scans, before = completed_scan_page(before)
        _group_log_findings(scans)
        if not scans:
            yield "No completed scans.\n"
        for scan in scans:
            lines = ["", f"Website: {scan['url']}", f"Scan: {scan['id']}"]
            for outcome, entries in scan["groups"].items():
                lines.extend(["", f"{outcome} ({len(entries)})"])
                for entry in entries:
                    lines.extend(["", f"Rule: {entry['rule']}"])
                    if entry["problem"]:
                        lines.append(f"Problem: {entry['problem']}")
                    if entry["selector"]:
                        lines.append(f"Element: {entry['selector']}")
                    if entry["operations"]:
                        lines.append("Proposed fix: " + json.dumps(entry["operations"], ensure_ascii=False))
                    lines.append(f"Reason: {entry['reason']}")
            yield "\n".join(lines) + "\n"
        if before is None:
            break


@router.get("/logs/download")
def download_logs(request: Request):
    if not _dashboard_allowed(request):
        raise HTTPException(404)
    return StreamingResponse(_log_text(), media_type="text/plain; charset=utf-8", headers={
        "Content-Disposition": 'attachment; filename="patchproof-finding-logs.txt"',
        "Cache-Control": "no-store",
    })


@router.post("/dashboard")
def update_dashboard(request: Request, action: str = Form(), website_id: str = Form(default="")):
    if not _dashboard_allowed(request):
        raise HTTPException(404)
    source = request.headers.get("origin")
    if request.headers.get("sec-fetch-site") == "cross-site" or (
        source and source.rstrip("/") != str(request.base_url).rstrip("/")
    ):
        raise HTTPException(403)
    if action == "clear":
        remove_from_dashboard()
    elif action == "remove":
        _website(website_id)
        remove_from_dashboard(website_id)
    else:
        raise HTTPException(422, "Choose remove or clear.")
    return RedirectResponse("/dashboard", status_code=303)


def _linked_report(site, report):
    summary = report["summary"]
    rows = {}
    tickets = {ticket["id"]: ticket for ticket in site["tickets"]}
    for item in summary["items"]:
        ticket_id = item.get("ticket_id")
        key = (item["rule_id"], ticket_id, "" if ticket_id else item.get("result_state", "person"))
        if key not in rows:
            rows[key] = {"id": ticket_id, "rule": key[0], "count": 0, "impact": "unknown",
                         "path": urlsplit(summary["final_url"]).path or "/",
                         "state": tickets[ticket_id]["state"] if ticket_id in tickets else
                                  "Not attempted" if key[2] == "skipped" else "Needs human review"}
        row = rows[key]
        row["count"] += 1
        if impact_rank(item.get("impact")) < impact_rank(row["impact"]):
            row["impact"] = item["impact"]
    findings = sorted(rows.values(), key=lambda row: (impact_rank(row["impact"]), row["rule"]))
    return {**site, "page_url": summary["final_url"], "scan_id": report["id"], "issues": findings,
            "tickets": [row for row in findings if row["id"]], "contact_page": {
                "url": report["url"], "final_url": summary["final_url"]}}


@router.get("/website/{identifier}")
def website_report(request: Request, identifier: str, scan: str = ""):
    site = _website(identifier)
    report = get_scan(scan) if scan else None
    own_scan = report and _completed_report_path(report) == f"/website/{identifier}?scan={scan}"
    if scan and not own_scan:
        raise HTTPException(404, "Scan not found on this website.")
    if own_scan and report.get("scope"):
        site = _linked_report(site, report)
    image_scan, slides = (scan, report["summary"].get("slides", [])) if own_scan else latest_report_images(identifier)
    return templates.TemplateResponse(request, "website_report.html", {
        "image_scan": image_scan, "slides": slides,
        "site": site, "email_lookup": bool(site.get("issues", site["tickets"])) and _can_contact(site),
        "report_link": _report_link(request, site), "scan_id": scan if own_scan else None,
    })


@router.get("/website/{identifier}/images/{scan}/{index}.jpg")
def report_image(identifier: str, scan: str, index: int):
    if not re.fullmatch(r"[0-9a-f]{32}", scan) or not 0 <= index < 6:
        raise HTTPException(404)
    summary = (_scan(scan)["summary"] or {})
    if summary.get("website_id") != identifier or index >= len(summary.get("slides", [])):
        raise HTTPException(404)
    path = DATA_DIR / "report_images" / scan / f"{index}.jpg"
    if not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, media_type="image/jpeg")


@router.post("/website/{identifier}/scan-link")
def scan_link(request: Request, identifier: str, url: str = Form()):
    if not _dashboard_allowed(request):
        raise HTTPException(404)
    site = _website(identifier)
    if not sublink_exists(identifier, url):
        raise HTTPException(404, "This page was not discovered on the website.")
    scan_id = create_scan(url, "", scope=site["origin"])
    request.app.state.executor.submit(run_scan, scan_id)
    return RedirectResponse(f"/scan/{scan_id}", status_code=303)


def _can_contact(site):
    return (not REPLAY and not demo_slug(site["origin"] + "/demo/registration")
            and site["origin"] != report_origin(UW_DEMO))


def _mail_website(identifier, scan=""):
    site = _website(identifier)
    if scan:
        report = _scan(scan)
        if not report.get("scope") or _completed_report_path(report) != f"/website/{identifier}?scan={scan}":
            raise HTTPException(404, "Linked page report not found.")
        site = _linked_report(site, report)
    if not _can_contact(site) or not site.get("issues", site["tickets"]):
        raise HTTPException(403, "Support lookup and Gmail sending are available for public sites in live mode.")
    return site


def _public_report_base():
    share = os.getenv("PATCHPROOF_PUBLIC_URL", "").rstrip("/")
    try:
        parts = validate_url(share)
    except ScanError:
        return None
    if (parts.scheme == "https" and not parts.query and not urlsplit(share).fragment
            and parts.hostname not in {"localhost", "127.0.0.1", "::1"}):
        return share
    return None


def _report_link(request, site):
    base = _public_report_base()
    link = f"{base}/website/{site['id']}" if base else str(request.url_for("website_report", identifier=site["id"]))
    return link + ("?scan=" + site["scan_id"] if site.get("scan_id") else "")


def _website_message(request, site):
    host = site.get("page_url") or urlsplit(site["origin"]).netloc
    count = len(site["tickets"])
    count_phrase = f"{count} ticket" + ("s" if count != 1 else "")
    if site.get("scan_id"):
        count = sum(row["count"] for row in site["issues"])
        count_phrase = f"{count} finding" + ("s" if count != 1 else "")
    body = (
        f"Hello,\n\nCould your team review the accessibility findings for {host}? "
        f"The report includes {count_phrase}, ordered by priority, with the evidence and suggested fixes.\n\n"
        f"Website report: {_report_link(request, site)}\n\nThank you."
    )
    return "Accessibility findings for review", body


def _mail_page(request, site, *, error=None, contacts=(), flow=None, review="", sent=None, looked=False):
    subject, body = (flow.subject, flow.body) if flow else _website_message(request, site)
    recipient = flow.recipient if flow else contacts[0][0] if contacts else None
    compose_url = None
    if recipient and not flow:
        if not _public_report_base():
            findings = []
            for ticket in site.get("issues", site["tickets"])[:5]:
                findings.append(f"- {ticket['impact'].capitalize()}: {ticket['rule']} on {ticket['path'][:140]}")
            body = body.replace("\n\nThank you.", "\n\nHighest priority findings:\n" + "\n".join(findings) + "\n\nThank you.")
        compose_url = "https://mail.google.com/mail/?" + urlencode({
            "view": "cm", "fs": "1", "to": recipient, "su": subject, "body": body,
        })
    config = gmail.settings()
    connected_origin = bool(config and origin(config[2]) == origin(str(request.url)))
    return templates.TemplateResponse(request, "ticket_mail.html", {
        "site": site, "subject": subject, "body": body,
        "local_report_link": not _public_report_base(),
        "sender": flow.sender if flow else None, "recipient": recipient, "compose_url": compose_url,
        "contacts": contacts, "review": review, "error": error, "sent": sent,
        "gmail_configured": connected_origin, "looked": looked,
    }, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


@router.get("/ticket/{identifier}/email")
def legacy_ticket_email(identifier: str):
    site_id = _ticket(identifier).get("website_id")
    _mail_website(site_id)
    return RedirectResponse(f"/website/{site_id}/email", status_code=303)


@router.get("/website/{identifier}/email")
def email_review(request: Request, identifier: str, scan: str = ""):
    return lookup_email(request, identifier, scan)


@router.post("/website/{identifier}/email/lookup")
def lookup_email(request: Request, identifier: str, scan: str = ""):
    site = _mail_website(identifier, scan)
    try:
        return _mail_page(request, site, contacts=find_contacts(site.get("contact_page") or site["tickets"][0]), looked=True)
    except ScanError as exc:
        return _mail_page(request, site, error=str(exc), looked=True)


@router.post("/website/{identifier}/email/connect")
def connect_gmail(request: Request, identifier: str, recipient: str = Form(), account: str = Form(default=""), scan: str = ""):
    site = _mail_website(identifier, scan)
    config = gmail.settings()
    if not config or origin(config[2]) != origin(str(request.url)):
        return _mail_page(request, site, error="Open PatchProof at its configured Gmail redirect address.")
    if not _public_report_base():
        return _mail_page(request, site, error="Set PATCHPROOF_PUBLIC_URL to a public HTTPS address before sending.")
    recipient, account = recipient.strip(), account.strip()
    if not valid_email(recipient) or (account and not valid_email(account)):
        return _mail_page(request, site, error="Enter valid email addresses before connecting Gmail.")
    try:
        subject, body = _website_message(request, site)
        target, browser = gmail.authorize(config, _delivery_scope(identifier, scan), recipient, subject, body, account)
    except gmail.GmailError as exc:
        return _mail_page(request, site, error=str(exc))
    response = RedirectResponse(target, status_code=303, headers={"Referrer-Policy": "no-referrer"})
    response.set_cookie(gmail.COOKIE, browser, max_age=gmail.TTL, httponly=True,
                        secure=config[2].startswith("https://"), samesite="lax")
    return response


def _delivery_scope(identifier, scan):
    return f"{identifier}:{scan}" if scan else identifier


@router.get("/gmail/callback")
def gmail_callback(request: Request, state: str = "", code: str = ""):
    config = gmail.settings()
    if REPLAY or not config or origin(config[2]) != origin(str(request.url)):
        raise HTTPException(403, "Gmail is unavailable at this address.")
    try:
        flow = gmail.take(state, request.cookies.get(gmail.COOKIE), "authorization")
    except gmail.GmailError as exc:
        raise HTTPException(400, str(exc), headers={"Referrer-Policy": "no-referrer"}) from exc
    identifier, _, scan = flow.website_id.partition(":")
    site = _mail_website(identifier, scan)
    if not code:
        return _mail_page(request, site, error="Google sign-in was cancelled.")
    try:
        review = gmail.exchange(config, flow, code)
    except gmail.GmailError as exc:
        return _mail_page(request, site, error=str(exc))
    query = urlencode({"review": review, **({"scan": scan} if scan else {})})
    return RedirectResponse(f"/website/{identifier}/email/confirm?{query}", status_code=303,
                            headers={"Referrer-Policy": "no-referrer", "Cache-Control": "no-store"})


@router.get("/website/{identifier}/email/confirm")
def confirm_email(request: Request, identifier: str, review: str, scan: str = ""):
    site = _mail_website(identifier, scan)
    try:
        flow = gmail.take(review, request.cookies.get(gmail.COOKIE), "send", _delivery_scope(identifier, scan), consume=False)
    except gmail.GmailError as exc:
        return _mail_page(request, site, error=str(exc))
    return _mail_page(request, site, flow=flow, review=review)


@router.post("/website/{identifier}/email/send")
def send_email(request: Request, identifier: str, review: str = Form(), scan: str = ""):
    site = _mail_website(identifier, scan)
    try:
        flow = gmail.take(review, request.cookies.get(gmail.COOKIE), "send", _delivery_scope(identifier, scan))
        gmail.send(flow)
    except gmail.GmailError as exc:
        return _mail_page(request, site, error=str(exc))
    for ticket in site["tickets"]:
        record_event(ticket["id"], "Website report emailed via Gmail")
    response = _mail_page(request, site, sent=flow.recipient)
    response.delete_cookie(gmail.COOKIE)
    return response
