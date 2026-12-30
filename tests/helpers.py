"""Shared helpers for the test suite."""

from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITE_DIR = ROOT / "site"
FIXTURES = ROOT / "tests" / "fixtures"

import sys

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from notam_scan.build import run_build  # noqa: E402

T0 = datetime(2026, 12, 30, 15, 0, 0, tzinfo=timezone.utc)


def make_config(tmp: Path, locations=None, routes=None, keywords=None) -> Path:
    cfg = tmp / "config"
    cfg.mkdir(parents=True, exist_ok=True)
    if locations is None:
        locations = [
            {"icao": "VHHH", "type": "airport"},
            {"icao": "VHHK", "type": "fir"},
            {"icao": "ZBAA", "type": "airport"},
        ]
    (cfg / "locations.json").write_text(json.dumps({"locations": locations}), encoding="utf-8")
    (cfg / "flight_routes.json").write_text(json.dumps({"routes": routes if routes is not None else {"HX600": ["VHHH", "VHHK"]}}), encoding="utf-8")
    (cfg / "keywords.json").write_text(json.dumps({"keywords": keywords if keywords is not None else ["TWY", "runway closure"]}), encoding="utf-8")
    return cfg


def copy_fixtures(dest: Path, keep=("VHHH", "VHHK", "ZBAA")) -> Path:
    dest.mkdir(parents=True, exist_ok=True)
    for code in keep:
        shutil.copyfile(FIXTURES / f"raw_{code}.json", dest / f"raw_{code}.json")
    return dest


def build(tmp: Path, now: datetime = T0, fixtures: Path = None, client=None, config_dir: Path = None, log=None):
    return run_build(
        root=tmp,
        config_dir=config_dir or make_config(tmp),
        site_dir=SITE_DIR,
        data_dir=tmp / "data",
        public_dir=tmp / "public",
        fixtures_dir=fixtures,
        now=now,
        client=client,
        log=log or (lambda _msg: None),
    )


def read_js_global(path: Path, name: str):
    text = path.read_text(encoding="utf-8")
    prefix = f"window.{name} = "
    assert text.startswith(prefix), f"{path} does not start with {prefix!r}"
    return json.loads(text[len(prefix):].strip().rstrip(";"))
