# HX NOTAM Scan

Static web app for Hong Kong Airlines flight operations: pulls effective NOTAMs from the FAA NMS API for a configurable list of ICAO locations, then lets staff search by flight number, browse and filter NOTAMs, highlight keywords, and review changes from each refresh.

- **Live site:** `https://hx852.github.io/notam_scan_hx/` (GitHub Pages, deployed by the refresh workflow)
- **Data source:** FAA NMS-API Staging (pre-production). This is **not** an official flight briefing. Always check official sources before flight.

## How it works

```
GitHub Actions (hourly / manual)
  -> scripts/build.py
       -> NMS OAuth + per-location fetch (throttled, retried)
       -> normalise GeoJSON NOTAMs to compact records
       -> diff against previous snapshot -> alert events (added / removed)
       -> write data/ snapshots + alerts, and public/ static site
  -> commit data/ and public/ (only when changed)
  -> deploy public/ to GitHub Pages
```

The page loads `public/logic.js`, `public/data.js`, `public/alerts.js` and `public/app.js`. Data is embedded as `window.NOTAM_DATA` / `window.NOTAM_ALERTS` globals, so the site works from `file://` and GitHub Pages with no API calls or CORS issues.

Per-user data lives in browser `localStorage`:

| Key | Content |
| --- | --- |
| `notamscan.routes` | User route edits/additions: flight number → ICAO designator list (JSON object) |
| `notamscan.routesDeleted` | Seed flight numbers the user deleted (JSON array) |
| `notamscan.keywords` | Keyword list (JSON array) |
| `notamscan.lastSeen` | Alerts `updatedAt` marker for the badge count |

Repo seed routes are the base layer. Browser edits and additions layer over them, so a new seed flight added to config later still appears for users who customised their table; deleted seed flights are remembered in `notamscan.routesDeleted`. Importing routes replaces the visible table. "Reset to seed" clears the browser route data. Keywords load from repo defaults until the user changes them; "Reset to defaults" restores the repo values.

## Repository layout

| Path | Purpose |
| --- | --- |
| `config/locations.json` | Watch list: 82 airports plus any FIRs added by hand |
| `config/flight_routes.json` | Seed flight → locations mapping |
| `config/keywords.json` | Seed keyword list |
| `notam_scan/nms_client.py` | OAuth token reuse, throttling, retry/backoff, 401 refresh |
| `notam_scan/normalize.py` | GeoJSON → compact record, dedupe across locations |
| `notam_scan/alerts.py` | Snapshot diff, event/snapshot pruning |
| `notam_scan/build.py` | Build pipeline and stale handling |
| `scripts/build.py` | CLI entry point |
| `site/` | Static source: `index.html`, `styles.css`, `logic.js`, `app.js` |
| `public/` | Generated site (copied by the build) |
| `data/` | Generated `current.json`, `alerts.json`, `snapshots/` (72 h) |
| `tests/` | Python `unittest`, Node logic tests, headless Chrome smoke check |
| `.github/workflows/refresh.yml` | Hourly + manual refresh, commit, Pages deploy |

## Config

`config/locations.json`:

```json
{
  "locations": [
    {"icao": "VHHH", "type": "airport"},
    {"icao": "VHHK", "type": "fir", "name": "Hong Kong FIR"}
  ]
}
```

- `icao`: 3–4 letters/digits, must be an ICAO location indicator, not an IATA code.
- `type`: `airport` or `fir`.
- `name`: optional.
- Add or remove entries freely. The repo seed lists 82 airports; FIRs such as `VHHK` work and can be appended at any time.

`config/flight_routes.json`:

```json
{
  "routes": {
    "HX600": ["VHHH", "VHHK", "RJTT"]
  }
}
```

Only designators present in `config/locations.json` can be used in the web app's Routes tab. Seed routes are editable in the browser and can be exported/imported as JSON (`{"HX600": ["VHHH", "VHHK"]}` from the Routes tab).

`config/keywords.json`:

```json
{
  "keywords": ["runway closure", "runway closed", "RWY CLSD"]
}
```

## Local setup

Requires Python 3.12+ (stdlib only, no pip install) and Node 20+ for the Node tests. Chrome is optional and only used by the smoke check.

### 1. Run the tests

```bash
python3 -m unittest discover -s tests -t tests -v
node --test tests/test_logic.mjs
python3 tests/smoke.py --require-chrome   # omit --require-chrome to skip when Chrome is absent
```

