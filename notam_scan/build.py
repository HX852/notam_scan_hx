#!/usr/bin/env python3
"""Build the static NOTAM site from the NMS API or recorded fixtures.

Pipeline: load config -> authenticate -> fetch per-location NOTAMs -> normalise
-> diff against the previous snapshot -> write data files and public/ site.
"""

from __future__ import annotations

import json
import os
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from .alerts import diff_snapshots, iso_z, latest_snapshot, parse_iso, prune_events, prune_snapshots
from .nms_client import NmsClient
from .normalize import dedupe, normalize_response

DEFAULT_BASE_URL = "https://api-staging.cgifederal-aim.com"
DEFAULT_MIN_INTERVAL = 4.0
RETENTION_HOURS = 72
DEFAULT_ALERT_WINDOW_HOURS = 24
LOOKAHEAD_OPTIONS = [6, 12, 24, 48, 72]
ICAO_PATTERN = re.compile(r"^[A-Z0-9]{3,4}$")
SITE_FILES = ("index.html", "styles.css", "app.js", "logic.js")


def environment_label(base_url: str) -> str:
    url = (base_url or "").lower()
    if "fixture" in url:
        return "Fixtures (offline)"
    if "staging" in url:
        return "Staging (Pre-Prod)"
    if "api-fit" in url:
        return "FIT"
    if "api-nms.aim.faa.gov" in url:
        return "Production"
    return base_url or "Unknown"


