"use strict";

// The page runs in one of two modes:
//  - "server": served by the FastAPI app, talks to /api/...
//  - "static": published on GitHub Pages; reads data/deals.json and data/status.json,
//    written by the daily GitHub Action. Refresh and source changes happen on GitHub.
const MODE = (document.querySelector('meta[name="app-mode"]') || {}).content || "server";
const STATIC = MODE === "static";

const state = {
  direction: "FDI,ODI,Unclear",
  q: "",
  source: "",
  rm: "",
  stateName: "",
  days: "30",
  lastFinishedRunId: null,
  running: false,
};

const $ = (sel) => document.querySelector(sel);
const el = (tag, props = {}, ...children) => {
  const node = document.createElement(tag);
  Object.assign(node, props);
  for (const child of children) node.append(child);
  return node;
};

async function fetchJson(path, options = {}) {
  const res = await fetch(path, { headers: { "Content-Type": "application/json" }, ...options });
  if (!res.ok) {
    let detail = res.statusText;
    try { detail = (await res.json()).detail || detail; } catch (_) { /* not JSON */ }
    throw new Error(detail);
  }
  return res.status === 204 ? null : res.json();
}

// ------------------------------------------------------------ data backends

const NO_LOCATION = "No location";
const UNASSIGNED = "Unassigned";

function filterDeals(deals, { direction, q, source, days, rm, stateName }) {
  const directions = direction ? direction.split(",") : null;
  const needle = q ? q.toLowerCase() : "";
  const since = days ? Date.now() - Number(days) * 86400000 : null;
  return deals.filter((d) => {
    if (directions && !directions.includes(d.direction)) return false;
    if (source && d.source_name !== source) return false;
    if (rm && !(d.rm_labels || []).some((n) => n.toLowerCase() === rm.toLowerCase())) return false;
    if (stateName === NO_LOCATION && d.state) return false;
    if (stateName && stateName !== NO_LOCATION && d.state !== stateName) return false;
    if (since && new Date(d.published_at || d.fetched_at).getTime() < since) return false;
    if (needle) {
      const text = [d.title, d.summary, ...(d.entities || []).map((e) => e.name)].join(" ").toLowerCase();
      if (!text.includes(needle)) return false;
    }
    return true;
  });
}

function computeStats(deals) {
  const byDirection = {};
  for (const d of deals) {
    const entry = byDirection[d.direction] || (byDirection[d.direction] = { count: 0, usd_m: 0 });
    entry.count += 1;
    entry.usd_m += d.amount_usd_m || 0;
  }
  const values = Object.values(byDirection);
  return {
    total: deals.length,
    total_usd_m: values.reduce((sum, v) => sum + v.usd_m, 0),
    by_direction: byDirection,
  };
}

const serverBackend = {
  readOnly: false,
  async deals() { return fetchJson(`/api/deals?${serverQuery()}`); },
  async stats() { return fetchJson(`/api/stats?${state.days ? `days=${state.days}` : ""}`); },
  async status() { return fetchJson("/api/status"); },
  async sources() { return fetchJson("/api/sources"); },
  async rmMapping() { return fetchJson(`/api/rm-mapping?${state.days ? `days=${state.days}` : ""}`); },
  sourceKey: (s) => String(s.id),
  csvLink: () => ({ href: `/api/deals.csv?${serverQuery()}` }),
};

function serverQuery() {
  const params = new URLSearchParams();
  if (state.direction) params.set("direction", state.direction);
  if (state.q) params.set("q", state.q);
  if (state.source) params.set("source_id", state.source);
  if (state.rm) params.set("rm", state.rm);
  if (state.stateName) params.set("state", state.stateName);
  if (state.days) params.set("days", state.days);
  return params.toString();
}

const staticBackend = {
  readOnly: true,
  cache: { deals: [], status: null, loadedAt: 0 },
  async load(force = false) {
    if (!force && this.cache.status && Date.now() - this.cache.loadedAt < 60000) return;
    const bust = `?t=${Date.now()}`;
    const [deals, status] = await Promise.all([
      fetchJson(`data/deals.json${bust}`),
      fetchJson(`data/status.json${bust}`),
    ]);
    this.cache = { deals, status, loadedAt: Date.now() };
  },
  async deals() { await this.load(); return filterDeals(this.cache.deals, state); },
  async stats() { await this.load(); return computeStats(filterDeals(this.cache.deals, { days: state.days })); },
  async status() {
    await this.load(true);
    const s = this.cache.status;
    return { running: false, last_finished_run: s.last_run, static: s };
  },
  async sources() { await this.load(); return this.cache.status.sources || []; },
  async rmMapping() {
    await this.load();
    const mapping = this.cache.status.rm_mapping || { states: {}, rms: [] };
    return { ...mapping, counts: countByRm(filterDeals(this.cache.deals, { days: state.days })) };
  },
  sourceKey: (s) => s.name,
  csvLink() {
    const rows = filterDeals(this.cache.deals, state);
    return { href: URL.createObjectURL(new Blob([toCsv(rows)], { type: "text/csv" })), download: "fdi-odi-deals.csv" };
  },
};

