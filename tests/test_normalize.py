#!/usr/bin/env python3
"""Tests for NOTAM normalisation and deduplication."""

from __future__ import annotations

import copy
import json
import unittest

from helpers import FIXTURES, ROOT  # noqa: F401

from notam_scan.normalize import dedupe, normalize_notam, normalize_response


def synthetic_feature(**overrides):
    notam = {
        "id": "NMS_ID_TEST_1",
        "number": "A1234/26",
        "series": "A",
        "year": "2026",
        "type": "N",
        "classification": "INTL",
        "location": "VHHH",
        "icaoLocation": "VHHH",
        "affectedFir": "VHHK",
        "issued": "2026-12-01T00:00:00Z",
        "effectiveStart": "2026-12-01T00:00:00Z",
        "effectiveEnd": "PERM",
        "estimated": "true",
        "schedule": "DAILY 0100-0500",
        "text": "RWY 09 CLSD",
        "minimumFl": "000",
        "maximumFl": "999",
        "coordinates": "2218N11410E",
        "radius": "5",
        "lastUpdated": "2026-12-02T00:00:00Z",
        "cancelationDate": None,
    }
    notam.update(overrides.pop("notam", {}))
    core = {
        "notam": notam,
        "notamTranslation": [
            {"type": "ICAO", "formattedText": "A1234/26 NOTAMN\nQ) VHHH/QMRLC/IV/NBO/A/000/999\nE) RWY 09 CLSD"},
            {"type": "LOCAL_FORMAT", "simpleText": "!VHHH A1234/26 RWY 09 CLSD"},
        ],
    }
    core.update(overrides.pop("core", {}))
    return {"type": "Feature", "properties": {"coreNOTAMData": core}}


class NormalizeTests(unittest.TestCase):
    def test_synthetic_feature_fields(self):
        record = normalize_notam(synthetic_feature(), "VHHH")
        self.assertEqual(record["id"], "NMS_ID_TEST_1")
        self.assertEqual(record["number"], "A1234/26")
        self.assertEqual(record["type"], "N")
        self.assertEqual(record["classification"], "INTL")
        self.assertEqual(record["affectedFir"], "VHHK")
        self.assertIsNone(record["effectiveEnd"])  # PERM -> no end time
        self.assertIs(record["estimated"], True)
        self.assertEqual(record["schedule"], "DAILY 0100-0500")
        self.assertEqual(record["text"], "RWY 09 CLSD")
        self.assertTrue(record["icaoText"].startswith("A1234/26 NOTAMN"))
        self.assertEqual(record["localText"], "!VHHH A1234/26 RWY 09 CLSD")
        self.assertEqual(record["queryLocations"], ["VHHH"])

    def test_end_values(self):
        self.assertIsNone(normalize_notam(synthetic_feature(notam={"effectiveEnd": "PERM"}), "VHHH")["effectiveEnd"])
        self.assertIsNone(normalize_notam(synthetic_feature(notam={"effectiveEnd": None}), "VHHH")["effectiveEnd"])
        self.assertEqual(
            normalize_notam(synthetic_feature(notam={"effectiveEnd": "2027-01-01T00:00:00Z"}), "VHHH")["effectiveEnd"],
            "2027-01-01T00:00:00Z",
        )

    def test_missing_translations_and_optional_fields(self):
        feature = synthetic_feature()
        feature["properties"]["coreNOTAMData"].pop("notamTranslation")
        feature["properties"]["coreNOTAMData"]["notam"].pop("schedule")
        record = normalize_notam(feature, "VHHH")
        self.assertIsNone(record["icaoText"])
        self.assertIsNone(record["localText"])
        self.assertIsNone(record["schedule"])

    def test_malformed_features_skipped(self):
        raw = {
            "status": "Success",
            "data": {"geojson": [synthetic_feature(), {"type": "Feature", "properties": {}}, "nonsense"]},
        }
        records = normalize_response(raw, "VHHH")
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["id"], "NMS_ID_TEST_1")

    def test_empty_response(self):
        self.assertEqual(normalize_response({"status": "Success", "data": {}}, "VHHH"), [])
        self.assertEqual(normalize_response({}, "VHHH"), [])

    def test_dedupe_merges_query_locations(self):
        a = normalize_notam(synthetic_feature(), "VHHH")
        b = normalize_notam(synthetic_feature(), "VHHK")
        c = normalize_notam(synthetic_feature(notam={"id": "NMS_ID_TEST_2"}), "VHHK")
        merged = dedupe([a, b, c])
        self.assertEqual([r["id"] for r in merged], ["NMS_ID_TEST_1", "NMS_ID_TEST_2"])
        self.assertEqual(merged[0]["queryLocations"], ["VHHH", "VHHK"])
        self.assertEqual(merged[1]["queryLocations"], ["VHHK"])

    def test_recorded_vhhh_fixture(self):
        raw = json.loads((FIXTURES / "raw_VHHH.json").read_text(encoding="utf-8"))
        records = normalize_response(raw, "VHHH")
        self.assertEqual(len(records), 5)
        first = records[0]
        self.assertEqual(first["number"], "A2887/26")
        self.assertEqual(first["icaoLocation"], "VHHH")
        self.assertEqual(first["classification"], "INTL")
        self.assertIn("ILS RWY 25R", first["text"])
        self.assertIsNotNone(first["icaoText"])
        for record in records:
            self.assertEqual(record["queryLocations"], ["VHHH"])
            self.assertTrue(record["id"].startswith("NMS_ID_"))

    def test_recorded_vhhk_fixture_perm(self):
        raw = json.loads((FIXTURES / "raw_VHHK.json").read_text(encoding="utf-8"))
        records = normalize_response(raw, "VHHK")
        perm = [r for r in records if r["number"] == "A2532/26"]
        self.assertEqual(len(perm), 2)
        for record in perm:
            self.assertIsNone(record["effectiveEnd"])

    def test_fixtures_are_not_mutated(self):
        raw = json.loads((FIXTURES / "raw_VHHH.json").read_text(encoding="utf-8"))
        snapshot = copy.deepcopy(raw)
        normalize_response(raw, "VHHH")
        self.assertEqual(raw, snapshot)


if __name__ == "__main__":
    unittest.main()
