"use strict";
// Fantasy Football Analyzer front end. Talks only to the local server (/api/...).

const $ = (s) => document.querySelector(s);
const POSITIONS = ["ALL", "QB", "RB", "WR", "TE", "FLEX", "K", "DEF"];
const FLEX = new Set(["RB", "WR", "TE"]);
const STAT_LABELS = {
  pass_cmp: "Cmp", pass_att: "Att", pass_yd: "Pass Yd", pass_td: "Pass TD", pass_int: "INT",
  rush_att: "Rush", rush_yd: "Rush Yd", rush_td: "Rush TD", rec_tgt: "Tgt", rec: "Rec",
  rec_yd: "Rec Yd", rec_td: "Rec TD", fgm: "FGM", fga: "FGA", fgm_50p: "50+", xpm: "XPM", xpa: "XPA",
  sack: "Sack", int: "INT", fum_rec: "FR", def_td: "TD", pts_allow: "Pts Allowed", yds_allow: "Yds Allowed",
};
const POS_STATS = {
  QB: ["pass_cmp", "pass_att", "pass_yd", "pass_td", "pass_int", "rush_att", "rush_yd", "rush_td"],
  RB: ["rush_att", "rush_yd", "rush_td", "rec_tgt", "rec", "rec_yd", "rec_td"],
  WR: ["rec_tgt", "rec", "rec_yd", "rec_td", "rush_att", "rush_yd"],
  TE: ["rec_tgt", "rec", "rec_yd", "rec_td"],
  K: ["fgm", "fga", "fgm_50p", "xpm", "xpa"],
  DEF: ["sack", "int", "fum_rec", "def_td", "pts_allow", "yds_allow"],
};

const S = {
  status: null, mode: "season", season: null, from: 1, to: 18, metric: "total", minGames: 1,
  pos: "ALL", q: "", sort: { key: "rank", asc: true }, data: null,
  board: [], boardPos: "ALL", leagueTeams: 12,
};

