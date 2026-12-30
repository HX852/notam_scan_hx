#!/usr/bin/env python3
"""Build the static NOTAM site.

Purpose: CLI wrapper around notam_scan.build.run_build.

Usage:
    python3 scripts/build.py                 # fetch live NMS (reads env / .env)
    python3 scripts/build.py --fixtures DIR   # offline build from recorded responses
    python3 scripts/build.py --strict         # exit 2 when the build is stale
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from notam_scan.build import run_build  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Build the HX NOTAM Scan static site")
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--config-dir", type=Path, default=None)
    parser.add_argument("--site-dir", type=Path, default=None)
    parser.add_argument("--data-dir", type=Path, default=None)
    parser.add_argument("--public-dir", type=Path, default=None)
    parser.add_argument("--fixtures", type=Path, default=None, help="directory of raw_<ICAO>.json fixtures")
    parser.add_argument("--now", default=None, help="fixed UTC timestamp for deterministic builds (ISO 8601)")
    parser.add_argument("--strict", action="store_true", help="exit with code 2 when the build is stale")
    parser.add_argument("--min-interval", type=float, default=4.0, help="seconds between NMS requests")
    args = parser.parse_args(argv)

    now = None
    if args.now:
        now = datetime.fromisoformat(args.now.replace("Z", "+00:00"))
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)

    try:
        result = run_build(
            root=args.root,
            config_dir=args.config_dir,
            site_dir=args.site_dir,
            data_dir=args.data_dir,
            public_dir=args.public_dir,
            fixtures_dir=args.fixtures,
            now=now,
            min_interval=args.min_interval,
        )
    except (ValueError, FileNotFoundError) as exc:
        print(f"build configuration error: {exc}", file=sys.stderr)
        return 1

    summary = (
        f"build {'STALE' if result['stale'] else 'ok'}: {result['records']} records, "
        f"{result['newEvents']} new alert events, {len(result['failedLocations'])} failed locations"
    )
    print(summary)
    if result["stale"] and args.strict:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
