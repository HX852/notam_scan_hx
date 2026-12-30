#!/usr/bin/env python3
"""Integration tests for the build pipeline using recorded fixtures."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from helpers import FIXTURES, T0, build, copy_fixtures, make_config, read_js_global

from notam_scan.nms_client import NmsError


def synthetic_raw(vhhh_path: Path) -> dict:
    raw = json.loads(vhhh_path.read_text(encoding="utf-8"))
    template = json.loads(json.dumps(raw["data"]["geojson"][0]))
    notam = template["properties"]["coreNOTAMData"]["notam"]
    notam.update(
        {
            "id": "NMS_ID_NEW_1",
            "number": "Z9999/26",
            "type": "N",
            "issued": "2026-12-30T15:30:00Z",
            "effectiveStart": "2026-12-30T16:00:00Z",
            "effectiveEnd": "2026-12-30T22:00:00Z",
            "text": "TWY J CLSD DUE WIP",
            "lastUpdated": "2026-12-30T15:30:00Z",
        }
    )
    return template


class BrokenClient:
    def get_notams(self, location):
        raise NmsError(f"boom for {location}", 503)


class PartialClient:
    def __init__(self):
        self.raw = json.loads((FIXTURES / "raw_VHHH.json").read_text(encoding="utf-8"))

    def get_notams(self, location):
        if location == "VHHH":
            return self.raw
        raise NmsError(f"timeout for {location}", 408)


class BuildTests(unittest.TestCase):
    def test_first_build_writes_data_and_site(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            result = build(tmp, fixtures=FIXTURES)
            self.assertFalse(result["stale"])
            self.assertEqual(result["records"], 15)
            self.assertEqual(result["newEvents"], 0)
            self.assertEqual(result["failedLocations"], [])

            data = read_js_global(tmp / "public" / "data.js", "NOTAM_DATA")
            self.assertEqual(len(data["records"]), 15)
            self.assertEqual(data["meta"]["environment"], "Fixtures (offline)")
            self.assertFalse(data["meta"]["stale"])
            self.assertEqual(data["meta"]["lastSuccessfulAt"], data["meta"]["generatedAt"])
            self.assertEqual(data["meta"]["recordCount"], 15)
            self.assertEqual(data["meta"]["locationCount"], 3)
            self.assertEqual(data["meta"]["defaultAlertWindowHours"], 24)
            self.assertEqual(data["meta"]["maxAlertWindowHours"], 72)
            self.assertEqual(data["meta"]["routes"], {"HX600": ["VHHH", "VHHK"]})
            self.assertEqual(data["meta"]["keywords"], ["TWY", "runway closure"])
            self.assertEqual([loc["icao"] for loc in data["meta"]["locations"]], ["VHHH", "VHHK", "ZBAA"])

            alerts = read_js_global(tmp / "public" / "alerts.js", "NOTAM_ALERTS")
            self.assertEqual(alerts["events"], [])
            self.assertEqual(alerts["updatedAt"], data["meta"]["generatedAt"])

            for name in ("index.html", "styles.css", "app.js", "logic.js", "data.js", "alerts.js"):
                self.assertTrue((tmp / "public" / name).is_file(), name)
            self.assertTrue((tmp / "data" / "current.json").is_file())
            self.assertTrue((tmp / "data" / "alerts.json").is_file())
            self.assertEqual(len(list((tmp / "data" / "snapshots").glob("*.json"))), 1)

    def test_second_identical_build_has_no_events(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            build(tmp, now=T0, fixtures=FIXTURES)
            result = build(tmp, now=T0 + timedelta(hours=1), fixtures=FIXTURES)
            self.assertEqual(result["newEvents"], 0)
            alerts = read_js_global(tmp / "public" / "alerts.js", "NOTAM_ALERTS")
            self.assertEqual(alerts["events"], [])
            self.assertEqual(len(list((tmp / "data" / "snapshots").glob("*.json"))), 2)

    def test_added_and_removed_events(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            build(tmp, now=T0, fixtures=FIXTURES)
            fx2 = copy_fixtures(tmp / "fx2")
            vhhh = json.loads((fx2 / "raw_VHHH.json").read_text(encoding="utf-8"))
            vhhh["data"]["geojson"].append(synthetic_raw(FIXTURES / "raw_VHHH.json"))
            (fx2 / "raw_VHHH.json").write_text(json.dumps(vhhh), encoding="utf-8")
            vhhk = json.loads((fx2 / "raw_VHHK.json").read_text(encoding="utf-8"))
            removed_id = vhhk["data"]["geojson"][0]["properties"]["coreNOTAMData"]["notam"]["id"]
            vhhk["data"]["geojson"] = vhhk["data"]["geojson"][1:]
            (fx2 / "raw_VHHK.json").write_text(json.dumps(vhhk), encoding="utf-8")

            t1 = T0 + timedelta(hours=1)
            result = build(tmp, now=t1, fixtures=fx2)
            self.assertEqual(result["newEvents"], 2)
            alerts = read_js_global(tmp / "public" / "alerts.js", "NOTAM_ALERTS")
            events = alerts["events"]
            self.assertEqual(len(events), 2)
            noted = {(e["kind"], e["notam"]["id"]): e for e in events}
            added = noted[("added", "NMS_ID_NEW_1")]
            self.assertEqual(added["runAt"], "2026-12-30T16:00:00Z")
            self.assertEqual(added["notam"]["text"], "TWY J CLSD DUE WIP")
            removed = noted[("removed", removed_id)]
            self.assertEqual(removed["reason"], "no-longer-listed")

            data = read_js_global(tmp / "public" / "data.js", "NOTAM_DATA")
            self.assertEqual(len(data["records"]), 15)  # +1 added, -1 removed
            self.assertIn("NMS_ID_NEW_1", [r["id"] for r in data["records"]])
            self.assertNotIn(removed_id, [r["id"] for r in data["records"]])

    def test_old_snapshots_and_events_pruned_after_72h(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            build(tmp, now=T0, fixtures=FIXTURES)
            fx2 = copy_fixtures(tmp / "fx2")
            vhhh = json.loads((fx2 / "raw_VHHH.json").read_text(encoding="utf-8"))
            vhhh["data"]["geojson"].append(synthetic_raw(FIXTURES / "raw_VHHH.json"))
            (fx2 / "raw_VHHH.json").write_text(json.dumps(vhhh), encoding="utf-8")
            build(tmp, now=T0 + timedelta(hours=1), fixtures=fx2)
            self.assertEqual(len(read_js_global(tmp / "public" / "alerts.js", "NOTAM_ALERTS")["events"]), 1)

            t2 = T0 + timedelta(hours=80)
            build(tmp, now=t2, fixtures=fx2)
            snapshots = sorted((tmp / "data" / "snapshots").glob("*.json"))
            self.assertEqual(len(snapshots), 1)
            self.assertEqual(snapshots[0].name, t2.strftime("%Y%m%dT%H%M%SZ") + ".json")
            alerts = read_js_global(tmp / "public" / "alerts.js", "NOTAM_ALERTS")
            self.assertEqual(alerts["events"], [])

    def test_stale_build_keeps_last_good_data_and_recovers(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            build(tmp, now=T0, fixtures=FIXTURES)
            before_current = (tmp / "data" / "current.json").read_text(encoding="utf-8")

            t1 = T0 + timedelta(hours=1)
            result = build(tmp, now=t1, fixtures=None, client=BrokenClient())
            self.assertTrue(result["stale"])
            self.assertIn("All 3 location requests failed", result["error"])
            self.assertEqual(result["records"], 15)
            self.assertEqual((tmp / "data" / "current.json").read_text(encoding="utf-8"), before_current)
            self.assertEqual(len(list((tmp / "data" / "snapshots").glob("*.json"))), 1)

            data = read_js_global(tmp / "public" / "data.js", "NOTAM_DATA")
            self.assertTrue(data["meta"]["stale"])
            self.assertEqual(data["meta"]["generatedAt"], "2026-12-30T16:00:00Z")
            self.assertEqual(data["meta"]["environment"], "Fixtures (offline)")
            self.assertEqual(data["meta"]["lastSuccessfulAt"], "2026-12-30T15:00:00Z")
            self.assertIn("boom", data["meta"]["error"])
            self.assertEqual(len(data["records"]), 15)

            t2 = T0 + timedelta(hours=2)
            recovered = build(tmp, now=t2, fixtures=FIXTURES)
            self.assertFalse(recovered["stale"])
            data = read_js_global(tmp / "public" / "data.js", "NOTAM_DATA")
            self.assertFalse(data["meta"]["stale"])
            self.assertIsNone(data["meta"]["error"])
            self.assertEqual(data["meta"]["lastSuccessfulAt"], "2026-12-30T17:00:00Z")
            self.assertEqual(len(list((tmp / "data" / "snapshots").glob("*.json"))), 2)

    def test_stale_build_preserves_existing_alert_events(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            build(tmp, now=T0, fixtures=FIXTURES)
            fx2 = copy_fixtures(tmp / "fx2")
            vhhh = json.loads((fx2 / "raw_VHHH.json").read_text(encoding="utf-8"))
            vhhh["data"]["geojson"].append(synthetic_raw(FIXTURES / "raw_VHHH.json"))
            (fx2 / "raw_VHHH.json").write_text(json.dumps(vhhh), encoding="utf-8")
            t1 = T0 + timedelta(hours=1)
            self.assertEqual(build(tmp, now=t1, fixtures=fx2)["newEvents"], 1)

            t2 = T0 + timedelta(hours=2)
            result = build(tmp, now=t2, fixtures=None, client=BrokenClient())
            self.assertTrue(result["stale"])
            alerts = read_js_global(tmp / "public" / "alerts.js", "NOTAM_ALERTS")
            self.assertEqual(len(alerts["events"]), 1)
            self.assertEqual(alerts["events"][0]["notam"]["id"], "NMS_ID_NEW_1")
            self.assertEqual(alerts["updatedAt"], "2026-12-30T16:00:00Z")
            self.assertEqual(json.loads((tmp / "data" / "alerts.json").read_text(encoding="utf-8"))["updatedAt"], "2026-12-30T16:00:00Z")

            t3 = T0 + timedelta(hours=3)
            self.assertFalse(build(tmp, now=t3, fixtures=fx2)["stale"])
            alerts = read_js_global(tmp / "public" / "alerts.js", "NOTAM_ALERTS")
            self.assertEqual(len(alerts["events"]), 1)
            self.assertEqual(alerts["updatedAt"], "2026-12-30T18:00:00Z")

    def test_stale_without_previous_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            result = build(tmp, fixtures=None, client=BrokenClient())
            self.assertTrue(result["stale"])
            self.assertEqual(result["records"], 0)
            data = read_js_global(tmp / "public" / "data.js", "NOTAM_DATA")
            self.assertTrue(data["meta"]["stale"])
            self.assertIsNone(data["meta"]["lastSuccessfulAt"])
            self.assertEqual(data["records"], [])
            self.assertTrue((tmp / "public" / "index.html").is_file())

    def test_partial_failure_is_tolerated_and_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            result = build(tmp, fixtures=None, client=PartialClient())
            self.assertFalse(result["stale"])
            self.assertEqual(result["records"], 5)
            self.assertEqual(result["failedLocations"], ["VHHK", "ZBAA"])
            data = read_js_global(tmp / "public" / "data.js", "NOTAM_DATA")
            self.assertEqual(data["meta"]["failedLocations"], ["VHHK", "ZBAA"])
            self.assertFalse(data["meta"]["stale"])

    def test_partial_failure_carries_forward_records_for_failed_locations(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            build(tmp, now=T0, fixtures=FIXTURES)
            result = build(tmp, now=T0 + timedelta(hours=1), fixtures=None, client=PartialClient())
            self.assertFalse(result["stale"])
            self.assertEqual(result["failedLocations"], ["VHHK", "ZBAA"])
            self.assertEqual(result["records"], 15)  # 5 fresh VHHH + 10 carried forward
            self.assertEqual(result["newEvents"], 0)
            alerts = read_js_global(tmp / "public" / "alerts.js", "NOTAM_ALERTS")
            self.assertEqual(alerts["events"], [])
            data = read_js_global(tmp / "public" / "data.js", "NOTAM_DATA")
            self.assertEqual(len(data["records"]), 15)
            self.assertEqual(data["meta"]["failedLocations"], ["VHHK", "ZBAA"])

    def test_partial_failure_does_not_carry_forward_expired_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            fx1 = copy_fixtures(tmp / "fx1")
            vhhk = json.loads((fx1 / "raw_VHHK.json").read_text(encoding="utf-8"))
            notam = vhhk["data"]["geojson"][0]["properties"]["coreNOTAMData"]["notam"]
            notam["effectiveStart"] = "2026-12-01T00:00:00Z"
            notam["effectiveEnd"] = "2026-12-30T15:30:00Z"  # expires before the next run
            (fx1 / "raw_VHHK.json").write_text(json.dumps(vhhk), encoding="utf-8")
            build(tmp, now=T0, fixtures=fx1)

            result = build(tmp, now=T0 + timedelta(hours=1), fixtures=None, client=PartialClient())
            self.assertFalse(result["stale"])
            self.assertEqual(result["records"], 14)  # expired VHHK record is not carried forward
            alerts = read_js_global(tmp / "public" / "alerts.js", "NOTAM_ALERTS")
            self.assertEqual(len(alerts["events"]), 1)
            removed = alerts["events"][0]
            self.assertEqual(removed["kind"], "removed")
            self.assertEqual(removed["reason"], "expired")
            self.assertEqual(removed["notam"]["id"], notam["id"])

    def test_missing_credentials_is_stale(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            import os

            saved = {k: os.environ.pop(k, None) for k in ("NMS_CLIENT_ID", "NMS_CLIENT_SECRET", "NMS_BASE_URL")}
            try:
                result = build(tmp, fixtures=None)
            finally:
                for key, value in saved.items():
                    if value is not None:
                        os.environ[key] = value
            self.assertTrue(result["stale"])
            self.assertIn("NMS_CLIENT_ID", result["error"])

    def test_config_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            cfg = make_config(tmp, locations=[{"icao": "bad code", "type": "airport"}])
            with self.assertRaises(ValueError):
                build(tmp, fixtures=FIXTURES, config_dir=cfg)
            cfg = make_config(tmp, locations=[{"icao": "VHHH", "type": "seaport"}])
            with self.assertRaises(ValueError):
                build(tmp, fixtures=FIXTURES, config_dir=cfg)


if __name__ == "__main__":
    unittest.main()
