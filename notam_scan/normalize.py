#!/usr/bin/env python3
"""Normalise NMS GeoJSON responses into compact, stable NOTAM records."""

from __future__ import annotations

from typing import Any, Iterable


def _as_bool(value: Any):
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ("true", "1", "yes"):
        return True
    if text in ("false", "0", "no"):
        return False
    return None


def _end(value: Any):
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.upper() == "PERM":
        return None
    return text


def _translation(core: dict, kind: str):
    translations = core.get("notamTranslation") or []
    if isinstance(translations, dict):
        translations = [translations]
    for item in translations:
        if not isinstance(item, dict):
            continue
        if str(item.get("type", "")).upper() == kind:
            text = item.get("formattedText") or item.get("simpleText")
            if text:
                return text.strip()
    return None


def normalize_notam(feature: dict, query_location: str) -> dict:
    """Convert one GeoJSON feature into a compact record. Raises KeyError/TypeError if malformed."""
    properties = feature["properties"]
    core = properties["coreNOTAMData"]
    notam = core["notam"]
    return {
        "id": notam["id"],
        "number": notam.get("number"),
        "series": notam.get("series"),
        "year": notam.get("year"),
        "type": notam.get("type"),
        "classification": notam.get("classification"),
        "location": notam.get("location"),
        "icaoLocation": notam.get("icaoLocation"),
        "affectedFir": notam.get("affectedFir"),
        "issued": notam.get("issued"),
        "effectiveStart": notam.get("effectiveStart"),
        "effectiveEnd": _end(notam.get("effectiveEnd")),
        "estimated": _as_bool(notam.get("estimated")),
        "schedule": (notam.get("schedule") or "").strip() or None,
        "text": (notam.get("text") or "").strip(),
        "icaoText": _translation(core, "ICAO"),
        "localText": _translation(core, "LOCAL_FORMAT"),
        "minimumFl": notam.get("minimumFl"),
        "maximumFl": notam.get("maximumFl"),
        "coordinates": notam.get("coordinates"),
        "radius": notam.get("radius"),
        "lastUpdated": notam.get("lastUpdated"),
        "cancelationDate": notam.get("cancelationDate"),
        "queryLocations": [query_location],
    }


def normalize_response(raw: dict, query_location: str) -> list:
    """Return compact records from one NMS response; malformed features are skipped."""
    data = (raw or {}).get("data") or {}
    features = data.get("geojson") or []
    records = []
    for feature in features:
        try:
            records.append(normalize_notam(feature, query_location))
        except (KeyError, TypeError, AttributeError):
            continue
    return records


def dedupe(records: Iterable[dict]) -> list:
    """Deduplicate by NOTAM id, merging every query location that returned the record."""
    by_id: dict = {}
    order = []
    for record in records:
        rid = record["id"]
        if rid in by_id:
            existing = by_id[rid]
            for loc in record.get("queryLocations", []):
                if loc not in existing["queryLocations"]:
                    existing["queryLocations"].append(loc)
        else:
            by_id[rid] = record
            order.append(rid)
    return [by_id[rid] for rid in order]
