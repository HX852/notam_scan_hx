// Node tests for the pure browser logic module (site/logic.js).
// Run: node --test tests/test_logic.mjs
import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import path from "node:path";

const require = createRequire(import.meta.url);
const here = path.dirname(fileURLToPath(import.meta.url));
const L = require(path.join(here, "..", "site", "logic.js"));

const NOW = Date.parse("2026-12-30T12:00:00Z");

function record(overrides = {}) {
  return {
    id: "NMS_ID_1",
    number: "A1234/26",
    classification: "INTL",
    location: "VHHH",
    icaoLocation: "VHHH",
    affectedFir: "VHHK",
    effectiveStart: "2026-12-30T00:00:00Z",
    effectiveEnd: "2026-12-31T00:00:00Z",
    text: "TWY J CLSD DUE WIP",
    icaoText: "A1234/26 NOTAMN\nE) TWY J CLSD",
    localText: null,
    queryLocations: ["VHHH"],
    ...overrides,
  };
}

test("UTC and HKT formatting", () => {
  assert.equal(L.formatUtc("2026-12-30T16:00:00Z"), "30 Dec 16:00Z");
  assert.equal(L.formatHkt("2026-12-30T16:00:00Z"), "31 Dec 00:00 HKT");
  assert.equal(L.formatHkt("2026-12-30T15:59:00Z"), "30 Dec 23:59 HKT");
  assert.equal(L.formatUtc("2027-01-01T00:05:00.000Z"), "01 Jan 00:05Z");
  assert.equal(L.formatUtc(null), "—");
  assert.equal(L.formatUtc("bogus"), "—");
  assert.equal(L.formatHkt(null), "—");
  const validity = L.formatValidity(record({ effectiveEnd: null }));
  assert.match(validity, /30 Dec 00:00Z \(30 Dec 08:00 HKT\) → PERM/);
});

test("flight normalisation and route lookup are case-insensitive", () => {
  assert.equal(L.normalizeFlight(" hx 600 "), "HX600");
  assert.equal(L.normalizeFlight("HX-600"), "HX600");
  const routes = L.normalizeRoutesObject({ hx600: ["vhhk", "VHHH", "vhhk"] });
  assert.deepEqual(routes, { HX600: ["VHHK", "VHHH"] });
  assert.deepEqual(L.lookupFlight(routes, "hx600"), ["VHHK", "VHHH"]);
  assert.equal(L.lookupFlight(routes, "HX999"), null);
  assert.equal(L.lookupFlight(routes, ""), null);
});

test("mergeRoutes layers stored routes over seed routes and honours deletions", () => {
  const seed = { HX600: ["VHHH", "VHHK"], HX700: ["RJTT"] };
  assert.deepEqual(L.mergeRoutes(seed, null), { HX600: ["VHHH", "VHHK"], HX700: ["RJTT"] });
  assert.deepEqual(L.mergeRoutes(seed, { hx700: ["ZBAA"], hx800: ["RJTT"] }), {
    HX600: ["VHHH", "VHHK"],
    HX700: ["ZBAA"],
    HX800: ["RJTT"],
  });
  assert.deepEqual(L.mergeRoutes(seed, {}, ["hx600"]), { HX700: ["RJTT"] });
  assert.deepEqual(L.mergeRoutes(seed, { HX600: ["ZBAA"] }, ["hx600"]), {
    HX600: ["ZBAA"],
    HX700: ["RJTT"],
  });
  assert.deepEqual(L.mergeRoutes(seed, {}), { HX600: ["VHHH", "VHHK"], HX700: ["RJTT"] });
  assert.deepEqual(L.mergeRoutes(seed, ["VHHH"]), { HX600: ["VHHH", "VHHK"], HX700: ["RJTT"] });
  assert.deepEqual(L.mergeRoutes(seed, null, null), { HX600: ["VHHH", "VHHK"], HX700: ["RJTT"] });
});

test("validateRoutes accepts valid mappings and rejects bad shapes", () => {
  const allowed = ["VHHH", "VHHK", "RJTT"];
  const ok = L.validateRoutes({ hx600: ["vhhh", "VHHK", "VHHH"] }, allowed);
  assert.equal(ok.ok, true);
  assert.deepEqual(ok.routes, { HX600: ["VHHH", "VHHK"] });

  assert.equal(L.validateRoutes(null, allowed).ok, false);
  assert.equal(L.validateRoutes([], allowed).ok, false);
  assert.equal(L.validateRoutes({ HX600: "VHHH" }, allowed).ok, false);
  assert.equal(L.validateRoutes({ HX600: [] }, allowed).ok, false);
  assert.equal(L.validateRoutes({ HX600: ["VHHH", 123] }, allowed).ok, false);
  assert.equal(L.validateRoutes({ HX600: ["ZZZZ"] }, allowed).ok, false);
  assert.equal(L.validateRoutes({ HX600: ["BAD CODE"] }, allowed).ok, false);
  assert.equal(L.validateRoutes({ "": ["VHHH"] }, allowed).ok, false);
  assert.equal(L.validateRoutes({ "!!": ["VHHH"] }, allowed).ok, false);
});

