# PatchProof

PatchProof turns a complaint about a government web page into a developer-ready, independently verified fix ticket, for people who do not have the source code, and re-checks the live page until it is fixed.

## Run the demo

On Windows, double-click **run.bat** for offline replay. From PowerShell, run **.\run.bat live** to scan public websites or install dependencies on first use.

From the repo in Bash or Git Bash, run `./run_local.sh`. The default is offline replay on `http://127.0.0.1:8000`. For a fresh checkout, run `REPLAY=0 ./run_local.sh` once with internet access to install Python packages and Chromium. Use `REPLAY=0 ./run_local.sh` to scan other public websites. Replay has a separate database under `data/replay`. Set `PORT` if port 8000 is occupied, and match `DEMO_BASE_URL` if you configured it explicitly.

1. Click **Accessible University (fictional)**. The website report opens after scanning. Use **View scan findings** for the three numbers and the **Form labels** ticket for the grouped fixes.
2. Start a new report and click **Registration**. Open the label ticket. Show the diff, accessibility tree, and constructed rejection.
3. Click **Mark as deployed (staged)** and then **Re-check live**. The badge changes after a fresh scan. In replay, PatchProof scans the current local staged page in memory for this step. To repeat, set the registration demo to broken on its demo page.

The University of Washington snapshot is bundled. The app caches the local demo starting pages when first used. Replay runs without outbound requests after installation. A public site?s live re-check requires live mode.

## Real vs staged

| Real | Staged |
| --- | --- |
| Scanning public pages and drafting fixes with rules and optional Adaption suggestions | The deployment step applies patches to PatchProof?s own demo pages |
| Applying a sandbox patch, re-scanning with both engines, and showing rejected fixes | Department integration is staged. Gmail delivery is available for public-site tickets after setup |
| Before and after accessibility tree, and a fresh live re-check | The rejected registration example is constructed to demonstrate the rejection path |

**Rule-verified by two engines** means both engines found the target issue before the patch and cleared it afterward.

## Measured in this workspace

- The staged registration demo took **6.4 seconds** from clicking the sample to seeing tickets in the replay run. The app labels the stopwatch by its actual start event.
- Both engines reported **zero errors** across the four tested PatchProof screens in desktop light mode and mobile dark mode. See `reports/own_ui_audit.json`.
- The baseline sampled **15** findings. The PatchProof loop cleared **13 of 13** findings that HTML_CodeSniffer could score. The one-shot comparison needs Adaption credentials. The **10** generated labels in `labels_to_review.csv` are awaiting hand review.

With the project virtual environment active:

```sh
python -m pytest
python -m scripts.audit_own_ui
python -m scripts.scan_batch urls.txt
python -m scripts.baseline
python -m scripts.label_check
```

Supply one public URL per line for the batch report. To run the one-shot baseline, set `ADAPTION_API_KEY` and `ADAPTION_MODEL` in a local `.env` and run with `REPLAY=0`. The baseline uses the same cached demo pages for both arms.

## Limits

CAPTCHA alternatives, image meaning, layout changes, and security decisions need people. A clean scan covers the automated checks that ran. A DOM patch gives the developer a selector + snippet against the rendered page. The source fix belongs in the site?s code. Adoption is untested. The layout smoke check compares counts of inputs, links, buttons, and headings. Scans cover server-rendered HTML and a bounded set of styles, images, and fonts. Client-side application scripts and embedded frames are outside that coverage.

## Credit

[Accessible University](https://projects.accesscomputing.uw.edu/au/before.html) is a fictional teaching site by the University of Washington, licensed [Creative Commons BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/). PatchProof?s bundled snapshot preserves the rendered HTML, captured assets, and scan findings for offline use.


## Send a public-site ticket through Gmail

1. Enable the Gmail API in Google Cloud, configure the OAuth consent screen, and add your Google account as a test user if the app is in Testing. Create a **Web application** OAuth client with the redirect URI **http://127.0.0.1:8000/gmail/callback**.
2. Put the client ID and secret in the local .env file as GMAIL_CLIENT_ID and GMAIL_CLIENT_SECRET. Set GMAIL_REDIRECT_URI to the exact registered URI. Start with **.\run.bat live** and open the matching address in your browser.
3. Set PATCHPROOF_PUBLIC_URL to the public HTTPS address that serves this PatchProof instance so the recipient can open the report.
4. Choose **Find support email and draft an email** on the website report. **Send with Gmail** opens a draft in the signed-in Gmail account. Review it and click **Send** in Gmail. This browser option works without app OAuth setup.
5. To send directly from PatchProof, use the connected Google account option after enabling the Gmail API and configuring OAuth.

The email links to the website report and its tickets ordered by axe impact. The Dashboard is available on the local server. **Remove** and **Clear dashboard** hide entries while keeping shared report links available. A new scan that creates a ticket adds the website back. Keep OAuth credentials in .env.

## Linked pages and user impact

After a scan, **Website report** lists public same-site links found in its rendered HTML. Choose **Scan page** next to a link to run the same checks and add its tickets to the website report. The linked scans skip sign-in or transaction paths, links with query parameters, and downloads. A page that needs a login may only show its public content.

Choose **Explain the user impact** on a finding or ticket for a plain-language explanation. To enable Gemini locally in live mode, set GEMINI_API_KEY in .env. GEMINI_MODEL defaults to gemini-3.8-flash and can be set to another Gemini model. Gemini receives the check, reported impact, element type, and rule guidance. The explanation describes possible user impact. If Gemini is unavailable, the app uses the built-in explanation.
