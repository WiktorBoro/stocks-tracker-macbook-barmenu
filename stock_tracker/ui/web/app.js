"use strict";

const TOKEN = window.__ST_TOKEN__;
const $ = (sel) => document.querySelector(sel);

// ---- API ------------------------------------------------------------------
async function api(path, options = {}) {
  const opts = Object.assign({ headers: {} }, options);
  opts.headers["X-ST-Token"] = TOKEN;
  if (opts.body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.method = opts.method || "POST";
    opts.body = JSON.stringify(opts.body);
  }
  const res = await fetch(path, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}

// ---- formatting -----------------------------------------------------------
function formatPrice(p) {
  if (p === null || p === undefined) return "–";
  const m = Math.abs(p);
  if (m >= 1000) return p.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  if (m >= 1) return p.toFixed(2);
  if (m >= 0.01) return p.toFixed(4);
  return p.toFixed(6);
}
function formatPct(c) {
  if (c === null || c === undefined) return "";
  const arrow = c >= 0 ? "▲" : "▼";
  return `${arrow} ${Math.abs(c).toFixed(2)}%`;
}
function debounce(fn, ms) {
  let t;
  return (...args) => { clearTimeout(t); t = setTimeout(() => fn(...args), ms); };
}
// Names and exchanges come from third-party APIs (and, for Investing.com, from
// a scraped page), so never interpolate them into markup unescaped.
function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function setStatus(ok) {
  const dot = $("#status-dot");
  dot.classList.toggle("ok", ok);
  dot.classList.toggle("err", !ok);
}

// ---- add / search ---------------------------------------------------------
let assetType = "stock";

function initTypeToggle() {
  document.querySelectorAll("#type-toggle .seg").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#type-toggle .seg").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      assetType = btn.dataset.type;
      $("#search").placeholder = assetType === "crypto"
        ? "Search e.g. BTC, ETH, SOL…" : "Search e.g. AAPL, Tesla, MSFT…";
      runSearch();
    });
  });
}

const runSearch = debounce(async () => {
  const q = $("#search").value.trim();
  const list = $("#results");
  if (!q) { list.hidden = true; list.innerHTML = ""; return; }
  try {
    const results = await api(`/api/search?q=${encodeURIComponent(q)}&type=${assetType}`);
    renderResults(results);
  } catch (e) {
    setStatus(false);
  }
}, 220);

function renderResults(results) {
  const list = $("#results");
  list.innerHTML = "";
  if (!results.length) {
    list.innerHTML = `<li class="empty">No matches</li>`;
    list.hidden = false;
    return;
  }
  for (const r of results) {
    const li = document.createElement("li");
    const quote = r.quote_currency ? ` / ${esc(r.quote_currency)}` : "";
    li.innerHTML =
      `<span class="sym">${esc(r.symbol)}${quote}</span>` +
      `<span class="name">${esc(r.name || "")}</span>` +
      `<span class="exch">${esc(r.exchange || "")}</span>`;
    li.addEventListener("click", () => addInstrument(r));
    list.appendChild(li);
  }
  list.hidden = false;
}

async function addInstrument(r) {
  $("#add-error").hidden = true;
  try {
    await api("/api/watchlist/add", {
      body: {
        symbol: r.symbol,
        asset_type: r.asset_type || assetType,
        quote_currency: r.quote_currency || undefined,
        name: r.name || undefined,
      },
    });
    $("#search").value = "";
    $("#results").hidden = true;
    $("#results").innerHTML = "";
    await refreshState();
  } catch (e) {
    const err = $("#add-error");
    err.textContent = e.message;
    err.hidden = false;
  }
}

// ---- watchlist ------------------------------------------------------------
// Key of the row whose Investing.com panel is open, if any.
let linkPanelKey = null;
let lastState = null;