test("parseCodeList splits on spaces, commas and semicolons", () => {
  assert.deepEqual(L.parseCodeList(" vhhh, vhhk;rjtt\nZBAA "), ["VHHH", "VHHK", "RJTT", "ZBAA"]);
  assert.deepEqual(L.parseCodeList(""), []);
});

test("keyword matching is case-insensitive across number and all text fields", () => {
  const r = record({ localText: "LOCAL RWY CLOSED NOTICE" });
  assert.deepEqual(L.matchKeywords(r, ["twy j", "RUNWAY CLOSURE", "rwy closed"]), ["twy j", "rwy closed"]);
  assert.deepEqual(L.matchKeywords(record({ text: "A2887/26", number: "B9999/26" }), ["a2887"]), ["a2887"]);
  assert.deepEqual(L.matchKeywords(r, ["", "   "]), []);
});

test("highlightHtml escapes HTML and wraps only matching text", () => {
  const html = L.highlightHtml('TWY J <img src=x onerror="alert(1)"> & twy', ["twy"]);
  assert.equal(html.includes("<img"), false);
  assert.equal(html.includes("<mark>TWY</mark>"), true);
  assert.equal(html.includes("<mark>twy</mark>"), true);
  assert.equal(html.includes("&lt;img src=x onerror=&quot;alert(1)&quot;&gt; &amp;"), true);
  assert.equal(L.highlightHtml("<b>x</b>", ["nope"]), "&lt;b&gt;x&lt;/b&gt;");
});

test("highlightParts merges overlapping and repeated matches with longest priority", () => {
  const parts = L.highlightParts("runway closure runway closed", ["runway", "runway closure", "closure"]);
  assert.deepEqual(parts, [
    { text: "runway closure", match: true },
    { text: " ", match: false },
    { text: "runway", match: true },
    { text: " closed", match: false },
  ]);
  const overlap = L.highlightParts("aaaa", ["aa"]);
  assert.deepEqual(overlap, [{ text: "aaaa", match: true }]);
  assert.deepEqual(L.highlightParts("", ["x"]), [{ text: "", match: false }]);
  assert.deepEqual(L.highlightParts("abc", []), [{ text: "abc", match: false }]);
});

test("keyword input parsing and validation", () => {
  assert.deepEqual(L.parseKeywordInput("runway closure, TWY\n\n RWY CLSD ,runway closure"), [
    "runway closure",
    "TWY",
    "RWY CLSD",
  ]);
  assert.deepEqual(L.validateKeywords({ keywords: [" a ", "a", "", "b"] }), {
    ok: true,
    keywords: ["a", "b"],
    error: null,
  });
  assert.equal(L.validateKeywords({ keywords: "x" }).ok, false);
  assert.equal(L.validateKeywords({ keywords: [1] }).ok, false);
  assert.equal(L.validateKeywords(null).ok, false);
});

test("overlapsWindow applies look-ahead and expiry rules", () => {
  assert.equal(L.overlapsWindow(record({ effectiveStart: "2026-12-30T17:00:00Z", effectiveEnd: "2026-12-30T20:00:00Z" }), NOW, 6), true);
  assert.equal(L.overlapsWindow(record({ effectiveStart: "2026-12-30T18:00:01Z", effectiveEnd: "2026-12-30T20:00:00Z" }), NOW, 6), false);
  assert.equal(L.overlapsWindow(record({ effectiveStart: "2026-12-30T18:00:01Z" }), NOW, 0), false);
  assert.equal(L.overlapsWindow(record({ effectiveStart: "2026-12-29T00:00:00Z", effectiveEnd: "2026-12-30T11:59:00Z" }), NOW, 24), false);
  assert.equal(L.overlapsWindow(record({ effectiveStart: "2026-12-29T00:00:00Z", effectiveEnd: null }), NOW, 0), true);
  assert.equal(L.overlapsWindow(record({ effectiveStart: "2026-12-29T00:00:00Z", effectiveEnd: "2026-12-30T12:00:00Z" }), NOW, 0), true);
});

