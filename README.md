# PatchProof

PatchProof turns a complaint about a government web page into a developer-ready, independently verified fix ticket, for people who do not have the source code, and re-checks the live page until it is fixed.

## Run

From the repository root in Bash, including Git Bash on Windows, run the command below. The first run prepares a Python 3.11+ virtual environment, project packages, and Chromium. The app listens on `http://127.0.0.1:8000` by default.

```sh
./run.sh
```

Choose **Registration** from the staged demos, or paste `http://127.0.0.1:8000/demo/registration`. Submit it, then open the `label` ticket for `#contact-email`. The ticket has the rendered DOM diff, the before and after accessibility tree, and a rejected constructed attempt. Choose **Mark as deployed (staged)**, then **Re-check live**. To repeat the walkthrough, use **Set staged demo to broken** on the registration page.

Copy `.env.example` to `.env` and set `ADAPTION_API_KEY` and `ADAPTION_MODEL` to enable suggestions for ambiguous names. Run `python -m scripts.llm_smoke_test` with the project virtual environment active to list models and send a connectivity check. If you change the app’s port, set `DEMO_BASE_URL` to the matching origin.

```sh
python -m pytest
python -m scripts.scan_batch urls.txt
```

Run these commands with the project virtual environment active. Supply one public URL per line for the batch script. The report defaults to `reports/scan_stats.json`. The app appends fix attempts to `data/fix_log.jsonl`, and stores tickets in SQLite under `data/`.

## Real

- Axe and HTML_CodeSniffer run locally against the rendered page. A fix is **rule-verified by two engines** only when both engines flagged the target before the change and both clear it afterward. The verifier checks for new axe findings and changes to counts of inputs, links, buttons, and headings.
- Tickets include a **selector + snippet against the rendered page** and the affected element’s accessibility tree. The app checks tickets marked as sent or staged about once a minute while running. A fresh scan must clear the targeted findings before the ticket becomes **Verified live**.
- `REPLAY=1` loads an existing cache entry for the submitted URL. Drafts are checked using cached page content and assets. In replay mode, live re-checks and Adaption calls are disabled.

## Staged

- The registration, service directory, and clean control pages are local samples. A staged deployment applies the ticket’s verified patch only to the matching hosted demo page.
- The rejected baseline is a constructed example with a missing label reference. Marking a ticket as sent records the report’s handoff in SQLite. Sharing the ticket is manual.

## Limits

- Scans cover public pages rendered from server HTML and a bounded set of styles, images, and fonts. Client-side application scripts and embedded frames are outside this version’s coverage.
- CAPTCHA decisions, image descriptions, and language guesses require human judgment. Color-contrast fixes are outside this version’s scope. HTML_CodeSniffer findings with no observed axe mapping are listed for inspection.
- Scan evidence and optional notes are stored locally. The hackathon app uses one server process and is intended for local or trusted demo use.
- HTML_CodeSniffer uses WCAG2AA. The two vendored JS engines are axe-core 4.10.3 and HTML_CodeSniffer 2.5.1. Their licenses are in `vendor/`.
