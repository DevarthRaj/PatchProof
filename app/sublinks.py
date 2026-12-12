import re
from html.parser import HTMLParser
from posixpath import splitext
from urllib.parse import unquote, urljoin

from app.network import ScanError, validate_url
from app.sites import report_origin

LIMIT = 20
ASSETS = {".css", ".csv", ".doc", ".docx", ".gif", ".ico", ".jpeg", ".jpg", ".js", ".json",
          ".mp3", ".mp4", ".pdf", ".png", ".svg", ".webp", ".xls", ".xlsx", ".zip"}
ACTIONS = re.compile(r"(?:^|[/_.-])(?:log[-_]?out|sign[-_]?out|delete|remove|pay(?:ment)?|download|"
                     r"captcha|verify|reset|submit|login|sign[-_]?in|register)(?:$|[/_.-])", re.I)


class PageLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.base = None
        self.links = []
        self.current = None
        self.hidden = None

    def handle_starttag(self, tag, attributes):
        if self.hidden:
            return
        if tag in {"script", "style", "template"}:
            self.hidden = tag
            return
        attrs = dict(attributes)
        if tag == "base" and self.base is None:
            self.base = attrs.get("href")
        if tag == "a":
            self.handle_endtag("a")
            if "download" not in attrs and attrs.get("href"):
                self.current = (attrs["href"], [attrs["aria-label"]] if attrs.get("aria-label") else [])

    def handle_data(self, data):
        if not self.hidden and self.current is not None:
            self.current[1].append(data)

    def handle_endtag(self, tag):
        if tag == self.hidden:
            self.hidden = None
        elif tag == "a" and self.current is not None:
            href, text = self.current
            self.links.append((href, " ".join(" ".join(text).split())[:100]))
            self.current = None


def discover_sublinks(url, html):
    parser = PageLinks()
    parser.feed(html)
    parser.close()
    parser.handle_endtag("a")
    try:
        base = urljoin(url, parser.base) if parser.base else url
    except ValueError:
        base = url
    website = report_origin(url)
    current_path = validate_url(url).path or "/"
    matches = {}
    for href, label in parser.links:
        try:
            if href.strip().startswith("#"):
                continue
            parts = validate_url(urljoin(base, href.strip()))
            path = unquote(parts.path or "/")
            if (report_origin(parts.geturl()) != website or parts.query or (parts.path or "/") == current_path
                    or ACTIONS.search(path) or ACTIONS.search(label.replace(" ", "-"))
                    or splitext(path)[1].lower() in ASSETS):
                continue
        except (ScanError, ValueError):
            continue
        target = website + (parts.path or "/")
        matches.setdefault(target, {"url": target, "path": parts.path or "/", "label": label})
        if len(matches) == LIMIT:
            break
    return list(matches.values())