function renderWatchlist(state, { force = false } = {}) {
  const ul = $("#watchlist");
  const items = state.watchlist;
  lastState = state;
  renderStockSourceSummary(items);
  renderInvestingCount(items);
  // The open link panel owns a text field the user may be typing into; the
  // 3-second state poll must not rebuild the list underneath them.
  if (linkPanelKey && !force) return;
  $("#watchlist-empty").hidden = items.length > 0;
  ul.innerHTML = "";
  for (const it of items) {
    const li = document.createElement("li");
    li.className = "row";
    const up = (it.change_percent ?? 0) >= 0;
    const badge = it.asset_type === "crypto" ? `<span class="badge">${esc(it.quote_currency)}</span>` : "";
    const PHASE = { closed: "market closed", pre: "pre-market", post: "after-hours" };
    let phase = "";
    if (it.asset_type === "stock" && PHASE[it.market_phase]) {
      let label = PHASE[it.market_phase];
      // In pre/post hours, note when the price is the previous close (source has
      // no extended-hours data) vs a genuine live pre/post-market print.
      if ((it.market_phase === "pre" || it.market_phase === "post") && it.has_quote && !it.is_extended) {
        label += " · at prev close";
      }
      phase = ` <span class="phase">· ${label}</span>`;
    }
    const src = it.source
      ? ` <span class="src src-${esc(it.source)}">${esc(it.source)}</span>` : "";
    const link = it.asset_type === "stock"
      ? `<button class="link-btn ${it.investing ? "on" : ""}" title="Real-time source (Investing.com)">⚡</button>`
      : `<span class="link-btn spacer"></span>`;
    li.innerHTML =
      `<button class="star ${it.is_primary ? "on" : ""}" title="Set as primary">${it.is_primary ? "★" : "☆"}</button>` +
      `<div class="ident"><div class="sym">${esc(it.symbol)}${badge}${src}</div>` +
      `<div class="name">${esc(it.display_name || "")}${phase}</div></div>` +
      `<div class="price">${it.has_quote ? formatPrice(it.price) : "–"}</div>` +
      `<div class="chg ${it.has_quote ? (up ? "up" : "down") : ""}">${it.has_quote ? formatPct(it.change_percent) : ""}</div>` +
      link +
      `<button class="remove" title="Remove">✕</button>`;
    li.querySelector(".star").addEventListener("click", () => setPrimary(it.key));
    li.querySelector(".remove").addEventListener("click", () => removeInstrument(it.key));
    const linkBtn = li.querySelector("button.link-btn");
    if (linkBtn) linkBtn.addEventListener("click", () => toggleLinkPanel(it.key));
    ul.appendChild(li);
    if (linkPanelKey === it.key) ul.appendChild(buildLinkPanel(it));
  }
}

function renderStockSourceSummary(items) {
  const el = $("#stock-source-summary");
  if (!el) return;
  const NAME = { yahoo: "Yahoo", finnhub: "Finnhub", binance: "Binance", investing: "Investing.com" };
  const sources = [...new Set(items.filter((i) => i.asset_type === "stock" && i.source).map((i) => i.source))];
  if (!sources.length) {
    el.textContent = "Live stock data: — (waiting for quotes)";
    el.className = "source-live muted small";
  } else {
    el.textContent = "Live stock data: " + sources.map((s) => NAME[s] || s).join(" + ");
    const accent = sources.includes("investing") ? "src-investing"
      : sources.includes("finnhub") ? "src-finnhub" : "src-yahoo";
    el.className = "source-live " + accent;
  }
}

function renderInvestingCount(items) {
  const el = $("#investing-count");
  if (!el) return;
  const linked = items.filter((i) => i.investing).length;
  el.textContent = linked
    ? `${linked} stock${linked === 1 ? "" : "s"} linked — use the ⚡ button to manage`
    : "No stocks linked yet — use the ⚡ button in the watchlist";
}

// ---- investing.com link panel ---------------------------------------------
function toggleLinkPanel(key) {
  linkPanelKey = linkPanelKey === key ? null : key;
  if (lastState) renderWatchlist(lastState, { force: true });
}

