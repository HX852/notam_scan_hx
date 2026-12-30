#!/usr/bin/env python3
"""Headless-Chrome smoke checks for the generated static site.

Purpose: prove the generated public/index.html works from file:// with no
network — renders NOTAM rows, runs a flight search, filters, highlights
keywords, shows alerts and the stale banner, and escapes hostile NOTAM text.

Usage:
    python3 tests/smoke.py                 # skips (exit 0) when Chrome is missing
    python3 tests/smoke.py --require-chrome  # fail when Chrome is missing
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT))

import helpers  # noqa: E402
from notam_scan.nms_client import NmsError  # noqa: E402

VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
}
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


# ---- minimal DOM -----------------------------------------------------------

class Node:
    def __init__(self, tag, attrs=None):
        self.tag = tag
        self.attrs = dict(attrs or [])
        self.children = []
        self.content = []  # ordered strings and child nodes

    @property
    def classes(self):
        return self.attrs.get("class", "").split()

    def has_class(self, name):
        return name in self.classes

    def has_attr(self, name):
        return name in self.attrs

    def text_content(self):
        parts = []
        for item in self.content:
            parts.append(item if isinstance(item, str) else item.text_content())
        return "".join(parts)

    def walk(self):
        yield self
        for child in self.children:
            yield from child.walk()

    def find_all(self, tag=None, cls=None, id=None):
        found = []
        for node in self.walk():
            if tag is not None and node.tag != tag:
                continue
            if cls is not None and not node.has_class(cls):
                continue
            if id is not None and node.attrs.get("id") != id:
                continue
            found.append(node)
        return found

    def by_id(self, element_id):
        found = self.find_all(id=element_id)
        if len(found) != 1:
            raise AssertionError(f"expected exactly one #{element_id}, found {len(found)}")
        return found[0]


class DomParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("#document")
        self.stack = [self.root]

    def _attach(self, tag, attrs):
        node = Node(tag, [(key, "" if value is None else value) for key, value in attrs])
        parent = self.stack[-1]
        parent.children.append(node)
        parent.content.append(node)
        return node

    def handle_starttag(self, tag, attrs):
        node = self._attach(tag, attrs)
        if tag not in VOID_TAGS:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self._attach(tag, attrs)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                return

    def handle_data(self, data):
        self.stack[-1].content.append(data)


# ---- Chrome driver ---------------------------------------------------------

def find_chrome():
    candidates = [
        os.environ.get("CHROME_BIN"),
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        shutil.which("google-chrome"),
        shutil.which("google-chrome-stable"),
        shutil.which("chromium"),
        shutil.which("chromium-browser"),
    ]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    return None


class Browser:
    def __init__(self, chrome, tmp):
        self.chrome = chrome
        self.tmp = tmp
        self.counter = 0

    def load(self, html_path: Path, probe_js: str = "", hash_fragment: str = ""):
        page = html_path
        if probe_js:
            self.counter += 1
            source = html_path.read_text(encoding="utf-8")
            assert "</body>" in source, "index.html must contain </body>"
            wrapped = (
                "<script>document.addEventListener('DOMContentLoaded', function () { try {"
                + probe_js
                + "} catch (err) { document.documentElement.setAttribute('data-probe-error', String(err && err.stack || err)); } });</script>"
            )
            page = html_path.with_name(f"probe_{self.counter}.html")
            page.write_text(source.replace("</body>", wrapped + "\n</body>", 1), encoding="utf-8")
        self.counter += 1
        profile = self.tmp / f"chrome-profile-{self.counter}"
        url = page.resolve().as_uri()
        if hash_fragment:
            url += "#" + hash_fragment
        command = [
            self.chrome,
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            "--disable-extensions",
            "--disable-background-networking",
            "--no-first-run",
            "--user-data-dir=" + str(profile),
            "--virtual-time-budget=4000",
            "--dump-dom",
            url,
        ]
        completed = subprocess.run(command, capture_output=True, text=True, timeout=90)
        if completed.returncode != 0:
            raise AssertionError(f"Chrome failed ({completed.returncode}): {completed.stderr[-800:]}")
        if "<html" not in completed.stdout:
            raise AssertionError("Chrome returned no DOM: " + completed.stderr[-800:])
        parser = DomParser()
        parser.feed(completed.stdout)
        dom = parser.root
        html_nodes = dom.find_all(tag="html")
        if html_nodes and html_nodes[0].has_attr("data-probe-error"):
            raise AssertionError("probe script error: " + html_nodes[0].attrs["data-probe-error"])
        return dom


# ---- fixture helpers -------------------------------------------------------

def format_utc(moment: datetime) -> str:
    return f"{moment.day:02d} {MONTHS[moment.month - 1]} {moment.hour:02d}:{moment.minute:02d}Z"


def format_hkt(moment: datetime) -> str:
    shifted = moment + timedelta(hours=8)
    return f"{shifted.day:02d} {MONTHS[shifted.month - 1]} {shifted.hour:02d}:{shifted.minute:02d} HKT"


class BrokenClient:
    def get_notams(self, location):
        raise NmsError(f"boom for {location}", 503)


def fresh_fixtures(dest: Path, now: datetime = None) -> Path:
    """Copy fixtures with effective windows around real 'now' so smoke never ages out."""
    now = now or datetime.now(timezone.utc).replace(microsecond=0)
    start = (now - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    end = (now + timedelta(hours=48)).strftime("%Y-%m-%dT%H:%M:%SZ")
    dest.mkdir(parents=True, exist_ok=True)
    for code in ("VHHH", "VHHK", "ZBAA"):
        raw = json.loads((helpers.FIXTURES / f"raw_{code}.json").read_text(encoding="utf-8"))
        for feature in raw["data"]["geojson"]:
            notam = feature["properties"]["coreNOTAMData"]["notam"]
            notam["effectiveStart"] = start
            notam["effectiveEnd"] = end
        (dest / f"raw_{code}.json").write_text(json.dumps(raw), encoding="utf-8")
    return dest


def synthetic_feature(template: dict, *, record_id, number, start, end, text) -> dict:
    feature = copy.deepcopy(template)
    notam = feature["properties"]["coreNOTAMData"]["notam"]
    notam.update(
        {
            "id": record_id,
            "number": number,
            "type": "N",
            "classification": "INTL",
            "issued": start,
            "effectiveStart": start,
            "effectiveEnd": end,
            "estimated": False,
            "text": text,
            "lastUpdated": start,
        }
    )
    return feature


# ---- checks ----------------------------------------------------------------

def check_fresh_site(browser: Browser, tmp: Path):
    site = tmp / "fresh"
    helpers.build(site, now=helpers.T0, fixtures=fresh_fixtures(tmp / "fx-fresh"))
    index = site / "public" / "index.html"

    dom = browser.load(index)
    assert dom.by_id("env-badge").text_content().strip() == "Fixtures (offline)"
    freshness = dom.by_id("freshness").text_content()
    assert "Last refreshed 30 Dec 15:00Z" in freshness, freshness
    assert "15 NOTAMs" in freshness and "3 locations" in freshness, freshness
    assert dom.by_id("stale-banner").has_attr("hidden"), "fresh site must hide stale banner"
    assert dom.by_id("partial-banner").has_attr("hidden"), "fresh site must hide partial banner"
    assert "Enter a flight number" in dom.by_id("flight-results").text_content()

    all_rows = dom.by_id("all-results").find_all(tag="details", cls="notam")
    assert len(all_rows) == 15, f"expected 15 NOTAM rows, got {len(all_rows)}"
    assert dom.by_id("count-all").text_content().strip() == "15"
    assert dom.by_id("alerts-badge").has_attr("hidden")
    assert len(dom.by_id("all-location").find_all(tag="option")) == 4  # All + 3 locations

    chips = [node.text_content() for node in dom.by_id("keyword-list").find_all(tag="span", cls="chip")]
    assert any(chip.startswith("TWY") for chip in chips), chips
    assert any(chip.startswith("runway closure") for chip in chips), chips
    assert len(dom.by_id("all-results").find_all(tag="mark")) >= 1, "keyword matches must be marked"
    assert len(dom.by_id("all-results").find_all(tag="details", cls="kw-hit")) >= 1

    routes_text = dom.by_id("routes-list").text_content()
    assert "HX600" in routes_text and "VHHH" in routes_text and "VHHK" in routes_text

    # Flight search for the seeded route.
    flight_probe = """
      var input = document.getElementById('flight-input');
      input.value = 'hx600';
      document.getElementById('flight-form').dispatchEvent(new Event('submit', {bubbles: true, cancelable: true}));
    """
    dom = browser.load(index, flight_probe)
    summary = dom.by_id("flight-summary")
    assert not summary.has_attr("hidden"), "flight summary should be visible"
    summary_text = summary.text_content()
    assert "HX600" in summary_text and "VHHH" in summary_text and "VHHK" in summary_text, summary_text
    results = dom.by_id("flight-results")
    headings = [node.text_content() for node in results.find_all(tag="h3", cls="loc-heading")]
    assert len(headings) == 2 and "VHHH" in headings[0] and "VHHK" in headings[1], headings
    rows = results.find_all(tag="details", cls="notam")
    assert len(rows) == 10, f"expected 10 flight NOTAM rows, got {len(rows)}"
    assert "Showing 10 of 10" in dom.by_id("flight-count").text_content()
    assert len(results.find_all(tag="mark")) >= 1, "flight results must highlight keywords"
    assert len(results.find_all(tag="details", cls="kw-hit")) >= 1

    # Unknown flight -> empty state -> add route -> search now returns its NOTAMs.
    route_probe = """
      var flightInput = document.getElementById('flight-input');
      flightInput.value = 'ZZ999';
      document.getElementById('flight-form').dispatchEvent(new Event('submit', {bubbles: true, cancelable: true}));
      var empty = document.getElementById('flight-empty');
      if (empty.hidden) throw new Error('unknown flight empty state is hidden');
      var addButton = empty.querySelector('button');
      if (!addButton) throw new Error('unknown flight has no add-route button');
      addButton.click();
      if (!document.getElementById('panel-routes').classList.contains('active')) throw new Error('routes tab not opened');
      if (document.getElementById('route-flight').value !== 'ZZ999') throw new Error('route flight not prefilled');
      document.getElementById('route-codes').value = 'VHHH';
      document.getElementById('route-form').dispatchEvent(new Event('submit', {bubbles: true, cancelable: true}));
      var saved = JSON.parse(window.localStorage.getItem('notamscan.routes') || '{}');
      if (!saved.ZZ999 || saved.ZZ999[0] !== 'VHHH') throw new Error('route was not saved to localStorage');
    """
    dom = browser.load(index, route_probe)
    routes_text = dom.by_id("routes-list").text_content()
    assert "ZZ999" in routes_text and "VHHH" in routes_text, routes_text
    stored = dom.by_id("panel-routes")
    assert "Saved route ZZ999" in stored.text_content() or "ZZ999" in routes_text
    flight_results = dom.by_id("flight-results")
    assert len(flight_results.find_all(tag="details", cls="notam")) == 5
    assert "ZZ999" in dom.by_id("flight-summary").text_content()

    # Location + free-text filter on the All NOTAMs tab.
    filter_probe = """
      document.querySelector('.tab[data-tab="all"]').click();
      var loc = document.getElementById('all-location');
      loc.value = 'VHHH';
      loc.dispatchEvent(new Event('change', {bubbles: true}));
      var text = document.getElementById('all-text');
      text.value = 'TWY';
      text.dispatchEvent(new Event('input', {bubbles: true}));
    """
    dom = browser.load(index, filter_probe)
    rows = dom.by_id("all-results").find_all(tag="details", cls="notam")
    assert len(rows) == 3, f"VHHH + TWY should show 3 rows, got {len(rows)}"
    assert dom.by_id("all-count").text_content() == "Showing 3 of 15 active NOTAMs."
    for row in rows:
        assert row.find_all(cls="loc")[0].text_content() == "VHHH"
    numbers = {row.find_all(cls="num")[0].text_content() for row in rows}
    assert numbers == {"A2974/26", "A2975/26", "A2976/26"}, numbers

    # Row expands to show raw and ICAO text.
    body_texts = dom.by_id("all-results").find_all(cls="notam-text")
    assert any("A2974/26 NOTAMN" in node.text_content() for node in body_texts)
    assert any("THE FLW TWY CLSD" in node.text_content() for node in body_texts)
    return index


def check_stale_site(browser: Browser, tmp: Path):
    site = tmp / "stale"
    helpers.build(site, now=helpers.T0, fixtures=fresh_fixtures(tmp / "fx-stale"))
    stale_now = helpers.T0 + timedelta(hours=1)
    result = helpers.build(site, now=stale_now, fixtures=None, client=BrokenClient())
    assert result["stale"] is True
    dom = browser.load(site / "public" / "index.html")
    banner = dom.by_id("stale-banner")
    assert not banner.has_attr("hidden"), "stale banner must be visible"
    banner_text = banner.text_content()
    assert "Data is stale" in banner_text, banner_text
    assert "30 Dec 15:00Z" in banner_text and "30 Dec 23:00 HKT" in banner_text, banner_text
    assert "boom" in banner_text, banner_text
    freshness = dom.by_id("freshness").text_content()
    assert "Last successful refresh 30 Dec 15:00Z" in freshness, freshness
    assert len(dom.by_id("all-results").find_all(tag="details", cls="notam")) == 15


def check_alerts_site(browser: Browser, tmp: Path):
    site = tmp / "alerts"
    now = datetime.now(timezone.utc).replace(microsecond=0)
    start = now - timedelta(hours=8)
    fx1 = fresh_fixtures(site / "fx1", now)
    vhhh = json.loads((fx1 / "raw_VHHH.json").read_text(encoding="utf-8"))
    vhhk = json.loads((fx1 / "raw_VHHK.json").read_text(encoding="utf-8"))

    # Make removal labels deterministic regardless of the current date.
    expired_feature = vhhh["data"]["geojson"][2]  # A2974/26
    expired_id = expired_feature["properties"]["coreNOTAMData"]["notam"]["id"]
    expired_feature["properties"]["coreNOTAMData"]["notam"]["effectiveEnd"] = (now - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    open_feature = vhhk["data"]["geojson"][0]  # A2964/26
    open_id = open_feature["properties"]["coreNOTAMData"]["notam"]["id"]
    open_feature["properties"]["coreNOTAMData"]["notam"]["effectiveEnd"] = (now + timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")

    (fx1 / "raw_VHHH.json").write_text(json.dumps(vhhh), encoding="utf-8")
    (fx1 / "raw_VHHK.json").write_text(json.dumps(vhhk), encoding="utf-8")
    helpers.build(site, now=start, fixtures=fx1)

    fx2 = site / "fx2"
    shutil.copytree(fx1, fx2)
    template = vhhh["data"]["geojson"][0]
    added = synthetic_feature(
        template,
        record_id="NMS_ID_SMOKE_NEW",
        number="Z9999/26",
        start=(now - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        end=(now + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        text="TWY J CLSD DUE WIP (smoke added)",
    )
    vhhh2 = copy.deepcopy(vhhh)
    vhhh2["data"]["geojson"] = [f for f in vhhh["data"]["geojson"] if f["properties"]["coreNOTAMData"]["notam"]["id"] != expired_id]
    vhhh2["data"]["geojson"].append(added)
    vhhk2 = copy.deepcopy(vhhk)
    vhhk2["data"]["geojson"] = [f for f in vhhk["data"]["geojson"] if f["properties"]["coreNOTAMData"]["notam"]["id"] != open_id]
    (fx2 / "raw_VHHH.json").write_text(json.dumps(vhhh2), encoding="utf-8")
    (fx2 / "raw_VHHK.json").write_text(json.dumps(vhhk2), encoding="utf-8")
    result = helpers.build(site, now=now, fixtures=fx2)
    assert result["newEvents"] == 3, result
    index = site / "public" / "index.html"

    dom = browser.load(index)
    badge = dom.by_id("alerts-badge")
    assert not badge.has_attr("hidden"), "badge should be visible before opening Alerts"
    assert badge.text_content().strip() == "3", badge.text_content()
    cards = dom.by_id("alerts-list").find_all(cls="alert-event")
    assert len(cards) == 3, f"expected 3 alert events, got {len(cards)}"
    labels = sorted(card.find_all(cls="alert-kind")[0].text_content().strip() for card in cards)
    assert labels == ["Added", "Expired", "No longer listed"], labels

    added_cards = [card for card in cards if card.has_class("kind-added")]
    assert len(added_cards) == 1
    added_card = added_cards[0]
    added_text = added_card.text_content()
    assert "Z9999/26" in added_text and "VHHH" in added_text, added_text
    assert format_utc(now) in added_card.find_all(cls="alert-time")[0].text_content()
    assert format_hkt(now) in added_card.find_all(cls="alert-time")[0].text_content()
    kw_badges = added_card.find_all(cls="kw-badge")
    assert any("TWY" in node.text_content() for node in kw_badges), "added keyword match must be flagged"
    assert len(added_card.find_all(tag="mark")) >= 1
    removed_cards = [card for card in cards if card.has_class("kind-removed")]
    assert all(not card.find_all(cls="kw-badge") for card in removed_cards), "removed events must not flag keywords"

    open_probe = """
      document.querySelector('.tab[data-tab="alerts"]').click();
      if (document.getElementById('alerts-window').value !== '24') throw new Error('default alert window is not 24h');
      if (!document.getElementById('alerts-badge').hidden) throw new Error('badge not cleared after opening Alerts');
    """
    dom = browser.load(index, open_probe)
    assert dom.by_id("panel-alerts").has_class("active")
    assert not dom.by_id("panel-alerts").has_attr("hidden")
    assert dom.by_id("alerts-badge").has_attr("hidden"), "opening Alerts should clear the badge"
    assert len(dom.by_id("alerts-list").find_all(cls="alert-event")) == 3
    assert "Showing 3 event(s)" in dom.by_id("alerts-note").text_content()


def check_escaping(browser: Browser, tmp: Path):
    site = tmp / "escape"
    cfg_dir = helpers.make_config(site, keywords=["onerror", "TWY"])
    fx = fresh_fixtures(site / "fx")
    vhhh = json.loads((fx / "raw_VHHH.json").read_text(encoding="utf-8"))
    hostile = '<img src=x onerror="alert(1)"> TWY <script>alert(2)</script>'
    notam = vhhh["data"]["geojson"][0]["properties"]["coreNOTAMData"]["notam"]
    notam["text"] = hostile
    vhhh["data"]["geojson"] = vhhh["data"]["geojson"][:1]
    (fx / "raw_VHHH.json").write_text(json.dumps(vhhh), encoding="utf-8")
    for code in ("VHHK", "ZBAA"):
        raw = json.loads((fx / f"raw_{code}.json").read_text(encoding="utf-8"))
        raw["data"]["geojson"] = []
        (fx / f"raw_{code}.json").write_text(json.dumps(raw), encoding="utf-8")
    helpers.build(site, now=helpers.T0, fixtures=fx, config_dir=cfg_dir)

    dom = browser.load(site / "public" / "index.html")
    assert dom.find_all(tag="img") == [], "hostile NOTAM text created an img element"
    assert len(dom.find_all(tag="script")) <= 5, "hostile NOTAM text created a script element"
    results = dom.by_id("all-results")
    assert hostile in results.text_content()
    assert len(results.find_all(tag="mark")) >= 2, "keywords inside escaped text must be marked"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Headless Chrome smoke checks")
    parser.add_argument("--require-chrome", action="store_true", help="fail if Chrome is not found")
    args = parser.parse_args(argv)

    chrome = find_chrome()
    if not chrome:
        if args.require_chrome:
            print("SMOKE FAIL: Chrome not found", file=sys.stderr)
            return 1
        print("smoke: SKIP (Chrome not found; set CHROME_BIN to run)")
        return 0

    with tempfile.TemporaryDirectory(prefix="notam-smoke-") as tmp_dir:
        tmp = Path(tmp_dir)
        browser = Browser(chrome, tmp)
        checks = [
            ("fresh site + flight search + routes + filter", lambda: check_fresh_site(browser, tmp)),
            ("stale banner", lambda: check_stale_site(browser, tmp)),
            ("alerts + badge + keywords", lambda: check_alerts_site(browser, tmp)),
            ("HTML escaping", lambda: check_escaping(browser, tmp)),
        ]
        for name, check in checks:
            check()
            print(f"smoke ok: {name}")
    print(f"smoke: {len(checks)} checks passed with {chrome}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
