import http.client
import ipaddress
import socket
import threading
import time
from urllib.parse import urljoin, urlsplit

from app.config import USER_AGENT
from demo_site.routes import demo_slug, origin

MAX_BODY = 3_000_000
REDIRECTS = {301, 302, 303, 307, 308}
_rate_lock = threading.Lock()
_next_request = {}


class ScanError(Exception):
    pass


def validate_url(url):
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as exc:
        raise ScanError("Enter a valid public HTTP or HTTPS URL.") from exc
    if (len(url) > 2048 or parts.scheme not in {"http", "https"} or not parts.hostname
            or parts.username is not None or parts.password is not None or port == 0
            or any(ord(char) < 33 or char == "\\" for char in url)
            or "%" in parts.hostname):
        raise ScanError("Enter a public HTTP or HTTPS URL without credentials.")
    return parts._replace(fragment="")


def _address(parts, port):
    hostname = parts.hostname.rstrip(".")
    if not demo_slug(parts.geturl()) and (hostname == "localhost" or hostname.endswith(".localhost")):
        raise ScanError("Use a public URL or one of the staged demo URLs.")
    try:
        addresses = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ScanError("The host could not be resolved.") from exc
    ips = [ipaddress.ip_address(address[4][0].split("%")[0]) for address in addresses]
    if not demo_slug(parts.geturl()) and any(not ip.is_global or ip.is_multicast for ip in ips):
        raise ScanError("Use a public URL or one of the staged demo URLs.")
    if not ips:
        raise ScanError("The host could not be resolved.")
    return str(ips[0])


def _pace(hostname, deadline):
    hostname = hostname.rstrip(".").encode("idna").decode("ascii")
    while True:
        with _rate_lock:
            now = time.monotonic()
            reserved = _next_request.get(hostname, now)
            if max(now, reserved) >= deadline:
                raise ScanError("The page exceeded the request time budget.")
            if reserved <= now:
                _next_request[hostname] = now + 2
                return
        time.sleep(max(0, reserved - now))


def fetch(url, deadline, *, allowed_origin=None):
    for _ in range(6):
        parts = validate_url(url)
        if allowed_origin is not None and origin(parts.geturl()) != allowed_origin:
            raise ScanError("The contact page redirects to a different site.")
        scheme, host = parts.scheme, parts.hostname
        port = parts.port or (443 if scheme == "https" else 80)
        address = _address(parts, port)
        _pace(host, deadline)
        connection_type = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
        connection = connection_type(host, port, timeout=min(8, deadline - time.monotonic()))
        # Connect to the validated address while retaining the original Host and TLS server name.
        connection._create_connection = lambda target, timeout, source: socket.create_connection(
            (address, target[1]), timeout, source
        )
        path = parts.path or "/"
        if parts.query:
            path += "?" + parts.query
        try:
            connection.request("GET", path, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "identity"})
            response = connection.getresponse()
            if response.status in REDIRECTS:
                location = response.getheader("Location")
                if not location:
                    raise ScanError("The page sent a redirect without a destination.")
                url = urljoin(parts.geturl(), location)
                continue
            content_type = response.getheader("Content-Type", "application/octet-stream")
            body = response.read(MAX_BODY + 1)
            if len(body) > MAX_BODY:
                raise ScanError("The page or resource is too large.")
            return parts.geturl(), response.status, content_type, body
        except (OSError, UnicodeError, http.client.HTTPException) as exc:
            raise ScanError(f"Could not fetch {host}: {type(exc).__name__}.") from exc
        finally:
            connection.close()
    raise ScanError("The page exceeded the redirect limit.")