const backend = STATIC ? staticBackend : serverBackend;

function countByRm(deals) {
  const counts = {};
  for (const d of deals) {
    for (const label of d.rm_labels || [NO_LOCATION]) {
      const c = counts[label] || (counts[label] = { total: 0, FDI: 0, ODI: 0 });
      c.total += 1;
      if (d.direction === "FDI" || d.direction === "ODI") c[d.direction] += 1;
    }
  }
  return counts;
}

function toCsv(deals) {
  const names = (list) => list.map((e) => `${e.name} (${e.role}${e.country ? ", " + e.country : ""})`).join("; ");
  const header = ["Published", "Direction", "Deal type", "Title", "Indian entities", "Foreign entities",
    "Other entities", "Amount (as reported)", "Amount USD mn", "Amount INR crore", "State / UT", "City", "RM",
    "Summary", "Source", "URL"];
  const rows = deals.map((d) => [d.published_at || d.fetched_at, d.direction, d.deal_type, d.title,
    names(d.indian_entities), names(d.foreign_entities), names(d.other_entities), d.amount_text,
    d.amount_usd_m ?? "", d.amount_inr_cr ?? "", d.state || "", d.city || "", (d.rm_labels || []).join(", "),
    d.summary, d.source_name, d.url]);
  const cell = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
  return [header, ...rows].map((r) => r.map(cell).join(",")).join("\r\n");
}

// ------------------------------------------------------------ formatting

const inrFormat = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 1 });

function fmtUsd(m) {
  if (m == null) return "";
  if (m >= 1000) return `$${(m / 1000).toFixed(m >= 10000 ? 0 : 2)} bn`;
  if (m >= 1) return `$${m.toFixed(m >= 100 ? 0 : 1)} mn`;
  return `$${(m * 1000).toFixed(0)}k`;
}

function fmtInr(cr) {
  if (cr == null) return "";
  if (cr >= 1) return `₹${inrFormat.format(cr)} crore`;
  return `₹${inrFormat.format(cr * 100)} lakh`;
}

function fmtDate(iso, withTime = false) {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const opts = { day: "numeric", month: "short", year: "numeric" };
  if (withTime) Object.assign(opts, { hour: "2-digit", minute: "2-digit" });
  return d.toLocaleString("en-IN", opts);
}

function safeUrl(url) {
  try {
    const u = new URL(url, location.href);
    return u.protocol === "http:" || u.protocol === "https:" ? u.href : null;
  } catch (_) {
    return null;
  }
}

// ------------------------------------------------------------ deals

function chip(entity, showCountry) {
  const role = entity.role && entity.role !== "other" ? entity.role : "";
  const extra = [role, showCountry && entity.country && entity.country !== "India" ? entity.country : ""]
    .filter(Boolean).join(", ");
  const node = el("span", { className: "chip" }, entity.name);
  if (extra) node.append(" ", el("small", { textContent: `· ${extra}` }));
  return node;
}

