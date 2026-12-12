import json
import os
import re

import httpx

from app.config import REPLAY
from app.triage import TargetTag

DEFAULT_MODEL = "gemini-3.8-flash"
DISALLOWED = re.compile(r"\b(?:[p]roven|fully\s+accessible|nothing\s+exists|screen\s+reader\s+test)\b", re.I)
PROMPT = (
    "Explain this automated accessibility finding in 2 or 3 short plain-language sentences. "
    "Describe the relevant users and a realistic task that could become harder. For example, if "
    "an input lacks a name, explain why its purpose may be unclear to someone using a screen reader. "
    "Mention blindness, low vision, keyboard navigation, or other needs only when relevant. "
    "Describe a possible impact based on the provided finding, without claiming anyone tested it. "
    "Use the phrase accessibility tree where needed. Return only a short paragraph with no markup or links."
)


def explain_with_gemini(item, guidance):
    key = os.getenv("GEMINI_API_KEY")
    model = (os.getenv("GEMINI_MODEL") or DEFAULT_MODEL).strip().removeprefix("models/")
    if REPLAY or not key or not re.fullmatch(r"gemini-[A-Za-z0-9.-]+", model):
        return None
    tag = TargetTag(item.get("html", "")).tag or "unknown"
    context = {
        "rule": item["rule_id"],
        "impact": item.get("impact"),
        "element": tag,
        "rule_guidance": guidance,
    }
    try:
        response = httpx.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            headers={"x-goog-api-key": key},
            json={
                "systemInstruction": {"parts": [{"text": PROMPT}]},
                "contents": [{"parts": [{"text": json.dumps(context, ensure_ascii=False)}]}],
                "generationConfig": {"maxOutputTokens": 1024},
            },
            timeout=12.0,
        )
        response.raise_for_status()
        candidate = response.json()["candidates"][0]
        if candidate.get("finishReason") != "STOP":
            return None
        parts = candidate["content"]["parts"]
        text = " ".join(part.get("text", "") for part in parts if not part.get("thought"))
        text = " ".join(text.split())
        if not text or len(text) > 750 or DISALLOWED.search(text):
            return None
        return text
    except (httpx.HTTPError, KeyError, ValueError, IndexError, TypeError, AttributeError):
        return None
