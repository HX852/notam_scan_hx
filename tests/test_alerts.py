#!/usr/bin/env python3
"""Tests for snapshot diffing, event pruning and snapshot retention."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from helpers import ROOT  # noqa: F401

from notam_scan.alerts import diff_snapshots, iso_z, latest_snapshot, parse_iso, prune_events, prune_snapshots

NOW = datetime(2026, 12, 30, 12, 0, 0, tzinfo=timezone.utc)


def rec(rid, end="2027-01-10T00:00:00Z"):
    return {"id": rid, "number": rid, "effectiveEnd": end, "text": "x"}


class DiffTests(unittest.TestCase):
    def test_added_and_removed_reasons(self):
        previous = [
            rec("A_EXPIRED", "2026-12-29T00:00:00Z"),
            rec("A_OPEN", "2027-01-01T00:00:00Z"),
            rec("A_PERM", None),
            rec("STAY"),
        ]
        current = [rec("STAY"), rec("NEW")]
        events = diff_snapshots(previous, current, NOW, iso_z(NOW))
        by_id = {(e["kind"], e["notam"]["id"]): e for e in events}
        self.assertEqual(len(events), 4)
        self.assertIn(("added", "NEW"), by_id)
        self.assertIsNone(by_id[("added", "NEW")]["reason"])
        self.assertEqual(by_id[("removed", "A_EXPIRED")]["reason"], "expired")
        self.assertEqual(by_id[("removed", "A_OPEN")]["reason"], "no-longer-listed")
        self.assertEqual(by_id[("removed", "A_PERM")]["reason"], "no-longer-listed")
        self.assertTrue(all(e["runAt"] == iso_z(NOW) for e in events))

    def test_no_changes_no_events(self):
        same = [rec("A"), rec("B")]
        self.assertEqual(diff_snapshots(same, same, NOW, iso_z(NOW)), [])

    def test_boundary_end_equal_now_is_expired(self):
        events = diff_snapshots([rec("A", iso_z(NOW))], [], NOW, iso_z(NOW))
        self.assertEqual(events[0]["reason"], "expired")

    def test_parse_iso(self):
        self.assertEqual(parse_iso("2026-12-30T12:00:00Z"), NOW)
        self.assertEqual(parse_iso("2026-12-30T12:00:00.000Z"), NOW)
        self.assertIsNone(parse_iso(None))
        self.assertIsNone(parse_iso("PERM"))
        self.assertIsNone(parse_iso("not a date"))


class PruningTests(unittest.TestCase):
    def test_prune_events_keeps_recent(self):
        events = [
            {"runAt": iso_z(NOW - timedelta(hours=73)), "kind": "added", "notam": rec("old")},
            {"runAt": iso_z(NOW - timedelta(hours=71)), "kind": "added", "notam": rec("new")},
        ]
        kept = prune_events(events, NOW, 72)
        self.assertEqual([e["notam"]["id"] for e in kept], ["new"])

    def test_prune_snapshots_keeps_newest_and_recent(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            times = [NOW - timedelta(hours=80), NOW - timedelta(hours=10), NOW]
            for moment in times:
                path = directory / (moment.strftime("%Y%m%dT%H%M%SZ") + ".json")
                path.write_text(json.dumps({"fetchedAt": iso_z(moment), "records": []}), encoding="utf-8")
            corrupt_old = (NOW - timedelta(hours=90)).strftime("%Y%m%dT%H%M%SZ") + ".json"
            (directory / corrupt_old).write_text("{not json", encoding="utf-8")
            newest = directory / (NOW.strftime("%Y%m%dT%H%M%SZ") + ".json")
            removed = prune_snapshots(directory, NOW, 72, keep=newest)
            self.assertEqual(
                sorted(p.name for p in removed),
                sorted([(NOW - timedelta(hours=80)).strftime("%Y%m%dT%H%M%SZ") + ".json", corrupt_old]),
            )
            remaining = sorted(p.name for p in directory.glob("*.json"))
            self.assertEqual(len(remaining), 2)

    def test_latest_snapshot_returns_newest_valid(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            for idx, hours in enumerate((5, 1)):
                moment = NOW - timedelta(hours=hours)
                (directory / (moment.strftime("%Y%m%dT%H%M%SZ") + ".json")).write_text(
                    json.dumps({"fetchedAt": iso_z(moment), "records": [rec(str(idx))]}), encoding="utf-8"
                )
            (directory / "zzz_corrupt.json").write_text("{not json", encoding="utf-8")
            latest = latest_snapshot(directory)
            self.assertEqual(latest["records"][0]["id"], "1")
            self.assertIsNone(latest_snapshot(directory / "missing"))


if __name__ == "__main__":
    unittest.main()