function renderDeal(deal) {
  const node = $("#dealTpl").content.firstElementChild.cloneNode(true);
  const url = safeUrl(deal.url);

  const thumb = node.querySelector(".thumb");
  const img = node.querySelector("img");
  const imageSrc = !STATIC && deal.snapshot_path
    ? `/snapshots/${encodeURIComponent(deal.snapshot_path)}`
    : safeUrl(deal.image_url);
  if (url) thumb.href = url;
  if (imageSrc) {
    img.src = imageSrc;
    img.referrerPolicy = "no-referrer";
    img.onerror = () => { img.remove(); thumb.classList.add("empty"); thumb.textContent = "No preview"; };
  } else {
    img.remove();
    thumb.classList.add("empty");
    thumb.textContent = "No preview";
  }

  const badge = node.querySelector(".badge");
  badge.textContent = deal.direction;
  badge.classList.add(deal.direction);
  node.querySelector(".type").textContent = deal.deal_type && deal.deal_type !== "other" ? deal.deal_type : "";
  node.querySelector(".source").textContent = deal.source_name;
  const time = node.querySelector("time");
  time.textContent = fmtDate(deal.published_at || deal.fetched_at);
  time.dateTime = deal.published_at || deal.fetched_at || "";

  const title = node.querySelector(".title");
  title.textContent = deal.title;
  if (url) title.href = url;
  node.querySelector(".summary").textContent = deal.summary || "";

  const loc = node.querySelector(".loc");
  const rmTag = node.querySelector(".rm");
  if (deal.state) {
    loc.textContent = deal.city && deal.city !== deal.state ? `${deal.city}, ${deal.state}` : deal.state;
    const rms = deal.rms || [];
    rmTag.textContent = rms.length ? `RM: ${rms.join(", ")}` : "RM: Unassigned";
    if (!rms.length) rmTag.classList.add("unassigned");
  } else {
    loc.textContent = "Location not found";
    loc.classList.add("unknown");
  }

  const groups = [
    [".party.india", deal.indian_entities || [], false],
    [".party.foreign", deal.foreign_entities || [], true],
    [".party.other", deal.other_entities || [], true],
  ];
  for (const [selector, list, showCountry] of groups) {
    const row = node.querySelector(selector);
    if (!list.length) { row.hidden = true; continue; }
    row.querySelector(".chips").append(...list.map((e) => chip(e, showCountry)));
  }

  const amount = node.querySelector(".amount");
  if (deal.amount_usd_m != null) {
    amount.querySelector(".usd").textContent = fmtUsd(deal.amount_usd_m);
    amount.querySelector(".inr").textContent = fmtInr(deal.amount_inr_cr);
    amount.querySelector(".reported").textContent = deal.amount_text ? `Reported: ${deal.amount_text}` : "";
  } else {
    amount.classList.add("none");
    amount.querySelector(".usd").textContent = "Amount not disclosed";
  }
  return node;
}

async function loadDeals() {
  const container = $("#deals");
  const deals = await backend.deals();
  container.replaceChildren();
  updateExportLink();
  if (!deals.length) {
    container.append(el("div", { className: "empty-state" },
      state.running ? "Scanning sources… new deals will appear here." :
        "No deals match these filters yet. Try “All”, a longer period, or refresh."));
    return;
  }
  container.append(...deals.map(renderDeal));
}

function updateExportLink() {
  const link = $("#exportBtn");
  const { href, download } = backend.csvLink();
  if (link.href.startsWith("blob:")) URL.revokeObjectURL(link.href);
  link.href = href;
  if (download) link.download = download; else link.removeAttribute("download");
}

async function loadStats() {
  const s = await backend.stats();
  const by = s.by_direction;
  const tile = (label, value, sub) => el("div", { className: "stat" },
    el("div", { className: "label", textContent: label }),
    el("div", { className: "value", textContent: value }),
    el("div", { className: "sub", textContent: sub }));
  const count = (d) => (by[d] ? by[d].count : 0);
  const usd = (d) => (by[d] ? by[d].usd_m : 0);
  const period = state.days ? `last ${state.days} days` : "all time";
  $("#stats").replaceChildren(
    tile("FDI deals (inbound)", count("FDI"), `${fmtUsd(usd("FDI")) || "$0"} disclosed · ${period}`),
    tile("ODI deals (outbound)", count("ODI"), `${fmtUsd(usd("ODI")) || "$0"} disclosed · ${period}`),
    tile("Direction unclear", count("Unclear"), "investment news to review"),
    tile("All deals tracked", s.total, `${fmtUsd(s.total_usd_m) || "$0"} disclosed in total`),
  );
}

async function refreshView() {
  await Promise.all([loadDeals(), loadStats()]);
}

// ------------------------------------------------------------ status & refresh

// Each item is a string or [label, boldValue]; items are joined with " · ".
function setStatus(items) {
  const box = $("#status");
  box.replaceChildren();
  items.forEach((item, i) => {
    if (i) box.append(" · ");
    if (Array.isArray(item)) box.append(item[0], el("strong", { textContent: item[1] }));
    else box.append(item);
  });
}

