#!/usr/bin/env python3
"""Compare consecutive NOTAM snapshots and manage the rolling alert history."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable, Optional


def parse_iso(value) -> Optional[datetime]:
    if not value:
        return None
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def iso_z(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def diff_snapshots(previous_records: Iterable[dict], current_records: Iterable[dict], now: datetime, run_at: str) -> list:
    """Return alert events: added ids and removed ids (reason expired or no-longer-listed)."""
    previous = list(previous_records)
    current = list(current_records)
    previous_ids = {record["id"] for record in previous}
    current_ids = {record["id"] for record in current}
    events = []
    for record in current:
        if record["id"] not in previous_ids:
            events.append({"runAt": run_at, "kind": "added", "reason": None, "notam": record})
    for record in previous:
        if record["id"] not in current_ids:
            end = parse_iso(record.get("effectiveEnd"))
            reason = "expired" if end is not None and end <= now else "no-longer-listed"
            events.append({"runAt": run_at, "kind": "removed", "reason": reason, "notam": record})
    return events


def prune_events(events: Iterable[dict], now: datetime, retention_hours: float) -> list:
    cutoff = now - timedelta(hours=retention_hours)
    kept = []
    for event in events:
        run_at = parse_iso(event.get("runAt"))
        if run_at is not None and run_at >= cutoff:
            kept.append(event)
    return kept


def latest_snapshot(snapshots_dir: Path) -> Optional[dict]:
    """Return the most recent snapshot payload by filename timestamp, or None."""
    if not snapshots_dir.is_dir():
        return None
    candidates = sorted(snapshots_dir.glob("*.json"))
    for path in reversed(candidates):
        try:
            import json

            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(payload, dict) and isinstance(payload.get("records"), list):
            payload["_path"] = str(path)
            return payload
    return None


def prune_snapshots(snapshots_dir: Path, now: datetime, retention_hours: float, keep: Optional[Path] = None) -> list:
    """Delete snapshot files older than retention; returns removed paths."""
    if not snapshots_dir.is_dir():
        return []
    import json

    cutoff = now - timedelta(hours=retention_hours)
    removed = []
    for path in sorted(snapshots_dir.glob("*.json")):
        if keep is not None and Path(keep).resolve() == path.resolve():
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            fetched = parse_iso(payload.get("fetchedAt"))
        except (OSError, ValueError):
            fetched = None
        if fetched is None:
            try:
                fetched = datetime.strptime(path.name, "%Y%m%dT%H%M%SZ.json").replace(tzinfo=timezone.utc)
            except ValueError:
                fetched = None
        if fetched is not None and fetched < cutoff:
            path.unlink()
            removed.append(path)
    return removed