The smoke check drives the generated page in headless Chrome from `file://` and covers rendering, flight search, route creation, filters, keyword highlighting, alerts, the stale banner, and HTML escaping. Set `CHROME_BIN` if Chrome is not in a standard location.

### 2. Offline fixture build

Recorded staging responses live in `tests/fixtures/`. This needs no credentials:

```bash
python3 scripts/build.py --fixtures tests/fixtures --now 2026-12-30T15:00:00Z
python3 -m http.server 8000 --directory public
# open http://127.0.0.1:8000/ (or open public/index.html directly)
```

`--now` is optional and only fixes the timestamp for deterministic output. `--fixtures` sets the environment label to `Fixtures (offline)`.

### 3. Live build against staging

Credentials come from environment variables. Never commit them.

```bash
export NMS_CLIENT_ID='...'
export NMS_CLIENT_SECRET='...'
export NMS_BASE_URL='https://api-staging.cgifederal-aim.com'   # optional, this is the default
python3 scripts/build.py --strict
```

You can also put `NMS_CLIENT_ID=...` / `NMS_CLIENT_SECRET=...` in `.env` at the repo root; `.env` is git-ignored and loaded only when the variable is not already set in the environment.

A full refresh makes one request per configured location, spaced 4 s apart (≈ 5.5 min for 82 locations). Adjust spacing with `NMS_MIN_INTERVAL` (seconds) only if needed. A quick single-location live check:

```bash
python3 - <<'EOF'
import os
from notam_scan.nms_client import NmsClient
c = NmsClient(os.environ.get("NMS_BASE_URL", "https://api-staging.cgifederal-aim.com"), os.environ["NMS_CLIENT_ID"], os.environ["NMS_CLIENT_SECRET"])
print(len(c.get_notams("VHHH")["data"]["geojson"]), "features for VHHH")
EOF
```

Environment variables:

| Name | Default | Purpose |
| --- | --- | --- |
| `NMS_CLIENT_ID` | — (required for live) | OAuth client key |
| `NMS_CLIENT_SECRET` | — (required for live) | OAuth client secret |
| `NMS_BASE_URL` | `https://api-staging.cgifederal-aim.com` | NMS host; change to production when valid production credentials exist |
| `NMS_MIN_INTERVAL` | `4.0` | Minimum seconds between NOTAM requests |
| `CHROME_BIN` | auto-detected | Chrome binary for `tests/smoke.py` |

CLI flags: `--fixtures DIR`, `--now ISO8601`, `--strict` (exit 2 when the build is stale, 1 on config error), `--min-interval SECONDS`, `--root`, `--config-dir`, `--site-dir`, `--data-dir`, `--public-dir`.

## What the page shows

- **Header:** environment label (for example `Staging (Pre-Prod)`), last refresh/successful refresh time in UTC and HKT, record and location counts. Both times use UTC primary with HKT alongside.
- **Flight Search (default tab):** type a flight number to see all active NOTAMs for its mapped locations, grouped by location. Unknown flights show an empty state with a button that opens Routes pre-filled. Filters: free text, validity look-ahead (effective now / next 6–72 h / all active), keyword-only.
- **All NOTAMs:** filter by location, classification, free text, validity look-ahead and keyword-only. "All active" lifts the look-ahead cap but still hides NOTAMs whose effective end has passed. Each row shows location, NOTAM number, type/classification, validity window (UTC and HKT), keyword preview and highlight badge. Click a row to expand full NOTAM details (issue/effective/last-updated times in UTC + HKT, schedule, FIR, flight levels, NMS id, raw text, and ICAO / local-format text when the API supplied it).
- **Routes:** add, edit, delete flight → ICAO mappings; only configured watch locations are accepted; export/import JSON; reset to repo seed.
- **Keywords:** add/remove terms, persisted in the browser; matching NOTAM text is wrapped in `<mark>` in every view (case-insensitive substring over NOTAM number, raw text, ICAO text and local text). Export/import JSON; reset to defaults.
- **Alerts:** events from the last 6/12/24/48/72 h (default 24 h). Added NOTAMs show a green `Added` label; removed NOTAMs show `Expired` when their effective end passed before the refresh, otherwise `No longer listed`. Added events matching the user's keywords are flagged and highlighted. The tab badge counts events since the last visit (stored in `localStorage`) and clears when Alerts is opened.