async function pollStatus() {
  let status;
  try {
    status = await backend.status();
  } catch (err) {
    setStatus([`Could not load data: ${err.message}`]);
    return setTimeout(pollStatus, 30000);
  }
  state.running = status.running;
  const btn = $("#refreshBtn");
  const finished = status.last_finished_run;
  const items = [];

  if (STATIC) {
    const s = status.static;
    items.push(finished
      ? ["Last updated ", `${fmtDate(finished.finished_at, true)} (${s.new_deals || 0} new)`]
      : "Not scanned yet");
    items.push(`Updates ${s.schedule}`);
    btn.dataset.href = s.workflow_url || "";
    $("#editSourcesLink").href = s.edit_sources_url || s.repo_url || "#";
    if (s.edit_rm_mapping_url) {
      $("#editRmLink").href = s.edit_rm_mapping_url;
      $("#editRmLink").hidden = false;
      $("#rmMappingHint").textContent = "The mapping is kept in the file rm_mapping.json in the GitHub repository. "
        + "Edit it and click Commit changes; the dashboard updates a few minutes later.";
    }
  } else {
    btn.classList.toggle("busy", status.running);
    btn.disabled = status.running;
    btn.querySelector(".label").textContent = status.running ? "Scanning…" : "Refresh now";
    if (status.running) items.push(["", "Scanning sources now…"]);
    if (finished) items.push(["Last updated ", `${fmtDate(finished.finished_at, true)} (${finished.new_deals} new)`]);
    else if (!status.running) items.push("Not scanned yet");
    if (status.next_scheduled_run) items.push(`Next auto-refresh ${fmtDate(status.next_scheduled_run, true)}`);
  }
  setStatus(items);

  const finishedId = finished ? `${finished.id}-${finished.finished_at}` : null;
  if (finishedId !== state.lastFinishedRunId) {
    state.lastFinishedRunId = finishedId;
    await Promise.all([refreshView(), loadSources(), loadRmMapping()]);
  }
  setTimeout(pollStatus, STATIC ? 300000 : status.running ? 4000 : 60000);
}

async function triggerRefresh(sourceId) {
  if (STATIC) {
    const href = $("#refreshBtn").dataset.href;
    if (href) window.open(href, "_blank", "noopener");
    return;
  }
  const body = sourceId ? JSON.stringify({ source_id: sourceId }) : "{}";
  const res = await fetchJson("/api/refresh", { method: "POST", body });
  if (!res.started) alert(res.message);
  state.running = true;
  $("#refreshBtn").classList.add("busy");
  $("#refreshBtn").disabled = true;
  setTimeout(pollStatus, 1500);
}

// ------------------------------------------------------------ sources

async function loadSources() {
  const sources = await backend.sources();
  const select = $("#sourceFilter");
  const current = select.value;
  select.replaceChildren(el("option", { value: "", textContent: "All sources" }),
    ...sources.map((s) => el("option", { value: backend.sourceKey(s), textContent: s.name })));
  select.value = current;

  const body = $("#sourcesBody");
  body.replaceChildren(...sources.map((s) => {
    let onCell;
    const actions = el("td", { className: "actions" });
    if (backend.readOnly) {
      onCell = el("td", { textContent: s.enabled ? "On" : "Paused" });
    } else {
      const toggle = el("input", { type: "checkbox", checked: !!s.enabled, title: "Include in scans" });
      toggle.addEventListener("change", () =>
        fetchJson(`/api/sources/${s.id}`, { method: "PATCH", body: JSON.stringify({ enabled: toggle.checked }) }));
      onCell = el("td", {}, toggle);

      const scan = el("button", { className: "btn", type: "button", textContent: "Scan now" });
      scan.addEventListener("click", () => triggerRefresh(s.id));
      const remove = el("button", { className: "btn", type: "button", textContent: "Remove" });
      remove.addEventListener("click", async () => {
        if (!confirm(`Remove ${s.name}? Deals already found are kept.`)) return;
        await fetchJson(`/api/sources/${s.id}`, { method: "DELETE" });
        loadSources();
      });
      actions.append(scan, " ", remove);
    }

    const result = el("td", { className: "result", textContent: s.last_status || "Not scanned yet" });
    if ((s.last_status || "").startsWith("error")) result.classList.add("error");
    const type = STATIC ? s.category : (s.is_default ? `Built-in · ${s.category}` : "Added by you");
    return el("tr", {},
      onCell,
      el("td", { className: "url" },
        el("div", { className: "src-name", textContent: s.name }),
        el("div", { className: "src-url", textContent: s.url })),
      el("td", { textContent: type }),
      el("td", { textContent: fmtDate(s.last_scanned_at, true) || "—" }),
      result,
      actions);
  }));
}

// ------------------------------------------------------------ RMs

function fillSelect(select, firstLabel, options) {
  const current = select.value;
  select.replaceChildren(el("option", { value: "", textContent: firstLabel }),
    ...options.map(([value, label]) => el("option", { value, textContent: label })));
  select.value = options.some(([value]) => value === current) ? current : "";
}

function showRmDeals(name) {
  state.rm = name;
  $("#rmFilter").value = name;
  document.querySelector('.tab[data-tab="deals"]').click();
  loadDeals();
}