function buildLinkPanel(it) {
  const li = document.createElement("li");
  li.className = "link-row";
  const inv = it.investing;
  const linked = inv
    ? `<div class="linked-chip"><span>⚡</span>` +
      `<span class="who">${esc(inv.name || "Investing pair #" + inv.pair_id)}` +
      `<small>${[inv.exchange, inv.currency, "#" + inv.pair_id].filter(Boolean).map(esc).join(" · ")}</small></span>` +
      `<button class="ghost" data-act="unlink">Unlink</button></div>`
    : `<p class="hint">Search Investing.com for this listing, or paste the URL of its
        instrument page. Pick the right exchange — the same company is listed in
        several places.</p>`;
  li.innerHTML =
    `<h3>Real-time source · Investing.com</h3>` + linked +
    `<input class="inv-search" type="text" autocomplete="off" spellcheck="false"
            placeholder="Search Investing.com — e.g. ${esc(it.display_name || it.symbol)}" />` +
    `<ul class="results inv-results" hidden></ul>` +
    `<div class="key-row"><input class="inv-url" type="text" autocomplete="off" spellcheck="false"
            placeholder="…or paste https://pl.investing.com/equities/…" />` +
    `<button class="ghost" data-act="link">Link</button></div>` +
    `<p class="error inv-error" hidden></p>`;

  const err = li.querySelector(".inv-error");
  const results = li.querySelector(".inv-results");
  const fail = (message) => { err.textContent = message; err.hidden = false; };

  const search = li.querySelector(".inv-search");
  // Slower than the local search debounce: every keystroke here is a request to
  // investing.com, and being gentle with them is the whole point.
  const run = debounce(async () => {
    const q = search.value.trim();
    if (!q) { results.hidden = true; results.innerHTML = ""; return; }
    err.hidden = true;
    results.hidden = false;
    results.innerHTML = `<li class="empty">Searching…</li>`;
    try {
      const matches = await api(`/api/investing/search?q=${encodeURIComponent(q)}`);
      results.innerHTML = matches.length
        ? "" : `<li class="empty">No matches</li>`;
      for (const m of matches) {
        const row = document.createElement("li");
        row.innerHTML =
          `<span class="sym">${esc(m.symbol || m.pair_id)}</span>` +
          `<span class="name">${esc(m.name)}</span>` +
          `<span class="exch">${esc([m.exchange, m.country].filter(Boolean).join(" · "))}</span>`;
        row.addEventListener("click", () => linkInvesting(it.key, m.url || m.pair_id, fail));
        results.appendChild(row);
      }
    } catch (e) {
      results.hidden = true;
      fail(e.message);
    }
  }, 350);
  search.addEventListener("input", run);

  li.querySelector('[data-act="link"]').addEventListener("click", () => {
    linkInvesting(it.key, li.querySelector(".inv-url").value.trim(), fail);
  });
  const unlink = li.querySelector('[data-act="unlink"]');
  if (unlink) unlink.addEventListener("click", () => unlinkInvesting(it.key, fail));
  return li;
}

async function linkInvesting(key, ref, fail) {
  if (!ref) { fail("Paste a link or pick a search result first"); return; }
  try {
    await api("/api/investing/link", { body: { key, ref } });
    linkPanelKey = null;
    await refreshState();
  } catch (e) { fail(e.message); }
}

async function unlinkInvesting(key, fail) {
  try {
    await api("/api/investing/unlink", { body: { key } });
    linkPanelKey = null;
    await refreshState();
  } catch (e) { fail(e.message); }
}

async function setPrimary(key) {
  try { await api("/api/watchlist/primary", { body: { key } }); await refreshState(); }
  catch (e) { setStatus(false); }
}
async function removeInstrument(key) {
  try { await api("/api/watchlist/remove", { body: { key } }); await refreshState(); }
  catch (e) { setStatus(false); }
}

// ---- settings -------------------------------------------------------------
const SLIDERS = {
  rotate_interval_sec: { out: "#rotate-out", fmt: (v) => `${v}s` },
  batch_size: { out: "#batch-out", fmt: (v) => `${v}` },
  ticker_speed_cps: { out: "#speed-out", fmt: (v) => `${v} ch/s` },
  ticker_window: { out: "#window-out", fmt: (v) => `${v} chars` },
  refresh_interval_sec: { out: "#refresh-out", fmt: (v) => `${v}s` },
  stock_refresh_interval_sec: { out: "#stock-refresh-out", fmt: (v) => `${v}s` },
  market_buffer_min: { out: "#buffer-out", fmt: (v) => `${v} min` },
};

// Merge pending changes so rapid edits to *different* settings aren't dropped
// (a plain debounce would keep only the last call's payload).
let pendingSettings = {};
const flushSettings = debounce(async () => {
  const changes = pendingSettings;
  pendingSettings = {};
  try { await api("/api/settings", { body: changes }); setStatus(true); }
  catch (e) { setStatus(false); }
}, 250);
function postSettings(changes) {
  Object.assign(pendingSettings, changes);
  flushSettings();
}

