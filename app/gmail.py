import base64
import hashlib
import os
import secrets
import time
from dataclasses import dataclass
from email.message import EmailMessage
from threading import Lock
from urllib.parse import urlencode, urlsplit

import httpx

from app.contact import valid_email

SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"
COOKIE = "patchproof_gmail"
TTL = 600
_lock = Lock()
_pending = {}


class GmailError(Exception):
    pass


@dataclass
class Delivery:
    website_id: str
    recipient: str
    subject: str
    body: str
    browser: str
    verifier: str
    expires: float
    stage: str = "authorization"
    token: str = ""
    sender: str = ""


def settings():
    client = os.getenv("GMAIL_CLIENT_ID")
    secret = os.getenv("GMAIL_CLIENT_SECRET")
    redirect = os.getenv("GMAIL_REDIRECT_URI")
    if not all((client, secret, redirect)):
        return None
    parts = urlsplit(redirect)
    if ((parts.scheme != "https" and not (parts.scheme == "http" and parts.hostname in {"localhost", "127.0.0.1"}))
            or not parts.hostname or parts.path != "/gmail/callback" or parts.query or parts.fragment
            or parts.username is not None):
        return None
    return client, secret, redirect


def _b64(data):
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _put(key, flow):
    now = time.monotonic()
    with _lock:
        for old in [key for key, item in _pending.items() if item.expires <= now]:
            del _pending[old]
        if len(_pending) >= 64:
            raise GmailError("Too many email requests are open. Try again in a few minutes.")
        _pending[key] = flow


def take(key, browser, stage, website_id=None, *, consume=True):
    if len(key) > 128 or not browser or not browser.isascii():
        raise GmailError("Start a new Gmail review from the website report.")
    with _lock:
        flow = _pending.get(key)
        if (not flow or flow.expires <= time.monotonic() or not secrets.compare_digest(flow.browser, browser)
                or flow.stage != stage or (website_id is not None and flow.website_id != website_id)):
            raise GmailError("This Gmail review has expired. Start again from the website report.")
        if consume:
            del _pending[key]
        return flow


def authorize(config, website_id, recipient, subject, body, hint):
    client, _, redirect = config
    state, browser, verifier = (secrets.token_urlsafe(32) for _ in range(3))
    _put(state, Delivery(website_id, recipient, subject, body, browser, verifier, time.monotonic() + TTL))
    query = {"client_id": client, "redirect_uri": redirect, "response_type": "code",
             "scope": f"openid email {SEND_SCOPE}", "state": state, "access_type": "online",
             "prompt": "select_account", "code_challenge_method": "S256",
             "code_challenge": _b64(hashlib.sha256(verifier.encode()).digest())}
    if hint:
        query["login_hint"] = hint
    return "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(query), browser


def exchange(config, flow, code):
    client, secret, redirect = config
    try:
        response = httpx.post("https://oauth2.googleapis.com/token", timeout=10, data={
            "client_id": client, "client_secret": secret, "redirect_uri": redirect,
            "grant_type": "authorization_code", "code": code, "code_verifier": flow.verifier,
        })
        response.raise_for_status()
        data = response.json()
        if SEND_SCOPE not in data.get("scope", "").split():
            raise GmailError("Grant Gmail send permission to continue.")
        token = data["access_token"]
        profile = httpx.get("https://openidconnect.googleapis.com/v1/userinfo", timeout=10,
                            headers={"Authorization": f"Bearer {token}"})
        profile.raise_for_status()
        account = profile.json()
        sender = account["email"]
        if account.get("email_verified") is not True or not valid_email(sender):
            raise GmailError("Google did not confirm the sending address.")
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        raise GmailError("Google could not connect this account. Start again from the website report.") from exc
    flow.token, flow.sender, flow.stage = token, sender, "send"
    flow.expires = time.monotonic() + min(TTL, data.get("expires_in", TTL))
    identifier = secrets.token_urlsafe(32)
    _put(identifier, flow)
    return identifier


def send(flow):
    message = EmailMessage()
    message["From"] = flow.sender
    message["To"] = flow.recipient
    message["Subject"] = flow.subject
    message.set_content(flow.body)
    try:
        result = httpx.post("https://gmail.googleapis.com/gmail/v1/users/me/messages/send", timeout=15,
                            headers={"Authorization": f"Bearer {flow.token}"},
                            json={"raw": _b64(message.as_bytes())})
        result.raise_for_status()
    except httpx.HTTPStatusError as exc:
        raise GmailError("Gmail rejected the send request. Check your account permissions.") from exc
    except httpx.RequestError as exc:
        raise GmailError("Gmail did not confirm delivery. Check Sent mail before retrying.") from exc