## Data and alert rules

- `data/snapshots/YYYYMMDDTHHMMSSZ.json`: compact snapshots for the last 72 h (pruned on each successful run).
- `data/current.json`: last successful record set (`fetchedAt`, `environment`, `baseUrl`, `records`).
- `data/alerts.json`: `updatedAt`, `retentionHours` (72), and `events` (`runAt`, `kind`: `added`/`removed`, `reason`: `expired`/`no-longer-listed`/`null`, `notam`).
- NOTAM identity is the NMS `id`. Records merge every queried location that returned the same NOTAM into `queryLocations`.
- First successful run with no previous snapshot records no events (no spurious alert flood).
- **Partial failure** (some locations fail, others succeed): the run is not stale; records that belong only to failed locations are carried forward from the previous snapshot so no false removed/added alerts appear (carried records that have already expired are dropped); `meta.failedLocations` lists failures and the page shows a warning banner.
- **Total failure** (all locations fail, bad/missing credentials, network error): the build keeps the last good `data/current.json` records and existing alerts, writes the site with `meta.stale = true` and an error summary, and shows a red stale banner with the last successful time. The next successful run clears the banner. `--strict` returns exit code 2 for stale builds so the workflow can flag it while still deploying the stale page.

## GitHub Actions and Pages setup

The repository is `https://github.com/HX852/notam_scan_hx`. The workflow `.github/workflows/refresh.yml` runs hourly at minute 17 UTC and on manual dispatch.

One-time setup in the GitHub web UI (the local deploy key cannot change repository settings or secrets):

1. **Actions secrets** — Settings → Secrets and variables → Actions → New repository secret:
   - `NMS_CLIENT_ID`
   - `NMS_CLIENT_SECRET`
   (Optionally add a repository variable `NMS_BASE_URL` to override the default staging URL.)
2. **Pages** — Settings → Pages → Build and deployment → Source: **GitHub Actions**.
3. **Actions general** — ensure Actions are enabled and workflow permissions allow read/write (the workflow declares `contents: write`, `pages: write`, `id-token: write`).
4. Run the workflow once via Actions → *Refresh NOTAM data* → *Run workflow*, or wait for the schedule. Check the first run's log to confirm tests, build and deploy succeed.

The workflow:
- runs Python tests, Node logic tests and the headless smoke check before building;
- builds with `--strict`; if the NMS refresh fails, it still commits and deploys the stale-marked site (with a warning annotation) so users keep the last good data and see the stale banner;
- commits `data/` and `public/` only when files changed, as `github-actions[bot]`, using the default `GITHUB_TOKEN` (pushes with that token do not re-trigger workflows; the workflow also has no `push` trigger);
- uploads `public/` with `actions/upload-pages-artifact` and deploys with `actions/deploy-pages`.

## Credentials and security

- Never commit real credentials, `.env`, or SSH keys. `.gitignore` excludes `.env*`, `SSH-KEY`, `SSH-KEY.pub` and Python caches.
- The NMS credentials shared during setup were pasted into chat, so treat them as exposed: ask the NMS team to rotate them, then update the two GitHub Actions secrets and any local `.env`.
- The deploy key pair in this folder (`SSH-KEY`, `SSH-KEY.pub`) is local-only and git-ignored; remove or rotate it if this machine or folder is shared.
- The site is public and contains only NOTAM data from the NMS API plus repo config. Per-user routes, keywords and the last-seen marker stay in each browser.

## Known limitations and open questions

- **Staging only:** production host `api-nms.aim.faa.gov` returned HTTP 401 with the current credentials. Switch `NMS_BASE_URL` once production credentials exist.
- **Possible 100-NOTAM cap:** `location=KSEA` returned exactly 100 features during probing. Handle this with the NMS team; the app shows what the API returns.
- **No automatic flight routes/schedules:** routes are manual browser data seeded from config; export JSON to share or promote into `config/flight_routes.json`.
- **FIR watch locations are manual:** add `{"icao": "VHHK", "type": "fir"}` to `config/locations.json` to include a FIR.
- **Alert history is 72 h:** older events and snapshots are pruned. Email/push/browser notifications are out of scope.
- **Not an official briefing:** data is informational; verify against official AIS/NOTAM sources before flight.
