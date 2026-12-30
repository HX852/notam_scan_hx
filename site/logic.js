/* Pure logic for the NOTAM Scan page. Loaded in the browser as window.NotamLogic and in Node for tests. */
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.NotamLogic = api;
})(typeof self !== "undefined" ? self : globalThis, function () {
  "use strict";

  const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const HKT_OFFSET_MS = 8 * 3600 * 1000;

  function pad2(value) {
    return String(value).padStart(2, "0");
  }

  function normalizeFlight(input) {
    return String(input == null ? "" : input).toUpperCase().replace(/[^A-Z0-9]/g, "");
  }

  function formatUtc(iso) {
    if (!iso) return "—";
    const d = new Date(iso);
    if (isNaN(d.getTime())) return "—";
    return pad2(d.getUTCDate()) + " " + MONTHS[d.getUTCMonth()] + " " + pad2(d.getUTCHours()) + ":" + pad2(d.getUTCMinutes()) + "Z";
  }

  function formatHkt(iso) {
    if (!iso) return "—";
    const d = new Date(iso);
    if (isNaN(d.getTime())) return "—";
    const h = new Date(d.getTime() + HKT_OFFSET_MS);
    return pad2(h.getUTCDate()) + " " + MONTHS[h.getUTCMonth()] + " " + pad2(h.getUTCHours()) + ":" + pad2(h.getUTCMinutes()) + " HKT";
  }

  function formatValidity(record) {
    const start = record.effectiveStart
      ? formatUtc(record.effectiveStart) + " (" + formatHkt(record.effectiveStart) + ")"
      : "—";
    const end = record.effectiveEnd
      ? formatUtc(record.effectiveEnd) + " (" + formatHkt(record.effectiveEnd) + ")"
      : "PERM";
    return start + " → " + end;
  }

  function normalizeDesignator(value) {
    return String(value == null ? "" : value).trim().toUpperCase();
  }

  function normalizeRoutesObject(obj) {
    const routes = {};
    if (!obj || typeof obj !== "object" || Array.isArray(obj)) return routes;
    for (const key of Object.keys(obj)) {
      const flight = normalizeFlight(key);
      if (!flight) continue;
      const raw = Array.isArray(obj[key]) ? obj[key] : [];
      const codes = [];
      for (const item of raw) {
        const code = normalizeDesignator(item);
        if (code && !codes.includes(code)) codes.push(code);
      }
      routes[flight] = codes;
    }
    return routes;
  }

  function mergeRoutes(seedRoutes, storedRoutes, deletedRoutes) {
    const routes = normalizeRoutesObject(seedRoutes || {});
    if (Array.isArray(deletedRoutes)) {
      for (const flight of deletedRoutes) delete routes[normalizeFlight(flight)];
    }
    if (storedRoutes && typeof storedRoutes === "object" && !Array.isArray(storedRoutes)) {
      const overrides = normalizeRoutesObject(storedRoutes);
      for (const flight of Object.keys(overrides)) routes[flight] = overrides[flight];
    }
    return routes;
  }

  function validateRoutes(obj, allowedCodes) {
    if (!obj || typeof obj !== "object" || Array.isArray(obj)) {
      return { ok: false, error: "Routes must be a JSON object mapping flight numbers to ICAO lists." };
    }
    const allowed = allowedCodes ? new Set(allowedCodes.map(normalizeDesignator)) : null;
    const routes = {};
    for (const key of Object.keys(obj)) {
      const flight = normalizeFlight(key);
      if (!flight) return { ok: false, error: "Invalid flight number: " + JSON.stringify(key) };
      const value = obj[key];
      if (!Array.isArray(value) || value.length === 0) {
        return { ok: false, error: "Route for " + flight + " must be a non-empty list of ICAO designators." };
      }
      const codes = [];
      for (const item of value) {
        if (typeof item !== "string") return { ok: false, error: "Route for " + flight + " contains a non-string designator." };
        const code = normalizeDesignator(item);
        if (!/^[A-Z0-9]{3,4}$/.test(code)) return { ok: false, error: "Invalid ICAO designator in " + flight + ": " + JSON.stringify(item) };
        if (allowed && !allowed.has(code)) return { ok: false, error: "Unknown watch location in " + flight + ": " + code };
        if (!codes.includes(code)) codes.push(code);
      }
      routes[flight] = codes;
    }
    return { ok: true, routes: routes, error: null };
  }

  function lookupFlight(routes, flight) {
    const key = normalizeFlight(flight);
    if (!key || !routes) return null;
    const found = routes[key];
    return Array.isArray(found) && found.length ? found.slice() : null;
  }

  function parseCodeList(text) {
    return String(text == null ? "" : text)
      .split(/[\s,;]+/)
      .map(normalizeDesignator)
      .filter(Boolean);
  }

  function keywordText(record) {
    return [record.number, record.text, record.icaoText, record.localText].filter(Boolean).join("\n");
  }

  function recordSearchText(record) {
    return [
      record.number,
      record.text,
      record.icaoText,
      record.localText,
      record.location,
      record.icaoLocation,
      record.affectedFir,
      record.classification,
    ]
      .filter(Boolean)
      .join("\n");
  }

  function escapeHtml(text) {
    return String(text == null ? "" : text).replace(/[&<>"']/g, function (ch) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch];
    });
  }

  function highlightParts(text, keywords) {
    const source = String(text == null ? "" : text);
    const terms = (keywords || [])
      .map(function (k) { return String(k == null ? "" : k); })
      .filter(Boolean)
      .sort(function (a, b) { return b.length - a.length; });
    if (!source || !terms.length) return [{ text: source, match: false }];
    const lower = source.toLowerCase();
    const ranges = [];
    for (const term of terms) {
      const needle = term.toLowerCase();
      let idx = lower.indexOf(needle, 0);
      while (idx !== -1) {
        ranges.push([idx, idx + needle.length]);
        idx = lower.indexOf(needle, idx + 1);
      }
    }
    if (!ranges.length) return [{ text: source, match: false }];
    ranges.sort(function (a, b) { return a[0] - b[0] || b[1] - a[1]; });
    const merged = [];
    for (const range of ranges) {
      const last = merged[merged.length - 1];
      if (last && range[0] <= last[1]) last[1] = Math.max(last[1], range[1]);
      else merged.push([range[0], range[1]]);
    }
    const parts = [];
    let pos = 0;
    for (const pair of merged) {
      if (pair[0] > pos) parts.push({ text: source.slice(pos, pair[0]), match: false });
      parts.push({ text: source.slice(pair[0], pair[1]), match: true });
      pos = pair[1];
    }
    if (pos < source.length) parts.push({ text: source.slice(pos), match: false });
    return parts;
  }

  function highlightHtml(text, keywords) {
    return highlightParts(text, keywords)
      .map(function (part) { return part.match ? "<mark>" + escapeHtml(part.text) + "</mark>" : escapeHtml(part.text); })
      .join("");
  }

  function matchKeywords(record, keywords) {
    const haystack = keywordText(record).toLowerCase();
    if (!haystack) return [];
    const matched = [];
    for (const word of keywords || []) {
      const needle = String(word == null ? "" : word).trim();
      if (!needle) continue;
      if (haystack.includes(needle.toLowerCase()) && !matched.includes(needle)) matched.push(needle);
    }
    return matched;
  }

  function parseKeywordInput(text) {
    const words = [];
    for (const chunk of String(text == null ? "" : text).split(/[\n,]+/)) {
      const word = chunk.trim();
      if (word && !words.includes(word)) words.push(word);
    }
    return words;
  }

  function validateKeywords(obj) {
    if (!obj || typeof obj !== "object" || !Array.isArray(obj.keywords)) {
      return { ok: false, error: "Keywords file must be a JSON object with a 'keywords' array.", keywords: [] };
    }
    const keywords = [];
    for (const item of obj.keywords) {
      if (typeof item !== "string") return { ok: false, error: "Keywords must be strings.", keywords: [] };
      const word = item.trim();
      if (word && !keywords.includes(word)) keywords.push(word);
    }
    return { ok: true, keywords: keywords, error: null };
  }

  function overlapsWindow(record, nowMs, lookaheadHours) {
    const start = record.effectiveStart ? Date.parse(record.effectiveStart) : NaN;
    const end = record.effectiveEnd ? Date.parse(record.effectiveEnd) : NaN;
    const limit = nowMs + (lookaheadHours || 0) * 3600 * 1000;
    if (!isNaN(start) && start > limit) return false;
    if (!isNaN(end) && end < nowMs) return false;
    return true;
  }

  function filterRecords(records, filters) {
    const f = filters || {};
    const nowMs = f.nowMs != null ? f.nowMs : Date.now();
    const text = String(f.text || "").trim().toLowerCase();
    const keywords = f.keywords || [];
    return (records || []).filter(function (record) {
      if (f.locations && f.locations.length) {
        const tags = record.queryLocations || [];
        if (!f.locations.some(function (loc) { return tags.includes(loc); })) return false;
      }
      if (f.location && !(record.queryLocations || []).includes(f.location)) return false;
      if (f.classification && record.classification !== f.classification) return false;
      // "all" means no look-ahead cap, but an already-expired NOTAM is never active.
      const end = record.effectiveEnd ? Date.parse(record.effectiveEnd) : NaN;
      if (!isNaN(end) && end < nowMs) return false;
      if (f.lookahead && f.lookahead !== "all") {
        const hours = f.lookahead === "now" ? 0 : Number(f.lookahead);
        if (!overlapsWindow(record, nowMs, hours)) return false;
      }
      if (text && !recordSearchText(record).toLowerCase().includes(text)) return false;
      if (f.keywordOnly && matchKeywords(record, keywords).length === 0) return false;
      return true;
    });
  }

  function groupByLocations(records, locations) {
    const groups = (locations || []).map(function (loc) { return { location: loc, records: [] }; });
    const byLocation = {};
    for (const group of groups) byLocation[group.location] = group;
    for (const record of records || []) {
      const tags = (record.queryLocations || []).map(normalizeDesignator);
      let target = null;
      for (const loc of locations || []) {
        if (tags.includes(normalizeDesignator(loc))) { target = byLocation[loc]; break; }
      }
      if (target) target.records.push(record);
    }
    return groups;
  }

  function filterAlerts(events, nowMs, windowHours) {
    const cutoff = nowMs - windowHours * 3600 * 1000;
    return (events || [])
      .filter(function (event) {
        const t = Date.parse(event.runAt);
        return !isNaN(t) && t >= cutoff;
      })
      .sort(function (a, b) { return Date.parse(b.runAt) - Date.parse(a.runAt); });
  }

  function countUnseen(events, lastSeenIso) {
    const seen = lastSeenIso ? Date.parse(lastSeenIso) : -Infinity;
    return (events || []).filter(function (event) {
      const t = Date.parse(event.runAt);
      return !isNaN(t) && t > seen;
    }).length;
  }

  function latestEventTime(events) {
    let latest = null;
    for (const event of events || []) {
      const t = Date.parse(event.runAt);
      if (isNaN(t)) continue;
      if (latest === null || t > Date.parse(latest)) latest = event.runAt;
    }
    return latest;
  }

  function alertLabel(event) {
    if (!event) return "";
    if (event.kind === "added") return "Added";
    if (event.kind === "removed") return event.reason === "expired" ? "Expired" : "No longer listed";
    return String(event.kind || "");
  }

  function eventMatchesKeywords(event, keywords) {
    if (!event || event.kind !== "added" || !event.notam) return [];
    return matchKeywords(event.notam, keywords);
  }

  return {
    normalizeFlight: normalizeFlight,
    normalizeDesignator: normalizeDesignator,
    normalizeRoutesObject: normalizeRoutesObject,
    mergeRoutes: mergeRoutes,
    validateRoutes: validateRoutes,
    lookupFlight: lookupFlight,
    parseCodeList: parseCodeList,
    formatUtc: formatUtc,
    formatHkt: formatHkt,
    formatValidity: formatValidity,
    keywordText: keywordText,
    recordSearchText: recordSearchText,
    escapeHtml: escapeHtml,
    highlightParts: highlightParts,
    highlightHtml: highlightHtml,
    matchKeywords: matchKeywords,
    parseKeywordInput: parseKeywordInput,
    validateKeywords: validateKeywords,
    overlapsWindow: overlapsWindow,
    filterRecords: filterRecords,
    groupByLocations: groupByLocations,
    filterAlerts: filterAlerts,
    countUnseen: countUnseen,
    latestEventTime: latestEventTime,
    alertLabel: alertLabel,
    eventMatchesKeywords: eventMatchesKeywords,
  };
});
