import json
import threading

from app.config import DATA_DIR

_lock = threading.Lock()


def append_attempt(item, proposal, verification):
    entry = {
        "rule_id": item["rule_id"],
        "html_snippet": item["html"],
        "page_lang": item["page_lang"],
        "proposed_fix": proposal["operations"],
        "source": proposal["source"],
        "verdict": verification["verdict"],
        "reason": verification["reason"],
    }
    with _lock:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        with (DATA_DIR / "fix_log.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(entry, ensure_ascii=False) + "\n")
