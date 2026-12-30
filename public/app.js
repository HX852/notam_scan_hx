/* UI for HX NOTAM Scan. All dynamic text is escaped through NotamLogic.highlightHtml / textContent. */
(function () {
  "use strict";

  const L = window.NotamLogic;
  const DATA = window.NOTAM_DATA || { meta: {}, records: [] };
  const META = DATA.meta || {};
  const RECORDS = Array.isArray(DATA.records) ? DATA.records : [];
  const ALERTS = window.NOTAM_ALERTS || { events: [] };
  const EVENTS = Array.isArray(ALERTS.events) ? ALERTS.events : [];
  const LOCATIONS = Array.isArray(META.locations) ? META.locations : [];
  const WATCH = LOCATIONS.map(function (loc) { return loc.icao; });
  const LOCATION_TYPE = {};
  LOCATIONS.forEach(function (loc) { LOCATION_TYPE[loc.icao] = loc.type || "airport"; });

  const STORE_ROUTES = "notamscan.routes";
  const STORE_ROUTES_DELETED = "notamscan.routesDeleted";
  const STORE_KEYWORDS = "notamscan.keywords";
  const STORE_SEEN = "notamscan.lastSeen";
  const TABS = ["flight", "all", "routes", "keywords", "alerts"];

  const state = {
    tab: "flight",
    routes: {},
    deletedRoutes: [],
    keywords: [],
    lastSeen: null,
    alertWindow: Number(META.defaultAlertWindowHours || 24),
    flight: { query: "", locations: null, text: "", lookahead: "all", keywordOnly: false },
    all: { location: "", classification: "", lookahead: "all", text: "", keywordOnly: false },
    editingRoute: null,
  };

  function $(id) { return document.getElementById(id); }

  function storeGet(key) {
    try { return window.localStorage.getItem(key); } catch (err) { return null; }
  }
  function storeSet(key, value) {
    try { window.localStorage.setItem(key, value); } catch (err) { /* storage unavailable */ }
  }
  function storeRemove(key) {
    try { window.localStorage.removeItem(key); } catch (err) { /* storage unavailable */ }
  }

  function loadDeletedRoutes() {
    const raw = storeGet(STORE_ROUTES_DELETED);
    if (!raw) return [];
    try {
      const parsed = JSON.parse(raw);
      if (!Array.isArray(parsed)) return [];
      const out = [];
      for (const item of parsed) {
        const flight = L.normalizeFlight(item);
        if (flight && !out.includes(flight)) out.push(flight);
      }
      return out;
    } catch (err) {
      return [];
    }
  }

  function loadRoutes() {
    const deleted = loadDeletedRoutes();
    const raw = storeGet(STORE_ROUTES);
    if (!raw) return L.mergeRoutes(META.routes || {}, null, deleted);
    try {
      return L.mergeRoutes(META.routes || {}, JSON.parse(raw), deleted);
    } catch (err) {
      return L.mergeRoutes(META.routes || {}, null, deleted);
    }
  }

  function loadKeywords() {
    const raw = storeGet(STORE_KEYWORDS);
    if (raw) {
      try {
        const parsed = JSON.parse(raw);
        if (Array.isArray(parsed)) return parsed.map(String).map(function (w) { return w.trim(); }).filter(Boolean);
      } catch (err) { /* fall back to defaults */ }
    }
    return L.validateKeywords({ keywords: META.keywords || [] }).keywords;
  }

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function showMsg(node, text, isError) {
    node.textContent = text;
    node.classList.toggle("error", Boolean(isError));
    node.hidden = false;
    if (!isError) {
      window.setTimeout(function () { if (node.textContent === text) node.hidden = true; }, 4000);
    }
  }

  function typePill(code) {
    const kind = LOCATION_TYPE[code] || "airport";
    return el("span", "pill " + kind, kind.toUpperCase());
  }

  // ---- header / banners ---------------------------------------------------

  function renderHeader() {
    $("env-badge").textContent = META.environment || "Unknown";
    const stamp = META.stale ? (META.lastSuccessfulAt || null) : (META.generatedAt || null);
    const count = META.recordCount != null ? META.recordCount : RECORDS.length;
    const locCount = META.locationCount != null ? META.locationCount : WATCH.length;
    const label = META.stale ? "Last successful refresh" : "Last refreshed";
    $("freshness").textContent = stamp
      ? label + " " + L.formatUtc(stamp) + " (" + L.formatHkt(stamp) + ") · " + count + " NOTAMs · " + locCount + " locations"
      : "No data yet";

    const stale = $("stale-banner");
    if (META.stale) {
      stale.hidden = false;
      stale.textContent = "Data is stale. Last successful refresh: " + L.formatUtc(META.lastSuccessfulAt) +
        " (" + L.formatHkt(META.lastSuccessfulAt) + "). " + (META.error || "");
    } else {
      stale.hidden = true;
    }
    const partial = $("partial-banner");
    if (!META.stale && Array.isArray(META.failedLocations) && META.failedLocations.length) {
      partial.hidden = false;
      partial.textContent = META.failedLocations.length + " location(s) failed this refresh: " + META.failedLocations.join(", ");
    } else {
      partial.hidden = true;
    }
  }

  // ---- NOTAM rendering ----------------------------------------------------

  function timesPair(iso) {
    if (!iso) return "—";
    return L.formatUtc(iso) + " (" + L.formatHkt(iso) + ")";
  }

  function sortRecords(records) {
    return records.slice().sort(function (a, b) {
      const la = (a.queryLocations && a.queryLocations[0]) || a.icaoLocation || "";
      const lb = (b.queryLocations && b.queryLocations[0]) || b.icaoLocation || "";
      if (la !== lb) return la < lb ? -1 : 1;
      const sa = a.effectiveStart || "";
      const sb = b.effectiveStart || "";
      if (sa !== sb) return sa < sb ? -1 : 1;
      return String(a.number || "").localeCompare(String(b.number || ""));
    });
  }

  function addFact(list, label, value) {
    if (!value) return;
    const wrap = document.createElement("div");
    wrap.appendChild(el("dt", null, label));
    wrap.appendChild(el("dd", null, value));
    list.appendChild(wrap);
  }

  function notamRow(record) {
    const matched = L.matchKeywords(record, state.keywords);
    const details = el("details", "notam" + (matched.length ? " kw-hit" : ""));
    details.dataset.id = record.id;

    const summary = el("summary");
    summary.appendChild(el("span", "num", record.number || record.id));
    const qloc = (record.queryLocations && record.queryLocations[0]) || record.icaoLocation || record.location || "";
    summary.appendChild(el("span", "loc", qloc));
    const kindLabel = [record.type, record.classification].filter(Boolean).join(" · ");
    if (kindLabel) summary.appendChild(el("span", "pill small", kindLabel));

    // A removed/expired NOTAM is shown for context only; keep the same row layout.
    const range = el("span", "range", L.formatUtc(record.effectiveStart) + " → " + (record.effectiveEnd ? L.formatUtc(record.effectiveEnd) : "PERM"));
    summary.appendChild(range);
    const rangeHkt = el("span", "range", L.formatHkt(record.effectiveStart) + " → " + (record.effectiveEnd ? L.formatHkt(record.effectiveEnd) : "PERM"));
    summary.appendChild(rangeHkt);
    matched.forEach(function (word) { summary.appendChild(el("span", "kw-badge", "Keyword: " + word)); });

    const textValue = record.text || "";
    const preview = textValue.length > 200 ? textValue.slice(0, 200) + "…" : textValue;
    const previewNode = el("span", "preview");
    previewNode.innerHTML = L.highlightHtml(preview, state.keywords);
    summary.appendChild(previewNode);
    details.appendChild(summary);

    const body = el("div", "notam-body");
    const facts = el("dl", "facts");
    addFact(facts, "Issued", timesPair(record.issued));
    addFact(facts, "Effective start", timesPair(record.effectiveStart));
    addFact(facts, "Effective end", record.effectiveEnd ? timesPair(record.effectiveEnd) + (record.estimated ? " (estimated)" : "") : "PERM (no end time)");
    addFact(facts, "Schedule", record.schedule);
    addFact(facts, "Type / classification", [record.type, record.classification].filter(Boolean).join(" · "));
    addFact(facts, "Affected FIR", record.affectedFir);
    addFact(facts, "Query locations", (record.queryLocations || []).join(", "));
    addFact(facts, "Flight level", record.minimumFl || record.maximumFl ? (record.minimumFl || "?") + " – " + (record.maximumFl || "?") : "");
    addFact(facts, "Last updated", timesPair(record.lastUpdated));
    addFact(facts, "NMS id", record.id);
    body.appendChild(facts);

    const rawTitle = el("h4", null, "NOTAM text");
    body.appendChild(rawTitle);
    const rawPre = el("pre", "notam-text");
    rawPre.innerHTML = L.highlightHtml(textValue, state.keywords);
    body.appendChild(rawPre);

    if (record.icaoText && record.icaoText.trim() !== textValue.trim()) {
      body.appendChild(el("h4", null, "ICAO format"));
      const pre = el("pre", "notam-text");
      pre.innerHTML = L.highlightHtml(record.icaoText, state.keywords);
      body.appendChild(pre);
    }
    if (record.localText && record.localText.trim() !== textValue.trim()) {
      body.appendChild(el("h4", null, "Local format"));
      const pre = el("pre", "notam-text");
      pre.innerHTML = L.highlightHtml(record.localText, state.keywords);
      body.appendChild(pre);
    }
    details.appendChild(body);
    return details;
  }

  function renderNotamList(container, records, groupLocations) {
    container.textContent = "";
    if (Array.isArray(groupLocations)) {
      const groups = L.groupByLocations(records, groupLocations);
      groups.forEach(function (group) {
        const heading = el("h3", "loc-heading");
        heading.appendChild(el("span", "loc-code", group.location));
        heading.appendChild(typePill(group.location));
        heading.appendChild(el("span", "count", group.records.length + " NOTAM" + (group.records.length === 1 ? "" : "s")));
        container.appendChild(heading);
        if (!group.records.length) {
          container.appendChild(el("div", "loc-empty", "No matching effective NOTAMs for " + group.location + "."));
          return;
        }
        sortRecords(group.records).forEach(function (record) { container.appendChild(notamRow(record)); });
      });
      return;
    }
    if (!records.length) {
      container.appendChild(el("div", "empty", "No matching NOTAMs."));
      return;
    }
    sortRecords(records).forEach(function (record) { container.appendChild(notamRow(record)); });
  }

  // ---- Flight Search ------------------------------------------------------

  function renderFlight() {
    const results = $("flight-results");
    const summary = $("flight-summary");
    const empty = $("flight-empty");
    const filters = $("flight-filters");
    const countNode = $("flight-count");
    const query = state.flight.query;

    if (!query) {
      summary.hidden = true; filters.hidden = true; empty.hidden = true; countNode.hidden = true;
      results.textContent = "";
      results.appendChild(el("div", "empty", "Enter a flight number to see all effective NOTAMs for its airports and FIRs."));
      return;
    }

    const locations = L.lookupFlight(state.routes, query);
    state.flight.locations = locations;
    if (!locations) {
      summary.hidden = true; filters.hidden = true; countNode.hidden = true; results.textContent = "";
      empty.textContent = "";
      empty.hidden = false;
      empty.appendChild(el("div", null, "No route is defined for " + query + " yet."));
      const btn = el("button", "ghost", "Add route for " + query);
      btn.type = "button";
      btn.addEventListener("click", function () {
        switchTab("routes");
        $("route-flight").value = query;
        $("route-codes").focus();
      });
      empty.appendChild(btn);
      return;
    }

    empty.hidden = true; summary.hidden = false; filters.hidden = false;
    summary.textContent = "";
    summary.appendChild(el("span", null, query + " →"));
    locations.forEach(function (code) {
      const chip = el("span", "code-chip");
      chip.appendChild(el("span", null, code));
      chip.appendChild(typePill(code));
      summary.appendChild(chip);
    });
    const editBtn = el("button", "link", "Edit route");
    editBtn.type = "button";
    editBtn.addEventListener("click", function () {
      switchTab("routes");
      startEditRoute(query);
    });
    summary.appendChild(editBtn);

    const base = { locations: locations, nowMs: Date.now() };
    const allForFlight = L.filterRecords(RECORDS, base);
    const filtered = L.filterRecords(RECORDS, Object.assign({}, base, {
      text: state.flight.text,
      lookahead: state.flight.lookahead,
      keywordOnly: state.flight.keywordOnly,
      keywords: state.keywords,
    }));
    countNode.hidden = false;
    countNode.textContent = "Showing " + filtered.length + " of " + allForFlight.length + " effective NOTAMs for these locations.";
    renderNotamList(results, filtered, locations);
  }

  // ---- All NOTAMs ---------------------------------------------------------

  function renderAll() {
    const filtered = L.filterRecords(RECORDS, {
      location: state.all.location,
      classification: state.all.classification,
      lookahead: state.all.lookahead,
      text: state.all.text,
      keywordOnly: state.all.keywordOnly,
      keywords: state.keywords,
      nowMs: Date.now(),
    });
    $("count-all").textContent = String(RECORDS.length);
    $("all-count").textContent = "Showing " + filtered.length + " of " + RECORDS.length + " active NOTAMs.";
    renderNotamList($("all-results"), filtered, null);
  }

  function populateAllControls() {
    const locSelect = $("all-location");
    WATCH.forEach(function (code) {
      const option = el("option", null, code + " (" + (LOCATION_TYPE[code] || "airport") + ")");
      option.value = code;
      locSelect.appendChild(option);
    });
    const classSelect = $("all-classification");
    const seen = {};
    RECORDS.forEach(function (record) {
      if (record.classification && !seen[record.classification]) {
        seen[record.classification] = true;
        const option = el("option", null, record.classification);
        option.value = record.classification;
        classSelect.appendChild(option);
      }
    });
  }

  // ---- Routes -------------------------------------------------------------

  function persistRoutes() {
    storeSet(STORE_ROUTES, JSON.stringify(state.routes));
    storeSet(STORE_ROUTES_DELETED, JSON.stringify(state.deletedRoutes));
  }

  function renderRoutes() {
    const list = $("routes-list");
    list.textContent = "";
    const flights = Object.keys(state.routes).sort();
    if (!flights.length) {
      list.appendChild(el("div", "empty", "No routes defined. Add a flight number and its ICAO locations above."));
      return;
    }
    const table = el("table", "data");
    const thead = document.createElement("thead");
    const headRow = document.createElement("tr");
    ["Flight", "Locations", "Actions"].forEach(function (label) { headRow.appendChild(el("th", null, label)); });
    thead.appendChild(headRow);
    table.appendChild(thead);
    const tbody = document.createElement("tbody");
    flights.forEach(function (flight) {
      const row = document.createElement("tr");
      row.appendChild(el("td", null, flight));
      const locCell = document.createElement("td");
      state.routes[flight].forEach(function (code) {
        const chip = el("span", "code-chip");
        chip.appendChild(el("span", null, code));
        chip.appendChild(typePill(code));
        locCell.appendChild(chip);
      });
      row.appendChild(locCell);
      const actions = document.createElement("td");
      const editBtn = el("button", "ghost", "Edit");
      editBtn.type = "button";
      editBtn.addEventListener("click", function () { startEditRoute(flight); });
      const deleteBtn = el("button", "ghost danger", "Delete");
      deleteBtn.type = "button";
      deleteBtn.addEventListener("click", function () {
        delete state.routes[flight];
        if (!state.deletedRoutes.includes(flight)) state.deletedRoutes.push(flight);
        if (state.editingRoute === flight) cancelEditRoute();
        persistRoutes();
        renderRoutes();
        renderFlight();
        showMsg($("route-msg"), "Deleted route " + flight + ".", false);
      });
      actions.appendChild(editBtn);
      actions.appendChild(document.createTextNode(" "));
      actions.appendChild(deleteBtn);
      row.appendChild(actions);
      tbody.appendChild(row);
    });
    table.appendChild(tbody);
    list.appendChild(table);
  }

  function startEditRoute(flight) {
    state.editingRoute = flight;
    $("route-flight").value = flight;
    $("route-codes").value = (state.routes[flight] || []).join(", ");
    $("route-cancel").hidden = false;
    $("route-save").textContent = "Update route";
  }

  function cancelEditRoute() {
    state.editingRoute = null;
    $("route-flight").value = "";
    $("route-codes").value = "";
    $("route-cancel").hidden = true;
    $("route-save").textContent = "Save route";
  }

  function handleRouteSubmit(event) {
    event.preventDefault();
    const flight = L.normalizeFlight($("route-flight").value);
    const codes = L.parseCodeList($("route-codes").value);
    const msg = $("route-msg");
    if (!flight) return showMsg(msg, "Enter a flight number.", true);
    if (!codes.length) return showMsg(msg, "Enter at least one ICAO location.", true);
    const check = L.validateRoutes((function () { const obj = {}; obj[flight] = codes; return obj; })(), WATCH);
    if (!check.ok) return showMsg(msg, check.error, true);
    if (state.editingRoute && state.editingRoute !== flight) {
      delete state.routes[state.editingRoute];
      if (!state.deletedRoutes.includes(state.editingRoute)) state.deletedRoutes.push(state.editingRoute);
    }
    state.deletedRoutes = state.deletedRoutes.filter(function (code) { return code !== flight; });
    state.routes[flight] = check.routes[flight];
    persistRoutes();
    cancelEditRoute();
    renderRoutes();
    if (state.flight.query) renderFlight();
    showMsg(msg, "Saved route " + flight + ".", false);
  }

  function downloadJson(filename, payload) {
    const blob = new Blob([JSON.stringify(payload, null, 1) + "\n"], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
  }

  // ---- Keywords -----------------------------------------------------------

  function persistKeywords() {
    storeSet(STORE_KEYWORDS, JSON.stringify(state.keywords));
  }

  function renderKeywords() {
    const list = $("keyword-list");
    list.textContent = "";
    if (!state.keywords.length) {
      list.appendChild(el("div", "empty", "No keywords yet. Add one above."));
      return;
    }
    state.keywords.forEach(function (word) {
      const chip = el("span", "chip");
      chip.appendChild(el("span", null, word));
      const remove = el("button", null, "×");
      remove.type = "button";
      remove.setAttribute("aria-label", "Remove keyword " + word);
      remove.addEventListener("click", function () {
        state.keywords = state.keywords.filter(function (w) { return w !== word; });
        persistKeywords();
        renderKeywords();
        renderFlight();
        renderAll();
        renderAlerts();
      });
      chip.appendChild(remove);
      list.appendChild(chip);
    });
  }

  function handleKeywordSubmit(event) {
    event.preventDefault();
    const input = $("keyword-input");
    const added = L.parseKeywordInput(input.value);
    const msg = $("keyword-msg");
    if (!added.length) return showMsg(msg, "Enter a keyword.", true);
    let count = 0;
    added.forEach(function (word) {
      if (!state.keywords.includes(word)) { state.keywords.push(word); count += 1; }
    });
    persistKeywords();
    input.value = "";
    renderKeywords();
    renderFlight();
    renderAll();
    renderAlerts();
    showMsg(msg, count ? "Added " + count + " keyword(s)." : "Keyword already exists.", false);
  }

  // ---- Alerts -------------------------------------------------------------

  function renderAlerts() {
    const list = $("alerts-list");
    list.textContent = "";
    const filtered = L.filterAlerts(EVENTS, Date.now(), state.alertWindow);
    $("alerts-note").textContent = "Changes are detected by comparing each refresh with the previous one. History: " +
      (META.retentionHours || 72) + " h. Showing " + filtered.length + " event(s).";
    if (!filtered.length) {
      list.appendChild(el("div", "empty", "No alerts in the last " + state.alertWindow + " hours."));
      return;
    }
    filtered.forEach(function (event) {
      const notam = event.notam || {};
      const isAdded = event.kind === "added";
      const matched = isAdded ? L.eventMatchesKeywords(event, state.keywords) : [];
      const card = el("div", "alert-event kind-" + (isAdded ? "added" : "removed"));
      const head = el("div", "alert-head");
      head.appendChild(el("span", "alert-kind", L.alertLabel(event)));
      head.appendChild(el("span", "alert-time", L.formatUtc(event.runAt) + " (" + L.formatHkt(event.runAt) + ")"));
      head.appendChild(el("span", "num", notam.number || notam.id || ""));
      head.appendChild(el("span", "loc", ((notam.queryLocations && notam.queryLocations[0]) || notam.icaoLocation || notam.location || "")));
      const kindLabel = [notam.type, notam.classification].filter(Boolean).join(" · ");
      if (kindLabel) head.appendChild(el("span", "pill small", kindLabel));
      card.appendChild(head);
      const textNode = el("div", "alert-text");
      textNode.innerHTML = L.highlightHtml(notam.text || "", matched.length ? state.keywords : []);
      card.appendChild(textNode);
      if (matched.length) {
        const kwWrap = el("div", "alert-kw");
        matched.forEach(function (word) { kwWrap.appendChild(el("span", "kw-badge", "Keyword: " + word)); });
        card.appendChild(kwWrap);
      }
      list.appendChild(card);
    });
  }

  function updateBadge() {
    const badge = $("alerts-badge");
    const count = L.countUnseen(EVENTS, state.lastSeen);
    if (count > 0) {
      badge.hidden = false;
      badge.textContent = count > 99 ? "99+" : String(count);
    } else {
      badge.hidden = true;
      badge.textContent = "";
    }
  }

  function markAlertsSeen() {
    if (ALERTS.updatedAt) {
      state.lastSeen = ALERTS.updatedAt;
      storeSet(STORE_SEEN, state.lastSeen);
    }
    updateBadge();
  }

  // ---- Tabs ---------------------------------------------------------------

  function switchTab(name) {
    state.tab = name;
    document.querySelectorAll(".tab").forEach(function (btn) {
      const active = btn.dataset.tab === name;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
    });
    document.querySelectorAll(".panel").forEach(function (panel) {
      const active = panel.id === "panel-" + name;
      panel.classList.toggle("active", active);
      panel.hidden = !active;
    });
    if (name === "alerts") { renderAlerts(); markAlertsSeen(); }
    if (name === "all") renderAll();
    if (name === "flight") renderFlight();
    if (name === "routes") renderRoutes();
    if (name === "keywords") renderKeywords();
  }

  // ---- Wiring -------------------------------------------------------------

  function bindEvents() {
    document.querySelectorAll(".tab").forEach(function (btn) {
      btn.addEventListener("click", function () { switchTab(btn.dataset.tab); });
    });

    $("flight-form").addEventListener("submit", function (event) {
      event.preventDefault();
      state.flight.query = L.normalizeFlight($("flight-input").value);
      renderFlight();
      try { window.history.replaceState(null, "", state.flight.query ? "#flight=" + encodeURIComponent(state.flight.query) : "#"); } catch (err) { /* file:// */ }
    });
    $("flight-text").addEventListener("input", function (e) { state.flight.text = e.target.value; renderFlight(); });
    $("flight-lookahead").addEventListener("change", function (e) { state.flight.lookahead = e.target.value; renderFlight(); });
    $("flight-keyword-only").addEventListener("change", function (e) { state.flight.keywordOnly = e.target.checked; renderFlight(); });

    $("all-location").addEventListener("change", function (e) { state.all.location = e.target.value; renderAll(); });
    $("all-classification").addEventListener("change", function (e) { state.all.classification = e.target.value; renderAll(); });
    $("all-lookahead").addEventListener("change", function (e) { state.all.lookahead = e.target.value; renderAll(); });
    $("all-text").addEventListener("input", function (e) { state.all.text = e.target.value; renderAll(); });
    $("all-keyword-only").addEventListener("change", function (e) { state.all.keywordOnly = e.target.checked; renderAll(); });
    $("all-reset").addEventListener("click", function () {
      state.all = { location: "", classification: "", lookahead: "all", text: "", keywordOnly: false };
      $("all-location").value = ""; $("all-classification").value = ""; $("all-lookahead").value = "all";
      $("all-text").value = ""; $("all-keyword-only").checked = false;
      renderAll();
    });

    $("route-form").addEventListener("submit", handleRouteSubmit);
    $("route-cancel").addEventListener("click", cancelEditRoute);
    $("routes-export").addEventListener("click", function () { downloadJson("notam-routes.json", state.routes); });
    $("routes-import-btn").addEventListener("click", function () { $("routes-import").click(); });
    $("routes-import").addEventListener("change", function (e) {
      const file = e.target.files && e.target.files[0];
      const msg = $("route-msg");
      if (!file) return;
      file.text().then(function (text) {
        let parsed;
        try { parsed = JSON.parse(text); } catch (err) { return showMsg(msg, "Import failed: not valid JSON.", true); }
        const check = L.validateRoutes(parsed, WATCH);
        if (!check.ok) return showMsg(msg, "Import failed: " + check.error, true);
        state.routes = check.routes;
        // Import replaces the visible table: seed flights absent from the file are tombstoned.
        const seedFlights = Object.keys(L.normalizeRoutesObject(META.routes || {}));
        state.deletedRoutes = seedFlights.filter(function (code) {
          return !Object.prototype.hasOwnProperty.call(check.routes, code);
        });
        persistRoutes();
        cancelEditRoute();
        renderRoutes();
        if (state.flight.query) renderFlight();
        showMsg(msg, "Imported " + Object.keys(check.routes).length + " route(s).", false);
      }).catch(function () { showMsg(msg, "Import failed: could not read file.", true); })
        .finally(function () { e.target.value = ""; });
    });
    $("routes-reset").addEventListener("click", function () {
      storeRemove(STORE_ROUTES);
      storeRemove(STORE_ROUTES_DELETED);
      state.deletedRoutes = [];
      state.routes = L.mergeRoutes(META.routes || {}, null, null);
      cancelEditRoute();
      renderRoutes();
      if (state.flight.query) renderFlight();
      showMsg($("route-msg"), "Routes reset to repo seed.", false);
    });

    $("keyword-form").addEventListener("submit", handleKeywordSubmit);
    $("keywords-export").addEventListener("click", function () { downloadJson("notam-keywords.json", { keywords: state.keywords }); });
    $("keywords-import-btn").addEventListener("click", function () { $("keywords-import").click(); });
    $("keywords-import").addEventListener("change", function (e) {
      const file = e.target.files && e.target.files[0];
      const msg = $("keyword-msg");
      if (!file) return;
      file.text().then(function (text) {
        let parsed;
        try { parsed = JSON.parse(text); } catch (err) { return showMsg(msg, "Import failed: not valid JSON.", true); }
        const check = L.validateKeywords(parsed);
        if (!check.ok) return showMsg(msg, "Import failed: " + check.error, true);
        state.keywords = check.keywords;
        persistKeywords();
        renderKeywords(); renderFlight(); renderAll(); renderAlerts();
        showMsg(msg, "Imported " + check.keywords.length + " keyword(s).", false);
      }).catch(function () { showMsg(msg, "Import failed: could not read file.", true); })
        .finally(function () { e.target.value = ""; });
    });
    $("keywords-reset").addEventListener("click", function () {
      storeRemove(STORE_KEYWORDS);
      state.keywords = L.validateKeywords({ keywords: META.keywords || [] }).keywords;
      renderKeywords(); renderFlight(); renderAll(); renderAlerts();
      showMsg($("keyword-msg"), "Keywords reset to defaults.", false);
    });

    $("alerts-window").addEventListener("change", function (e) { state.alertWindow = Number(e.target.value); renderAlerts(); });
  }

  function populateDatalist() {
    const datalist = $("watch-list");
    WATCH.forEach(function (code) {
      const option = document.createElement("option");
      option.value = code;
      option.label = (LOCATION_TYPE[code] || "airport");
      datalist.appendChild(option);
    });
  }

  function applyHash() {
    const hash = String(window.location.hash || "").replace(/^#/, "");
    if (!hash) return;
    const params = new URLSearchParams(hash);
    const flight = params.get("flight");
    if (flight) {
      state.flight.query = L.normalizeFlight(flight);
      $("flight-input").value = state.flight.query;
    }
    const keyword = params.get("keyword");
    if (keyword && !state.keywords.includes(keyword)) {
      state.keywords.push(keyword);
      persistKeywords();
    }
    const tab = params.get("tab");
    if (tab && TABS.includes(tab)) window.setTimeout(function () { switchTab(tab); }, 0);
  }

  function init() {
    state.deletedRoutes = loadDeletedRoutes();
    state.routes = loadRoutes();
    state.keywords = loadKeywords();
    state.lastSeen = storeGet(STORE_SEEN);
    const windowSelect = $("alerts-window");
    if (windowSelect.querySelector('option[value="' + state.alertWindow + '"]')) windowSelect.value = String(state.alertWindow);
    $("flight-lookahead").value = state.flight.lookahead;

    renderHeader();
    populateAllControls();
    populateDatalist();
    bindEvents();
    renderAlerts();
    renderKeywords();
    renderRoutes();
    renderAll();
    updateBadge();
    applyHash();
    renderFlight();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