// ---------- helpers ----------
async function api(path, body) {
  const opts = body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  };
  const res = await fetch(path, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = (v, d = 1) => (v === null || v === undefined || Number.isNaN(v) ? "–" : Number(v).toFixed(d));
const posBadge = (p) => `<span class="pos ${esc(p)}">${esc(p)}</span>`;
const injBadge = (s) => (s ? `<span class="inj" title="${esc(s)}">${esc(s.slice(0, 3).toUpperCase())}</span>` : "");
// Green-to-red badge: 1 is green, `max` is red (hue 130 -> 0).
function scaleBadge(n, max, text = n, title = "") {
  const t = max > 1 ? (n - 1) / (max - 1) : 0;
  const hue = Math.round(130 * (1 - Math.min(1, Math.max(0, t))));
  return `<span class="tier" style="--tier-h:${hue}" title="${esc(title)}">${esc(text)}</span>`;
}
function tierBadge(tier, maxTier, text = tier) {
  return scaleBadge(tier, maxTier, text, `Tier ${tier} of ${maxTier}`);
}
function ordinal(n) {
  const s = ["th", "st", "nd", "rd"], v = n % 100;
  return n + (s[(v - 20) % 10] || s[v] || s[0]);
}
function option(v, label, sel) { return `<option value="${esc(v)}"${String(v) === String(sel) ? " selected" : ""}>${esc(label)}</option>`; }

const tip = $("#tooltip");
function showTip(html, ev) {
  tip.innerHTML = html; tip.classList.remove("hidden");
  const x = Math.min(ev.clientX + 14, window.innerWidth - tip.offsetWidth - 8);
  tip.style.left = x + "px"; tip.style.top = ev.clientY + 14 + "px";
}
function hideTip() { tip.classList.add("hidden"); }

// ---------- status & sync ----------
function lastStatWeek(season) {
  const s = S.status?.seasons?.[season];
  return s?.stats_weeks ? s.stats_weeks[1] : 18;
}
function currentWeek() { return Number(S.status?.state?.week) || 1; }

async function loadStatus() {
  S.status = await api("/api/status");
  const st = S.status.state || {};
  $("#nflState").textContent = st.season
    ? `NFL ${st.season} · ${st.season_type === "regular" ? "Week " + st.week : st.season_type}`
      + (S.status.players_synced ? ` · synced ${new Date(S.status.players_synced.synced_at).toLocaleString()}` : " · not synced yet")
    : (S.status.state_error ? "Offline: can't reach Sleeper" : "");
  $("#leagueBtn").title = `League settings: ${S.status.league}`;
  setAppMode(S.status.app_mode || "redraft");

  // The Rankings season menu also picks what Sync downloads: every synced season plus the last four,
  // the ones not on this computer yet marked so.
  const seasons = new Set(Object.keys(S.status.seasons));
  if (st.season) for (let i = 0; i < 4; i++) seasons.add(String(Number(st.season) - i));
  const sorted = [...seasons].sort().reverse();
  if (!S.season || !seasons.has(S.season)) S.season = sorted.find((s) => S.status.seasons[s]) || st.season;
  $("#season").innerHTML = sorted.map((s) => option(s, S.status.seasons[s] ? s : `${s} (not synced)`, S.season)).join("");

  const p = S.status.progress;
  if (p.running) pollSync();
  return S.status;
}

// ---------- Redraft / Dynasty: each has its own league, board, mock draft and rankings order ----------
const defaultSort = () => ({ key: S.appMode === "dynasty" ? "dyn_rank" : "rank", asc: true });
function setAppMode(mode) {
  const first = !S.appMode;
  S.appMode = mode;
  document.body.classList.toggle("mode-dynasty", mode === "dynasty");
  document.querySelectorAll("#modeSwitch [data-app-mode]").forEach((b) => {
    const on = b.dataset.appMode === mode;
    b.classList.toggle("on", on); b.setAttribute("aria-checked", on);
  });
  if (first && mode === "dynasty" && S.sort.key === "rank") S.sort = { key: "dyn_rank", asc: true };
}

async function switchAppMode(mode) {
  if (mode === S.appMode) return;
  document.body.classList.add("mode-switching");
  try { await api("/api/mode", { mode }); }
  catch (e) { document.body.classList.remove("mode-switching"); alert(e.message); return; }
  sessionStorage.setItem("tab", document.querySelector(".tab.active")?.dataset.view || "rankings");
  location.reload();  // everything (league, rosters, board, rankings, tabs) reloads for the other mode
}

// ---------- league pills: every saved league (Sleeper, CBS, ESPN, your own) for this mode ----------
// LP.connecting: null, "menu" (pick a site), or the site whose form is open.
const LP = { data: null, connecting: null };
const SITE_NAME = { sleeper: "Sleeper", cbs: "CBS Sports", espn: "ESPN" };
// The site's own icon (cached on this computer by the server); a league you built gets a pencil.
const siteLogo = (l) => l.custom
  ? `<span class="lpill-logo mine" title="A league you built" aria-label="Your own league">✎</span>`
  : `<img class="lpill-logo" src="/img/site/${esc(l.site || "sleeper")}" alt="${SITE_NAME[l.site] || "Sleeper"}" title="${SITE_NAME[l.site] || "Sleeper"}" onerror="this.replaceWith(Object.assign(document.createElement('span'),{className:'lpill-logo txt',textContent:'${(SITE_NAME[l.site] || "S")[0]}'}))">`;

async function loadLeaguePills() {
  try { LP.data = await api("/api/leagues"); } catch { LP.data = null; }
  renderLeaguePills();
}

const typeSelect = (id, val) => `<select id="${id}" aria-label="League type">${["redraft", "keeper", "dynasty"].map((v) => `<option value="${v}"${v === val ? " selected" : ""}>${v[0].toUpperCase() + v.slice(1)}</option>`).join("")}</select>`;

function connectPanel(d) {
  const mode = S.appMode === "dynasty" ? "dynasty" : "redraft";
  const close = `<button type="button" class="lp-close" id="lpCancel" aria-label="Close">×</button>`;
  if (LP.connecting === "menu") return `<div class="lp-pop" role="dialog" aria-label="Connect a league">${close}<h4>Connect a league</h4>
      <button type="button" class="lp-site" data-site="sleeper"><b>Sleeper</b><span>Every league you're in, from your username</span></button>
      <button type="button" class="lp-site" data-site="cbs"><b>CBS Sports</b><span>With your CBS access token</span></button>
      <button type="button" class="lp-site" data-site="espn"><b>ESPN</b><span>League ID, plus two cookies if it's private</span></button></div>`;
  if (LP.connecting === "sleeper") return `<form class="lp-pop" id="lpForm" data-site="sleeper">${close}<h4>Sleeper</h4>
      <label>Sleeper username<input id="lpUser" value="${esc(d?.username || localStorage.getItem("sleeperUser") || "")}" autocomplete="off"></label>
      <p class="hint small">Adds every league you're in. Dynasty leagues go to Dynasty, the rest to Redraft. Checked again once a day.</p>
      ${d?.deleted ? `<label class="lp-check"><input type="checkbox" id="lpRestore"> Bring back the ${d.deleted} Sleeper league${d.deleted === 1 ? "" : "s"} you deleted</label>` : ""}
      <button type="submit" class="primary">Connect all</button></form>`;
  if (LP.connecting === "cbs") return `<form class="lp-pop" id="lpForm" data-site="cbs">${close}<h4>CBS Sports</h4>
      <label>League name or address<input id="lpCbsLeague" placeholder="myleague  or  https://myleague.football.cbssports.com" autocomplete="off"></label>
      <label>Access token<input id="lpCbsToken" type="password" placeholder="Paste the token (or the whole api.cbssports.com address)" autocomplete="off" spellcheck="false"></label>
      <div class="lp-row"><label>Type ${typeSelect("lpCbsType", mode)}</label>
        <label>Scoring <select id="lpCbsPreset"><option value="ppr">PPR</option><option value="half">Half PPR</option><option value="std">Standard</option></select></label></div>
      <details class="hint small"><summary>Where do I get the token?</summary><ol>
        <li>In your normal browser, sign in at cbssports.com and open your league.</li>
        <li>Open the developer tools (F12) → <b>Network</b> tab, type <code>access_token</code> in its filter, then reload the page.</li>
        <li>Click any request to <code>api.cbssports.com</code> and copy its whole address (or just the value after <code>access_token=</code>). Paste it above.</li></ol>
        The token is saved only on this computer and sent only to CBS. It expires now and then; paste a fresh one when the app asks.</details>
      <button type="submit" class="primary">Connect</button></form>`;
  if (LP.connecting === "espn") return `<form class="lp-pop" id="lpForm" data-site="espn">${close}<h4>ESPN</h4>
      <label>League ID or address<input id="lpEspnLeague" placeholder="https://fantasy.espn.com/football/league?leagueId=…" autocomplete="off"></label>
      <label>espn_s2 cookie<input id="lpEspnS2" type="password" placeholder="Only for a private league" autocomplete="off" spellcheck="false"></label>
      <label>SWID cookie<input id="lpEspnSwid" type="password" placeholder="{XXXXXXXX-XXXX-…}" autocomplete="off" spellcheck="false"></label>
      <label>Type <select id="lpEspnType"><option value="">From ESPN's settings</option><option value="redraft">Redraft</option><option value="keeper">Keeper</option><option value="dynasty">Dynasty</option></select></label>
      <details class="hint small"><summary>Where do I get the cookies?</summary><ol>
        <li>In your normal browser, sign in at espn.com and open your fantasy league.</li>
        <li>Open the developer tools (F12) → <b>Application</b> tab (Firefox: <b>Storage</b>) → <b>Cookies</b> → <code>https://fantasy.espn.com</code>.</li>
        <li>Copy the values of <code>espn_s2</code> and <code>SWID</code> into the two boxes.</li></ol>
        They're saved only on this computer and sent only to ESPN. They last about a year; paste fresh ones if the app says they expired.</details>
      <button type="submit" class="primary">Connect</button></form>`;
  return "";
}

function renderLeaguePills(msg) {
  const d = LP.data;
  const typeIcon = { dynasty: "👑", keeper: "🔒", redraft: "" };
  const pills = (d?.leagues || []).map((l) => `<span class="lpill${l.active ? " on" : ""}${l.custom ? " custom" : ""}" title="${esc(l.full_name || l.name)} · ${l.teams || "?"} teams · ${esc(l.type)}${l.active ? " (active)" : " · click to switch"}">
      <button type="button" class="lpill-go" data-league="${esc(l.league_id)}">${siteLogo(l)}${esc(l.name.replace(/ \((CBS|ESPN)\)$/, ""))}${typeIcon[l.type] ? ` <span aria-hidden="true">${typeIcon[l.type]}</span>` : ""}</button></span>`).join("");
  const add = `<button type="button" class="lpill add" id="lpAdd" aria-expanded="${!!LP.connecting}" title="Connect leagues from Sleeper, CBS or ESPN">${d?.leagues?.length ? "+" : "+ Connect your leagues"}</button>`;
  const none = d && !d.leagues.length ? `<span class="lpill-none">No ${S.appMode === "dynasty" ? "dynasty" : "redraft"} leagues</span>` : "";
  $("#leaguePills").innerHTML = none + pills + `<span class="lp-anchor">${add}${connectPanel(d)}</span>` + (msg && !LP.connecting ? `<span class="lpill-msg">${esc(msg)}</span>` : "");
  if (msg && LP.connecting && $("#lpForm")) $("#lpForm button[type=submit]").insertAdjacentHTML("beforebegin", `<p class="lp-err">${esc(msg)}</p>`);
  $("#lpForm input")?.focus();
}

function reloadKeepingTab() {
  sessionStorage.setItem("tab", document.querySelector(".tab.active")?.dataset.view || "rankings");
  location.reload();
}

async function leaguePillClick(e) {
  const go = e.target.closest("[data-league]"), site = e.target.closest(".lp-site");
  if (e.target.closest("#lpAdd")) { LP.connecting = LP.connecting ? null : "menu"; renderLeaguePills(); return; }
  if (e.target.closest("#lpCancel")) { LP.connecting = null; renderLeaguePills(); return; }
  if (site) { LP.connecting = site.dataset.site; renderLeaguePills(); return; }
  if (go) {
    const l = LP.data.leagues.find((p) => p.league_id === go.dataset.league);
    if (l?.active) return;
    document.body.classList.add("mode-switching");
    try { await api("/api/leagues/activate", { league_id: go.dataset.league }); }
    catch (err) { document.body.classList.remove("mode-switching"); renderLeaguePills(err.message); return; }
    reloadKeepingTab();
  }
}

async function leagueConnectSubmit(e) {
  if (e.target.id !== "lpForm") return;
  e.preventDefault();
  const site = e.target.dataset.site, btn = $("#lpForm button[type=submit]");
  const v = (id) => $(id).value.trim();
  let url, body;
  if (site === "sleeper") {
    if (!v("#lpUser")) return;
    localStorage.setItem("sleeperUser", v("#lpUser"));
    url = "/api/leagues/connect"; body = { username: v("#lpUser"), restore: !!$("#lpRestore")?.checked };
  } else if (site === "cbs") {
    url = "/api/leagues/cbs"; body = { league: v("#lpCbsLeague"), token: v("#lpCbsToken"), league_type: $("#lpCbsType").value, preset: $("#lpCbsPreset").value };
  } else {
    url = "/api/leagues/espn"; body = { league: v("#lpEspnLeague"), espn_s2: v("#lpEspnS2"), swid: v("#lpEspnSwid"), league_type: $("#lpEspnType").value };
  }
  btn.disabled = true; btn.textContent = "Connecting…";
  try {
    const r = await api(url, body);
    LP.connecting = null;
    if (site === "sleeper" && !r.added.length && LP.data?.leagues?.some((l) => l.active)) {
      LP.data = r; renderLeaguePills(`No new leagues · ${r.total} connected${r.skipped.length ? ` · ${r.skipped.length} deleted left out` : ""}`); return;
    }
    if (site !== "sleeper" && r.mode !== (S.appMode === "dynasty" ? "dynasty" : "redraft")) {
      LP.data = r; renderLeaguePills(`${r.name} connected under ${r.mode === "dynasty" ? "👑 Dynasty" : "🔁 Redraft"}`); return;
    }
    reloadKeepingTab();
  } catch (err) { btn.disabled = false; btn.textContent = "Connect"; renderLeaguePillsKeep(err.message); }
}

// Re-show a form with its error, keeping what was typed (the passwords too, so nothing needs re-pasting).
function renderLeaguePillsKeep(msg) {
  const vals = [...document.querySelectorAll("#lpForm input, #lpForm select")].map((i) => [i.id, i.value]);
  renderLeaguePills(msg);
  for (const [id, val] of vals) if ($("#" + id)) $("#" + id).value = val;
}
// Sync downloads the season picked in the Rankings tab (this season unless you chose another).
async function startSync(season) {
  S.syncing = season || S.season || S.status?.state?.season;
  try {
    await api("/api/sync", { season: S.syncing });
    pollSync();
  } catch (e) { showProgress({ error: e.message, step: "Failed" }); }
}

let pollTimer = null;
function pollSync() {
  clearTimeout(pollTimer);
  $("#syncBtn").disabled = true; $("#emptySync").disabled = true;
  const tick = async () => {
    const p = await api("/api/sync/progress").catch(() => null);
    if (!p) { window.FFLoader?.hold("sync", false); return; }
    showProgress(p);
    window.FFLoader?.hold("sync", !!p.running);
    if (p.running) { pollTimer = setTimeout(tick, 700); return; }
    $("#syncBtn").disabled = false; $("#emptySync").disabled = false;
    await loadStatus();
    const synced = S.syncing || S.season;
    if (S.status.seasons[synced]) S.season = synced;
    $("#season").value = S.season;
    resetWeeks();
    await loadRankings();
    if (!p.error) setTimeout(() => $("#progress").classList.add("hidden"), 2500);
  };
  tick();
}

function showProgress(p) {
  const el = $("#progress");
  el.classList.remove("hidden");
  el.classList.toggle("error", !!p.error);
  const pct = p.total ? Math.round((100 * p.done) / p.total) : 0;
  $("#progressBar").style.width = (p.error ? 100 : pct) + "%";
  $("#progressText").textContent = p.error
    ? `Sync failed: ${p.error}`
    : p.running ? `Syncing from Sleeper: ${p.step} (${p.done}/${p.total})` : "Sync complete";
}

// ---------- rankings controls ----------
function weekOptions() {
  const opts = Array.from({ length: 18 }, (_, i) => i + 1);
  $("#weekFrom").innerHTML = opts.map((w) => option(w, w, S.from)).join("");
  $("#weekTo").innerHTML = opts.map((w) => option(w, w, S.to)).join("");
}

function quickRanges() {
  const last = lastStatWeek(S.season);
  const cur = currentWeek();
  const isCurrent = S.season === S.status?.state?.season;
  const ranges = S.mode === "season"
    ? [["Full season", 1, last], ["Last 4 wks", Math.max(1, last - 3), last], ["Last 8 wks", Math.max(1, last - 7), last]]
    : isCurrent ? [["This week", cur, cur], ["Next week", Math.min(18, cur + 1), Math.min(18, cur + 1)], ["Rest of season", cur, 18]] : [];
  $("#quickWeeks").innerHTML = ranges.map(([l, a, b]) => `<button data-from="${a}" data-to="${b}">${l}</button>`).join("");
}

function resetWeeks() {
  if (S.mode === "season") { S.from = 1; S.to = lastStatWeek(S.season); }
  else { S.from = currentWeek(); S.to = currentWeek(); }
  weekOptions(); quickRanges();
}

function renderPosSeg(el, current) {
  el.innerHTML = POSITIONS.map((p) => `<button data-pos="${p}" class="${p === current ? "on" : ""}">${p}</button>`).join("");
}

async function loadRankings() {
  const hasData = !!S.status?.seasons?.[S.season];
  $("#emptyState").classList.toggle("hidden", hasData);
  if (!hasData && S.status) {
    const none = !Object.keys(S.status.seasons).length;
    $("#emptyTitle").textContent = none ? "No data yet" : `No ${S.season} data on this computer yet`;
    $("#emptyText").textContent = none
      ? "Pull this season's stats and projections from Sleeper. They're saved on this computer, so later syncs only fetch what's new."
      : `Click Sync to download the ${S.season} season from Sleeper, or pick another season above.`;
  }
  $(".table-wrap").classList.toggle("hidden", !hasData);
  if (!hasData) return;
  document.querySelectorAll(".season-only").forEach((e) => e.classList.toggle("hidden", S.mode !== "season"));
  const qs = new URLSearchParams({ mode: S.mode, season: S.season, from: S.from, to: S.to, metric: S.metric, min_games: S.minGames });
  $("#rankMeta").textContent = "Loading…";
  try {
    S.data = await api("/api/rankings?" + qs);
  } catch (e) {
    $("#rankMeta").textContent = e.message; return;
  }
  renderRankings();
  if (!$("#view-board").classList.contains("hidden")) renderBoard();
}

function columns() {
  const proj = S.mode === "proj";
  const single = S.from === S.to;
  const dyn = S.appMode === "dynasty" && S.data?.meta?.app_mode === "dynasty";
  const cols = [
    dyn ? { key: "dyn_rank", label: "#", d: 0 } : { key: "rank", label: "#" },
    { key: "pos_rank", label: "Pos" },
    { key: "tier", label: "Tier" },
    { key: "name", label: "Player", l: true },
    { key: "team", label: "Team", l: true },
  ];
  if (dyn) cols.push({ key: "age", label: "Age", d: 0 }, { key: "dyn", label: "Dynasty", d: 1 });
  if (S.rosters) cols.push({ key: "_owner", label: "League", l: true, get: (r) => ({ mine: 0, available: 1, taken: 2 })[ownership(r.player_id)] });
  if (proj) {
    if (single) cols.push({ key: "opponent", label: "Opp", l: true });
    cols.push({ key: "proj", label: single ? "Proj" : "Proj Total", d: 1 });
    if (!single) cols.push({ key: "_ppw", label: "Proj/Wk", d: 1, get: (r) => r.proj / (r.proj_weeks || 1) });
    cols.push({ key: "ppg", label: "Season PPG", d: 1 });
  } else {
    cols.push({ key: "gp", label: "GP", d: 0 }, { key: "total", label: "Total", d: 1 },
      { key: "ppg", label: "PPG", d: 1 }, { key: "last3", label: "Last 3", d: 1 },
      { key: "stdev", label: "±", d: 1 }, { key: "snap_pct", label: "Snap %", d: 0 });
  }
  cols.push({ key: "vor", label: "VOR", d: 1 });
  cols.push({ key: "athl", label: "Athl.", l: true });
  if (S.data?.meta?.sos_teams) cols.push({ key: "sos_rank", label: "SoS" });
  if (!single) cols.push({ key: "_spark", label: proj ? "Weekly proj" : "Weekly pts", sort: false, l: true });
  if (!proj && POS_STATS[S.pos]) {
    for (const k of POS_STATS[S.pos]) cols.push({ key: "s." + k, label: STAT_LABELS[k], d: 0, get: (r) => r.stats?.[k] });
  }
  return cols;
}

function valueOf(col, r) {
  if (col.get) return col.get(r);
  if (col.key === "name") return r.name.toLowerCase();
  if (col.key === "pos_rank") {
    const pr = S.data?.meta?.app_mode === "dynasty" ? r.dyn_pos_rank : r.pos_rank;
    return pr === undefined ? null : pr;
  }
  return r[col.key];
}

function filteredRows() {
  const q = S.q.trim().toLowerCase();
  let rows = S.data?.rows || [];
  if (S.pos === "FLEX") rows = rows.filter((r) => FLEX.has(r.position));
  else if (S.pos !== "ALL") rows = rows.filter((r) => r.position === S.pos);
  if (q) rows = rows.filter((r) => r.name.toLowerCase().includes(q) || (r.team || "").toLowerCase() === q);
  if (S.avail) rows = rows.filter((r) => availMatch(r.player_id));
  const col = columns().find((c) => c.key === S.sort.key) || { key: "rank" };
  const dir = S.sort.asc ? 1 : -1;
  return [...rows].sort((a, b) => {
    const va = valueOf(col, a), vb = valueOf(col, b);
    if (va === vb) return (a.rank ?? 1e9) - (b.rank ?? 1e9);
    if (va === null || va === undefined) return 1;
    if (vb === null || vb === undefined) return -1;
    return (va < vb ? -1 : 1) * dir;
  });
}

function sparkline(weekly, from, to, team) {
  const w = 96, h = 22, pad = 2;
  const max = Math.max(10, ...weekly.map((x) => x[1]));
  const color = S.mode === "proj" ? "var(--s-proj)" : "var(--s-actual)";
  const x = (wk) => to === from ? w / 2 : pad + ((wk - from) / (to - from)) * (w - 2 * pad);
  const y = (v) => pad + (h - 2 * pad) * (1 - Math.max(0, v) / max);
  const pts = Object.fromEntries(weekly.filter(([wk]) => wk >= from && wk <= to));
  // Missed weeks break the line.
  let d = "", pen = false;
  for (let wk = from; wk <= to; wk++) {
    if (pts[wk] === undefined) { pen = false; continue; }
    d += `${pen ? "L" : "M"}${x(wk).toFixed(1)},${y(pts[wk]).toFixed(1)} `;
    pen = true;
  }
  const last = Object.keys(pts).map(Number).sort((a, b) => b - a)[0];
  const end = last !== undefined ? `<circle cx="${x(last)}" cy="${y(pts[last])}" r="2" fill="${color}"/>` : "";
  // Mark byes (gray ring) and completed games he missed (red x) along the baseline.
  let marks = "";
  const byes = [], missed = [];
  const tw = team && S.data?.meta?.team_weeks?.[team];
  if (tw && S.mode === "season") {
    const done = new Set(tw.done), bye = new Set(tw.bye);
    for (let wk = from; wk <= to; wk++) {
      if (pts[wk] !== undefined) continue;
      const bx = x(wk), by = h - pad;
      if (bye.has(wk)) { byes.push(wk); marks += `<circle cx="${bx}" cy="${by - 1}" r="2" fill="none" stroke="var(--muted)" stroke-width="1"/>`; }
      else if (done.has(wk)) {
        missed.push(wk);
        marks += `<path d="M${bx - 2},${by - 3} L${bx + 2},${by + 1} M${bx + 2},${by - 3} L${bx - 2},${by + 1}" stroke="var(--danger)" stroke-width="1.2"/>`;
      }
    }
  }
  const title = [byes.length ? `Bye: week ${byes.join(", ")}` : "", missed.length ? `Did not play: week ${missed.join(", ")}` : ""].filter(Boolean).join(" · ");
  return `<svg class="spark" width="${w}" height="${h}">${title ? `<title>${title}</title>` : ""}<path d="${d}" fill="none" stroke="${color}" stroke-width="1.5" stroke-linejoin="round" stroke-linecap="round"/>${end}${marks}</svg>`;
}

function renderRankings() {
  const cols = columns();
  const rows = filteredRows();
  const onBoard = new Set(S.board.map((b) => b.player_id));
  $("#rankTable thead").innerHTML = "<tr>" + cols.map((c) =>
    `<th data-key="${c.key}" class="${c.l ? "l" : ""} ${S.sort.key === c.key ? "sorted" + (S.sort.asc ? " asc" : "") : ""}">${esc(c.label)}</th>`).join("") + "</tr>";

  const tierBreaks = S.pos !== "ALL" && S.pos !== "FLEX" && ["rank", "dyn_rank", "pos_rank", "vor", "total", "proj", "ppg"].includes(S.sort.key) && !S.q;
  // Tiers are per position, so each position's scale runs from its own Tier 1 to its own last tier.
  const maxTier = {};
  for (const r of S.data?.rows || []) if (r.tier) maxTier[r.position] = Math.max(maxTier[r.position] || 1, r.tier);
  let prevTier = null;
  const html = rows.slice(0, 600).map((r) => {
    const tb = tierBreaks && prevTier !== null && r.tier !== prevTier;
    prevTier = r.tier;
    const cells = cols.map((c) => {
      switch (c.key) {
        case "rank": return `<td>${r.rank ?? "–"}</td>`;
        case "pos_rank": {
          const pr = S.data?.meta?.app_mode === "dynasty" ? r.dyn_pos_rank : r.pos_rank;
          return `<td><span class="pos ${esc(r.position)}">${esc(r.position)}${pr ?? ""}</span></td>`;
        }
        case "tier": return `<td>${r.tier ? tierBadge(r.tier, maxTier[r.position] || r.tier) : ""}</td>`;
        case "name": return `<td class="l name"><span class="who">${headshot(r.player_id, r.position, r.team)}<span>${esc(r.name)}${injBadge(r.injury_status)}</span></span></td>`;
        case "team": return `<td class="l dim">${teamTag(r.team)}</td>`;
        case "_owner": return `<td class="l">${ownerBadge(r.player_id)}</td>`;
        case "athl": return `<td class="l">${athlBar(r.athl)}</td>`;
        case "opponent": return `<td class="l dim">${teamTag(r.opponent, "BYE")}</td>`;
        case "vor": return `<td class="${r.vor < 0 ? "pos-neg" : ""}"><b>${fmt(r.vor)}</b></td>`;
        case "dyn_rank": return `<td>${r.dyn_rank ?? "–"}</td>`;
        case "dyn": return `<td title="Dynasty value: points per game over replacement, adjusted for age and youth upside"><b class="dyn-val">${r.dyn === null || r.dyn === undefined ? "–" : fmt(r.dyn)}</b></td>`;
        case "sos_rank": return `<td>${r.sos_rank ? scaleBadge(r.sos_rank, S.data.meta.sos_teams, r.sos_rank,
          `Rest-of-season schedule vs ${r.position}: ${ordinal(r.sos_rank)} easiest of ${S.data.meta.sos_teams} (${r.sos_pct > 0 ? "+" : ""}${r.sos_pct}% points allowed vs average)`) : ""}</td>`;
        case "_spark": return `<td class="l">${sparkline(r.weekly || [], S.from, S.to, r.team)}</td>`;
        default: return `<td>${fmt(valueOf(c, r), c.d ?? 1)}</td>`;
      }
    }).join("");
    return `<tr data-pid="${esc(r.player_id)}" class="${tb ? "tier-break" : ""}">${cells}</tr>`;
  }).join("");
  $("#rankTable tbody").innerHTML = html || `<tr><td colspan="${cols.length}" class="l dim">No players match.</td></tr>`;

  const m = S.data.meta;
  const repl = Object.entries(m.replacement).filter(([, v]) => v).map(([p, v]) => `${p} ${fmt(v)}`).join(" · ");
  $("#rankMeta").textContent = `${rows.length} players · weeks ${m.weeks[0]}–${m.weeks[1]} · replacement level: ${repl}`;
}

// ---------- athleticism (0-100, from combine results, age-adjusted) ----------
// Bar color runs red (0) through amber to green (100).
function athlBar(score, title) {
  if (score === null || score === undefined) return `<span class="athl none" title="No NFL Combine results for this player">–</span>`;
  return `<span class="athl" title="${esc(title || `Athleticism ${score}/100`)}"><span class="athl-track"><span class="athl-fill" style="width:${score}%;--h:${Math.round(score * 1.3)}"></span></span><b>${score}</b></span>`;
}

const feetIn = (inches) => inches ? `${Math.floor(inches / 12)}'${Math.round(inches % 12)}"` : "–";

function athlPanel(a, pos) {
  if (!a) {
    const why = ["QB", "RB", "WR", "TE"].includes(pos)
      ? "No NFL Combine results for this player (didn't attend, or skipped the drills)."
      : "Only scored for QB, RB, WR and TE.";
    return `<details class="wx fold"><summary><h3>Athleticism</h3>${athlBar(null)}</summary><p class="hint">${why}</p></details>`;
  }
  const d = a.drills, p = a.pct;
  const ft = feetIn;
  const rows = [
    ["Height", ft(d.height), p.height, "at combine"],
    ["Weight", d.weight ? d.weight + " lb" : "–", p.weight, "at combine"],
    ["Build for a " + pos, "", p.build, a.build_text],
    ["40-yard dash", d.forty ? d.forty.toFixed(2) + " s" : "–", p.speed, pos === "QB" ? "" : "size-adjusted"],
    ["Vertical jump", d.vertical ? d.vertical + '"' : "–", p.vertical],
    ["Broad jump", ft(d.broad_jump), p.broad_jump],
    ["3-cone drill", d.cone ? d.cone.toFixed(2) + " s" : "–", p.cone],
    ["20-yd shuttle", d.shuttle ? d.shuttle.toFixed(2) + " s" : "–", p.shuttle],
    ["Bench press", d.bench ? d.bench + " reps" : "–", null, "not scored"],
  ];
  return `<details class="wx fold"><summary><h3>Athleticism</h3>${athlBar(a.score)}
      <span class="hint">combine ${a.combine_score}${a.age_penalty ? ` − ${fmt(a.age_penalty)} for age` : ""}</span></summary>
    <p class="hint small">Each measurement is ranked against every ${esc(pos)} at the NFL Combine since 2000 (the bar is that percentile).
      Weighting: speed 35%, jumps 25%, agility 20%, build 20%. Height and weight bars show how big the player is for the position; only the build row counts toward the score.
      Combine score ${a.combine_score}/100 (${esc(a.combine_year)} combine).
      ${a.age_penalty ? `Age ${a.age} is past the typical ${esc(pos)} athletic peak of ${a.peak_age}, so ${fmt(a.age_penalty)} points come off.` : `Age ${a.age ?? "–"}: at or before the ${esc(pos)} athletic peak of ${a.peak_age}, so no age adjustment.`}</p>
    <table class="drills"><tbody>${rows.map(([label, val, pct, note]) => `<tr><td class="l">${label}${note ? ` <span class="dim small">${note}</span>` : ""}</td><td>${val}</td>
      <td class="l">${pct !== null && pct !== undefined ? athlBar(Math.round(pct), `${label}: better than ${Math.round(pct)}% of ${pos}s`) : `<span class="dim">–</span>`}</td></tr>`).join("")}</tbody></table>
  </details>`;
}

// ---------- Fantasy Doctor: career injury profile ----------
const DOC_CELL = {
  P: ["played", "Played"], M: ["missed", "Missed (his team played without him)"], B: ["bye", "Bye week"],
  R: ["rest", "Sat out week 18 (rest before the playoffs; not counted)"], X: ["pre", "Before his NFL debut"], "-": ["future", "Not played yet"],
};
const wkRange = (ws) => {
  const out = []; let s = null;
  ws.forEach((w, i) => { if (s === null) s = w; if (ws[i + 1] !== w + 1) { out.push(s === w ? `${s}` : `${s}–${w}`); s = null; } });
  return (ws.length === 1 ? "wk " : "wks ") + out.join(", ");
};
function doctorPanel(doc) {
  if (!doc) return "";
  if (!doc.applies) return `<details class="wx fold"><summary><h3>Fantasy Doctor</h3><span class="hint">${esc(doc.reason)}</span></summary></details>`;
  const now = doc.now || {};
  const what = [now.body_part, now.notes].filter(Boolean).join(": ");
  const nowPill = now.status
    ? `<span class="doc-now hurt"><span class="dr-inj inline"></span> ${esc(now.status)}${what ? " · " + esc(what) : ""}</span>`
    : `<span class="doc-now ok">No current injury</span>`;
  if (doc.score == null) return `<details class="wx fold"><summary><h3>Fantasy Doctor</h3><span class="hint">No games on record</span></summary>
    <p>${nowPill}</p><p class="hint">${esc(doc.message || "")}</p></details>`;
  const s = doc.summary, pt = doc.parts;
  const rows = doc.seasons.map((x) => `<tr>
      <td class="l"><b>${x.season}</b></td><td class="l dim">${esc(x.team || "–")}</td>
      <td>${x.gp}</td><td class="${x.missed ? "down" : "dim"}">${x.missed ? `<b>${x.missed}</b>` : "0"}</td>
      <td class="l small">${x.full_season ? "Missed the whole season" : x.runs.length ? x.runs.map((r) => `${wkRange(r.weeks)} <span class="dim">(${r.games})</span>${r.now ? ` <span class="down">· out now</span>` : ""}`).join("<br>") : `<span class="dim">–</span>`}</td>
      <td class="l"><span class="doc-tl">${x.timeline.map((c, i) => `<i class="${DOC_CELL[c][0]}" title="Week ${i + 1}: ${DOC_CELL[c][1]}"></i>`).join("")}</span></td></tr>`).join("");
  return `<details class="wx fold doc-box"><summary><h3>Fantasy Doctor</h3>
      ${athlBar(doc.score, `Injury rating ${doc.score}/100: 100 = durable, 0 = very injury-prone`)}
      <span class="hint">${esc(doc.label)} · missed ${s.missed} of ${s.possible} games since ${s.first_season}</span></summary>
    <div class="doc-head">${nowPill}
      <span class="hint small">Rating ${doc.score}/100 = 100 − ${fmt(pt.missed)} for games missed (${s.weighted_missed_pct}% of his team's games, recent seasons weighted most)
        − ${pt.absences} for ${s.recent_absences} absence${s.recent_absences === 1 ? "" : "s"} of 2+ games in the last three seasons${pt.now ? ` − ${pt.now} for being ${esc(now.status)} now` : ""}.
        Longest absence: ${s.longest} game${s.longest === 1 ? "" : "s"}.${doc.small_sample ? " <b>Small sample:</b> fewer than 17 games on record." : ""}</span></div>
    <table class="doc-table"><thead><tr><th class="l">Season</th><th class="l">Team</th><th title="Games played">GP</th><th title="Games his team played without him">Missed</th>
      <th class="l">Absences</th><th class="l">Weeks 1–18</th></tr></thead><tbody>${rows}</tbody></table>
    <div class="doc-legend">${["P", "M", "B", "R"].map((c) => `<span><i class="${DOC_CELL[c][0]}"></i>${DOC_CELL[c][1].split(" (")[0]}</span>`).join("")}</div>
    <p class="hint small">Sleeper doesn't publish injury history, so absences come from the weekly stats on this computer (seasons ${s.first_season}–now): a game his team played without him counts as missed.
      Most long absences are injuries, but a suspension, benching or release looks the same. Only a current injury is named.</p>
  </details>`;
}

// ---------- potential (your call on the player's ceiling), saved with My Board ----------
const POTENTIAL = [
  { key: "elite", label: "Elite", hint: "League-winner: a top-3 player at the position" },
  { key: "star", label: "Star", hint: "Every-week starter you build around" },
  { key: "flex", label: "Flex", hint: "Startable depending on matchup" },
  { key: "backup", label: "Backup", hint: "Bench depth or bye-week fill-in" },
];
function potentialHtml(cur) {
  return `<div class="potential" id="potentialMenu"><span class="potential-label">Potential</span>
    <span class="seg" role="group" aria-label="Potential">${POTENTIAL.map((o) =>
      `<button type="button" class="pot-${o.key} ${cur === o.key ? "on" : ""}" data-potential="${o.key}" aria-pressed="${cur === o.key}" title="${esc(o.hint)}">${o.label}</button>`).join("")}</span>
    <span class="hint small">${cur ? "Click again to clear" : "Not set"}</span></div>`;
}
function potentialMenu(pid) {
  const entry = S.board.find((b) => b.player_id === pid);
  return entry ? potentialHtml(entry.potential) : "";
}
// Small colored tag for tables, e.g. on the prospects board.
function potentialTag(cur) {
  const o = POTENTIAL.find((x) => x.key === cur);
  return o ? `<span class="pot-tag pot-${o.key}" title="${esc(o.hint)}">${o.label}</span>` : "";
}

// ---------- player detail ----------
async function openPlayer(pid) {
  const row = S.data?.rows.find((r) => r.player_id === pid);
  S.playerId = pid; P.openId = null;
  const dlg = $("#playerDlg");
  $("#playerBody").innerHTML = "<p class='hint'>Loading…</p>";
  dlg.showModal();
  let d;
  try { d = await api(`/api/player/${encodeURIComponent(pid)}?season=${S.season}`); }
  catch (e) { $("#playerBody").innerHTML = `<p class="msg err">${esc(e.message)}</p>`; return; }
  const p = d.player, pos = p.position || row?.position;
  const actual = d.weeks.filter((w) => w.actual !== null && w.actual !== undefined).map((w) => w.actual);
  const total = actual.reduce((a, b) => a + b, 0);
  const VIEW = "From the current Rankings tab view";
  const kpis = [
    ["Overall", row?.rank ?? "–", VIEW], ["Pos rank", row?.pos_rank ? pos + row.pos_rank : "–", VIEW],
    ["VOR", fmt(row?.vor), "Value over replacement, " + VIEW.toLowerCase()], ["Games", actual.length], ["Season pts", fmt(total)],
    ["PPG", fmt(actual.length ? total / actual.length : null)], ["Best game", fmt(actual.length ? Math.max(...actual) : null)],
  ];
  const statKeys = POS_STATS[pos] || [];
  $("#playerBody").innerHTML = `
    <div class="pl-head">${headshot(pid, pos, p.team, "big")}<h2>${esc(p.full_name || pid)}</h2>${posBadge(pos)}
      <span class="dim">${teamTag(p.team)}${p.age ? " · age " + p.age : ""}${d.body?.height ? " · " + feetIn(d.body.height) : ""}${d.body?.weight ? " · " + Math.round(d.body.weight) + " lb" : ""}${p.years_exp != null ? " · " + p.years_exp + " yrs exp" : ""}</span>
      ${injBadge(p.injury_status)} ${ownerBadge(pid)} ${keeperButton(pid)}</div>
    <div data-keep-detail="${esc(pid)}">${keeperDetail(pid)}</div>
    <div class="kpis">${kpis.map(([k, v, t]) => `<div class="kpi"${t ? ` title="${esc(t)}"` : ""}><div class="v">${esc(v)}</div><div class="k">${esc(k)}</div></div>`).join("")}</div>
    ${potentialMenu(pid)}
    ${athlPanel(d.athletic, pos)}
    ${doctorPanel(d.doctor)}
    ${ratingsPanel(pid)}
    <section class="wx" id="wxBox"><span class="hint">Loading game-day forecast…</span></section>
    <details class="wx fold" id="matchBox"><summary><h3>Strength of schedule &amp; next opponent</h3><span class="hint" id="matchPeek">Loading…</span></summary>
      <div id="matchBody"><span class="hint">Loading matchup and schedule…</span></div></details>
    <div class="legend">
      <span><svg width="22" height="10" aria-hidden="true"><line x1="1" x2="21" y1="5" y2="5" class="sw actual"/></svg>Actual points</span>
      <span><svg width="22" height="10" aria-hidden="true"><line x1="1" x2="21" y1="5" y2="5" class="sw proj"/></svg>Sleeper projection</span></div>
    ${weekChart(d.weeks)}
    <table class="weektable"><thead><tr><th class="l">Wk</th><th class="l">Opp</th><th>Pts</th><th>Proj</th>
      ${statKeys.map((k) => `<th>${STAT_LABELS[k]}</th>`).join("")}</tr></thead>
      <tbody>${d.weeks.filter((w) => !(w.reason === "Upcoming" && w.proj == null)).map((w) => `<tr><td class="l">${w.week}</td><td class="l dim">${w.reason === "BYE" ? "" : teamTag(w.opponent, "")}</td>
        <td>${w.actual != null ? `<b>${fmt(w.actual)}</b>` : w.reason && w.reason !== "Upcoming"
          ? `<span class="miss-tag ${w.reason === "OUT" ? "out" : ""}" title="${esc(w.reason_detail)}">${esc(w.reason)}</span>` : "–"}</td><td class="dim">${fmt(w.proj)}</td>
        ${statKeys.map((k) => `<td>${w.stats && w.actual != null ? fmt(w.stats[k] || 0, 0) : "–"}</td>`).join("")}</tr>`).join("")}</tbody></table>`;
  const svg = $("#playerBody .chart");
  const xhair = svg.querySelector(".xhair");
  svg.addEventListener("mousemove", (ev) => {
    const t = ev.target.closest("[data-wk]");
    if (!t) { xhair.setAttribute("visibility", "hidden"); return hideTip(); }
    xhair.setAttribute("x1", t.dataset.cx); xhair.setAttribute("x2", t.dataset.cx);
    xhair.setAttribute("visibility", "visible");
    const w = d.weeks.find((x) => x.week === Number(t.dataset.wk)) || { week: t.dataset.wk };
    const showWhy = w.reason && (w.reason !== "Upcoming" || w.proj == null);
    const why = showWhy ? `<br>${esc(w.reason_detail)}` : "";
    showTip(`<b>Week ${w.week}</b>${w.opponent && w.reason !== "BYE" ? " vs " + esc(w.opponent) : ""}<br>Actual: ${fmt(w.actual)}<br>Projected: ${fmt(w.proj)}${why}`, ev);
  });
  svg.addEventListener("mouseleave", () => { xhair.setAttribute("visibility", "hidden"); hideTip(); });
  loadWeather(p.team || row?.team);
  loadMatchup(pid);
}

// ---------- matchup & strength of schedule ----------
async function loadMatchup(pid) {
  const box = $("#matchBody");
  let m;
  try { m = await api(`/api/matchup/${encodeURIComponent(pid)}`); }
  catch (e) { box.innerHTML = `<span class="hint">Matchup data unavailable: ${esc(e.message)}</span>`; $("#matchPeek").textContent = "Unavailable"; return; }
  if (!box.isConnected) return;
  if (!m.available) { box.innerHTML = `<span class="hint">${esc(m.message)}</span>`; $("#matchPeek").textContent = m.message; return; }
  const N = 32, pos = m.position;
  const posLabel = pos === "DEF" ? "team defenses" : pos + "s";
  // Badge shows the defense's 1–32 rank vs the position (1 = stingiest, red;
  // 32 = most generous, green); the points behind it are in the hover text.
  const matchupBadge = (rank, pts, p = pos) => rank ? scaleBadge(N + 1 - rank, N, rank,
    `${ordinal(rank)} of ${N} vs ${p} (1 = allows the fewest points): ${fmt(pts)} fantasy pts/game allowed`) : "–";

  // What shows on the collapsed bar: SoS rank and the next opponent.
  const peek = [];
  if (m.sos) peek.push(`SoS ${scaleBadge(m.sos.rank, N, ordinal(m.sos.rank) + " easiest", "1 = easiest remaining schedule")}`);
  if (m.next) peek.push(`Next: Wk ${m.next.week} ${m.next.home ? "vs" : "@"} ${teamTag(m.next.opp)}`);
  $("#matchPeek").innerHTML = peek.join(" · ");

  let html = `<h3>Strength of schedule vs ${esc(pos)}</h3>`;
  if (m.sos) {
    const pct = m.sos.vs_avg_pct;
    html += `<p class="sos-line">${scaleBadge(m.sos.rank, N, ordinal(m.sos.rank) + " easiest", "1 = easiest remaining schedule")}
      Remaining opponents allow <b>${fmt(m.sos.avg)}</b> pts/game to ${esc(posLabel)},
      <b>${pct > 0 ? "+" : ""}${pct}%</b> ${pct >= 0 ? "more" : "less"} than the league average of ${fmt(m.league_avg_allowed)}.</p>`;
  }
  if (m.remaining.length) {
    html += `<div class="sched">${m.remaining.map((g) => `<div class="sched-g">
        <div class="dim">Wk ${g.week}</div><div><b>${g.home ? "vs" : "@"} ${teamTag(g.opp)}</b></div>
        <div>${matchupBadge(g.rank, g.pts)}</div></div>`).join("")}
      ${m.bye_weeks.map((w) => `<div class="sched-g"><div class="dim">Wk ${w}</div><div><b>BYE</b></div><div></div></div>`).join("")}</div>
      <p class="hint small">Each badge ranks that opponent 1–32 by fantasy points allowed per game to ${esc(posLabel)} under your league's scoring: 1 = allows the fewest (toughest matchup, red), 32 = allows the most (best matchup, green). Hover for the points.</p>`;
  } else {
    html += `<p class="hint">No regular-season games left.</p>`;
  }

  const n = m.next;
  if (n) {
    const statTable = (title, rows) => `<div><h4>${esc(n.opp)} ${title}</h4><table class="teamstats"><tbody>
      ${rows.map((s) => `<tr><td class="l">${esc(s.label)}</td><td>${fmt(s.value)}</td><td class="dim">${ordinal(s.rank)}</td></tr>`).join("")}
      </tbody></table></div>`;
    html += `<h3 class="mt">Next opponent: Week ${n.week} ${n.home ? "vs" : "@"} ${teamTag(n.opp)}</h3>
      <p class="hint">Per-game averages over ${n.games} games. Rank among 32 teams, 1st = best unit (so a 1st-ranked defense is the toughest matchup).</p>
      <div class="vs-pos">${n.vs_pos.map((v) => `<div class="${v.pos === pos ? "me" : ""}"><span class="dim">vs ${esc(v.pos)}</span> ${matchupBadge(v.rank, v.pts, v.pos)}</div>`).join("")}</div>
      <p class="hint small">${esc(n.opp)}'s rank 1–32 against each position by fantasy points allowed per game: 1 = allows the fewest (red), 32 = allows the most (green). Hover for the points.</p>
      ${["QB", "RB", "WR", "TE"].includes(pos) && n.scheme ? schemeCard(n.opp, n.scheme, pos) : ""}
      <div class="two-col">${statTable("offense", n.offense)}${statTable("defense", n.defense)}</div>`;
  }
  box.innerHTML = html;
}

// ---------- opponent's base defensive scheme ----------
const COVERAGE = {
  cover1: { name: "Cover 1 (man, single-high)", deep: 1, man: true,
    text: "Man-to-man under one deep safety.",
    fantasy: { WR: "Receivers who win one-on-one against press can feast; those who don't, disappear.", TE: "A TE matched on a linebacker or safety is a mismatch.", RB: "Backs who can beat a linebacker in man get targets; the extra box defender is tough on runs.", QB: "Tight windows, but one missed tackle or beaten corner is a big play." } },
  cover3: { name: "Cover 3 (zone, single-high)", deep: 3,
    text: "Three deep thirds with four underneath zones; an eighth defender near the box.",
    fantasy: { WR: "Seams, curls and comebacks between the zones are open; deep outside shots are harder.", TE: "Seam routes and the middle are the soft spot.", RB: "Checkdowns to the flat are open; the eighth man in the box makes runs tougher.", QB: "Steady underneath completions; deep shots mainly down the seams." } },
  cover2: { name: "Cover 2 (zone, two-high)", deep: 2,
    text: "Two safeties split the deep field in halves; five underneath.",
    fantasy: { WR: "Sideline deep balls are taken away; the hole between corner and safety is open.", TE: "The deep middle between the safeties is the classic Cover 2 hole.", RB: "Lighter boxes help the run; flats are open.", QB: "Efficient short game; fewer explosive plays." } },
  quarters: { name: "Quarters / Cover 4 (two-high)", deep: 4,
    text: "Four defenders each take a deep quarter; safeties read the receivers and fill on runs.",
    fantasy: { WR: "Few deep shots; volume comes on shorter routes underneath.", TE: "Underneath and short middle targets pile up.", RB: "Light boxes help runs and checkdowns: usually good for running backs.", QB: "Has to be patient; fewer big plays, more completions." } },
  cover6: { name: "Cover 6 (quarter-quarter-half)", deep: 3, six: true,
    text: "Quarters to one side, Cover 2 to the other; a two-high mix.",
    fantasy: { WR: "Depends on the side: the Cover 2 side has the sideline hole.", TE: "Middle of the field is usually open.", RB: "Light boxes help runs.", QB: "Fewer explosive plays; patient passing wins." } },
};
const PRESSURE_TEXT = {
  high: "Blitzes often: more sacks and turnovers, but hot routes and big plays when it misses.",
  medium: "Blitzes a normal amount, often with disguised or simulated pressure.",
  low: "Rarely blitzes: rushes four and drops seven into coverage.",
};
const FRONT_TEXT = {
  "3-4": "3-4 front: three down linemen (two ends and a nose tackle) with four linebackers; the outside linebackers are the edge rushers.",
  "4-3": "4-3 front: four down linemen with three linebackers; pressure mostly comes from the four-man rush.",
};

function schemeDiagram(s) {
  const W = 300, H = 168, los = 122, cov = COVERAGE[s.coverage] || COVERAGE.cover3;
  let g = "";
  // Deep coverage zones (top of the field).
  const zone = (x, w, lbl) => g += `<rect class="zone" x="${x}" y="6" width="${w}" height="44" rx="4"/><text class="zone-lbl" x="${x + w / 2}" y="22">${lbl}</text>`;
  const fieldX = 8, fieldW = W - 16;
  if (cov.six) { zone(fieldX, fieldW / 4 - 2, "¼"); zone(fieldX + fieldW / 4, fieldW / 4 - 2, "¼"); zone(fieldX + fieldW / 2, fieldW / 2, "½"); }
  else if (cov.man) zone(fieldX + fieldW / 3, fieldW / 3, "deep middle");
  else { const n = cov.deep, w = fieldW / n; for (let i = 0; i < n; i++) zone(fieldX + i * w, w - 3, n === 3 ? "⅓" : n === 2 ? "½" : "¼"); }
  // Line of scrimmage and offensive line.
  g += `<line class="los" x1="4" x2="${W - 4}" y1="${los}" y2="${los}"/>`;
  for (let i = -2; i <= 2; i++) g += `<rect class="ol" x="${W / 2 + i * 20 - 6}" y="${los + 6}" width="12" height="12" rx="2"/>`;
  g += `<text class="lbl" x="${W / 2}" y="${H - 2}">offensive line</text>`;
  // Defenders.
  const dot = (x, y, t, cls = "") => g += `<g class="def ${cls}"><circle cx="${x}" cy="${y}" r="8.5"/><text x="${x}" y="${y + 3.5}">${t}</text></g>`;
  const c = W / 2;
  if (s.front === "3-4") {
    dot(c - 26, los - 12, "E", "dl"); dot(c, los - 12, "N", "dl"); dot(c + 26, los - 12, "E", "dl");
    dot(c - 62, los - 16, "O", "lb"); dot(c + 62, los - 16, "O", "lb");
    dot(c - 18, los - 42, "M", "lb"); dot(c + 18, los - 42, "W", "lb");
  } else {
    dot(c - 46, los - 12, "E", "dl"); dot(c - 14, los - 12, "T", "dl"); dot(c + 14, los - 12, "T", "dl"); dot(c + 46, los - 12, "E", "dl");
    dot(c - 40, los - 42, "S", "lb"); dot(c, los - 46, "M", "lb"); dot(c + 40, los - 42, "W", "lb");
  }
  dot(22, los - 14, "C", "db"); dot(W - 22, los - 14, "C", "db");
  if (cov.deep === 1 || cov.deep === 3 && !cov.six) { dot(c, 36, "FS", "db"); dot(c + 78, los - 52, "SS", "db"); }
  else { dot(c - 72, 38, "S", "db"); dot(c + 72, 38, "S", "db"); }
  if (s.pressure === "high") g += `<path class="blitz" d="M${s.front === "3-4" ? c - 18 : c} ${los - 33} L${s.front === "3-4" ? c - 8 : c + 4} ${los - 4}" marker-end="url(#arrowhead)"/>`;
  return `<svg class="scheme-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(s.front)} front with ${esc(cov.name)}">
    <defs><marker id="arrowhead" viewBox="0 0 8 8" refX="6" refY="4" markerWidth="6" markerHeight="6" orient="auto"><path d="M0 0 L8 4 L0 8z" class="blitz-head"/></marker></defs>${g}</svg>`;
}

function schemeCard(team, s, pos) {
  const cov = COVERAGE[s.coverage] || COVERAGE.cover3;
  const conf = { high: "Well established", medium: "Likely", low: "Best guess" }[s.confidence] || "";
  return `<div class="scheme">
    <h4>${teamTag(team)} base defense: <b>${esc(s.front)}</b> · ${esc(cov.name)}</h4>
    <div class="scheme-body">
      <figure>${schemeDiagram(s)}
        <figcaption class="hint small">Circles are defenders (E end, T tackle, N nose, O outside LB, M/W/S linebackers, C corner, FS/SS safeties). Shaded boxes are the deep zones.${s.pressure === "high" ? " The arrow is a blitz." : ""}</figcaption></figure>
      <div>
        <p><b>Coordinator:</b> ${esc(s.dc)}</p>
        <p>${esc(FRONT_TEXT[s.front] || "")}</p>
        <p><b>Coverage:</b> ${esc(cov.text)} <b>Pressure:</b> ${esc(PRESSURE_TEXT[s.pressure] || "")}</p>
        <p class="scheme-fantasy"><b>For a ${esc(pos)}:</b> ${esc(cov.fantasy[pos] || "")}</p>
        <p class="hint small">${esc(s.note || "")} Like every NFL defense, they play nickel (five DBs) on most passing downs. <span title="How sure the scheme is: inferred from the coordinator's system, not charted 2026 snaps">${conf}</span> · as of ${esc(s.updated || "")}.</p>
      </div>
    </div>
  </div>`;
}

// ---------- game-day weather ----------
const DOME = "🏟️";
// WMO weather code -> symbol. Clear and mostly clear switch to a moon at night.
function wxIcon(code, isDay = true) {
  if (code === null || code === undefined) return "🌡️";
  if (code === 0) return isDay ? "☀️" : "🌙";
  if (code === 1) return isDay ? "🌤️" : "🌙";
  if (code === 2) return isDay ? "⛅" : "☁️";
  if (code === 3) return "☁️";
  if (code === 45 || code === 48) return "🌫️";
  if (code >= 51 && code <= 55) return "🌦️";
  if (code === 56 || code === 57 || code === 66 || code === 67) return "🧊";
  if (code >= 61 && code <= 65) return "🌧️";
  if (code >= 71 && code <= 77) return "❄️";
  if (code >= 80 && code <= 82) return "🌦️";
  if (code === 85 || code === 86) return "🌨️";
  if (code >= 95) return "⛈️";
  return "🌡️";
}

async function loadWeather(team) {
  const box = $("#wxBox");
  let w;
  try { w = await api(`/api/weather/${encodeURIComponent(team || "")}`); }
  catch (e) { box.innerHTML = `<span class="hint">Forecast unavailable: ${esc(e.message)}</span>`; return; }
  if (!box.isConnected) return;
  if (!w.game) { box.innerHTML = `<h3>Next game</h3><span class="hint">${esc(w.message)}</span>`; return; }
  const g = w.game;
  const kick = new Date(g.kickoff);
  const when = kick.toLocaleString(undefined, { weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
  const place = [g.venue, [g.city, g.state].filter(Boolean).join(", ")].filter(Boolean).join(" · ");
  const icon = w.indoor ? DOME : w.forecast ? wxIcon(w.forecast.code, w.forecast.is_day) : "";
  const label = w.indoor ? "Indoor stadium" : w.forecast ? w.forecast.condition : "";
  let html = `<div class="wx-head">${icon ? `<span class="wx-icon" role="img" aria-label="${esc(label)}" title="${esc(label)}">${icon}</span>` : ""}
    <div><h3>Next game: Week ${g.week} ${g.is_home ? "vs" : "@"} ${teamTag(g.opponent)}</h3>
    <div class="hint">${esc(when)} · ${esc(place)}${g.neutral ? " (neutral site)" : ""}${w.indoor ? " · Indoors" : ""}</div></div></div>`;
  if (w.forecast) {
    const f = w.forecast;
    const precip = f.snow_in >= 0.1 ? `${f.snow_in}" snow` : `${f.precip_in}" rain`;
    html += `<div class="wx-tiles">
      <div class="kpi"><div class="v">${f.temp_f}°F</div><div class="k">${esc(f.condition)} · feels ${f.feels_like_f}°</div></div>
      <div class="kpi"><div class="v">${f.wind_mph} mph</div><div class="k">Wind · gusts ${f.gust_mph}</div></div>
      <div class="kpi"><div class="v">${f.precip_prob}%</div><div class="k">Precip chance · ${esc(precip)}</div></div>
    </div>
    <div class="wx-hours">${w.hourly.map((h) => `<span><b>${new Date(h.time).toLocaleTimeString(undefined, { hour: "numeric" })}</b> <span aria-hidden="true">${wxIcon(h.code, h.is_day)}</span> ${h.temp_f}° · ${h.wind_mph} mph · ${h.precip_prob ?? 0}% · ${esc(h.condition)}</span>`).join("")}</div>`;
  } else if (w.message) {
    html += `<p class="hint">${esc(w.message)}</p>`;
  }
  if (w.impact) {
    const label = { high: "High impact", moderate: "Some impact", none: "No impact" };
    html += `<div class="wx-impact">${w.impact.map((n) =>
      `<span class="impact-pill ${esc(n.level)}"><b>${label[n.level] || ""}</b> ${esc(n.text)}</span>`).join("")}</div>`;
  }
  if (w.source) html += `<div class="hint small">${esc(w.source)} · numbers cover kickoff through about 3 hours in</div>`;
  box.innerHTML = html;
}

function weekChart(weeks) {
  const W = 800, H = 200, padL = 34, padB = 22, padT = 8;
  const byWeek = Object.fromEntries(weeks.map((w) => [w.week, w]));
  const max = Math.max(10, ...weeks.map((w) => Math.max(w.actual || 0, w.proj || 0)));
  const step = max > 40 ? 10 : 5, top = Math.ceil(max / step) * step;
  const y = (v) => padT + (H - padT - padB) * (1 - v / top);
  const slot = (W - padL) / 18;
  const cx = (wk) => padL + (wk - 0.5) * slot;
  let g = "";
  for (let v = 0; v <= top; v += step) g += `<line class="grid" x1="${padL}" x2="${W}" y1="${y(v)}" y2="${y(v)}"/><text x="${padL - 6}" y="${y(v) + 4}" text-anchor="end">${v}</text>`;
  for (let wk = 1; wk <= 18; wk++) g += `<text x="${cx(wk)}" y="${H - 6}" text-anchor="middle">${wk}</text>`;
  // Weeks with no points: shade byes, and label every missed week with its reason.
  for (let wk = 1; wk <= 18; wk++) {
    const r = byWeek[wk]?.reason;
    if (!r || r === "Upcoming") continue;
    const band = (cls) => `<rect class="${cls}" x="${padL + (wk - 1) * slot + 2}" y="${padT}" width="${slot - 4}" height="${y(0) - padT}" rx="3"/>`;
    if (r === "BYE") g += band("bye-band");
    // Missed games (unknown reason or a current injury): faint red column with an injury symbol.
    if (r === "DNP" || r === "OUT") {
      g += band("miss-band");
      g += `<text class="miss-icon" x="${cx(wk)}" y="${y(0) - 26}" text-anchor="middle">🩹</text>`;
    }
    g += `<text class="miss ${r === "OUT" ? "out" : ""}" x="${cx(wk)}" y="${y(0) - 8}" text-anchor="middle">${esc(r)}</text>`;
  }
  g += `<line class="xhair" x1="0" x2="0" y1="${padT}" y2="${y(0)}" visibility="hidden"/>`;
  // One line per series; missed weeks (bye, injury) break the line instead of bridging it.
  const series = (key, cls) => {
    let d = "", pen = false, dots = "";
    for (let wk = 1; wk <= 18; wk++) {
      const v = byWeek[wk]?.[key];
      if (v === null || v === undefined) { pen = false; continue; }
      d += `${pen ? "L" : "M"}${cx(wk)},${y(Math.max(0, v))} `;
      pen = true;
      dots += `<circle class="dot ${cls}" cx="${cx(wk)}" cy="${y(Math.max(0, v))}" r="4"/>`;
    }
    return d ? `<path class="line ${cls}" d="${d}"/>${dots}` : "";
  };
  g += series("proj", "proj") + series("actual", "actual");
  for (let wk = 1; wk <= 18; wk++) {
    g += `<rect class="hit" data-wk="${wk}" data-cx="${cx(wk)}" x="${padL + (wk - 1) * slot}" y="0" width="${slot}" height="${H - padB}"/>`;
  }
  return `<svg class="chart" viewBox="0 0 ${W} ${H}" width="100%" role="img" aria-label="Weekly fantasy points, actual and projected">${g}</svg>`;
}

// ---------- pictures (served and cached by the local server, from Sleeper) ----------
// A team defense uses its team logo as its picture.
function headshot(pid, pos, team, size = "") {
  if (pos === "DEF") return teamLogo(team || pid, size || "hs");
  if (!pid) return "";
  return `<img class="hs ${size}" src="/img/player/${encodeURIComponent(pid)}" alt="" loading="lazy">`;
}
function teamLogo(team, size = "") {
  if (!team) return "";
  return `<img class="tlogo ${size}" src="/img/team/${encodeURIComponent(team)}" alt="" loading="lazy">`;
}
// Team name with its logo in front.
const teamTag = (team, fallback = "FA") => team ? `<span class="team-tag">${teamLogo(team)}${esc(team)}</span>` : esc(fallback);

// ---------- my board ----------
// Flags: one per player (red, green or sleeper), or none.
const FLAG_SVG = `<svg viewBox="0 0 16 16" width="15" height="15" aria-hidden="true"><path d="M3 1.5v13" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/><path d="M3.8 2.2h8.7l-2.2 3.3 2.2 3.3H3.8z" fill="currentColor"/></svg>`;
// The flag button cycles: no flag → red → green → no flag. Zzz is a separate on/off button.
const FLAG_CYCLE = { "": "red", red: "green", green: "" };
const FLAG_NAMES = { red: "Red flag", green: "Green flag" };
function flagButtons(i, cur) {
  const isFlag = cur === "red" || cur === "green";
  const flagTitle = isFlag ? `${FLAG_NAMES[cur]}. Click for ${FLAG_CYCLE[cur] ? FLAG_NAMES[FLAG_CYCLE[cur]].toLowerCase() : "no flag"}` : "No flag. Click for red flag";
  return `<span class="flags" role="group" aria-label="Flag">
    <button type="button" class="flag ${isFlag ? `on f-${cur}` : ""}" data-flag="cycle" data-fi="${i}" title="${flagTitle}" aria-label="${flagTitle}">${FLAG_SVG}</button>
    <button type="button" class="flag f-sleep ${cur === "sleep" ? "on" : ""}" data-flag="sleep" data-fi="${i}" title="Sleeper (zzz)" aria-label="Sleeper" aria-pressed="${cur === "sleep"}"><span class="zzz" aria-hidden="true">Z<small>z</small><small>z</small></span></button></span>`;
}

// Star-rating categories, shown in the player profile and saved with My Board.
// Add an entry here to add a category. More stars is always better.
const RATINGS = [
  { key: "skill", label: "Skill level", hint: "Route running, vision, accuracy: how good the player is at the job" },
  { key: "athleticism", label: "Athleticism", hint: "Speed, size, explosiveness" },
  { key: "pan_out", label: "Likelihood to pan out", hint: "How sure you are the player becomes what you're betting on" },
  { key: "opportunity", label: "Opportunity / role", hint: "Expected snaps, targets or carries; depth-chart security" },
  { key: "situation", label: "Offensive situation", hint: "QB play, offensive line, scheme and pace" },
  { key: "coaching", label: "Coaching & scheme fit", hint: "Does the play-caller use the player the right way?" },
  { key: "upside", label: "Ceiling / upside", hint: "Best-case outcome: league-winner potential" },
  { key: "floor", label: "Floor / consistency", hint: "How rarely the player has a dud week" },
  { key: "durability", label: "Durability", hint: "Injury history and risk (5 = rarely misses time)" },
  { key: "longevity", label: "Age & longevity", hint: "Years of production left (matters most in dynasty/keeper)" },
  { key: "td_upside", label: "Touchdown upside", hint: "Red-zone and goal-line role" },
  { key: "gut", label: "Gut feel", hint: "Your overall conviction" },
];

function starInput(pid, cat, value) {
  let s = `<span class="stars" role="group" aria-label="${esc(cat.label)}: ${value || 0} of 5">`;
  for (let n = 1; n <= 5; n++) {
    s += `<button type="button" class="star ${n <= (value || 0) ? "on" : ""}" data-star="${esc(pid)}" data-cat="${cat.key}" data-n="${n}" aria-label="${n} star${n > 1 ? "s" : ""}">${n <= (value || 0) ? "★" : "☆"}</button>`;
  }
  return s + "</span>";
}

// Collapsed by default; `open` keeps it open when re-drawn after a star click.
function ratingsPanel(pid, open = false) {
  const entry = S.board.find((b) => b.player_id === pid);
  if (!entry) return `<details class="wx fold ratings-box"><summary><h3>My ratings</h3><span class="hint">Not available</span></summary>
    <p class="hint">Only players on My Board can be rated (players with stats this season).</p></details>`;
  const r = entry.ratings || {};
  const vals = RATINGS.map((c) => r[c.key]).filter(Boolean);
  const avg = vals.length ? (vals.reduce((a, b) => a + b, 0) / vals.length).toFixed(1) : null;
  return `<details class="wx fold ratings-box" id="ratingsBox"${open ? " open" : ""}>
    <summary><h3>My ratings</h3>
      <span class="hint">${avg ? `Average <b>${avg} ★</b> across ${vals.length} of ${RATINGS.length} categories` : "Not rated yet"}</span></summary>
    <p class="hint small">Click a star to rate, click it again to clear. Saves automatically.</p>
    <div class="ratings-grid">${RATINGS.map((c) => `<div class="rating-row" title="${esc(c.hint)}">
      <span class="rating-label">${esc(c.label)}<span class="hint small">${esc(c.hint)}</span></span>${starInput(pid, c, r[c.key])}</div>`).join("")}</div>
  </details>`;
}
async function loadBoard() {
  const d = await api("/api/myboard");
  S.board = d.rows;
}

let saveTimer = null;
function saveBoard() {
  clearTimeout(saveTimer);
  $("#boardMeta").textContent = "Saving…";
  saveTimer = setTimeout(async () => {
    try {
      await api("/api/myboard", { rows: S.board.map((r) => ({ player_id: r.player_id, tier: r.tier, note: r.note, ratings: r.ratings || {}, flag: r.flag || null, potential: r.potential || null })) });
      $("#boardMeta").textContent = `${S.board.length} players · saved`;
    } catch (e) { $("#boardMeta").textContent = "Save failed: " + e.message; }
  }, 400);
}

function renumberTiers(breakAt) {
  // breakAt: index whose "new tier starts here" flag is toggled.
  const breaks = S.board.map((r, i) => i > 0 && r.tier > S.board[i - 1].tier);
  if (breakAt !== undefined && breakAt > 0) breaks[breakAt] = !breaks[breakAt];
  let t = 1;
  S.board.forEach((r, i) => { if (breaks[i]) t++; r.tier = t; });
}

function renderBoard() {
  renderPosSeg($("#boardPosSeg"), S.boardPos);
  let computed = Object.fromEntries((S.data?.rows || []).map((r) => [r.player_id, r]));
  if (S.appMode === "dynasty" && S.data?.meta?.app_mode === "dynasty") {
    // Compare with the dynasty order: overall dynasty rank, and dynasty rank within the position.
    const seen = {};
    computed = Object.fromEntries((S.data.rows || []).filter((r) => r.dyn_rank).sort((a, b) => a.dyn_rank - b.dyn_rank)
      .map((r) => [r.player_id, { rank: r.dyn_rank, pos_rank: (seen[r.position] = (seen[r.position] || 0) + 1) }]));
  }
  const posCount = {};
  const q = (S.boardQ || "").trim().toLowerCase();
  const fl = S.boardFlag || "";
  const show = (r) => (S.boardPos === "ALL" || (S.boardPos === "FLEX" ? FLEX.has(r.position) : r.position === S.boardPos))
    && (!fl || (fl === "any" ? !!r.flag : fl === "none" ? !r.flag : r.flag === fl))
    && availMatch(r.player_id)
    && (!q || (r.name || "").toLowerCase().includes(q) || (r.team || "").toLowerCase() === q);
  // Compare like with like: overall rank vs overall, or position rank vs position rank.
  const items = [];
  const boardMaxTier = Math.max(1, ...S.board.map((r) => r.tier || 1));
  let lastTier = null;
  S.board.forEach((r, i) => {
    posCount[r.position] = (posCount[r.position] || 0) + 1;
    if (!show(r)) return;
    if (r.tier !== lastTier) {
      items.push(`<li class="tierline"><span>${tierBadge(r.tier, boardMaxTier, "Tier " + r.tier)}</span></li>`);
      lastTier = r.tier;
    }
    const c = computed[r.player_id];
    const mine = S.boardPos === "ALL" ? i + 1 : posCount[r.position];
    const theirs = c ? (S.boardPos === "ALL" ? c.rank : c.pos_rank) : null;
    const delta = theirs ? theirs - mine : null;
    const dcls = delta > 0 ? "delta-up" : delta < 0 ? "delta-down" : "dim";
    const dtxt = delta === null ? "–" : delta === 0 ? "0" : (delta > 0 ? "+" : "") + delta;
    items.push(`<li draggable="true" data-i="${i}">
      <input class="rk" type="number" min="1" max="${S.board.length}" value="${i + 1}" data-rank="${i}" title="Type a new rank and press Enter to move him there" aria-label="Rank">


      ${posBadge(r.position || "?")}
      <span><span class="handle" aria-hidden="true">⋮⋮</span> ${headshot(r.player_id, r.position, r.team)}<button type="button" class="linkbtn" data-open="${esc(r.player_id)}" title="Open profile and ratings">${esc(r.name || r.player_id)}</button>${injBadge(r.injury_status)} <span class="dim">${r.position === "DEF" ? esc(r.team || "") : teamTag(r.team)} · ${esc(r.position)}${posCount[r.position]}</span> ${ownerBadge(r.player_id)}</span>
      <span class="dim" title="Computed rank in the current Rankings view">${theirs ? (S.boardPos === "ALL" ? "#" : r.position) + theirs : "–"}</span>
      <span class="${dcls}" title="Positive = you rank this player higher than the computed rankings">Δ ${dtxt}</span>
      <span class="flagcell">${flagButtons(i, r.flag)}${keeperButton(r.player_id, true)}</span>
      <input class="note" data-note="${i}" value="${esc(r.note || "")}" placeholder="Note…">
      <span class="btns"><button data-up="${i}" title="Move up">↑</button><button data-down="${i}" title="Move down">↓</button><button data-tier="${i}" title="Start a new tier here">⊤</button></span>
    </li>`);
  });
  $("#board").innerHTML = items.join("");
  $("#boardEmpty").classList.toggle("hidden", S.board.length > 0);
  const shown = items.filter((x) => x.startsWith("<li draggable")).length;
  $("#boardMeta").textContent = shown === S.board.length ? `${S.board.length} players` : `Showing ${shown} of ${S.board.length} players`;
}

function moveItem(from, to) {
  if (to < 0 || to >= S.board.length || from === to) return;
  const [it] = S.board.splice(from, 1);
  // Moved players join the tier of the player they land beside.
  const neighbor = S.board[Math.min(to, S.board.length - 1)];
  S.board.splice(to, 0, it);
  if (neighbor) it.tier = neighbor.tier;
  renumberTiers();
  renderBoard(); saveBoard();
}

async function resetBoard() {
  if (!confirm("Reset your board to the computed full-season order? Your custom order, tiers and notes will be lost.")) return;
  clearTimeout(saveTimer);
  await api("/api/myboard/reset", {});
  await loadBoard();
  renderBoard();
}

// ---------- league rosters: who owns whom ----------
// S.rosters = {teams[], owners{pid: {roster_id, slot}}, my_roster_id, fetched_at} when a Sleeper league is connected.
function setRosters(r) {
  S.rosters = r && r.teams?.length ? r : null;
  S.teamById = Object.fromEntries((S.rosters?.teams || []).map((t) => [t.roster_id, t]));
  document.querySelectorAll("[data-avail]").forEach((sel) => {
    sel.classList.toggle("hidden", !S.rosters);
    sel.querySelector('option[value="mine"]').disabled = !S.rosters?.my_roster_id;
    if (!S.rosters) { sel.value = ""; S.avail = ""; }
  });
}
// "mine" | "taken" | "available", or null when no league is connected.
function ownership(pid) {
  if (!S.rosters) return null;
  const o = S.rosters.owners[pid];
  if (!o) return "available";
  return o.roster_id === S.rosters.my_roster_id ? "mine" : "taken";
}
function ownerBadge(pid) {
  const kind = ownership(pid);
  if (!kind) return "";
  if (kind === "available") return `<span class="own fa" title="Not on any roster in your league">Available</span>${draftTag(pid)}`;
  const o = S.rosters.owners[pid], t = S.teamById[o.roster_id] || {};
  const slot = o.slot === "starter" ? "starting" : o.slot === "IR" ? "on IR" : o.slot === "taxi" ? "on taxi squad" : o.slot === "roster" ? "on the roster" : "on bench";
  if (kind === "mine") return `<span class="own mine" title="On your team (${slot})">My team</span>${draftTag(pid)}${keeperMark(pid)}`;
  return `<span class="own taken" title="${esc(t.name)}${t.owner && t.owner !== t.name ? " (" + esc(t.owner) + ")" : ""}, ${slot}">${esc(t.name || "Rostered")}</span>${draftTag(pid)}`;
}

// ---------- league draft position and keepers ----------
const pickLabelOf = (d) => d.amount ? `$${d.amount}` : `R${d.round}.${String(d.in_round).padStart(2, "0")}`;
function pickText(d) {
  const who = S.teamById?.[d.roster_id]?.name;
  return `${d.season}: ${d.amount ? `$${d.amount} in the auction` : `round ${d.round}, pick ${d.in_round} (${ordinal(d.pick_no)} overall)`}${who ? " by " + who : ""}${d.keeper ? " (kept)" : ""}`;
}
// Where the player went in this season's league draft, e.g. "R3.05". Earlier seasons are in the tooltip.
function draftTag(pid) {
  const seasons = S.rosters?.draft_seasons;
  if (!seasons?.length) return "";
  const list = S.rosters.drafts[pid] || [], cur = seasons[0];
  const d = list.find((x) => x.season === cur);
  const earlier = list.filter((x) => x !== d);
  const history = earlier.length ? "\nEarlier seasons:\n" + earlier.map(pickText).join("\n") : "";
  if (d) return ` <span class="dpick${d.keeper ? " kept" : ""}" title="${esc(`Drafted in your league, ${pickText(d)}${history}`)}">${pickLabelOf(d)}${d.keeper ? " K" : ""}</span>`;
  if (!S.rosters.owners[pid]) return "";
  return ` <span class="dpick undrafted" title="${esc(`Not drafted in your league's ${cur} draft: added from waivers or free agency${history}`)}">Undrafted</span>`;
}
const isKeeper = (pid) => !!S.rosters?.keeper?.players?.includes(pid);
const keeperMark = (pid) => isKeeper(pid) ? ` <span class="keeper-mark" title="You've marked him as a keeper">Keeper</span>` : "";
// ---------- keeper rules ----------
// First year kept: the round he was drafted in (undrafted: round 8). Kept again the next year: round 1.
// Whether he can be kept at all is your call ("Not keepable" in his profile). "This season" is the
// league's latest draft.
function keeperSeason() {
  return String(S.rosters?.draft_seasons?.[0] || S.status?.state?.season || new Date().getFullYear());
}
function keeperRule(pid) {
  const k = S.rosters?.keeper || {}, rules = k.rules || { undrafted_round: 8, second_year_round: 1 };
  const s0 = keeperSeason();
  const cur = (S.rosters?.drafts?.[pid] || []).find((p) => String(p.season) === s0);
  const keptNow = !!cur?.keeper || (k.kept?.[s0] || []).includes(pid);
  const base = { s0, keptNow, blocked: (k.blocked || []).includes(pid) };
  if (base.blocked) return { ...base, ok: false, why: "You marked him as not keepable." };
  if (keptNow) return { ...base, ok: true, round: rules.second_year_round, why: `Kept in ${s0}, so keeping him again costs a round-${rules.second_year_round} pick.` };
  if (cur?.round) return { ...base, ok: true, round: cur.round, why: `First year as a keeper: the round he was drafted in ${s0}.` };
  return { ...base, ok: true, round: rules.undrafted_round, why: `Not drafted in ${s0} (a waiver or free-agent pickup): round ${rules.undrafted_round}.` };
}
const roundLabel = (n) => `${n}${["th", "st", "nd", "rd"][(n % 100 >= 11 && n % 100 <= 13) ? 0 : (n % 10 < 4 ? n % 10 : 0)]}`;

// Positions and names for any player (the board has them all).
let _pinfo = null, _pinfoKey = null;
function playerInfo(pid) {
  const key = (S.board?.length || 0) + ":" + (S.data?.rows?.length || 0);
  if (_pinfoKey !== key) {
    _pinfo = {};
    for (const r of [...(S.data?.rows || []), ...(S.board || [])]) _pinfo[r.player_id] = { name: r.name, pos: r.position };
    _pinfoKey = key;
  }
  return _pinfo[pid] || {};
}

// Team limits, checked against the team he's on right now: at most `max` keepers per team
// (League settings; 2 when not set) and one keeper per position. Returns the reason he's locked, or "".
function keeperTeamLock(pid) {
  const k = S.rosters?.keeper, owner = S.rosters?.owners?.[pid];
  if (!k || !owner || isKeeper(pid)) return "";
  const limit = k.max || 2, team = owner.roster_id;
  const tname = S.rosters.teams?.find((t) => t.roster_id === team)?.name || "His team";
  const mates = (k.players || []).filter((x) => S.rosters.owners[x]?.roster_id === team);
  const names = (list) => list.map((x) => playerInfo(x).name || "a player").join(" and ");
  if (mates.length >= limit) return `${tname} already has ${mates.length} keeper${mates.length === 1 ? "" : "s"} (${names(mates)}). Turn one off to pick someone else.`;
  const pos = playerInfo(pid).pos, same = mates.filter((x) => playerInfo(x).pos === pos);
  if (pos && same.length) return `${tname} is already keeping a ${pos} (${names(same)}). Only one keeper per position.`;
  return "";
}

// The K toggle, on every player. compact = the small one on My Board next to the flag and Zzz.
// Red, crossed out: you marked him not keepable. Grey: his team's keeper slots or that position are taken.
function keeperButton(pid, compact = false) {
  const k = S.rosters?.keeper;
  if (!k?.enabled) return "";
  const rule = keeperRule(pid), on = isKeeper(pid);
  const common = `data-keeper="${esc(pid)}"${compact ? ` data-kv="compact"` : ""} aria-pressed="${on}"`;
  const base = `keeper-btn${compact ? " compact" : ""}${on ? " on" : ""}`;
  if (!rule.ok) {
    const title = `Not keepable: you marked him that way (undo it in his profile).${on ? " Click to take him off the keepers." : ""}`;
    return `<button type="button" class="${base} banned" ${common} ${on ? "" : "disabled"} title="${esc(title)}" aria-label="${esc(title)}"><s>K</s>${compact ? "" : " Not keepable"}</button>`;
  }
  const lock = keeperTeamLock(pid);
  if (lock) return `<button type="button" class="${base} locked" ${common} disabled title="${esc(lock)}" aria-label="${esc("Can't keep: " + lock)}">K${compact ? "" : " · team full"}</button>`;
  const r = rule.round;
  const title = on ? `Keeper in the ${roundLabel(r)} round. ${rule.why} Click to turn off.` : `Keep him: it would cost a ${roundLabel(r)}-round pick. ${rule.why}`;
  const label = compact ? (on ? `K<small>${r}</small>` : "K") : (on ? `Keeper · ${roundLabel(r)} round` : `Keep (${roundLabel(r)} round)`);
  return `<button type="button" class="${base}" ${common} title="${esc(title)}" aria-label="${esc(title)}">${label}</button>`;
}
// In a profile: the keeper cost in words, and your "Not keepable" switch.
function keeperDetail(pid) {
  if (!S.rosters?.keeper?.enabled) return "";
  const rule = keeperRule(pid);
  const block = `<button type="button" class="keep-block${rule.blocked ? " on" : ""}" data-keep-block="${esc(pid)}" aria-pressed="${rule.blocked}"
    title="${rule.blocked ? "Click to make him keepable again" : "Mark him as not keepable (for example, kept too many years in a row)"}">🚫 ${rule.blocked ? "Not keepable" : "Mark not keepable"}</button>`;
  const lock = rule.ok ? keeperTeamLock(pid) : "";
  return `<div class="keep-rule${rule.ok ? "" : " banned"}">${rule.ok ? `Keeper cost: <b>${roundLabel(rule.round)} round</b>. ${esc(rule.why)}${lock ? ` <span class="keep-lock">Can't pick him now: ${esc(lock)}</span>` : ""}` : "<b>Not keepable.</b>"} ${block}</div>`;
}
function refreshKeeperBits(pids) {
  for (const pid of pids) {
    document.querySelectorAll(`[data-keeper="${CSS.escape(pid)}"]`).forEach((b) => (b.outerHTML = keeperButton(pid, b.dataset.kv === "compact")));
    document.querySelectorAll(`[data-keep-detail="${CSS.escape(pid)}"]`).forEach((d) => (d.innerHTML = keeperDetail(pid)));
  }
}

async function toggleKeeper(pid) {
  try {
    const r = await api("/api/league/keeper", { player_id: pid, on: !isKeeper(pid) });
    rosterChanged(r.rosters);
    refreshKeeperBits([pid]);
  } catch (e) { alert(e.message); }
}

async function setKeeperBlocked(pid, on) {
  try {
    rosterChanged((await api("/api/league/keeper_block", { player_id: pid, on })).rosters);
    refreshKeeperBits([pid]);
  } catch (e) { alert(e.message); }
}

const availMatch = (pid) => !S.avail || ownership(pid) === S.avail;

function showRosters() {
  const r = S.rosters;
  $("#myTeamBox").classList.toggle("hidden", !r);
  if (!r) return;
  $("#myTeam").innerHTML = `<option value="">Choose your team…</option>` +
    r.teams.map((t) => `<option value="${t.roster_id}" ${t.roster_id === r.my_roster_id ? "selected" : ""}>${esc(t.name)}${t.owner && t.owner !== t.name ? " (" + esc(t.owner) + ")" : ""}</option>`).join("");
  const mins = Math.round((Date.now() / 1000 - r.fetched_at) / 60);
  $("#rosterAge").textContent = r.custom ? "Your own league: edit teams with the button below" : `Rosters updated ${mins < 1 ? "just now" : mins + " min ago"}`;
  $("#refreshRosters").classList.toggle("hidden", !!r.custom);
  $("#leagueTeams").innerHTML = `<table class="teamstats"><thead><tr><th class="l">Team</th><th>W-L</th><th>Players</th></tr></thead><tbody>${r.teams.map((t) =>
    `<tr class="${t.roster_id === r.my_roster_id ? "me" : ""}"><td class="l">${esc(t.name)}${t.owner && t.owner !== t.name ? ` <span class="dim">${esc(t.owner)}</span>` : ""}</td><td>${t.wins}-${t.losses}${t.ties ? "-" + t.ties : ""}</td><td>${t.players}</td></tr>`).join("")}</tbody></table>`;
}

function rosterChanged(r) {
  setRosters(r);
  showRosters();
  renderRankings();
  renderBoard();
  MT.data = null;
  if (!$("#view-myteam").classList.contains("hidden")) loadMyTeam();
}

// ---------- my team: roster, position needs, trade targets ----------
const MT = { data: null, loading: null };
const OUTLOOK = {
  contending: ["Contending", "Top third of the league by starting-lineup strength"],
  middle: ["Middle of the pack", "Middle third of the league by starting-lineup strength"],
  rebuilding: ["Rebuilding", "Bottom third of the league by starting-lineup strength"],
};
const SLOT_LABEL = { SUPER_FLEX: "SF", WRRB_FLEX: "W/R", REC_FLEX: "W/T", FLEX: "FLEX" };
const valCell = (v) => `<span class="${v < 0 ? "dim" : ""}">${v > 0 ? "+" : ""}${fmt(v)}</span>`;

async function loadMyTeam() {
  if (MT.loading) return MT.loading;
  $("#mtMeta").textContent = "Analyzing league…";
  MT.loading = (async () => {
    try { MT.data = await api("/api/myteam"); }
    catch (e) { $("#mtBody").innerHTML = `<p class="msg err">${esc(e.message)}</p>`; $("#mtMeta").textContent = ""; return; }
    finally { MT.loading = null; }
    renderMyTeam();
  })();
  return MT.loading;
}

function renderMyTeam() {
  const d = MT.data;
  const connected = d?.connected && d.teams?.length;
  $("#mtEmpty").classList.toggle("hidden", !!connected);
  if (d && d.connected && d.error) { $("#mtBody").innerHTML = `<p class="msg err">${esc(d.error)}</p>`; }
  if (!connected) { $("#mtBody").innerHTML = ""; $("#mtMeta").textContent = ""; $("#mtTeam").innerHTML = ""; $("#mtType").innerHTML = ""; return; }
  const L = d.league, n = d.teams.length;
  const byId = Object.fromEntries(d.teams.map((t) => [t.roster_id, t]));
  const players = {};
  d.teams.forEach((t) => t.players.forEach((p) => (players[p.player_id] = { ...p, owner: t.name })));
  $("#mtTeam").innerHTML = option("", "Choose your team…", d.my_roster_id ?? "") +
    [...d.teams].sort((a, b) => a.name.localeCompare(b.name)).map((t) => option(t.roster_id, t.name, d.my_roster_id)).join("");
  const src = L.custom ? "League setting" : `${{ cbs: "CBS", espn: "ESPN" }[S.rosters?.site] || "Sleeper"} setting`;
  const sl = L.sleeper_type ? `${src} (${L.sleeper_type})` : src;
  $("#mtType").innerHTML = option("", sl, "") + ["redraft", "keeper", "dynasty"].map((t) => option(t, t[0].toUpperCase() + t.slice(1), "")).join("");
  if (L.type !== L.sleeper_type) $("#mtType").value = L.type;
  $("#mtMeta").textContent = `${L.name} · ${n} teams · values are ${L.value_type === "dynasty" ? "dynasty (age-adjusted, multi-year)" : "rest of this season"} · rosters as of ${new Date(d.fetched_at * 1000).toLocaleString()}`;

  const me = byId[d.my_roster_id];
  if (!me) { $("#mtBody").innerHTML = `<p class="hint">Pick your team above to see your roster and trade targets.</p>` + leagueGrid(d, byId); return; }

  const rank = (r) => scaleBadge(r, n, ordinal(r), `${ordinal(r)} of ${n} (1 = strongest)`);
  const posCards = ["QB", "RB", "WR", "TE"].map((pos) => {
    const x = me.pos[pos];
    const label = x.surplus.length ? `<span class="mt-flag surplus">Surplus: ${x.surplus.length}</span>`
      : x.need ? `<span class="mt-flag need">Needs help</span>` : x.rank <= n / 3 ? `<span class="mt-flag strong">Strong</span>` : `<span class="mt-flag ok">OK</span>`;
    return `<div class="mt-pos"><div class="mt-pos-head">${posBadge(pos)} ${rank(x.rank)} ${label}</div>
      <ul>${x.starters.map((pid) => `<li><span>${esc(players[pid].name)}</span>${valCell(players[pid].value)}</li>`).join("") || `<li class="dim">No starter</li>`}</ul>
      <div class="hint small">${x.gap > 0 ? `${fmt(x.gap)} pts/wk behind the league median` : `${fmt(-x.gap)} pts/wk ahead of the league median`}
        ${x.surplus.length ? `<br>Extra: ${x.surplus.map((pid) => esc(players[pid].name)).join(", ")}` : ""}</div></div>`;
  }).join("");

  const slotOrder = (p) => p.lineup ? L.roster.indexOf(p.lineup) : p.sleeper_slot === "IR" ? 900 : p.sleeper_slot === "taxi" ? 950 : 500 - p.value;
  const roster = [...me.players].sort((a, b) => slotOrder(a) - slotOrder(b) || b.value - a.value);
  const rosterRows = roster.map((p) => `<tr data-pid="${esc(p.player_id)}" class="${p.lineup ? "" : "bench"}">
      <td class="l"><span class="slot">${esc(p.lineup ? (SLOT_LABEL[p.lineup] || p.lineup) : p.sleeper_slot === "IR" ? "IR" : p.sleeper_slot === "taxi" ? "Taxi" : "BN")}</span></td>
      <td class="l name"><span class="who">${headshot(p.player_id, p.position, p.team)}<span>${esc(p.name)}${injBadge(p.injury_status)}</span></span></td>
      <td class="l">${posBadge(p.position)}</td><td class="l dim">${teamTag(p.team)}</td>
      <td class="l">${draftTag(p.player_id) || `<span class="dim">–</span>`}</td>
      <td>${p.age ?? "–"}</td><td>${p.gp || "–"}</td><td>${fmt(p.ppg)}</td>
      <td title="Rest of season">${valCell(p.redraft)}</td><td title="Dynasty">${valCell(p.dynasty)}</td></tr>`).join("");

  const order = ["QB", "RB", "WR", "TE"].sort((a, b) => me.pos[b].rank - me.pos[a].rank);
  const targetCards = order.map((pos) => {
    const t = d.targets[pos];
    const rows = t.targets.map((c) => {
      const p = players[c.player_id], o = c.offer;
      const offer = o ? `<div class="mt-offer"><b>Suggested offer:</b> ${o.players.map((pid) => `${esc(players[pid].name)} <span class="dim small">(${players[pid].position}, ${fmt(players[pid].value)})</span>`).join(" + ")}
          <span class="hint small"> · your lineup gains about ${fmt(o.gain)} pts/wk${o.uses_starter ? " · includes a current starter you can cover" : ""}${o.fills_need ? ` · fills a ${esc(c.team_name)} need` : ""}</span></div>`
        : `<div class="mt-offer dim small">No even trade from your roster leaves your lineup better off: this one would take a bigger package.</div>`;
      return `<li data-pid="${esc(c.player_id)}"><div class="mt-target">
          <span class="who">${headshot(p.player_id, p.position, p.team)}<span><b>${esc(p.name)}</b>${injBadge(p.injury_status)}<br>
            <span class="dim small">${esc(p.team || "FA")} · age ${p.age ?? "–"} · on <b>${esc(c.team_name)}</b></span>${draftTag(p.player_id)}</span></span>
          <span class="mt-num"><b>${valCell(c.value)}</b><small>value</small></span>
          <span class="mt-num"><b class="up">+${fmt(c.upgrade)}</b><small>upgrade</small></span></div>
        <ul class="mt-why">${c.why.map((w) => `<li>${esc(w)}</li>`).join("")}</ul>${offer}</li>`;
    }).join("");
    return `<section class="mt-tcard"><h3>${posBadge(pos)} ${rank(t.rank)} ${t.need ? `<span class="mt-flag need">Area to improve</span>` : ""}</h3>
      ${rows ? `<ol>${rows}</ol>` : `<p class="hint">No players on other teams would start for you here.</p>`}</section>`;
  }).join("");

  const out = OUTLOOK[me.outlook];
  $("#mtBody").innerHTML = `
    <div class="mt-summary"><h2>${esc(me.name)}</h2>
      <span class="dim">${me.wins}-${me.losses}${me.ties ? "-" + me.ties : ""} · ${esc(me.owner)}</span>
      <span class="mt-flag ${me.outlook}" title="${esc(out[1])}">${out[0]}</span>
      <span class="hint">Lineup strength ${ordinal(me.strength_rank)} of ${n} · starters average ${me.avg_age ?? "–"} years old</span></div>
    <h3 class="mt-h">Position by position</h3>
    <div class="mt-poses">${posCards}</div>
    <h3 class="mt-h">Roster</h3>
    <div class="table-wrap"><table class="mt-roster"><thead><tr><th class="l">Slot</th><th class="l">Player</th><th class="l">Pos</th><th class="l">Team</th>
      <th class="l" title="Where he went in your league's draft this season">Drafted</th>
      <th>Age</th><th>GP</th><th>PPG</th><th title="Rest-of-season value">Redraft value</th><th title="Age-adjusted multi-year value">Dynasty value</th>
</tr></thead>
      <tbody>${rosterRows}</tbody></table></div>
    <h3 class="mt-h">Trade targets <span class="hint">· weakest positions first · ${L.value_type === "dynasty" ? "dynasty: age and each team's plan (contending or rebuilding) count" : "redraft: only this season counts"}</span></h3>
    <div class="mt-targets">${targetCards}</div>
    <h3 class="mt-h">League at a glance</h3>
    ${leagueGrid(d, byId)}
    <p class="footnote"><b>Value</b> = fantasy points per game above a replacement-level player (the best one who wouldn't start in this league); 0 is a waiver-wire player.
      Redraft value uses Sleeper's rest-of-season projections (70%) and this season's points per game (30%). Dynasty value adjusts that for age: more for years left before the position's usual decline (RB 26, WR 28, TE 29, QB 33), less after it, plus a bonus for young players the market rates highly.
      Each position's rank compares the players each team would start there. A <b>surplus</b> is a bench player who'd start for a typical team. Suggested offers are roughly equal in value and must leave your best lineup better than before; they don't include draft picks or account for each manager's own opinions.</p>`;
}

function leagueGrid(d, byId) {
  const n = d.teams.length;
  return `<div class="table-wrap"><table class="mt-grid"><thead><tr><th class="l">Team</th><th class="l">Record</th><th class="l">Outlook</th><th>Lineup</th>
      ${["QB", "RB", "WR", "TE"].map((p) => `<th>${p}</th>`).join("")}<th title="Average age of starters">Avg age</th></tr></thead><tbody>
    ${d.teams.map((t) => `<tr class="${t.roster_id === d.my_roster_id ? "mine" : ""}"><td class="l name">${esc(t.name)}</td>
      <td class="l dim">${t.wins}-${t.losses}${t.ties ? "-" + t.ties : ""}</td><td class="l"><span class="mt-flag ${t.outlook}">${OUTLOOK[t.outlook][0]}</span></td>
      <td>${scaleBadge(t.strength_rank, n, t.strength_rank)}</td>
      ${["QB", "RB", "WR", "TE"].map((p) => { const x = t.pos[p]; return `<td>${scaleBadge(x.rank, n, x.rank, `${p}: ${ordinal(x.rank)} of ${n}`)}${x.surplus.length ? ` <span class="mt-plus" title="${x.surplus.length} extra ${p}${x.surplus.length > 1 ? "s" : ""} on the bench">+${x.surplus.length}</span>` : ""}</td>`; }).join("")}
      <td>${t.avg_age ?? "–"}</td></tr>`).join("")}</tbody></table></div>
    <p class="hint small">Ranks: 1 = strongest at the position. <b>+N</b> = extra startable players on the bench: teams to call when you need that position.</p>`;
}

// ---------- league settings ----------
async function openLeague() {
  const d = await api("/api/league");
  const cfg = d.config;
  $("#presetSel").innerHTML = Object.entries(d.presets).map(([k, l]) => option(k, l, cfg.preset)).join("");
  $("#teamsInput").value = cfg.teams;
  $("#leagueId").value = cfg.league_id || "";
  const counts = {};
  cfg.roster.forEach((s) => (counts[s] = (counts[s] || 0) + 1));
  $("#slots").innerHTML = d.slots.map((s) => `<label>${s.replace("_", " ")} <input type="number" min="0" max="6" data-slot="${s}" value="${counts[s] || 0}"></label>`).join("");
  $("#leagueMsg").textContent = ""; $("#leagueMsg").className = "msg";
  $("#sleeperUser").value = localStorage.getItem("sleeperUser") || "";
  $("#leagueList").innerHTML = "";
  showLeagueSummary(cfg);
  showRosters();
  api("/api/league/custom").then((c) => showCustomInfo(cfg, c.custom)).catch(() => {});
  showDeleteBox(cfg);
  showKeeperSwitch();
  $("#leagueDlg").showModal();
}

// ---------- deleting the league you're on (League settings, two steps) ----------
const SITE_OF = { sleeper: "Sleeper", cbs: "CBS Sports", espn: "ESPN" };

function showDeleteBox(cfg) {
  const site = cfg.source, can = ["sleeper", "cbs", "espn", "custom"].includes(site);
  $("#deleteBox").classList.toggle("hidden", !can);
  $("#deleteStep1").classList.remove("hidden"); $("#deleteStep2").classList.add("hidden");
  if (!can) return;
  const name = cfg.name.replace(/ \((CBS|ESPN|\d{4})\)$/, "");
  $("#deleteBox").dataset.league = site === "custom" ? "custom" : cfg.league_id;
  $("#deleteInfo").textContent = site === "custom"
    ? `Erases ${name}, the league you built, with all its teams and rosters. This can't be undone.`
    : `Removes ${name} from this app: its saved settings and your keeper picks${site !== "sleeper" ? `, plus the ${SITE_OF[site]} login saved for it` : ""}. The league itself stays on ${SITE_OF[site]}.`
      + (site === "sleeper" ? " The daily check won't add it back; you can restore it from + → Sleeper." : " You can connect it again with +.");
  $("#deleteAsk").textContent = `Delete ${name}?`;
}

async function deleteActiveLeague() {
  const btn = $("#deleteYes");
  btn.disabled = true; btn.textContent = "Deleting…";
  try { await api("/api/leagues/disconnect", { league_id: $("#deleteBox").dataset.league }); }
  catch (err) { btn.disabled = false; btn.textContent = "Yes, delete it"; $("#leagueMsg").textContent = err.message; $("#leagueMsg").className = "msg err"; return; }
  reloadKeepingTab();
}

function showKeeperSwitch() {
  const k = S.rosters?.keeper;
  $("#formatBox").classList.toggle("hidden", !k);
  if (!k) return;
  $("#mtKeepers").checked = !!k.enabled;
  $("#mtKeepMaxWrap").classList.toggle("hidden", !k.enabled);
  $("#mtKeepMax").value = k.max || 2;
  $("#mtKeepAuto").classList.toggle("hidden", !k.set);
  $("#keepHint").textContent = (k.set
    ? `You turned keepers ${k.enabled ? "on" : "off"} (the league's own setting is ${k.auto ? "on" : "off"}).`
    : `Following the league's setting: ${k.auto ? "keepers on" : "no keepers"}.`)
    + ` When on, a K button on My Board (next to the flag and Zzz) and in player profiles marks keepers: up to ${k.max || 2} per team, one per position.`;
}
function showLeagueSummary(cfg) {
  const sc = cfg.scoring;
  $("#leagueSummary").innerHTML = `<b>Active:</b> ${esc(cfg.name)} · ${cfg.teams} teams · starters: ${esc(cfg.roster.join(", "))}
    <br>Key scoring: ${sc.rec ?? 0} per reception, ${sc.pass_td ?? 4} per pass TD, ${sc.pass_yd ? Math.round(1 / sc.pass_yd) : "–"} pass yds per point
    ${sc.bonus_rec_te ? `, TE premium +${sc.bonus_rec_te}` : ""}`;
}

async function afterLeagueChange(cfg, msg) {
  $("#leagueMsg").textContent = msg; $("#leagueMsg").className = "msg";
  S.leagueTeams = cfg.teams;
  showLeagueSummary(cfg);
  $("#leagueBtn").title = `League settings: ${cfg.name}`;
  await loadRankings();
}

// ---------- your own league: teams and rosters entered by hand ----------
const CL = { data: null, names: {}, timer: null };

async function openCustom() {
  const [c, lg] = await Promise.all([api("/api/league/custom"), api("/api/league")]);
  CL.presets = lg.presets; CL.slotNames = lg.slots;
  CL.data = c.custom ? structuredClone(c.custom) : (() => {
    const n = S.leagueTeams || 12;
    return { name: "My league", preset: lg.config.preset || "ppr", league_type: "redraft", max_keepers: 0,
             roster: [...lg.config.roster], my_roster_id: 1,
             teams: Array.from({ length: n }, (_, i) => ({ roster_id: i + 1, name: i ? `Team ${i + 1}` : "My team", owner: "", players: [] })) };
  })();
  const ids = CL.data.teams.flatMap((t) => t.players);
  if (ids.length) Object.assign(CL.names, (await api("/api/players/names?ids=" + ids.join(","))).players);
  $("#clMsg").textContent = ""; $("#clMsg").className = "msg";
  renderCustom();
  $("#customDlg").showModal();
}

function renderCustom() {
  const d = CL.data;
  $("#clName").value = d.name;
  $("#clPreset").innerHTML = Object.entries(CL.presets).map(([k, l]) => option(k, l, d.preset)).join("");
  $("#clType").value = d.league_type;
  $("#clKeepers").value = d.max_keepers || 0;
  $("#clKeepWrap").classList.toggle("hidden", d.league_type !== "keeper");
  const counts = {};
  d.roster.forEach((s) => (counts[s] = (counts[s] || 0) + 1));
  $("#clSlots").innerHTML = `<span class="hint small">Starting lineup:</span> ` + CL.slotNames.map((s) =>
    `<label>${s.replace("_", " ")} <input type="number" min="0" max="6" data-cslot="${s}" value="${counts[s] || 0}"></label>`).join("");
  $("#clCount").textContent = `· ${d.teams.length} teams · ${d.teams.reduce((n, t) => n + t.players.length, 0)} players`;
  $("#clTeams").innerHTML = d.teams.map((t) => {
    const mine = t.roster_id === d.my_roster_id;
    const order = ["QB", "RB", "WR", "TE", "K", "DEF"];
    const players = [...t.players].sort((a, b) => order.indexOf(CL.names[a]?.position) - order.indexOf(CL.names[b]?.position));
    return `<div class="cl-team${mine ? " mine" : ""}" data-team="${t.roster_id}">
      <div class="cl-head">
        <button type="button" class="cl-mine${mine ? " on" : ""}" data-clmine="${t.roster_id}" title="${mine ? "This is your team" : "Make this your team"}">${mine ? "◉" : "○"}</button>
        <input class="cl-tname" data-clname="${t.roster_id}" value="${esc(t.name)}" maxlength="40" aria-label="Team name">
        <input class="cl-owner" data-clowner="${t.roster_id}" value="${esc(t.owner || "")}" maxlength="40" placeholder="Manager (optional)">
        <span class="dim small">${t.players.length} players</span>
        <button type="button" class="linkbtn danger-text" data-clremove="${t.roster_id}" title="Remove this team">Remove</button>
      </div>
      <div class="cl-players">${players.map((pid) => {
        const p = CL.names[pid] || { name: pid };
        return `<span class="cl-chip">${posBadge(p.position || "?")} ${esc(p.name)} <span class="dim small">${esc(p.team || "FA")}</span><button type="button" data-cldrop="${t.roster_id}" data-pid="${esc(pid)}" aria-label="Remove ${esc(p.name)}">×</button></span>`;
      }).join("") || `<span class="hint small">No players yet.</span>`}</div>
      <div class="cl-add"><input type="search" data-clsearch="${t.roster_id}" placeholder="Add a player: type a name…" autocomplete="off"><div class="cl-results" data-clresults="${t.roster_id}"></div></div>
    </div>`;
  }).join("");
}

function clOwnerOf(pid) { return CL.data.teams.find((t) => t.players.includes(pid)); }

function clAdd(rid, p) {
  const team = CL.data.teams.find((t) => t.roster_id === rid);
  const prev = clOwnerOf(p.player_id);
  if (prev) prev.players = prev.players.filter((x) => x !== p.player_id);
  team.players.push(p.player_id);
  CL.names[p.player_id] = p;
  renderCustom();
  const box = document.querySelector(`[data-clsearch="${rid}"]`);
  box?.focus();
  $("#clMsg").textContent = prev && prev !== team ? `Moved ${p.name} from ${prev.name} to ${team.name}.` : "";
}

async function clSearch(input) {
  const rid = +input.dataset.clsearch, out = document.querySelector(`[data-clresults="${rid}"]`), text = input.value.trim();
  if (text.length < 2) { out.innerHTML = ""; return; }
  const { players } = await api("/api/players/search?q=" + encodeURIComponent(text));
  if (input.value.trim() !== text) return; // typed more since
  CL.results = Object.fromEntries(players.map((p) => [p.player_id, p]));
  out.innerHTML = players.length ? players.map((p) => {
    const owner = clOwnerOf(p.player_id);
    return `<button type="button" class="cl-result" data-cladd="${rid}" data-pid="${esc(p.player_id)}">${posBadge(p.position)} ${esc(p.name)}
      <span class="dim small">${esc(p.team || "FA")}${p.age ? " · " + p.age : ""}${owner ? ` · on ${esc(owner.name)}${owner.roster_id === rid ? "" : " (moves him)"}` : ""}</span></button>`;
  }).join("") : `<span class="hint small">No player matches “${esc(text)}”.</span>`;
}

function clCollect() {
  const d = CL.data, roster = [];
  d.name = $("#clName").value; d.preset = $("#clPreset").value; d.league_type = $("#clType").value;
  d.max_keepers = +$("#clKeepers").value || 0;
  document.querySelectorAll("[data-cslot]").forEach((i) => { for (let n = 0; n < +i.value; n++) roster.push(i.dataset.cslot); });
  d.roster = roster;
}

async function saveCustom() {
  clCollect();
  try {
    const r = await api("/api/league/custom", { league: CL.data });
    CL.data = structuredClone(r.custom);
    $("#customDlg").close();
    rosterChanged(r.rosters);
    await afterLeagueChange(r.config, `Saved. Now using your league “${r.config.name}”.`);
    showCustomInfo(r.config, r.custom);
  } catch (e) { $("#clMsg").textContent = e.message; $("#clMsg").className = "msg err"; }
}

function showCustomInfo(cfg, custom) {
  $("#customOpen").textContent = custom ? "Edit my league" : "Create a league";
  $("#customUse").classList.toggle("hidden", !custom || cfg.source === "custom");
  $("#customInfo").textContent = !custom ? "" : cfg.source === "custom" ? `“${custom.name}” is active` : `Saved: “${custom.name}”, ${custom.teams.length} teams`;
}

// ---------- draft analyzer: how each real draft pick turned out ----------
const DR = { data: null, color: "value", loading: false };
const signed = (v, d = 0) => `${v > 0 ? "+" : v < 0 ? "−" : ""}${Math.abs(v).toFixed(d)}`;
// Green for value, red for a bust, neutral near zero. t runs -1..1.
function drShade(t) {
  t = Math.max(-1, Math.min(1, t || 0));
  if (Math.abs(t) < 0.04) return "";
  const hue = t > 0 ? 135 : 0, a = (0.12 + 0.5 * Math.abs(t)).toFixed(2);
  return `background:hsla(${hue},62%,48%,${a})`;
}

async function loadDraftReview(leagueId, season) {
  DR.loading = true;
  $("#drMeta").textContent = "Loading draft…";
  try {
    const qs = new URLSearchParams();
    if (leagueId) qs.set("league_id", leagueId);
    if (season) qs.set("season", season);
    DR.data = await api("/api/draftreview?" + qs);
  } catch (e) { DR.data = null; $("#drMeta").textContent = ""; $("#drEmpty").classList.remove("hidden"); $("#drEmptyMsg").textContent = e.message; $("#drBody").innerHTML = ""; return; }
  finally { DR.loading = false; }
  renderDraftReview();
}

function renderDraftReview() {
  const d = DR.data;
  if (!d?.ready) {
    $("#drEmpty").classList.remove("hidden"); $("#drBody").innerHTML = ""; $("#drMeta").textContent = "";
    if (d?.message) $("#drEmptyMsg").textContent = d.message;
    return;
  }
  $("#drLeague").value = d.site === "sleeper" ? d.league_id : "";
  $("#drIdBox").classList.toggle("hidden", d.site === "cbs" || d.site === "espn");
  $("#drSeason").innerHTML = d.seasons.map((s) => option(s.season, `${s.season}${s.drafts ? "" : " (no draft)"}`, d.season)).join("");
  if (!d.picks) {
    $("#drEmpty").classList.remove("hidden"); $("#drEmptyMsg").textContent = d.message || "No draft to show."; $("#drBody").innerHTML = ""; $("#drMeta").textContent = "";
    return;
  }
  $("#drEmpty").classList.add("hidden");
  const D = d.draft, byNo = Object.fromEntries(d.picks.map((p) => [p.pick_no, p]));
  const steals = new Set(d.steals), busts = new Set(d.busts);
  $("#drMeta").textContent = `${d.league_name} ${d.season} · ${D.teams} teams · ${D.rounds} rounds · scored with this league's settings, weeks 1–${D.weeks}`;
  const lbl = (p) => `${p.round}.${String(p.in_round).padStart(2, "0")}`;
  const posMove = (p) => p.pos_finish ? `${p.position}${p.pos_drafted} → ${p.position}${p.pos_finish}` : `${p.position}${p.pos_drafted} → didn't play`;
  const tip = (p) => `${p.name} (${p.position}, ${p.team || "FA"}), pick ${lbl(p)}, ${ordinal(p.pick_no)} overall by ${p.team_name}${p.keeper ? " (keeper)" : ""}
Drafted as the ${ordinal(p.pos_drafted)} ${p.position}; finished ${p.pos_finish ? `${p.position}${p.pos_finish}, ${ordinal(p.finish)} overall` : "without a game"}
${fmt(p.total)} pts in ${p.gp} games (${fmt(p.ppg)}/game)
Value over replacement ${fmt(p.vor)} vs ${fmt(p.expected)} expected at this pick: ${signed(p.value, 1)}${p.injury ? `\nInjury: ${p.injury.detail}` : ""}`;
  const injIcon = (p) => p.injury ? `<span class="dr-inj" title="${esc(`Injury hurt his season: ${p.injury.detail}`)}" aria-label="Injury: ${esc(p.injury.detail)}">+</span>` : "";
  const shade = (p) => DR.color === "pos"
    ? drShade(p.pos_gain == null ? -0.6 : p.pos_gain / 25)
    : drShade(p.value / Math.max(60, d.max_value * 0.6));

  // Board: rounds down, draft slots across.
  const head = `<thead><tr><th class="md-rd">Rd</th>${d.columns.map((c) => `<th title="${esc(c.name)}">${esc(c.name)}</th>`).join("")}</tr></thead>`;
  const grid = {};
  d.picks.forEach((p) => (grid[`${p.round}:${p.draft_slot}`] = p));
  const body = Array.from({ length: D.rounds }, (_, r) => `<tr><th class="md-rd">${r + 1}</th>${d.columns.map((c) => {
    const p = grid[`${r + 1}:${c.slot}`];
    if (!p) return `<td></td>`;
    const tag = steals.has(p.pick_no) ? `<span class="dr-flag steal" title="One of the 10 best-value picks">★</span>` : busts.has(p.pick_no) ? `<span class="dr-flag bust" title="One of the 10 biggest busts">▼</span>` : "";
    return `<td class="dr-cell${steals.has(p.pick_no) ? " steal" : ""}${busts.has(p.pick_no) ? " bust" : ""}" style="${shade(p)}" title="${esc(tip(p))}">
      ${injIcon(p)}<span class="md-lbl">${lbl(p)}${p.keeper ? " K" : ""} ${tag}</span>
      <button type="button" class="linkbtn" data-open="${esc(p.player_id)}">${esc(p.name)}</button>
      <span class="md-sub">${esc(posMove(p))}</span>
      <span class="dr-val">${DR.color === "pos" ? (p.pos_gain == null ? "–" : signed(p.pos_gain) + " spots") : signed(p.value)}</span></td>`;
  }).join("")}</tr>`).join("");

  const pickRow = (p) => `<li><span class="who">${headshot(p.player_id, p.position, p.team)}<span>
      <button type="button" class="linkbtn" data-open="${esc(p.player_id)}"><b>${esc(p.name)}</b></button>${p.injury ? ` <span class="dr-inj inline" title="${esc(`Injury hurt his season: ${p.injury.detail}`)}">+</span>` : ""}
      <span class="dim small">${esc(p.team_name)} · pick ${lbl(p)}</span><br><span class="small">${esc(posMove(p))}</span></span></span>
      <span class="dr-big ${p.value >= 0 ? "up" : "down"}">${signed(p.value)}</span></li>`;
  const grades = d.grades.map((t) => `<tr><td><span class="dr-grade g-${t.grade}">${t.grade}</span></td><td class="l">${esc(t.name)}</td>
      <td class="${t.value >= 0 ? "up" : "down"}"><b>${signed(t.value)}</b></td>
      <td class="l small">${t.best ? `${esc(t.best.name)} <span class="up">${signed(t.best.value)}</span>` : ""}</td>
      <td class="l small">${t.worst ? `${esc(t.worst.name)} <span class="down">${signed(t.worst.value)}</span>` : ""}</td></tr>`).join("");
  const und = d.undrafted.map((u) => `<li><span class="who">${headshot(u.player_id, u.position, u.team)}<span>
      <button type="button" class="linkbtn" data-open="${esc(u.player_id)}"><b>${esc(u.name)}</b></button>
      <span class="dim small">${esc(u.team || "FA")}</span><br><span class="small">Finished ${u.position}${u.pos_finish}, ${ordinal(u.finish)} overall</span></span></span>
      <span class="dr-big up">${fmt(u.vor)}</span></li>`).join("");

  $("#drBody").innerHTML = `
    <div class="dr-panels">
      <section class="dr-panel"><h3>Best value picks</h3><ol class="dr-list">${d.steals.map((n) => pickRow(byNo[n])).join("")}</ol></section>
      <section class="dr-panel"><h3>Biggest busts</h3><ol class="dr-list">${d.busts.map((n) => pickRow(byNo[n])).join("")}</ol></section>
      <section class="dr-panel"><h3>Draft grades</h3>
        <table class="dr-grades"><thead><tr><th></th><th class="l">Team</th><th title="Total value over draft slot, compared with the league average">vs avg</th><th class="l">Best pick</th><th class="l">Worst pick</th></tr></thead><tbody>${grades}</tbody></table>
        <h3 class="dr-sub">Best players nobody drafted</h3><ol class="dr-list">${und}</ol></section>
    </div>
    <h3 class="mt-h">Draft board <span class="hint">· ★ = 10 best-value picks · ▼ = 10 biggest busts · <span class="dr-inj inline">+</span> = season hurt by injury (missed 3+ games, or out now) · hover a pick for details</span></h3>
    <div class="table-wrap"><table class="md-board dr-board">${head}<tbody>${body}</tbody></table></div>
    <p class="footnote"><b>Value over draft slot</b> = the player's season value over replacement (fantasy points above the best player who wouldn't start in this league, using this league's scoring and lineup; anything below replacement counts as 0) minus what that pick usually returns: the average of the players who finished within half a round of that spot overall. Example: a 9th-round pick who finishes 3rd overall is a big plus; a 1st-rounder who finishes 21st is a minus.
      <b>Position</b> view compares his place among players at his position when drafted (RB33 = 33rd RB taken) with where he finished (RB2). Draft grades rank teams by their total value over slot, compared with the league average.</p>`;
}

// ---------- standings: normal, breakdown (all-play), extra game vs median ----------
const ST = { data: null, view: "normal", older: false };

async function loadStandings(season) {
  $("#stMeta").textContent = "Loading standings…";
  try { ST.data = await api("/api/standings" + (season ? `?season=${encodeURIComponent(season)}` : "")); }
  catch (e) { ST.data = { ready: false, message: e.message }; }
  renderStandings();
}

function renderStandings() {
  const d = ST.data;
  document.querySelectorAll("#stSeg button").forEach((b) => b.classList.toggle("on", b.dataset.st === ST.view));
  if (!d?.ready || !d.normal) {
    $("#stEmpty").classList.remove("hidden"); $("#stBody").innerHTML = ""; $("#stMeta").textContent = "";
    $("#stEmptyMsg").textContent = d?.message || "";
    if (d?.seasons) $("#stSeason").innerHTML = d.seasons.map((s) => option(s.season, s.season, d.season)).join("");
    return;
  }
  $("#stEmpty").classList.add("hidden");
  $("#stSeason").innerHTML = d.seasons.map((s) => option(s.season, s.season, d.season)).join("");
  $("#stMeta").textContent = `${d.league_name} ${d.season} · regular season, ${d.weeks} week${d.weeks === 1 ? "" : "s"} played · top ${d.playoff_teams} make the playoffs`;

  const rec = (w, l, t) => `${w}-${l}${t ? `-${t}` : ""}`;
  const pct = (p) => p.toFixed(3).replace(/^0/, "");
  const avatar = (r) => r.avatar ? `<img class="st-av" src="/img/avatar/${encodeURIComponent(r.avatar)}" alt="" loading="lazy">` : `<span class="st-av st-av-blank">${esc((r.name || "?")[0])}</span>`;
  const team = (r) => `<td class="l"><span class="st-team">${avatar(r)}<span><b>${esc(r.name)}</b>${r.mine ? ` <span class="st-me">You</span>` : ""}<br><span class="dim small">${esc(r.owner)}</span></span></span></td>`;
  const move = (m) => !m ? `<span class="dim">–</span>` : `<span class="${m > 0 ? "up" : "down"}">${m > 0 ? "▲" : "▼"}${Math.abs(m)}</span>`;
  const form = (r) => r.weekly.slice(-5).map((w) => `<i class="st-res ${w.res || ""}" title="Week ${w.week}: ${fmt(w.pts)} – ${fmt(w.opp_pts)} vs ${esc(w.opp || "?")}">${w.res || "·"}</i>`).join("");
  const heat = (r) => r.weekly.map((w) => {
    const share = w.of ? w.beat / w.of : 0;
    return `<i class="st-heat" style="--h:${Math.round(share * 120)}" title="Week ${w.week}: ${fmt(w.pts)} pts beat ${w.beat} of ${w.of} teams">${w.beat}</i>`;
  }).join("");
  const medDots = (r) => r.weekly.map((w) => `<i class="st-res ${w.mres}" title="Week ${w.week}: ${fmt(w.pts)} vs median ${fmt(w.median)}">${w.mres}</i>`).join("");

  let head, rows, note;
  if (ST.view === "breakdown") {
    head = `<th>#</th><th class="l">Team</th><th title="Record if you played every other team every week">Breakdown</th><th>Win %</th><th title="Actual head-to-head record">Actual</th>
      <th title="Wins your breakdown win rate predicts for the games you played">Exp. wins</th><th title="Actual wins minus expected wins: + = lucky schedule, − = unlucky">Luck</th>
      <th title="Weeks with the league's top score">Top score</th><th title="Place compared with the normal standings">vs normal</th><th class="l" title="Teams beaten each week (green = beat most of the league)">Teams beaten each week</th>`;
    rows = d.breakdown.map((r) => `<tr class="${r.mine ? "st-mine" : ""}${r.rank === d.playoff_teams ? " st-cut" : ""}"><td><b>${r.rank}</b></td>${team(r)}
      <td><b>${rec(r.bw, r.bl, r.bt)}</b></td><td>${pct(r.bpct)}</td><td class="dim">${rec(r.w, r.l, r.t)}</td><td>${fmt(r.exp_w)}</td>
      <td><span class="st-luck ${r.luck > 0.5 ? "lucky" : r.luck < -0.5 ? "unlucky" : ""}">${r.luck > 0 ? "+" : ""}${fmt(r.luck)}</span></td>
      <td>${r.high ? `🔥 ${r.high}` : `<span class="dim">0</span>`}</td><td>${move(r.move)}</td><td class="l"><span class="st-strip">${heat(r)}</span></td></tr>`).join("");
    note = `<b>Breakdown</b> = your record if you played all ${d.normal.length - 1} other teams every week: a win for every team you outscored, a loss for every team that outscored you. It takes schedule luck out.
      <b>Exp. wins</b> = your breakdown win rate times the games you played. <b>Luck</b> = actual wins minus expected wins (green = you won more than your scores deserved, red = fewer).`;
  } else if (ST.view === "median") {
    head = `<th>#</th><th class="l">Team</th><th title="Head-to-head games">Head-to-head</th>
      <th title="An extra game each week: win if you scored above the league median">vs median</th><th class="st-comb" title="Head-to-head plus vs-median games">Combined record</th><th>Win %</th>
      <th>PF</th><th title="Place compared with the normal standings">vs normal</th><th class="l">Each week vs the median</th>`;
    rows = d.median.map((r) => `<tr class="${r.mine ? "st-mine" : ""}${r.rank === d.playoff_teams ? " st-cut" : ""}"><td><b>${r.rank}</b></td>${team(r)}
      <td>${rec(r.w, r.l, r.t)}</td><td>${rec(r.mw, r.ml, r.mt)}</td>
      <td class="st-comb"><b>${rec(r.cw, r.cl, r.ct)}</b></td><td>${pct(r.cpct)}</td>
      <td>${fmt(r.pf)}</td><td>${move(r.move)}</td><td class="l"><span class="st-strip">${medDots(r)}</span></td></tr>`).join("");
    note = `<b>vs Median</b> = an extra game each week against the league's median score: a win if you scored above the middle of the league that week, a loss if below. <b>Combined record</b> = head-to-head + vs median, which sets the order here.${d.median_on ? " Your league already plays this extra game, so Sleeper's official record includes it." : ""}`;
  } else {
    head = `<th>#</th><th class="l">Team</th><th>Record</th><th>Win %</th><th title="Points for">PF</th><th title="Points against">PA</th><th title="Points per game">PPG</th><th class="l" title="Last 5 games">Last 5</th>`;
    rows = d.normal.map((r) => `<tr class="${r.mine ? "st-mine" : ""}${r.rank === d.playoff_teams ? " st-cut" : ""}"><td><b>${r.rank}</b>${r.rank <= d.playoff_teams ? ` <span class="st-po" title="Playoff spot">●</span>` : ""}</td>${team(r)}
      <td><b>${rec(r.w, r.l, r.t)}</b></td><td>${pct(r.pct)}</td><td>${fmt(r.pf)}</td><td class="dim">${fmt(r.pa)}</td><td>${fmt(r.ppg)}</td><td class="l"><span class="st-strip">${form(r)}</span></td></tr>`).join("");
    note = `<b>Standings</b> = head-to-head record from ${SITE_OF[d.site] || "Sleeper"}'s weekly matchups (ties count as half a win), then points for. The dashed line marks the playoff cut (top ${d.playoff_teams}).`;
  }
  $("#stBody").innerHTML = `<div class="table-wrap st-wrap"><table class="st-table"><thead><tr>${head}</tr></thead><tbody>${rows}</tbody></table></div>
    <p class="footnote">${note} Regular season only (weeks before the playoffs start week ${d.playoff_start}); weeks ${SITE_OF[d.site] || "Sleeper"} hasn't finished scoring aren't counted yet.</p>`;
}

// ---------- waiver wizard: how every pickup worked out ----------
const WW = { data: null, filter: "" };

async function loadWaivers(leagueId, season) {
  $("#wwMeta").textContent = "Loading pickups… (the first load of a season takes a few seconds)";
  try {
    const qs = new URLSearchParams();
    if (leagueId) qs.set("league_id", leagueId);
    if (season) qs.set("season", season);
    WW.data = await api("/api/waivers?" + qs);
  } catch (e) { WW.data = null; $("#wwMeta").textContent = ""; $("#wwEmpty").classList.remove("hidden"); $("#wwEmptyMsg").textContent = e.message; $("#wwBody").innerHTML = ""; return; }
  renderWaivers();
}

function wwMatch(m) {
  const f = WW.filter;
  if (!f) return true;
  return f.split(",").includes(m.grade);
}

function renderWaivers() {
  const d = WW.data;
  if (!d?.ready || !d.moves) {
    $("#wwEmpty").classList.remove("hidden"); $("#wwBody").innerHTML = ""; $("#wwMeta").textContent = "";
    if (d?.message) $("#wwEmptyMsg").textContent = d.message;
    if (d?.seasons) { $("#wwLeague").value = d.site === "sleeper" ? d.league_id : ""; $("#wwIdBox").classList.toggle("hidden", d.site === "cbs" || d.site === "espn"); $("#wwSeason").innerHTML = d.seasons.map((s) => option(s.season, s.season, d.season)).join(""); }
    return;
  }
  $("#wwEmpty").classList.add("hidden");
  $("#wwLeague").value = d.site === "sleeper" ? d.league_id : ""; $("#wwIdBox").classList.toggle("hidden", d.site === "cbs" || d.site === "espn");
  $("#wwSeason").innerHTML = d.seasons.map((s) => option(s.season, s.season, d.season)).join("");
  const c = d.counts;
  $("#wwMeta").textContent = `${d.league_name} ${d.season} · ${d.moves.length} pickups through week ${d.weeks} · ${c.great} great, ${c.good} good, ${c.ok} OK, ${c.bad} bad`;
  const byId = Object.fromEntries(d.moves.map((m) => [m.id, m]));
  const how = (m) => m.type === "waiver" ? `waiver claim${m.bid ? ` ($${m.bid})` : ""}` : "free-agent add";
  const span = (m) => m.through > m.week ? `weeks ${m.week}–${m.through}` : `week ${m.week}`;
  const tip = (m) => `${m.name} (${m.position}, ${m.team || "FA"}): ${how(m)} by ${m.team_name}, week ${m.week}${m.dropped.length ? `, dropping ${m.dropped.map((x) => x.name).join(", ")}` : ""}
${m.pending ? `Picked up after week ${d.weeks}, the last week scored: no points yet` : m.flipped ? "Picked up again the same week: the later pickup gets his points" : `${fmt(m.value)} pts in ${span(m)} (${m.gp} game${m.gp === 1 ? "" : "s"}, ${fmt(m.ppg)}/game)${m.through < d.weeks ? `, until he was picked up again` : ""}
Better than ${m.pct}% of this season's ${m.position} pickups: ${m.grade_label}`}
On ${m.team_name}'s roster ${m.held} week${m.held === 1 ? "" : "s"}, started ${m.started}`;
  const chip = (m) => `<button type="button" class="ww-chip g-${m.grade}${m.top ? " top" : ""}" data-open="${esc(m.player_id)}" title="${esc(tip(m))}">
      ${m.top ? "★ " : ""}<b>${esc(m.name)}</b> <span class="ww-sub">${esc(m.position)} · ${m.pending ? "not scored yet" : m.flipped ? "re-added" : `${fmt(m.value)} pts`}</span></button>`;

  // Board: weeks down, teams across, each cell the pickups that team made that week.
  const cells = {};
  d.moves.filter(wwMatch).forEach((m) => (cells[`${m.week}:${m.roster_id}`] ||= []).push(m));
  const head = `<thead><tr><th class="md-rd">Wk</th>${d.columns.map((col) => `<th title="${esc(col.name)}">${esc(col.name)}</th>`).join("")}</tr></thead>`;
  const body = Array.from({ length: d.board_weeks || d.weeks }, (_, i) => i + 1).map((w) => `<tr class="${w >= d.playoff_week ? "ww-playoff" : ""}"><th class="md-rd" title="${w >= d.playoff_week ? "Fantasy playoffs" : ""}">${w}</th>${d.columns.map((col) =>
    `<td>${(cells[`${w}:${col.roster_id}`] || []).sort((a, b) => b.value - a.value).map(chip).join("")}</td>`).join("")}</tr>`).join("");

  const row = (m, cls) => `<li><span class="who">${headshot(m.player_id, m.position, m.team)}<span>
      <button type="button" class="linkbtn" data-open="${esc(m.player_id)}"><b>${esc(m.name)}</b></button>
      <span class="dim small">${esc(m.team_name)} · week ${m.week}</span><br>
      <span class="small">${m.gp} game${m.gp === 1 ? "" : "s"} in ${span(m)} (${fmt(m.ppg)}/game)</span></span></span>
      <span class="dr-big ${cls ?? (m.grade === "great" || m.grade === "good" ? "up" : m.grade === "bad" ? "down" : "")}">${fmt(m.value)}</span></li>`;
  const recent = (d.recent || []).map((id) => row(byId[id], "up")).join("");
  const [rFrom, rTo] = d.recent_weeks || [];
  const grades = d.grades.map((t) => `<tr><td><span class="dr-grade g-${t.grade}">${t.grade}</span></td><td class="l">${esc(t.name)}</td>
      <td>${t.moves}</td><td><b>${fmt(t.value)}</b></td>
      <td class="small"><span class="ww-dot g-great"></span>${t.great + t.good} <span class="ww-dot g-bad"></span>${t.bad}</td>
      <td class="l small">${t.best ? `${esc(t.best.name)} <span class="up">${fmt(t.best.value)}</span>` : "–"}</td></tr>`).join("");

  $("#wwBody").innerHTML = `
    <div class="dr-panels">
      <section class="dr-panel"><h3>Best pickups</h3><ol class="dr-list">${d.best.map((id) => row(byId[id])).join("") || `<li class="hint">None started yet.</li>`}</ol></section>
      <section class="dr-panel"><h3>Worst pickups</h3><ol class="dr-list">${d.worst.map((id) => row(byId[id])).join("") || `<li class="hint">No bad pickups.</li>`}</ol></section>
      <section class="dr-panel"><h3>Waiver grades</h3>
        <table class="dr-grades"><thead><tr><th></th><th class="l">Team</th><th title="Pickups">Moves</th><th title="Season points scored by all of the team's pickups after they were picked up">Points</th>
          <th title="Great or good · bad">Hits / misses</th><th class="l">Best pickup</th></tr></thead><tbody>${grades}</tbody></table>
        <h3 class="dr-sub">Best pickups, last 3 weeks <span class="hint">(weeks ${rFrom}–${rTo})</span></h3><ol class="dr-list">${recent || `<li class="hint">No pickups in those weeks.</li>`}</ol></section>
    </div>
    <h3 class="mt-h">Pickups by week <span class="hint">· <span class="ww-key g-great">Great</span> <span class="ww-key g-good">Good</span> <span class="ww-key g-ok">OK</span> <span class="ww-key g-bad">Bad</span> · ★ = 10 best · hover for details${d.playoff_week <= d.weeks ? ` · shaded rows = fantasy playoffs (week ${d.playoff_week}+)` : ""}</span></h3>
    <div class="table-wrap"><table class="md-board ww-board">${head}<tbody>${body}</tbody></table></div>
    <p class="footnote"><b>Points</b> = the fantasy points the player scored from the week he was picked up to the end of the season (week ${d.weeks}), whether he started, sat on the bench, or was traded or dropped later. If someone picked him up again, his points from then on count for that later pickup instead.
      Grades compare him with this season's other pickups at his position: <b>Great</b> = top 10%, <b>Good</b> = next 20%, <b>OK</b> = middle 40%, <b>Bad</b> = bottom 30% or no points.
      <b>Best pickups, last 3 weeks</b> = pickups made in weeks ${rFrom}–${rTo}, the last 3 weeks scored, by points so far. Points use your league's scoring.</p>`;
}

// ---------- mock draft: every pick made by hand ----------
const MD = { mock: null, pos: "ALL", q: "", timer: null };
const MD_POS = ["ALL", "QB", "RB", "WR", "TE", "K", "DEF"];

// A new mock for the open league (Sleeper, CBS, ESPN or your own): its teams, in the order they
// picked in its latest draft when the app has it, with that draft's number of rounds.
function mdDefault() {
  const R = S.rosters, teams = R?.teams || [], season = R?.draft_seasons?.[0];
  const slot = {}; let rounds = 0;
  for (const lst of Object.values(R?.drafts || {})) for (const p of lst) {
    if (p.season !== season) continue;
    rounds = Math.max(rounds, p.round || 0);
    if (p.round === 1 && p.in_round) slot[p.roster_id] = p.in_round;
  }
  const ordered = teams.length && teams.every((t) => slot[t.roster_id]) ? [...teams].sort((a, b) => slot[a.roster_id] - slot[b.roster_id]) : teams;
  const mine = ordered.findIndex((t) => t.roster_id === R?.my_roster_id);
  return { teams: ordered.length || S.leagueTeams || 12, rounds: rounds || 15, order: "snake", my_slot: mine >= 0 ? mine + 1 : 1,
           source: "board", names: ordered.map((t) => t.name), picks: [] };
}
// Team (0-based) that makes overall pick i.
function mdSlotOf(i, m = MD.mock) {
  const round = Math.floor(i / m.teams), k = i % m.teams;
  return m.order === "snake" && round % 2 ? m.teams - 1 - k : k;
}
const mdName = (slot) => MD.mock.names[slot] || `Team ${slot + 1}`;
const mdPickLabel = (i) => `${Math.floor(i / MD.mock.teams) + 1}.${String(i % MD.mock.teams + 1).padStart(2, "0")}`;
const mdTotal = () => MD.mock.teams * MD.mock.rounds;

function mdSave() {
  clearTimeout(MD.timer);
  MD.timer = setTimeout(() => api("/api/mockdraft", { mock: MD.mock }).catch((e) => ($("#mdMeta").textContent = e.message)), 300);
}

// Player pool in draft order, with each player's rank overall and at his position.
function mdPool() {
  let rows = MD.mock.source === "rank" ? [...(S.data?.rows || [])].filter((r) => r.rank).sort((a, b) => a.rank - b.rank) : S.board;
  const posN = {};
  return rows.map((r, i) => ({ player_id: r.player_id, name: r.name, position: r.position, team: r.team,
    injury_status: r.injury_status, tier: r.tier, ovr: i + 1, posRank: (posN[r.position] = (posN[r.position] || 0) + 1) }));
}

async function loadMock() {
  if (!S.board.length) await loadBoard().catch(() => {});
  if (!MD.mock) {
    const saved = (await api("/api/mockdraft").catch(() => ({}))).mock;
    MD.mock = saved ? { ...mdDefault(), ...saved } : mdDefault();
  }
  renderMock2();
}

function renderMock2() {
  const m = MD.mock, total = mdTotal();
  m.picks = m.picks.slice(0, total);
  const pool = mdPool(), byId = Object.fromEntries(pool.map((p) => [p.player_id, p]));
  // Players drafted earlier may not be in the current pool (e.g. after switching source): keep their names from the board.
  for (const r of S.board) if (!byId[r.player_id]) byId[r.player_id] = { ...r, ovr: null, posRank: null };
  const taken = new Set(m.picks);
  const cur = m.picks.length, done = cur >= total, slot = done ? null : mdSlotOf(cur);

  $("#mdTeams").value = m.teams; $("#mdRounds").value = m.rounds; $("#mdOrder").value = m.order; $("#mdSource").value = m.source;
  $("#mdSlot").innerHTML = Array.from({ length: m.teams }, (_, s) => `<option value="${s + 1}" ${s + 1 === m.my_slot ? "selected" : ""}>${s + 1}: ${esc(mdName(s))}</option>`).join("");
  $("#mdPosSeg").innerHTML = MD_POS.map((p) => `<button data-mdpos="${p}" class="${p === MD.pos ? "on" : ""}">${p}</button>`).join("");

  // On the clock, and how far away your next pick is.
  let myNext = -1;
  for (let i = cur; i < total; i++) if (mdSlotOf(i) === m.my_slot - 1) { myNext = i; break; }
  $("#mdClock").innerHTML = done
    ? `<b>Draft complete.</b> <span class="dim">${total} picks made. Undo to change one, or restart.</span>`
    : `<span class="md-on${slot === m.my_slot - 1 ? " me" : ""}">On the clock: <b>${esc(mdName(slot))}</b></span>
       <span class="dim">Pick ${mdPickLabel(cur)} (${ordinal(cur + 1)} overall)</span>
       ${slot === m.my_slot - 1 ? `<span class="own mine">Your pick</span>` : myNext >= 0 ? `<span class="dim">· your next pick: ${mdPickLabel(myNext)}, ${myNext - cur} pick${myNext - cur === 1 ? "" : "s"} away</span>` : ""}`;
  $("#mdMeta").textContent = `${cur} of ${total} picks made`;

  // Available players.
  const q = MD.q.toLowerCase();
  const avail = pool.filter((p) => !taken.has(p.player_id) && (MD.pos === "ALL" || p.position === MD.pos)
    && (!q || (p.name || "").toLowerCase().includes(q) || (p.team || "").toLowerCase().includes(q)));
  $("#mdAvail thead").innerHTML = `<tr><th>#</th><th class="l">Player</th><th class="l">Pos</th><th class="l">Team</th><th class="l">League</th><th></th></tr>`;
  $("#mdAvail tbody").innerHTML = !pool.length
    ? `<tr><td colspan="6" class="dim l">No players yet. Click Sync first${m.source === "rank" ? ", then open the Rankings tab" : ""}.</td></tr>`
    : avail.slice(0, 200).map((p) => `<tr data-mdpick="${esc(p.player_id)}">
        <td class="dim">${p.ovr}</td>
        <td class="l name"><span class="who">${headshot(p.player_id, p.position, p.team)}<span><button type="button" class="linkbtn" data-open="${esc(p.player_id)}">${esc(p.name || p.player_id)}</button>${injBadge(p.injury_status)}</span></span></td>
        <td class="l">${posBadge(p.position)} <span class="dim small">${p.position}${p.posRank}</span></td>
        <td class="l dim">${p.position === "DEF" ? "" : teamTag(p.team)}</td>
        <td class="l">${ownerBadge(p.player_id)}</td>
        <td><button type="button" class="primary small-btn" data-mddraft="${esc(p.player_id)}" ${done ? "disabled" : ""}>Draft</button></td></tr>`).join("")
      + (avail.length > 200 ? `<tr><td colspan="6" class="dim l">${avail.length - 200} more: search or filter by position to find them.</td></tr>` : "");

  // Your team so far, by position.
  const mine = m.picks.map((pid, i) => ({ pid, i })).filter((x) => mdSlotOf(x.i) === m.my_slot - 1);
  const groups = {};
  for (const x of mine) { const p = byId[x.pid] || {}; (groups[p.position || "?"] ||= []).push({ ...x, p }); }
  $("#mdMine").innerHTML = mine.length
    ? ["QB", "RB", "WR", "TE", "K", "DEF"].concat(Object.keys(groups).filter((k) => !MD_POS.includes(k))).filter((k) => groups[k]).map((k) =>
        `<div class="md-grp"><div class="md-grp-h">${posBadge(k)} <span class="dim">${groups[k].length}</span></div>
          ${groups[k].map(({ p, pid, i }) => `<div class="md-mine-row"><span class="dim small">${mdPickLabel(i)}</span>
            <button type="button" class="linkbtn" data-open="${esc(pid)}">${esc(p.name || pid)}</button> <span class="dim small">${esc(p.team || "")}</span></div>`).join("")}</div>`).join("")
    : `<p class="hint">You're pick ${m.my_slot}. Your players show up here as you draft them.</p>`;

  // Board grid: rounds down, teams across.
  const head = `<thead><tr><th class="md-rd">Rd</th>${Array.from({ length: m.teams }, (_, s) =>
    `<th class="${s === m.my_slot - 1 ? "me" : ""}${s === slot ? " clock" : ""}"><button type="button" class="linkbtn md-name" data-mdrename="${s}" title="Rename">${esc(mdName(s))}</button></th>`).join("")}</tr></thead>`;
  const body = Array.from({ length: m.rounds }, (_, r) => {
    const cells = Array(m.teams);
    for (let k = 0; k < m.teams; k++) {
      const i = r * m.teams + k, s = mdSlotOf(i), pid = m.picks[i], p = pid ? byId[pid] || { name: pid } : null;
      cells[s] = `<td class="${s === m.my_slot - 1 ? "me" : ""}${i === cur ? " now" : ""}${p ? " pos-" + esc(p.position || "") : ""}">
        <span class="md-lbl">${mdPickLabel(i)}</span>${p ? `<button type="button" class="linkbtn" data-open="${esc(pid)}">${esc(p.name)}</button><span class="md-sub">${esc(p.position || "")} · ${esc(p.team || "FA")}</span>` : ""}</td>`;
    }
    return `<tr><th class="md-rd">${r + 1}</th>${cells.join("")}</tr>`;
  }).join("");
  $("#mdBoard").innerHTML = head + `<tbody>${body}</tbody>`;
}

function mdDraft(pid) {
  const m = MD.mock;
  if (m.picks.length >= mdTotal() || m.picks.includes(pid)) return;
  m.picks.push(pid);
  if (MD.q) { MD.q = ""; $("#mdSearch").value = ""; }
  mdSave(); renderMock2();
}
function mdSetting(changes) {
  const m = MD.mock;
  Object.assign(m, changes);
  m.my_slot = Math.min(Math.max(1, m.my_slot), m.teams);
  if (m.picks.length > mdTotal()) m.picks = m.picks.slice(0, mdTotal());
  mdSave(); renderMock2();
}

// ---------- prospects (next NFL draft, from ESPN's big board) ----------
const P = { data: null, view: "board", pos: "FAN", conf: "", q: "", sort: { key: "rank", asc: true }, loading: null };
const PROSP_POS = [
  ["FAN", "Fantasy", ["QB", "RB", "WR", "TE"]], ["ALL", "All", null], ["QB", "QB", ["QB"]], ["RB", "RB", ["RB", "FB"]],
  ["WR", "WR", ["WR"]], ["TE", "TE", ["TE"]], ["OL", "OL", ["OT", "OG", "C"]], ["DL", "DL", ["DT", "EDGE", "DE"]],
  ["LB", "LB", ["LB"]], ["DB", "DB", ["CB", "S"]],
];
const PROSP_STATS = {
  QB: [["pass_yd", "Pass Yd"], ["pass_td", "Pass TD"], ["pass_int", "INT"], ["cmp_pct", "Cmp %"], ["rush_yd", "Rush Yd"], ["rush_td", "Rush TD"]],
  RB: [["rush_att", "Rush"], ["rush_yd", "Rush Yd"], ["ypc", "Y/Car"], ["rush_td", "Rush TD"], ["rec", "Rec"], ["rec_yd", "Rec Yd"]],
  WR: [["rec", "Rec"], ["rec_yd", "Rec Yd"], ["ypr", "Y/Rec"], ["rec_td", "Rec TD"]],
  TE: [["rec", "Rec"], ["rec_yd", "Rec Yd"], ["ypr", "Y/Rec"], ["rec_td", "Rec TD"]],
  DEF: [["tkl", "Tkl"], ["tfl", "TFL"], ["sack", "Sacks"], ["def_int", "INT"], ["pd", "PD"]],
};
const statGroup = (pos) => PROSP_STATS[pos] ? pos : (pos === "FB" ? "RB" : ["DT", "EDGE", "DE", "LB", "CB", "S"].includes(pos) ? "DEF" : null);
const n0 = (v) => (v === undefined || v === null ? "–" : Number.isInteger(v) ? v.toLocaleString() : v.toFixed(1));
// Short college stat line, e.g. "94 rec · 1,572 yd · 20 TD".
function statLine(p) {
  const s = p.stats || {}, g = statGroup(p.position);
  const parts = {
    QB: [[s.pass_yd, "pass yd"], [s.pass_td, "TD"], [s.pass_int, "INT"], [s.rush_yd, "rush yd"]],
    RB: [[s.rush_yd, "rush yd"], [s.rush_td, "TD"], [s.rec, "rec"], [s.rec_yd, "rec yd"]],
    WR: [[s.rec, "rec"], [s.rec_yd, "yd"], [s.rec_td, "TD"]],
    TE: [[s.rec, "rec"], [s.rec_yd, "yd"], [s.rec_td, "TD"]],
    DEF: [[s.tkl, "tkl"], [s.tfl, "TFL"], [s.sack, "sacks"], [s.def_int, "INT"]],
  }[g] || [];
  const txt = parts.filter(([v]) => v).map(([v, l]) => `${n0(v)} ${l}`).join(" · ");
  return txt ? txt + (s.gp ? ` <span class="dim small">(${s.gp} g)</span>` : "") : `<span class="dim">–</span>`;
}
const collegeLogo = (p, size = "") => p.school_id ? `<img class="tlogo ${size}" src="/img/cfbt/${encodeURIComponent(p.school_id)}" alt="" loading="lazy">` : "";
const prospShot = (p, size = "") => p.athlete_id ? `<img class="hs ${size}" src="/img/cfbp/${encodeURIComponent(p.athlete_id)}" alt="" loading="lazy">` : "";
const pickLabel = (p) => p.proj_pick ? `${p.proj_round}.${String(p.proj_slot).padStart(2, "0")}` : "";
const projTag = (p) => p.proj_pick
  ? `<span class="proj" title="${esc(`Pick ${p.proj_pick} overall to ${p.proj_team}. ${p.proj_reason || ""}`)}"><b>${pickLabel(p)}</b> ${teamTag(p.proj_team)}</span>`
  : `<span class="dim" title="Beyond the projected picks">–</span>`;

async function loadProspects(refresh = false) {
  if (P.loading) return P.loading;
  $("#prospEmpty").classList.toggle("hidden", !!P.data);
  $("#prospMeta").textContent = refresh ? "Refreshing from ESPN…" : (P.data ? "" : "Loading…");
  P.loading = (async () => {
    try {
      P.data = await api("/api/prospects" + (refresh ? "?refresh=1" : ""));
      let fan = 0;
      for (const p of P.data.players) p.fan_rank = ["QB", "RB", "WR", "TE"].includes(p.position) ? ++fan : null;
      const confs = [...new Set(P.data.players.map((p) => p.conference).filter(Boolean))].sort();
      $("#prospConf").innerHTML = option("", "All conferences", P.conf) + confs.map((c) => option(c, c, P.conf)).join("");
    } catch (e) {
      $("#prospEmpty").innerHTML = `<h2>Couldn't load prospects</h2><p>${esc(e.message)}</p>`;
      $("#prospEmpty").classList.remove("hidden");
      $("#prospMeta").textContent = "";
      return;
    } finally { P.loading = null; }
    $("#prospEmpty").classList.add("hidden");
    renderProspects();
  })();
  return P.loading;
}

function prospMatch(p) {
  const allowed = PROSP_POS.find(([k]) => k === P.pos)[2];
  if (allowed && !allowed.includes(p.position)) return false;
  if (P.conf && p.conference !== P.conf) return false;
  const q = P.q.trim().toLowerCase();
  return !q || [p.name, p.school, p.conference, p.position, p.proj_team].some((v) => String(v || "").toLowerCase().includes(q));
}

function prospColumns() {
  const single = PROSP_STATS[P.pos] ? P.pos : P.pos === "DL" || P.pos === "LB" || P.pos === "DB" ? "DEF" : null;
  const cols = [
    { key: "rank", label: "#" }, { key: "fan_rank", label: "Fan." }, { key: "pos_rank", label: "Pos", l: true },
    { key: "name", label: "Prospect", l: true }, { key: "school", label: "School", l: true },
    { key: "conference", label: "Conf.", l: true }, { key: "class", label: "Class", l: true },
    { key: "height", label: "Ht" }, { key: "weight", label: "Wt" },
  ];
  if (single) PROSP_STATS[single].forEach(([k, label]) => cols.push({ key: "s." + k, label }));
  else cols.push({ key: "_stats", label: `${P.data?.draft_year - 1 || ""} college stats`, l: true, sort: false });
  cols.push({ key: "athl", label: "Athl.", l: true }, { key: "potential", label: "Potential", l: true },
    { key: "proj_pick", label: "Proj. pick", l: true });
  return cols;
}

// Athleticism bar for a prospect. Before the combine only height/weight are known: "build" only.
function prospAthl(p) {
  const a = p.athletic;
  if (!a) return athlBar(null, ["QB", "RB", "WR", "TE", "FB"].includes(p.position) ? "No height/weight" : "Only scored for QB, RB, WR and TE");
  if (!a.build_only) return athlBar(a.score, `Athleticism ${a.score}/100 from the ${a.combine_year} NFL Combine`);
  return `${athlBar(a.score, `Build only: ${a.score}/100 for a ${p.position} (${a.build_text}). Speed, jumps and agility are added after the NFL Combine in late February.`)}<small class="dim build-tag">build</small>`;
}

function prospAthlPanel(p) {
  const a = p.athletic;
  if (!a || !a.build_only) return athlPanel(a, p.position === "FB" ? "RB" : p.position);
  const pc = a.pct;
  const rows = [["Height", feetIn(a.drills.height), pc.height], ["Weight", a.drills.weight ? Math.round(a.drills.weight) + " lb" : "–", pc.weight],
    ["Build for a " + p.position, "", pc.build, a.build_text]];
  return `<details class="wx fold"><summary><h3>Athleticism</h3>${athlBar(a.score)}<span class="hint">build only, until the combine</span></summary>
    <p class="hint small">The ${P.data.draft_year} NFL Combine is in late February. Until then only height and weight (ESPN's listing) are known, so this is the build score alone:
      how well the frame fits the position compared with every ${esc(p.position)} at the Combine since 2000. Once nflverse publishes the results, speed, jumps and agility are added automatically and this becomes the full score, as on the Rankings tab.</p>
    <table class="drills"><tbody>${rows.map(([label, val, pct, note]) => `<tr><td class="l">${label}${note ? ` <span class="dim small">${note}</span>` : ""}</td><td>${val}</td>
      <td class="l">${pct != null ? athlBar(Math.round(pct), `${label}: more than ${Math.round(pct)}% of ${p.position}s`) : "–"}</td></tr>`).join("")}</tbody></table></details>`;
}

async function setProspectPotential(id, key) {
  const p = P.data?.players.find((x) => x.id === id); if (!p) return;
  const next = p.potential === key ? null : key, before = p.potential;
  p.potential = next;
  $("#potentialMenu").outerHTML = potentialHtml(next);
  try { await api("/api/prospects/potential", { id, potential: next }); }
  catch (e) { p.potential = before; $("#potentialMenu").outerHTML = potentialHtml(before); alert("Couldn't save: " + e.message); }
  renderProspects();
}

function renderProspects() {
  renderPosSeg2();
  if (!P.data) return;
  const rows = P.data.players.filter(prospMatch);
  $("#prospBoardWrap").classList.toggle("hidden", P.view !== "board");
  $("#mockWrap").classList.toggle("hidden", P.view !== "mock");
  const when = new Date(P.data.fetched_at * 1000).toLocaleString();
  $("#prospMeta").textContent = `${P.data.draft_year} NFL Draft · ${rows.length} of ${P.data.players.length} prospects · ESPN board as of ${when}`
    + (P.data.stale ? " · offline, showing saved copy" : "") + (P.data.mock_error ? " · no standings, so no mock draft" : "");
  if (P.view === "mock") return renderMock(rows);

  const cols = prospColumns();
  const potOrder = { elite: 1, star: 2, flex: 3, backup: 4 };
  const val = (p, k) => k.startsWith("s.") ? p.stats?.[k.slice(2)]
    : k === "pos_rank" ? (p.position || "") + String(p.pos_rank).padStart(3, "0")
    : k === "potential" ? potOrder[p.potential] : p[k];
  const dir = P.sort.asc ? 1 : -1;
  rows.sort((a, b) => {
    const x = val(a, P.sort.key), y = val(b, P.sort.key);
    if (x == null && y == null) return a.rank - b.rank;
    if (x == null) return 1; if (y == null) return -1;
    return (typeof x === "string" ? x.localeCompare(y) : x - y) * dir || a.rank - b.rank;
  });
  $("#prospTable thead").innerHTML = "<tr>" + cols.map((c) =>
    `<th data-key="${c.key}" class="${c.l ? "l" : ""} ${P.sort.key === c.key ? "sorted" + (P.sort.asc ? " asc" : "") : ""}">${esc(c.label)}</th>`).join("") + "</tr>";
  $("#prospTable tbody").innerHTML = rows.map((p) => `<tr data-prospect="${esc(p.id)}">${cols.map((c) => {
    switch (c.key) {
      case "rank": return `<td><b>${p.rank ?? "–"}</b></td>`;
      case "fan_rank": return `<td class="dim">${p.fan_rank ?? ""}</td>`;
      case "pos_rank": return `<td class="l">${posBadge(p.position)} <span class="dim small">${p.pos_rank ?? ""}</span></td>`;
      case "name": return `<td class="l name"><span class="who">${prospShot(p)}<span>${esc(p.name)}</span></span></td>`;
      case "school": return `<td class="l"><span class="team-tag">${collegeLogo(p)}${esc(p.school || "–")}</span></td>`;
      case "conference": return `<td class="l dim">${esc(p.conference || "–")}</td>`;
      case "class": return `<td class="l dim">${esc(p.class || "–")}</td>`;
      case "height": return `<td>${feetIn(p.height)}</td>`;
      case "weight": return `<td>${p.weight ? Math.round(p.weight) : "–"}</td>`;
      case "_stats": return `<td class="l statline">${statLine(p)}</td>`;
      case "proj_pick": return `<td class="l">${projTag(p)}</td>`;
      case "athl": return `<td class="l">${prospAthl(p)}</td>`;
      case "potential": return `<td class="l">${potentialTag(p.potential)}</td>`;
      default: return `<td>${n0(p.stats?.[c.key.slice(2)])}</td>`;
    }
  }).join("")}</tr>`).join("") || `<tr><td colspan="${cols.length}" class="l dim">No prospects match.</td></tr>`;
}

function renderPosSeg2() {
  $("#prospPosSeg").innerHTML = PROSP_POS.map(([k, label, list]) =>
    `<button data-ppos="${k}" class="${P.pos === k ? "on" : ""}" title="${list ? list.join(", ") : "Every position"}">${label}</button>`).join("");
}

function renderMock(rows) {
  const show = new Set(rows.map((p) => p.id));
  const byId = Object.fromEntries(P.data.players.map((p) => [p.id, p]));
  const picks = P.data.picks.filter((k) => show.has(k.prospect));
  if (!picks.length) {
    $("#mockWrap").innerHTML = `<p class="hint">${P.data.mock_error ? "Couldn't load NFL standings, so there's no projected draft order. " + esc(P.data.mock_error) : "No picks match."}</p>`;
    return;
  }
  const rounds = {};
  picks.forEach((k) => (rounds[k.round] ||= []).push(k));
  $("#mockWrap").innerHTML = Object.entries(rounds).map(([r, list]) => `<section class="mock-round"><h3>Round ${r}</h3>
    <ol>${list.map((k) => { const p = byId[k.prospect]; return `<li data-prospect="${esc(p.id)}" class="${["QB", "RB", "WR", "TE"].includes(p.position) ? "fan" : ""}">
      <span class="mk-pick">${k.round}.${String(k.pick).padStart(2, "0")}<small>#${k.overall}</small></span>
      <span class="mk-team">${teamLogo(k.team)}<b>${esc(k.team)}</b><small class="dim">${esc(k.record)}</small></span>
      <span class="who">${prospShot(p)}<span><b>${esc(p.name)}</b> ${potentialTag(p.potential)}<br><span class="dim small">${esc(p.school || "")}${p.conference ? " · " + esc(p.conference) : ""}</span></span></span>
      <span>${posBadge(p.position)} <span class="dim small">${p.position}${p.pos_rank ?? ""} · board #${p.rank}</span></span>
      <span class="mk-why small dim">${esc(k.reason)}</span></li>`; }).join("")}</ol></section>`).join("");
}

function openProspect(id) {
  const p = P.data?.players.find((x) => x.id === id); if (!p) return;
  const g = statGroup(p.position);
  const stats = g ? PROSP_STATS[g].filter(([k]) => p.stats?.[k] !== undefined) : [];
  const kpis = [["Big board", "#" + (p.rank ?? "–")], ["Pos rank", `${p.position}${p.pos_rank ?? ""}`],
    ["Fantasy rank", p.fan_rank ? "#" + p.fan_rank : "–"], ["Proj. pick", p.proj_pick ? `${pickLabel(p)} (#${p.proj_pick})` : "–"],
    ["Games", p.stats?.gp ?? "–"]];
  S.playerId = null; P.openId = id;
  $("#playerBody").innerHTML = `
    <div class="pl-head">${prospShot(p, "big")}<h2>${esc(p.name)}</h2>${posBadge(p.position)}
      <span class="dim"><span class="team-tag">${collegeLogo(p)}${esc(p.school || "")}</span>${p.conference ? " · " + esc(p.conference) : ""}${p.class ? " · " + esc(p.class) : ""}${p.height ? " · " + feetIn(p.height) : ""}${p.weight ? " · " + Math.round(p.weight) + " lb" : ""}</span></div>
    <div class="kpis">${kpis.map(([k, v]) => `<div class="kpi"><div class="v">${esc(v)}</div><div class="k">${esc(k)}</div></div>`).join("")}</div>
    ${potentialHtml(p.potential)}
    ${prospAthlPanel(p)}
    ${p.proj_pick ? `<section class="wx"><h3>Projected landing spot</h3>
      <p class="land">${teamLogo(p.proj_team, "big")}<span><b>${esc(p.proj_team)}</b>, round ${p.proj_round}, pick ${p.proj_slot} (${p.proj_pick} overall)<br>
      <span class="hint">${esc(p.proj_reason)}</span></span></p></section>` : ""}
    ${p.report ? `<section class="wx"><h3>Scouting report</h3><blockquote class="report">${esc(p.report)}</blockquote><p class="hint small">From ESPN's draft big board.</p></section>` : ""}
    <section class="wx"><h3>${P.data.draft_year - 1} college season</h3>
      ${stats.length ? `<table class="drills"><tbody>${stats.map(([k, label]) => `<tr><td class="l">${label}</td><td>${n0(p.stats[k])}</td></tr>`).join("")}</tbody></table>`
        : `<p class="hint">No stats for this position.</p>`}</section>`;
  $("#playerDlg").showModal();
}

// ---------- events ----------
function bind() {
  $("#prospViewSeg").addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    P.view = b.dataset.pview;
    document.querySelectorAll("#prospViewSeg button").forEach((x) => x.classList.toggle("on", x === b));
    renderProspects();
  });
  $("#prospPosSeg").addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    P.pos = b.dataset.ppos;
    if (P.sort.key.startsWith("s.")) P.sort = { key: "rank", asc: true };
    renderProspects();
  });
  $("#prospConf").addEventListener("change", (e) => { P.conf = e.target.value; renderProspects(); });
  $("#prospSearch").addEventListener("input", (e) => { P.q = e.target.value; renderProspects(); });
  $("#prospRefresh").addEventListener("click", () => loadProspects(true));
  $("#prospTable thead").addEventListener("click", (e) => {
    const th = e.target.closest("th"); if (!th) return;
    const col = prospColumns().find((c) => c.key === th.dataset.key);
    if (!col || col.sort === false) return;
    const ascDefault = ["rank", "fan_rank", "pos_rank", "name", "school", "conference", "class", "proj_pick", "potential"].includes(col.key);
    P.sort = P.sort.key === col.key ? { key: col.key, asc: !P.sort.asc } : { key: col.key, asc: ascDefault };
    renderProspects();
  });
  $("#view-prospects").addEventListener("click", (e) => {
    const el = e.target.closest("[data-prospect]");
    if (el && !e.target.closest("thead")) openProspect(el.dataset.prospect);
  });

  document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach((x) => x.classList.toggle("active", x === t));
    document.querySelectorAll(".view").forEach((v) => v.classList.toggle("hidden", v.id !== "view-" + t.dataset.view));
    if (t.dataset.view === "board") renderBoard();
    else if (t.dataset.view === "prospects") { if (P.data) renderProspects(); else loadProspects(); }
    else if (t.dataset.view === "myteam") { if (MT.data) renderMyTeam(); loadMyTeam(); }  // league settings may have changed
    else if (t.dataset.view === "mock") loadMock();
    // Every tab opens on the current (most recent) season; an older season picked earlier is dropped.
    else if (t.dataset.view === "draftreview") {
      if (DR.data && !DR.older) renderDraftReview(); else { DR.older = false; loadDraftReview(DR.data?.league_id); }
    } else if (t.dataset.view === "standings") {
      if (ST.data && !ST.older) renderStandings(); else { ST.older = false; loadStandings(); }
    } else if (t.dataset.view === "waivers") {
      if (WW.data && !WW.older) renderWaivers(); else { WW.older = false; loadWaivers(WW.data?.league_id); }
    } else {
      const opts = [...$("#season").options].map((o) => o.value);
      const latest = opts.find((s) => S.status?.seasons?.[s]) || opts[0];
      if (latest && S.season !== latest) { S.season = latest; $("#season").value = latest; resetWeeks(); loadRankings(); }
      else renderRankings();
    }
  }));

  // Draft analyzer
  $("#drLoad").addEventListener("click", () => loadDraftReview($("#drLeague").value.trim()));
  $("#drLeague").addEventListener("keydown", (e) => { if (e.key === "Enter") loadDraftReview(e.target.value.trim()); });
  $("#drSeason").addEventListener("change", (e) => { DR.older = true; loadDraftReview(DR.data?.league_id, e.target.value); });
  $("#drColor").addEventListener("change", (e) => { DR.color = e.target.value; renderDraftReview(); });
  $("#view-draftreview").addEventListener("click", (e) => {
    const o = e.target.closest("[data-open]"); if (o) openPlayer(o.dataset.open);
  });

  // League pills, and deleting a league (League settings only)
  $("#leaguePills").addEventListener("click", leaguePillClick);
  $("#deleteStart").addEventListener("click", () => { $("#deleteStep1").classList.add("hidden"); $("#deleteStep2").classList.remove("hidden"); $("#deleteNo").focus(); });
  $("#deleteNo").addEventListener("click", () => { $("#deleteStep2").classList.add("hidden"); $("#deleteStep1").classList.remove("hidden"); });
  $("#deleteYes").addEventListener("click", deleteActiveLeague);
  $("#leaguePills").addEventListener("submit", leagueConnectSubmit);

  // Redraft / Dynasty
  $("#modeSwitch").addEventListener("click", (e) => { const b = e.target.closest("[data-app-mode]"); if (b) switchAppMode(b.dataset.appMode); });

  // Standings
  $("#stSeg").addEventListener("click", (e) => { const b = e.target.closest("[data-st]"); if (b) { ST.view = b.dataset.st; renderStandings(); } });
  $("#stSeason").addEventListener("change", (e) => { ST.older = true; loadStandings(e.target.value); });

  // Waiver wizard
  $("#wwLoad").addEventListener("click", () => loadWaivers($("#wwLeague").value.trim()));
  $("#wwLeague").addEventListener("keydown", (e) => { if (e.key === "Enter") loadWaivers(e.target.value.trim()); });
  $("#wwSeason").addEventListener("change", (e) => { WW.older = true; loadWaivers(WW.data?.league_id, e.target.value); });
  $("#wwFilter").addEventListener("change", (e) => { WW.filter = e.target.value; renderWaivers(); });
  $("#view-waivers").addEventListener("click", (e) => {
    const o = e.target.closest("[data-open]"); if (o) openPlayer(o.dataset.open);
  });

  // Mock draft
  const mdNum = (el, key) => el.addEventListener("change", () => {
    const v = parseInt(el.value, 10);
    if (!Number.isFinite(v)) return renderMock2();
    const lim = key === "teams" ? [2, 32] : [1, 40];
    const n = Math.min(lim[1], Math.max(lim[0], v));
    if (MD.mock.picks.length > 0 && key === "teams" && n !== MD.mock.teams
        && !confirm("Changing the number of teams reshuffles who made each pick. Keep going?")) return renderMock2();
    mdSetting({ [key]: n });
  });
  mdNum($("#mdTeams"), "teams"); mdNum($("#mdRounds"), "rounds");
  $("#mdOrder").addEventListener("change", (e) => mdSetting({ order: e.target.value }));
  $("#mdSlot").addEventListener("change", (e) => mdSetting({ my_slot: +e.target.value }));
  $("#mdSource").addEventListener("change", (e) => mdSetting({ source: e.target.value }));
  $("#mdUndo").addEventListener("click", () => { if (MD.mock.picks.length) { MD.mock.picks.pop(); mdSave(); renderMock2(); } });
  $("#mdReset").addEventListener("click", () => {
    if (!MD.mock.picks.length || confirm("Clear all picks and start the draft over?")) mdSetting({ picks: [] });
  });
  $("#mdSearch").addEventListener("input", (e) => { MD.q = e.target.value; renderMock2(); });
  $("#view-mock").addEventListener("click", (e) => {
    const pos = e.target.closest("[data-mdpos]"); if (pos) { MD.pos = pos.dataset.mdpos; return renderMock2(); }
    const d = e.target.closest("[data-mddraft]"); if (d) return mdDraft(d.dataset.mddraft);
    const o = e.target.closest("[data-open]"); if (o) return openPlayer(o.dataset.open);
    const rn = e.target.closest("[data-mdrename]");
    if (rn) {
      const s = +rn.dataset.mdrename, name = prompt("Team name", mdName(s));
      if (name != null) { const names = [...MD.mock.names]; names[s] = name.trim(); mdSetting({ names }); }
    }
  });
  $("#mdAvail").addEventListener("dblclick", (e) => {
    const tr = e.target.closest("[data-mdpick]"); if (tr) mdDraft(tr.dataset.mdpick);
  });
  $("#syncBtn").addEventListener("click", () => startSync());
  $("#emptySync").addEventListener("click", () => startSync());
  $("#modeSeg").addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    S.mode = b.dataset.mode;
    document.querySelectorAll("#modeSeg button").forEach((x) => x.classList.toggle("on", x === b));
    S.sort = defaultSort();
    resetWeeks(); loadRankings();
  });
  $("#season").addEventListener("change", (e) => { S.season = e.target.value; resetWeeks(); loadRankings(); });
  $("#weekFrom").addEventListener("change", (e) => { S.from = +e.target.value; loadRankings(); });
  $("#weekTo").addEventListener("change", (e) => { S.to = +e.target.value; loadRankings(); });
  $("#quickWeeks").addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    S.from = +b.dataset.from; S.to = +b.dataset.to; weekOptions(); loadRankings();
  });
  $("#metric").addEventListener("change", (e) => { S.metric = e.target.value; loadRankings(); });
  $("#minGames").addEventListener("change", (e) => { S.minGames = Math.max(1, +e.target.value || 1); loadRankings(); });
  $("#posSeg").addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    S.pos = b.dataset.pos; renderPosSeg($("#posSeg"), S.pos);
    if (S.sort.key.startsWith("s.")) S.sort = defaultSort();
    renderRankings();
  });
  $("#search").addEventListener("input", (e) => { S.q = e.target.value; renderRankings(); });
  $("#rankTable thead").addEventListener("click", (e) => {
    const th = e.target.closest("th"); if (!th) return;
    const col = columns().find((c) => c.key === th.dataset.key);
    if (!col || col.sort === false) return;
    const ascDefault = ["rank", "dyn_rank", "age", "pos_rank", "tier", "name", "team", "opponent", "stdev", "sos_rank"].includes(col.key);
    S.sort = S.sort.key === col.key ? { key: col.key, asc: !S.sort.asc } : { key: col.key, asc: ascDefault };
    renderRankings();
  });
  $("#rankTable tbody").addEventListener("click", (e) => {
    const tr = e.target.closest("tr[data-pid]");
    if (tr) openPlayer(tr.dataset.pid);
  });

  // A player with no headshot shows a plain placeholder; a missing logo is just hidden.
  document.addEventListener("error", (e) => {
    const img = e.target;
    if (img.tagName !== "IMG") return;
    if (img.classList.contains("hs")) img.classList.add("noimg");
    else if (img.classList.contains("tlogo")) img.remove();
  }, true);

  // Potential in the player profile. Clicking the current value again clears it.
  $("#playerBody").addEventListener("click", (e) => {
    const b = e.target.closest("[data-potential]"); if (!b) return;
    if (P.openId) return setProspectPotential(P.openId, b.dataset.potential);
    const pid = S.playerId, entry = S.board.find((x) => x.player_id === pid);
    if (!entry) return;
    entry.potential = entry.potential === b.dataset.potential ? null : b.dataset.potential;
    $("#potentialMenu").outerHTML = potentialMenu(pid);
    saveBoard();
  });

  // Star ratings in the player profile. Clicking the current value again clears it.
  $("#playerBody").addEventListener("click", (e) => {
    const b = e.target.closest("[data-star]"); if (!b) return;
    const entry = S.board.find((x) => x.player_id === b.dataset.star);
    if (!entry) return;
    entry.ratings = entry.ratings || {};
    const n = +b.dataset.n, key = b.dataset.cat;
    if (entry.ratings[key] === n) delete entry.ratings[key]; else entry.ratings[key] = n;
    $("#ratingsBox").outerHTML = ratingsPanel(entry.player_id, $("#ratingsBox").open);
    saveBoard();
  });

  // Board
  $("#boardPosSeg").addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    S.boardPos = b.dataset.pos; renderBoard();
  });
  $("#resetBoard").addEventListener("click", resetBoard);
  $("#boardSearch").addEventListener("input", (e) => { S.boardQ = e.target.value; renderBoard(); });
  $("#boardFlag").addEventListener("change", (e) => { S.boardFlag = e.target.value; renderBoard(); });
  const board = $("#board");
  board.addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    if (b.dataset.open) return openPlayer(b.dataset.open);
    if (b.dataset.flag) {
      const r = S.board[+b.dataset.fi];
      if (b.dataset.flag === "cycle") {
        const cur = r.flag === "red" || r.flag === "green" ? r.flag : "";
        r.flag = FLAG_CYCLE[cur] || null;
      } else r.flag = r.flag === "sleep" ? null : "sleep";
      b.closest(".flags").outerHTML = flagButtons(+b.dataset.fi, r.flag);
      saveBoard();
      return;
    }
    if (b.dataset.up) moveItem(+b.dataset.up, +b.dataset.up - 1);
    else if (b.dataset.down) moveItem(+b.dataset.down, +b.dataset.down + 1);
    else if (b.dataset.tier) { renumberTiers(+b.dataset.tier); renderBoard(); saveBoard(); }
  });
  // Type a rank number to jump a player straight there (Enter or leaving the box).
  board.addEventListener("change", (e) => {
    if (e.target.dataset.rank === undefined) return;
    const from = +e.target.dataset.rank;
    const to = Math.min(S.board.length, Math.max(1, Math.round(+e.target.value) || from + 1)) - 1;
    if (to === from) { e.target.value = from + 1; return; }
    moveItem(from, to);
  });
  board.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && e.target.dataset.rank !== undefined) e.target.blur();
  });
  board.addEventListener("input", (e) => {
    if (e.target.dataset.note !== undefined) { S.board[+e.target.dataset.note].note = e.target.value; saveBoard(); }
  });
  let dragFrom = null;
  board.addEventListener("dragstart", (e) => {
    const li = e.target.closest("li[data-i]"); if (!li) return;
    dragFrom = +li.dataset.i; li.classList.add("dragging"); e.dataTransfer.effectAllowed = "move";
  });
  board.addEventListener("dragover", (e) => {
    const li = e.target.closest("li[data-i]"); if (!li || dragFrom === null) return;
    e.preventDefault();
    board.querySelectorAll(".drop-above").forEach((x) => x.classList.remove("drop-above"));
    li.classList.add("drop-above");
  });
  board.addEventListener("drop", (e) => {
    const li = e.target.closest("li[data-i]"); if (!li || dragFrom === null) return;
    e.preventDefault();
    let to = +li.dataset.i;
    if (dragFrom < to) to -= 1;
    moveItem(dragFrom, to);
  });
  board.addEventListener("dragend", () => { dragFrom = null; renderBoard(); });

  // League
  $("#leagueBtn").addEventListener("click", openLeague);
  $("#mtConnect").addEventListener("click", openLeague);
  $("#mtTeam").addEventListener("change", async (e) => {
    try { rosterChanged((await api("/api/league/myteam", { roster_id: e.target.value || null })).rosters); }
    catch (err) { $("#mtMeta").textContent = err.message; }
  });
  $("#mtType").addEventListener("change", async (e) => {
    // The type decides whether keepers apply, so reload rosters too (that also reloads this tab).
    try { await api("/api/league/type", { type: e.target.value || null }); rosterChanged((await api("/api/league/rosters")).rosters); }
    catch (err) { $("#mtMeta").textContent = err.message; }
  });
  // Keepers switch: on/off and how many; the board and profiles pick it up from the reloaded rosters.
  const saveKeepers = async (on) => {
    const max = $("#mtKeepMax").value;
    try { rosterChanged((await api("/api/league/keepers", { on, max: on === null ? null : (max === "" ? null : +max) })).rosters); showKeeperSwitch(); }
    catch (err) { $("#leagueMsg").textContent = err.message; $("#leagueMsg").className = "msg err"; }
  };
  $("#mtKeepers").addEventListener("change", (e) => saveKeepers(e.target.checked));
  $("#mtKeepMax").addEventListener("change", () => saveKeepers(true));
  $("#mtKeepAuto").addEventListener("click", () => saveKeepers(null));
  $("#mtRefresh").addEventListener("click", async () => {
    $("#mtMeta").textContent = "Refreshing rosters…";
    try { rosterChanged((await api("/api/league/rosters/refresh", {})).rosters); }
    catch (err) { $("#mtMeta").textContent = err.message; }
  });
  // Keeper on/off buttons (roster table and player profile). Capture so the row's own click doesn't open the profile.
  document.addEventListener("click", (e) => {
    const c = e.target.closest("[data-keep-block]"); if (!c) return;
    e.stopPropagation(); setKeeperBlocked(c.dataset.keepBlock, c.getAttribute("aria-pressed") !== "true");
  });
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-keeper]"); if (!b) return;
    e.stopPropagation(); e.preventDefault();
    toggleKeeper(b.dataset.keeper);
  }, true);
  $("#mtBody").addEventListener("click", (e) => {
    const el = e.target.closest("[data-pid]");
    if (el) openPlayer(el.dataset.pid);
  });
  const leagueErr = (e) => { $("#leagueMsg").textContent = e.message; $("#leagueMsg").className = "msg err"; };
  const connect = async (leagueId, userId) => {
    $("#leagueMsg").textContent = "Connecting…"; $("#leagueMsg").className = "msg";
    try {
      const d = await api("/api/league/import", { league_id: leagueId, user_id: userId || null });
      $("#leagueId").value = d.config.league_id;
      rosterChanged(d.rosters);
      const mine = d.rosters?.my_roster_id ? S.teamById[d.rosters.my_roster_id]?.name : null;
      await afterLeagueChange(d.config, `Connected ${d.config.name}.` + (mine ? ` Your team: ${mine}.` : " Choose your team below."));
    } catch (e) { leagueErr(e); }
  };
  $("#importLeague").addEventListener("click", () => connect($("#leagueId").value.trim()));
  $("#findLeagues").addEventListener("click", async () => {
    const name = $("#sleeperUser").value.trim();
    $("#leagueList").innerHTML = `<span class="hint">Looking up ${esc(name)}…</span>`;
    try {
      const d = await api(`/api/league/find?username=${encodeURIComponent(name)}`);
      localStorage.setItem("sleeperUser", name);
      S.sleeperUserId = d.user.user_id;
      $("#leagueList").innerHTML = d.leagues.length
        ? d.leagues.map((l) => `<button class="league-pick" data-league="${esc(l.league_id)}"><b>${esc(l.name)}</b><span class="dim">${l.teams} teams · ${esc(l.scoring)} · ${esc(l.status || "")}</span></button>`).join("")
        : `<span class="hint">${esc(d.user.display_name)} isn't in any NFL leagues for ${esc(d.season)}.</span>`;
    } catch (e) { $("#leagueList").innerHTML = ""; leagueErr(e); }
  });
  $("#sleeperUser").addEventListener("keydown", (e) => { if (e.key === "Enter") $("#findLeagues").click(); });
  $("#leagueList").addEventListener("click", (e) => {
    const b = e.target.closest("[data-league]"); if (b) connect(b.dataset.league, S.sleeperUserId);
  });
  $("#myTeam").addEventListener("change", async (e) => {
    try { rosterChanged((await api("/api/league/myteam", { roster_id: e.target.value || null })).rosters); }
    catch (err) { leagueErr(err); }
  });
  $("#refreshRosters").addEventListener("click", async () => {
    $("#rosterAge").textContent = "Refreshing…";
    try { rosterChanged((await api("/api/league/rosters/refresh", {})).rosters); }
    catch (err) { leagueErr(err); }
  });
  document.querySelectorAll("[data-avail]").forEach((sel) => sel.addEventListener("change", (e) => {
    S.avail = e.target.value;
    document.querySelectorAll("[data-avail]").forEach((s) => (s.value = S.avail));
    renderRankings(); renderBoard();
  }));
  // Your own league
  $("#customOpen").addEventListener("click", () => openCustom().catch((e) => { $("#leagueMsg").textContent = e.message; $("#leagueMsg").className = "msg err"; }));
  $("#customUse").addEventListener("click", async () => {
    try {
      const r = await api("/api/league/custom/use", {});
      rosterChanged(r.rosters);
      await afterLeagueChange(r.config, `Now using your league “${r.config.name}”.`);
      showCustomInfo(r.config, (await api("/api/league/custom")).custom);
    } catch (e) { $("#leagueMsg").textContent = e.message; $("#leagueMsg").className = "msg err"; }
  });
  $("#clSave").addEventListener("click", saveCustom);
  $("#clType").addEventListener("change", (e) => { CL.data.league_type = e.target.value; $("#clKeepWrap").classList.toggle("hidden", e.target.value !== "keeper"); });
  $("#clAddTeam").addEventListener("click", () => {
    clCollect();
    const d = CL.data;
    if (d.teams.length >= 32) return;
    const rid = Math.max(0, ...d.teams.map((t) => t.roster_id)) + 1;
    d.teams.push({ roster_id: rid, name: `Team ${d.teams.length + 1}`, owner: "", players: [] });
    renderCustom();
    document.querySelector(`[data-clname="${rid}"]`)?.select();
  });
  const cdlg = $("#customDlg");
  cdlg.addEventListener("input", (e) => {
    const t = e.target, d = CL.data;
    if (t.dataset.clname) d.teams.find((x) => x.roster_id === +t.dataset.clname).name = t.value;
    else if (t.dataset.clowner) d.teams.find((x) => x.roster_id === +t.dataset.clowner).owner = t.value;
    else if (t.dataset.clsearch) { clearTimeout(CL.timer); CL.timer = setTimeout(() => clSearch(t).catch(() => {}), 200); }
  });
  cdlg.addEventListener("keydown", (e) => {
    // Enter in a search box adds the top match.
    if (e.key !== "Enter" || !e.target.dataset.clsearch) return;
    e.preventDefault();
    const first = document.querySelector(`[data-clresults="${e.target.dataset.clsearch}"] [data-cladd]`);
    if (first) first.click();
  });
  cdlg.addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    const d = CL.data;
    if (b.dataset.cladd) { clCollect(); return clAdd(+b.dataset.cladd, CL.results[b.dataset.pid]); }
    if (b.dataset.cldrop) {
      clCollect();
      const t = d.teams.find((x) => x.roster_id === +b.dataset.cldrop);
      t.players = t.players.filter((x) => x !== b.dataset.pid);
      return renderCustom();
    }
    if (b.dataset.clmine) { clCollect(); d.my_roster_id = +b.dataset.clmine; return renderCustom(); }
    if (b.dataset.clremove) {
      const t = d.teams.find((x) => x.roster_id === +b.dataset.clremove);
      if (d.teams.length <= 2) { $("#clMsg").textContent = "A league needs at least 2 teams."; return; }
      if (t.players.length && !confirm(`Remove ${t.name} and its ${t.players.length} players?`)) return;
      clCollect();
      d.teams = d.teams.filter((x) => x !== t);
      if (d.my_roster_id === t.roster_id) d.my_roster_id = null;
      return renderCustom();
    }
  });

  $("#savePreset").addEventListener("click", async () => {
    const roster = [];
    document.querySelectorAll("[data-slot]").forEach((i) => { for (let n = 0; n < +i.value; n++) roster.push(i.dataset.slot); });
    try {
      const d = await api("/api/league", { source: "preset", preset: $("#presetSel").value, teams: +$("#teamsInput").value, roster });
      rosterChanged(null); // a standard format has no rosters
      await afterLeagueChange(d.config, "Saved. Sleeper league disconnected.");
    } catch (e) { $("#leagueMsg").textContent = e.message; $("#leagueMsg").className = "msg err"; }
  });
}