test("filterRecords combines location, classification, text and look-ahead with AND", () => {
  const records = [
    record({ id: "1", queryLocations: ["VHHH"], classification: "INTL" }),
    record({ id: "2", queryLocations: ["VHHK"], classification: "DOM", text: "RWY 07 CLOSED", icaoText: null }),
    record({ id: "3", queryLocations: ["VHHH", "VHHK"], classification: "INTL", effectiveStart: "2027-01-05T00:00:00Z", effectiveEnd: "2027-01-06T00:00:00Z", text: "ILS U/S", icaoText: null }),
    record({ id: "4", queryLocations: ["VHHH"], classification: "INTL", effectiveStart: "2026-12-28T00:00:00Z", effectiveEnd: "2026-12-30T11:00:00Z", text: "OLD CLOSURE", icaoText: null }),
  ];
  const ids = (filters) =>
    L.filterRecords(records, { nowMs: NOW, lookahead: "all", ...filters }).map((r) => r.id);
  assert.deepEqual(ids({}), ["1", "2", "3"]);
  assert.deepEqual(ids({ location: "VHHH" }), ["1", "3"]);
  assert.deepEqual(ids({ classification: "INTL" }), ["1", "3"]);
  assert.deepEqual(ids({ classification: "INTL", text: "ils" }), ["3"]);
  assert.deepEqual(ids({ locations: ["VHHK"] }), ["2", "3"]);
  assert.deepEqual(ids({ locations: ["VHHK"], location: "VHHH" }), ["3"]);
  assert.deepEqual(ids({ text: "rwy 07" }), ["2"]);
  assert.deepEqual(ids({ lookahead: "24" }), ["1", "2"]);
  assert.deepEqual(ids({ lookahead: "now" }), ["1", "2"]);
  assert.deepEqual(ids({ lookahead: "all" }), ["1", "2", "3"]);
  assert.deepEqual(ids({ keywordOnly: true, keywords: ["twy j"] }), ["1"]);
  assert.deepEqual(ids({ keywordOnly: true, keywords: [] }), []);
  // "all" lifts the look-ahead cap but still hides already-expired NOTAMs.
  assert.ok(!ids({ lookahead: "all" }).includes("4"));
  assert.ok(!ids({}).includes("4"));
  assert.deepEqual(ids({ lookahead: "72" }), ["1", "2"]);
});

test("groupByLocations preserves requested order and groups each record once", () => {
  const records = [
    record({ id: "1", queryLocations: ["VHHH", "VHHK"] }),
    record({ id: "2", queryLocations: ["VHHK"] }),
    record({ id: "3", queryLocations: ["ZBAA"] }),
  ];
  const groups = L.groupByLocations(records, ["VHHK", "VHHH", "ZBAA"]);
  assert.deepEqual(groups.map((g) => g.location), ["VHHK", "VHHH", "ZBAA"]);
  assert.deepEqual(groups[0].records.map((r) => r.id), ["1", "2"]);
  assert.deepEqual(groups[1].records.map((r) => r.id), []);
  assert.deepEqual(groups[2].records.map((r) => r.id), ["3"]);
});

test("filterAlerts applies the time window and sorts newest first", () => {
  const events = [
    { runAt: "2026-12-29T00:00:00Z", kind: "added" },
    { runAt: "2026-12-30T11:00:00Z", kind: "removed" },
    { runAt: "2026-12-30T09:30:00Z", kind: "added" },
  ];
  assert.deepEqual(
    L.filterAlerts(events, NOW, 24).map((e) => e.runAt),
    ["2026-12-30T11:00:00Z", "2026-12-30T09:30:00Z"],
  );
  assert.deepEqual(L.filterAlerts(events, NOW, 2).map((e) => e.runAt), ["2026-12-30T11:00:00Z"]);
  assert.deepEqual(L.filterAlerts(events, NOW, 6).map((e) => e.runAt), ["2026-12-30T11:00:00Z", "2026-12-30T09:30:00Z"]);
  assert.deepEqual(L.filterAlerts(events, NOW, 72).length, 3);
  assert.deepEqual(L.filterAlerts(null, NOW, 24), []);
});

test("badge count, latest event time and alert labels", () => {
  const events = [
    { runAt: "2026-12-30T10:00:00Z", kind: "added", notam: record() },
    { runAt: "2026-12-30T11:30:00Z", kind: "removed", reason: "expired", notam: record() },
    { runAt: "2026-12-30T11:45:00Z", kind: "removed", reason: "no-longer-listed", notam: record() },
  ];
  assert.equal(L.countUnseen(events, null), 3);
  assert.equal(L.countUnseen(events, "2026-12-30T11:30:00Z"), 1);
  assert.equal(L.countUnseen(events, "2026-12-30T12:00:00Z"), 0);
  assert.equal(L.latestEventTime(events), "2026-12-30T11:45:00Z");
  assert.equal(L.latestEventTime([]), null);
  assert.equal(L.alertLabel(events[0]), "Added");
  assert.equal(L.alertLabel(events[1]), "Expired");
  assert.equal(L.alertLabel(events[2]), "No longer listed");
});

test("eventMatchesKeywords only flags added events", () => {
  const added = { kind: "added", notam: record({ text: "TWY J CLSD" }) };
  const removed = { kind: "removed", reason: "expired", notam: record({ text: "TWY J CLSD" }) };
  assert.deepEqual(L.eventMatchesKeywords(added, ["twy j"]), ["twy j"]);
  assert.deepEqual(L.eventMatchesKeywords(removed, ["twy j"]), []);
  assert.deepEqual(L.eventMatchesKeywords(null, ["twy j"]), []);
});
