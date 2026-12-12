#!/usr/bin/env python3

import argparse
import json
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import ROOT
from app.network import ScanError
from app.scanner import chromium, scan


def batch(urls):
    rule_counts = Counter()
    pages_by_rule = Counter()
    failures = []
    scanned = 0
    with chromium() as browser:
        for url in urls:
            try:
                result = scan(url, browser=browser)
            except ScanError as exc:
                failures.append({"url": url, "reason": str(exc)})
                continue
            scanned += 1
            rules = [finding["rule_id"] for finding in result["violations"]]
            rule_counts.update(rules)
            pages_by_rule.update(set(rules))
    return {"pages_scanned": scanned, "rule_counts": dict(rule_counts),
            "pages_by_rule": dict(pages_by_rule), "failures": failures}


def main():
    parser = argparse.ArgumentParser(description="Scan the public URLs you supply, one per line.")
    parser.add_argument("urls", type=Path, help="URL list")
    parser.add_argument("--output", type=Path, default=ROOT / "reports" / "scan_stats.json")
    args = parser.parse_args()
    try:
        urls = [line.strip() for line in args.urls.read_text(encoding="utf-8-sig").splitlines()
                if line.strip() and not line.lstrip().startswith("#")]
    except OSError as exc:
        parser.error(str(exc))
    with ThreadPoolExecutor(max_workers=1) as executor:
        result = executor.submit(batch, urls).result()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"{result['pages_scanned']}/{len(urls)} pages scanned. Report at {args.output}")
    return int(bool(result["failures"]))


if __name__ == "__main__":
    sys.exit(main())