async function loadRmMapping() {
  const data = await backend.rmMapping();
  const states = data.states || {};
  const counts = data.counts || {};
  const rms = data.rms || [];

  fillSelect($("#rmFilter"), "All RMs",
    [...rms.map((n) => [n, n]), [UNASSIGNED, "Unassigned states"], [NO_LOCATION, "No location found"]]);
  fillSelect($("#stateFilter"), "All states",
    [...Object.keys(states).sort().map((s) => [s, s]), [NO_LOCATION, "No location found"]]);

  const card = (name, label, special) => {
    const c = counts[name] || { total: 0, FDI: 0, ODI: 0 };
    const node = el("button", { type: "button", className: `rm-card${special ? " special" : ""}` },
      el("div", { className: "name", textContent: label }),
      el("div", { className: "count", textContent: c.total }),
      el("div", { className: "sub", textContent: `${c.FDI} FDI · ${c.ODI} ODI` }));
    node.addEventListener("click", () => showRmDeals(name));
    return node;
  };
  $("#rmCards").replaceChildren(...rms.map((n) => card(n, n, false)),
    card(UNASSIGNED, "Unassigned states", true), card(NO_LOCATION, "No location found", true));

  const stateCounts = {};
  if (STATIC) {
    for (const d of filterDeals(staticBackend.cache.deals, { days: state.days })) {
      stateCounts[d.state || NO_LOCATION] = (stateCounts[d.state || NO_LOCATION] || 0) + 1;
    }
  }
  $("#rmTableBody").replaceChildren(...Object.entries(states).map(([stateName, names]) => {
    const rmCell = el("td", { textContent: names.length ? names.join(", ") : UNASSIGNED });
    if (!names.length) rmCell.classList.add("unassigned");
    const link = el("button", { type: "button", className: "btn", textContent: STATIC ? String(stateCounts[stateName] || 0) : "View" });
    link.addEventListener("click", () => {
      state.stateName = stateName;
      $("#stateFilter").value = stateName;
      document.querySelector('.tab[data-tab="deals"]').click();
      loadDeals();
    });
    return el("tr", {}, el("td", { textContent: stateName }), rmCell, el("td", {}, link));
  }));
}

async function addSource(event) {
  event.preventDefault();
  const msg = $("#sourceMsg");
  msg.className = "form-msg";
  msg.textContent = "Adding…";
  try {
    const source = await fetchJson("/api/sources", {
      method: "POST",
      body: JSON.stringify({ url: $("#sourceUrl").value, name: $("#sourceName").value }),
    });
    msg.textContent = `Added ${source.name}. Scanning it now; results appear in the table and the Deals tab.`;
    $("#addSource").reset();
    await loadSources();
    setTimeout(pollStatus, 1500);
  } catch (err) {
    msg.className = "form-msg error";
    msg.textContent = err.message;
  }
}

// ------------------------------------------------------------ wiring

function debounce(fn, ms) {
  let t;
  return (...args) => { clearTimeout(t); t = setTimeout(() => fn(...args), ms); };
}

function init() {
  if (STATIC) {
    $("#addSource").hidden = true;
    $("#githubSources").hidden = false;
    const btn = $("#refreshBtn");
    btn.querySelector(".label").textContent = "Refresh on GitHub";
    btn.title = "Opens the scan on GitHub: click “Run workflow” there. New deals appear here a few minutes later.";
  }

  document.querySelectorAll(".tab").forEach((tab) => tab.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach((t) => {
      t.classList.toggle("active", t === tab);
      t.setAttribute("aria-selected", t === tab);
    });
    document.querySelectorAll(".tab-panel").forEach((p) => { p.hidden = p.id !== `tab-${tab.dataset.tab}`; });
  }));

  $("#directionFilter").addEventListener("click", (e) => {
    const btn = e.target.closest("button");
    if (!btn) return;
    $("#directionFilter").querySelectorAll("button").forEach((b) => b.classList.toggle("active", b === btn));
    state.direction = btn.dataset.dir;
    loadDeals();
  });
  $("#search").addEventListener("input", debounce((e) => { state.q = e.target.value.trim(); loadDeals(); }, 300));
  $("#sourceFilter").addEventListener("change", (e) => { state.source = e.target.value; loadDeals(); });
  $("#daysFilter").addEventListener("change", (e) => { state.days = e.target.value; refreshView(); loadRmMapping(); });
  $("#rmFilter").addEventListener("change", (e) => { state.rm = e.target.value; loadDeals(); });
  $("#stateFilter").addEventListener("change", (e) => { state.stateName = e.target.value; loadDeals(); });
  $("#refreshBtn").addEventListener("click", () => triggerRefresh());
  $("#addSource").addEventListener("submit", addSource);

  pollStatus();
}

init();
