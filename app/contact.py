import re
import time
from html.parser import HTMLParser
from urllib.parse import unquote, urljoin

from app.network import ScanError, fetch, validate_url
from app.scanner import scan
from demo_site.routes import origin

EMAIL = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_{}|~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
CONTACT = re.compile(r"accessibility|support|contact|feedback|help|webmaster", re.I)
ROLE = re.compile(
    r"^(?:accessib[a-z]*|a11y|support|contact|help(?:desk)?|webmaster|feedback|info|enquir[a-z]*|inquir[a-z]*|webteam)"
    r"(?:[-_.][a-z0-9]+)*$", re.I,
)
AT_MARK = re.compile(r"\s*(?:\[\s*at\s*\]|\(\s*at\s*\)|\{\s*at\s*\})\s*", re.I)
DOT_MARK = re.compile(r"\s*(?:\[\s*dot\s*\]|\(\s*dot\s*\)|\{\s*dot\s*\})\s*", re.I)


def valid_email(value):
    return isinstance(value, str) and len(value) <= 254 and EMAIL.fullmatch(value) is not None


def normalize_address(text):
    return DOT_MARK.sub(".", AT_MARK.sub("@", unquote(text)))


def role_address(address):
    return valid_email(address) and ROLE.fullmatch(address.split("@")[0])


class Contacts(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.links = []
        self.emails = set()
        self.hidden = None
        self.text = []
        self.feed(html)
        self.emails.update(address for address in EMAIL.findall(normalize_address("".join(self.text)))
                           if role_address(address))

    def handle_starttag(self, tag, attrs):
        if self.hidden:
            return
        if tag in {"script", "style", "template"}:
            self.hidden = tag
        if tag in {"a", "br", "div", "footer", "li", "p", "section", "td"}:
            self.text.append("\n")
        href = dict(attrs).get("href")
        if tag == "a" and href:
            if href.lower().startswith("mailto:"):
                address = normalize_address(href[7:].split("?", 1)[0]).strip()
                if role_address(address):
                    self.emails.add(address)
            elif CONTACT.search(href.split("?", 1)[0]):
                self.links.append(href)

    def handle_endtag(self, tag):
        if tag == self.hidden:
            self.hidden = None
        if not self.hidden and tag in {"a", "div", "footer", "li", "p", "section", "td"}:
            self.text.append("\n")

    def handle_data(self, data):
        if self.hidden is None:
            self.text.append(data)


def contact_priority(address):
    local = address.lower().split("@")[0]
    if local.startswith(("accessib", "a11y")):
        return 0
    if local.startswith(("help", "support")):
        return 1
    return 2


def find_contacts(ticket):
    url = ticket["final_url"]
    site = origin(url)
    deadline = time.monotonic() + 14
    try:
        initial = scan(ticket["url"], replay=True)
        if origin(initial["final_url"]) != site:
            raise ScanError("The saved scan belongs to a different site.")
        html = initial["rendered_html"]
    except ScanError:
        _, status, kind, body = fetch(url, deadline, allowed_origin=site)
        if status != 200 or not kind.lower().startswith("text/html"):
            return []
        html = body.decode("utf8", errors="replace")
    contacts = Contacts(html)
    results = {address: url for address in sorted(contacts.emails)}
    if any(contact_priority(address) < 2 for address in results):
        return sorted(results.items(), key=lambda row: (contact_priority(row[0]), row[0]))[:8]
    pages = []
    for href in [*contacts.links[:30], "/contact", "/accessibility"]:
        try:
            link = validate_url(urljoin(url, href)).geturl()
            if origin(link) == site and link != url and link not in pages:
                pages.append(link)
        except ScanError:
            continue
    for link in pages[:3]:
        if len(results) >= 5:
            break
        try:
            final_url, status, kind, body = fetch(link, deadline, allowed_origin=site)
            if status == 200 and kind.lower().startswith("text/html"):
                for address in sorted(Contacts(body.decode("utf8", errors="replace")).emails):
                    results.setdefault(address, final_url)
        except ScanError:
            continue
    root = urljoin(url, "/")
    if not results and root != url and root not in pages[:3]:
        try:
            final_url, status, kind, body = fetch(root, deadline, allowed_origin=site)
            if status == 200 and kind.lower().startswith("text/html"):
                results.update((address, final_url) for address in Contacts(body.decode("utf8", errors="replace")).emails)
        except ScanError:
            pass
    return sorted(results.items(), key=lambda row: (contact_priority(row[0]), row[0]))[:8]