function initSettingsInputs() {
  document.querySelectorAll('input[name="mode"]').forEach((radio) => {
    radio.addEventListener("change", () => {
      if (radio.checked) { applyModeVisibility(radio.value); postSettings({ display_mode: radio.value }); }
    });
  });
  document.querySelectorAll('input[name="market"]').forEach((radio) => {
    radio.addEventListener("change", () => {
      if (radio.checked) { applyMarketVisibility(radio.value); postSettings({ market_filter: radio.value }); }
    });
  });
  for (const [id, cfg] of Object.entries(SLIDERS)) {
    const input = document.getElementById(id);
    input.addEventListener("input", () => {
      $(cfg.out).textContent = cfg.fmt(input.value);
      postSettings({ [id]: Number(input.value) });
    });
  }
  TOGGLES.forEach((id) => {
    document.getElementById(id).addEventListener("change", (e) => {
      postSettings({ [id]: e.target.checked });
    });
  });
  const themeSel = document.getElementById("theme");
  themeSel.addEventListener("change", () => {
    applyTheme(themeSel.value);
    postSettings({ theme: themeSel.value });
  });
  const edition = document.getElementById("investing_edition");
  edition.addEventListener("change", () => postSettings({ investing_edition: edition.value }));
}

const TOGGLES = ["emoji_reactions", "price_odometer", "market_vibe", "investing_enabled"];

function applyTheme(theme) {
  if (!theme || theme === "system") document.documentElement.removeAttribute("data-theme");
  else document.documentElement.setAttribute("data-theme", theme);
}

function applyModeVisibility(mode) {
  document.querySelectorAll(".slider-row[data-mode]").forEach((row) => {
    const modes = row.dataset.mode.split(/\s+/);
    row.classList.toggle("hidden", !modes.includes(mode));
  });
}

function applyMarketVisibility(mode) {
  // The buffer slider only applies to the "session" filter.
  document.getElementById("buffer-row").classList.toggle("hidden", mode !== "session");
}

let settingsTouched = false;
function renderSettings(s) {
  // Finnhub status is safe to refresh even mid-drag.
  const status = $("#finnhub-status");
  if (status) {
    status.textContent = s.finnhub_configured
      ? "✓ Finnhub fallback active" : "No key set — using Yahoo only.";
    status.style.color = s.finnhub_configured ? "var(--up)" : "";
  }
  // Toggles + theme are click-instant → safe to sync anytime.
  TOGGLES.forEach((id) => { document.getElementById(id).checked = !!s[id]; });
  document.getElementById("theme").value = s.theme || "system";
  document.getElementById("investing_edition").value = s.investing_edition || "pl";
  applyTheme(s.theme);
  // Don't stomp on controls the user is actively dragging.
  if (settingsTouched) return;
  const radio = document.querySelector(`input[name="mode"][value="${s.display_mode}"]`);
  if (radio) radio.checked = true;
  applyModeVisibility(s.display_mode);
  const market = document.querySelector(`input[name="market"][value="${s.market_filter}"]`);
  if (market) market.checked = true;
  applyMarketVisibility(s.market_filter);
  for (const [id, cfg] of Object.entries(SLIDERS)) {
    const input = document.getElementById(id);
    input.value = s[id];
    $(cfg.out).textContent = cfg.fmt(s[id]);
  }
}

// ---- state loop -----------------------------------------------------------
async function refreshState() {
  try {
    const state = await api("/api/state");
    setStatus(true);
    renderWatchlist(state);
    renderSettings(state.settings);
    return state;
  } catch (e) {
    setStatus(false);
  }
}

function init() {
  initTypeToggle();
  initSettingsInputs();
  $("#search").addEventListener("input", runSearch);
  $("#search").addEventListener("blur", () => setTimeout(() => { $("#results").hidden = true; }, 150));
  $("#refresh-btn").addEventListener("click", async () => {
    try { await api("/api/refresh", { body: {} }); } catch (e) {}
    setTimeout(refreshState, 400);
  });
  $("#finnhub-save").addEventListener("click", async () => {
    const input = $("#finnhub-key");
    try {
      await api("/api/settings", { body: { finnhub_api_key: input.value.trim() } });
      input.value = "";
      await refreshState();
    } catch (e) { setStatus(false); }
  });
  // Mark settings as "in use" briefly so polling doesn't fight the user.
  document.querySelectorAll('input[type="range"], input[name="mode"], input[name="market"]').forEach((el) => {
    el.addEventListener("pointerdown", () => { settingsTouched = true; });
    el.addEventListener("change", () => { setTimeout(() => { settingsTouched = false; }, 600); });
  });
  refreshState();
  setInterval(refreshState, 3000);
}

document.addEventListener("DOMContentLoaded", init);
