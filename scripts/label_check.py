"""Export generated demo labels for a person to review."""

import csv
from concurrent.futures import ThreadPoolExecutor
from itertools import islice

from app.config import ROOT
from app.fixer import propose
from app.scanner import chromium
from scripts.baseline import demo_findings


def labels():
    with chromium() as browser:
        for baseline, item, context in demo_findings(browser):
            proposal = propose(item, **context)
            for operation in proposal["operations"]:
                if operation["attr"] == "aria-label":
                    yield [baseline["url"], item["rule_id"], operation["selector"], operation["value"],
                           proposal["source"], "", ""]


def collect():
    generator = labels()
    try:
        return list(islice(generator, 10))
    finally:
        generator.close()


def main():
    with ThreadPoolExecutor(max_workers=1) as executor:
        rows = executor.submit(collect).result()
    target = ROOT / "labels_to_review.csv"
    with target.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["url", "rule", "selector", "generated_label", "source", "review", "notes"])
        writer.writerows(rows)
    print(f"{len(rows)} generated labels written for hand review.")
    return int(len(rows) != 10)


if __name__ == "__main__":
    raise SystemExit(main())