def load_env_file(path: Path) -> None:
    """Load KEY=VALUE lines into os.environ without overriding existing variables."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def load_config(config_dir: Path) -> dict:
    locations_raw = json.loads((config_dir / "locations.json").read_text(encoding="utf-8"))
    locations = []
    seen = set()
    for item in locations_raw.get("locations", []):
        icao = str(item.get("icao", "")).strip().upper()
        kind = str(item.get("type", "")).strip().lower()
        if not ICAO_PATTERN.match(icao):
            raise ValueError(f"invalid ICAO designator: {icao!r}")
        if kind not in ("airport", "fir"):
            raise ValueError(f"invalid location type for {icao}: {kind!r}")
        if icao in seen:
            continue
        seen.add(icao)
        entry = {"icao": icao, "type": kind}
        if item.get("name"):
            entry["name"] = str(item["name"])
        locations.append(entry)
    if not locations:
        raise ValueError("locations.json has no locations")
    routes_raw = json.loads((config_dir / "flight_routes.json").read_text(encoding="utf-8"))
    routes = {}
    for flight, designators in (routes_raw.get("routes") or {}).items():
        clean = [str(code).strip().upper() for code in designators if str(code).strip()]
        routes[str(flight).strip().upper()] = clean
    keywords_raw = json.loads((config_dir / "keywords.json").read_text(encoding="utf-8"))
    keywords = []
    for word in keywords_raw.get("keywords") or []:
        text = str(word).strip()
        if text and text not in keywords:
            keywords.append(text)
    return {"locations": locations, "routes": routes, "keywords": keywords}


def fetch_records(client, locations: list) -> tuple:
    records = []
    failures = {}
    for location in locations:
        icao = location["icao"]
        try:
            raw = client.get_notams(icao)
            if not isinstance(raw, dict) or raw.get("status") not in (None, "Success"):
                status = raw.get("status") if isinstance(raw, dict) else type(raw).__name__
                failures[icao] = f"unexpected response status: {status}"
                continue
            records.extend(normalize_response(raw, icao))
        except Exception as exc:  # one bad location must not stop the run
            failures[icao] = str(exc)
    return dedupe(records), failures


def fetch_from_fixtures(fixtures_dir: Path, locations: list) -> tuple:
    records = []
    failures = {}
    for location in locations:
        icao = location["icao"]
        path = fixtures_dir / f"raw_{icao}.json"
        if not path.is_file():
            continue
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            records.extend(normalize_response(raw, icao))
        except (OSError, ValueError) as exc:
            failures[icao] = f"bad fixture: {exc}"
    return dedupe(records), failures


def _write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def _write_js(path: Path, name: str, payload) -> None:
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    path.write_text(f"window.{name} = {text};\n", encoding="utf-8")


def run_build(
    *,
    root: Path,
    config_dir: Optional[Path] = None,
    site_dir: Optional[Path] = None,
    data_dir: Optional[Path] = None,
    public_dir: Optional[Path] = None,
    fixtures_dir: Optional[Path] = None,
    now: Optional[datetime] = None,
    client=None,
    min_interval: float = DEFAULT_MIN_INTERVAL,
    log: Callable[[str], None] = print,
) -> dict:
    root = Path(root)
    config_dir = Path(config_dir) if config_dir else root / "config"
    site_dir = Path(site_dir) if site_dir else root / "site"
    data_dir = Path(data_dir) if data_dir else root / "data"
    public_dir = Path(public_dir) if public_dir else root / "public"

    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    now_iso = iso_z(now)
    config = load_config(config_dir)
    locations = config["locations"]

    data_dir.mkdir(parents=True, exist_ok=True)
    public_dir.mkdir(parents=True, exist_ok=True)

    current_path = data_dir / "current.json"
    alerts_path = data_dir / "alerts.json"
    snapshots_dir = data_dir / "snapshots"
    previous_current = {}
    if current_path.is_file():
        try:
            previous_current = json.loads(current_path.read_text(encoding="utf-8"))
        except ValueError:
            previous_current = {}
    previous_alerts = {"updatedAt": None, "events": []}
    if alerts_path.is_file():
        try:
            loaded = json.loads(alerts_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and isinstance(loaded.get("events"), list):
                previous_alerts = loaded
        except ValueError:
            pass
    previous_snapshot = latest_snapshot(snapshots_dir)

    base_url = DEFAULT_BASE_URL
    failures = {}
    records = []
    stale = False
    error = None
    new_event_count = 0

    if fixtures_dir is not None:
        base_url = "fixtures"
        records, failures = fetch_from_fixtures(Path(fixtures_dir), locations)
        log(f"loaded {len(records)} records from fixtures ({len(failures)} failed locations)")
    else:
        load_env_file(root / ".env")
        base_url = os.environ.get("NMS_BASE_URL", DEFAULT_BASE_URL)
        client_id = os.environ.get("NMS_CLIENT_ID", "")
        client_secret = os.environ.get("NMS_CLIENT_SECRET", "")
        try:
            min_interval = float(os.environ.get("NMS_MIN_INTERVAL", min_interval))
        except ValueError:
            pass
        if client is None:
            if not client_id or not client_secret:
                stale = True
                error = "NMS_CLIENT_ID and NMS_CLIENT_SECRET must be set"
            else:
                client = NmsClient(base_url, client_id, client_secret, min_interval=min_interval)
        if not stale:
            log(f"fetching {len(locations)} locations from {base_url} ...")
            records, failures = fetch_records(client, locations)
            log(f"fetched {len(records)} records ({len(failures)} failed locations)")
            if failures and len(failures) == len(locations):
                first = next(iter(failures.items()))
                stale = True
                error = f"All {len(locations)} location requests failed (e.g. {first[0]}: {first[1]})"

    env_label = environment_label(base_url)
    failed_locations = sorted(failures.keys()) if not stale else []

    if stale:
        records = list(previous_current.get("records") or [])
        last_successful_at = previous_current.get("fetchedAt")
        if previous_current.get("environment"):
            env_label = previous_current["environment"]
        if previous_current.get("baseUrl"):
            base_url = previous_current["baseUrl"]
        alerts_updated_at = previous_alerts.get("updatedAt")
        alerts_events = prune_events(previous_alerts.get("events") or [], now, RETENTION_HOURS)
        log(f"STALE build: {error}")
    else:
        last_successful_at = now_iso
        if failures and previous_snapshot is not None:
            # Carry forward records that belong only to failed locations so a
            # partial outage does not raise false "removed" (or next-run "added") alerts.
            failed_set = set(failures)
            present_ids = {record["id"] for record in records}
            carried = []
            for record in previous_snapshot["records"]:
                if record["id"] in present_ids:
                    continue
                end = parse_iso(record.get("effectiveEnd"))
                if end is not None and end < now:
                    continue
                tags = record.get("queryLocations") or []
                if tags and all(tag in failed_set for tag in tags):
                    carried.append(record)
            if carried:
                records = dedupe(records + carried)
                log(f"carried forward {len(carried)} records for failed locations")
        if previous_snapshot is not None:
            new_events = diff_snapshots(previous_snapshot["records"], records, now, now_iso)
        else:
            new_events = []
        new_event_count = len(new_events)
        alerts_events = prune_events(list(previous_alerts.get("events") or []) + new_events, now, RETENTION_HOURS)
        alerts_updated_at = now_iso

        snapshot_path = snapshots_dir / f"{now.strftime('%Y%m%dT%H%M%SZ')}.json"
        _write_json(snapshot_path, {"fetchedAt": now_iso, "environment": env_label, "records": records})
        prune_snapshots(snapshots_dir, now, RETENTION_HOURS, keep=snapshot_path)
        _write_json(
            current_path,
            {
                "fetchedAt": now_iso,
                "environment": env_label,
                "baseUrl": base_url,
                "recordCount": len(records),
                "records": records,
            },
        )
        _write_json(
            alerts_path,
            {"updatedAt": alerts_updated_at, "retentionHours": RETENTION_HOURS, "events": alerts_events},
        )
        log(f"wrote snapshot with {len(records)} records and {len(new_events)} new alert events")

    meta = {
        "generatedAt": now_iso,
        "lastSuccessfulAt": last_successful_at,
        "stale": stale,
        "error": error,
        "environment": env_label,
        "baseUrl": base_url,
        "retentionHours": RETENTION_HOURS,
        "defaultAlertWindowHours": DEFAULT_ALERT_WINDOW_HOURS,
        "maxAlertWindowHours": RETENTION_HOURS,
        "lookaheadOptions": LOOKAHEAD_OPTIONS,
        "locations": locations,
        "routes": config["routes"],
        "keywords": config["keywords"],
        "failedLocations": failed_locations,
        "recordCount": len(records),
        "locationCount": len(locations),
    }

    for name in SITE_FILES:
        source = site_dir / name
        if not source.is_file():
            raise FileNotFoundError(f"missing site file: {source}")
        shutil.copyfile(source, public_dir / name)
    _write_js(public_dir / "data.js", "NOTAM_DATA", {"meta": meta, "records": records})
    _write_js(
        public_dir / "alerts.js",
        "NOTAM_ALERTS",
        {"updatedAt": alerts_updated_at, "retentionHours": RETENTION_HOURS, "events": alerts_events},
    )

    return {
        "stale": stale,
        "error": error,
        "records": len(records),
        "failedLocations": failed_locations,
        "newEvents": new_event_count,
        "publicDir": str(public_dir),
    }