// ---------- scores ticker in the header ----------
let tickerTimer = null;
async function loadTicker() {
  clearTimeout(tickerTimer);
  let d;
  try { d = await api("/api/scores"); } catch { tickerTimer = setTimeout(loadTicker, 5 * 60e3); return; }
  const games = d.games || [];
  if (!games.length) { $("#ticker").classList.add("hidden"); tickerTimer = setTimeout(loadTicker, 30 * 60e3); return; }
  const when = (iso) => {
    const t = new Date(iso);
    return `${t.toLocaleDateString([], { weekday: "short" })} ${t.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}`;
  };
  const side = (s, g) => {
    const res = g.state === "post" ? (s.winner ? "win" : "lose") : "";
    return `<span class="tk-team ${res}" title="${esc(s.name)}${s.record ? ` (${esc(s.record)})` : ""}">${teamLogo(s.team)}<b>${esc(s.team)}</b>${g.state === "pre" ? (s.record ? `<span class="tk-score dim">${esc(s.record)}</span>` : "") : `<span class="tk-score">${esc(s.score ?? "")}</span>`}</span>`;
  };
  const status = (g) => g.state === "post" ? `<span class="final">${esc(g.detail || "Final")}</span>`
    : g.state === "in" ? `<span class="live">${esc(g.detail)}</span>${g.broadcast ? `<span class="tv">${esc(g.broadcast)}</span>` : ""}`
    : `<span>${esc(when(g.kickoff))}</span>${g.broadcast ? `<span class="tv">${esc(g.broadcast)}</span>` : ""}`;
  const html = games.map((g) => `<div class="tk-game"><div class="tk-teams">${side(g.away, g)}${side(g.home, g)}</div><div class="tk-status">${status(g)}</div></div>`).join("");
  $("#tickerLabel").textContent = `${d.label}`;
  $("#tickerTrack").innerHTML = html + html;  // two copies, so the scroll loops seamlessly
  $("#tickerTrack").style.setProperty("--ticker-dur", `${Math.max(30, games.length * 5)}s`);
  $("#ticker").classList.remove("hidden");
  // Refresh every minute while a game is on, otherwise every 10 minutes.
  tickerTimer = setTimeout(loadTicker, games.some((g) => g.state === "in") ? 60e3 : 10 * 60e3);
}

async function init() {
  bind();
  renderPosSeg($("#posSeg"), S.pos);
  loadTicker();
  try {
    await loadStatus();
    loadLeaguePills();
    const lg = await api("/api/league");
    S.leagueTeams = lg.config.teams;
    if (["sleeper", "custom", "cbs", "espn"].includes(lg.config.source)) {
      try { setRosters((await api("/api/league/rosters")).rosters); } catch { setRosters(null); } // offline: no ownership
    }
    await loadBoard();
  } catch (e) {
    $("#nflState").textContent = "Can't reach the local server: " + e.message;
    return;
  }
  resetWeeks();
  await loadRankings();
  // After switching Redraft/Dynasty, come back to the tab you were on.
  const back = sessionStorage.getItem("tab");
  sessionStorage.removeItem("tab");
  if (back && back !== "rankings") document.querySelector(`.tab[data-view="${back}"]`)?.click();
  // Podcast Studio links here as /?player=<id>: open that player's profile.
  const linked = new URLSearchParams(location.search).get("player");
  if (linked) {
    history.replaceState(null, "", location.pathname);
    openPlayer(linked);
  }
}
init();
