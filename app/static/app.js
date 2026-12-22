"use strict";

const state = {
  direction: "FDI,ODI,Unclear",
  q: "",
  sourceId: "",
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

async function api(path, options = {}) {
  const res = await fetch(path, { headers: { "Content-Type": "application/json" }, ...options });
  if (!res.ok) {
    let detail = res.statusText;
    try { detail = (await res.json()).detail || detail; } catch (_) { /* not JSON */ }
    throw new Error(detail);
  }
  return res.status === 204 ? null : res.json();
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

function queryString(extra = {}) {
  const params = new URLSearchParams();
  if (state.direction) params.set("direction", state.direction);
  if (state.q) params.set("q", state.q);
  if (state.sourceId) params.set("source_id", state.sourceId);
  if (state.days) params.set("days", state.days);
  for (const [k, v] of Object.entries(extra)) params.set(k, v);
  return params.toString();
}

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
  const imageSrc = deal.snapshot_path ? `/snapshots/${encodeURIComponent(deal.snapshot_path)}` : safeUrl(deal.image_url);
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

  const groups = [
    [".party.india", deal.indian_entities, false],
    [".party.foreign", deal.foreign_entities, true],
    [".party.other", deal.other_entities, true],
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
  const deals = await api(`/api/deals?${queryString()}`);
  container.replaceChildren();
  if (!deals.length) {
    container.append(el("div", { className: "empty-state" },
      state.running ? "Scanning sources… new deals will appear here." :
        "No deals match these filters yet. Try “All”, a longer period, or press Refresh now."));
    return;
  }
  container.append(...deals.map(renderDeal));
  $("#exportBtn").href = `/api/deals.csv?${queryString()}`;
}

async function loadStats() {
  const s = await api(`/api/stats?${state.days ? `days=${state.days}` : ""}`);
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

async function pollStatus() {
  let status;
  try {
    status = await api("/api/status");
  } catch (err) {
    $("#status").textContent = `Server unreachable: ${err.message}`;
    return setTimeout(pollStatus, 15000);
  }
  state.running = status.running;
  const btn = $("#refreshBtn");
  btn.classList.toggle("busy", status.running);
  btn.disabled = status.running;
  btn.querySelector(".label").textContent = status.running ? "Scanning…" : "Refresh now";

  const finished = status.last_finished_run;
  const parts = [];
  if (status.running) parts.push("<strong>Scanning sources now…</strong>");
  if (finished) {
    parts.push(`Last updated <strong>${fmtDate(finished.finished_at, true)}</strong> (${finished.new_deals} new)`);
  } else if (!status.running) {
    parts.push("Not scanned yet");
  }
  if (status.next_scheduled_run) parts.push(`Next auto-refresh ${fmtDate(status.next_scheduled_run, true)}`);
  // Values are dates and numbers formatted above, not page content.
  $("#status").innerHTML = parts.join(" · ");

  const finishedId = finished ? finished.id : null;
  if (finishedId !== state.lastFinishedRunId) {
    state.lastFinishedRunId = finishedId;
    await Promise.all([refreshView(), loadSources()]);
  }
  setTimeout(pollStatus, status.running ? 4000 : 60000);
}

async function triggerRefresh(sourceId) {
  const body = sourceId ? JSON.stringify({ source_id: sourceId }) : "{}";
  const res = await api("/api/refresh", { method: "POST", body });
  if (!res.started) alert(res.message);
  state.running = true;
  $("#refreshBtn").classList.add("busy");
  $("#refreshBtn").disabled = true;
  setTimeout(pollStatus, 1500);
}

// ------------------------------------------------------------ sources

async function loadSources() {
  const sources = await api("/api/sources");
  const select = $("#sourceFilter");
  const current = select.value;
  select.replaceChildren(el("option", { value: "", textContent: "All sources" }),
    ...sources.map((s) => el("option", { value: String(s.id), textContent: s.name })));
  select.value = current;

  const body = $("#sourcesBody");
  body.replaceChildren(...sources.map((s) => {
    const toggle = el("input", { type: "checkbox", checked: !!s.enabled, title: "Include in scans" });
    toggle.addEventListener("change", () =>
      api(`/api/sources/${s.id}`, { method: "PATCH", body: JSON.stringify({ enabled: toggle.checked }) }));

    const scan = el("button", { className: "btn", type: "button", textContent: "Scan now" });
    scan.addEventListener("click", () => triggerRefresh(s.id));
    const remove = el("button", { className: "btn", type: "button", textContent: "Remove" });
    remove.addEventListener("click", async () => {
      if (!confirm(`Remove ${s.name}? Deals already found are kept.`)) return;
      await api(`/api/sources/${s.id}`, { method: "DELETE" });
      loadSources();
    });

    const result = el("td", { className: "result", textContent: s.last_status || "Not scanned yet" });
    if ((s.last_status || "").startsWith("error")) result.classList.add("error");
    return el("tr", {},
      el("td", {}, toggle),
      el("td", { className: "url" },
        el("div", { className: "src-name", textContent: s.name }),
        el("div", { className: "src-url", textContent: s.url })),
      el("td", { textContent: s.is_default ? `Built-in · ${s.category}` : "Added by you" }),
      el("td", { textContent: fmtDate(s.last_scanned_at, true) || "—" }),
      result,
      el("td", { className: "actions" }, scan, " ", remove));
  }));
}

async function addSource(event) {
  event.preventDefault();
  const msg = $("#sourceMsg");
  msg.className = "form-msg";
  msg.textContent = "Adding…";
  try {
    const source = await api("/api/sources", {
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
  $("#sourceFilter").addEventListener("change", (e) => { state.sourceId = e.target.value; loadDeals(); });
  $("#daysFilter").addEventListener("change", (e) => { state.days = e.target.value; refreshView(); });
  $("#refreshBtn").addEventListener("click", () => triggerRefresh());
  $("#addSource").addEventListener("submit", addSource);

  pollStatus();
}

init();
