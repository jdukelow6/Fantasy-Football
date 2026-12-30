// Podcast Studio: segment ideas and metrics from the analyzer's data, plus an episode builder.
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

async function api(path, body) {
  const res = await fetch(path, body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}

const S = { data: null, plan: null, week: null };

// Column labels and formatting for the segment tables.
const COLS = {
  pts: ["Pts", (v) => fmt(v)], proj: ["Proj", (v) => fmt(v)], diff: ["+/-", (v) => signed(v)],
  owner: ["Owned by", (v) => v ? esc(v) : "<span class='dim'>Free agent</span>", "l"],
  before: ["Before", (v) => fmt(v)], last3: ["Last 3", (v) => fmt(v)], delta: ["Change", (v) => signed(v)],
  snap: ["Snap %", (v) => v == null ? "–" : `${Math.round(v)}%`],
  ppg: ["PPG", (v) => fmt(v)], expected: ["Expected", (v) => fmt(v)], touches: ["Touches/g", (v) => fmt(v)],
  opp: ["Opp", (v) => esc(v || "–"), "l"], opp_rank: ["Opp rank", (v) => v ?? "–"], opp_allowed: ["Opp allows", (v) => fmt(v)],
  pos_rank: ["Pos rank", (v) => esc(v ?? "–")], injury: ["Injury", (v) => esc(v || "–"), "l"],
  my_rank: ["My #", (v) => v], calc_rank: ["Calc #", (v) => v], flag: ["Flag", (v) => ({ green: "🟢", red: "🔴", sleep: "💤" }[v] || ""), "l"],
  note: ["Note", (v) => esc(v), "note"],
};
const fmt = (v) => v == null || v === "" ? "–" : (typeof v === "number" ? v.toFixed(1) : esc(v));
const signed = (v) => v == null ? "–" : `<span class="${v > 0 ? "up" : v < 0 ? "down" : ""}">${v > 0 ? "+" : ""}${Number(v).toFixed(1)}</span>`;
const playerLink = (p) => `<a class="pl" href="/?player=${encodeURIComponent(p.player_id)}" target="_blank" rel="noopener" title="Open ${esc(p.name)}'s profile in the analyzer">${esc(p.name)}</a>`;
const posTag = (pos) => `<span class="pos ${esc(pos)}">${esc(pos)}</span>`;

function toast(msg) {
  const t = $("#pcToast");
  t.textContent = msg;
  t.classList.remove("hidden");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => t.classList.add("hidden"), 1800);
}
async function copy(text, what = "Copied") {
  try { await navigator.clipboard.writeText(text); toast(what); }
  catch { toast("Couldn't reach the clipboard"); }
}

// ---------- load ----------
async function load() {
  $("#pcError").classList.add("hidden");
  $("#pcState").textContent = "Building segments…";
  let d;
  try { d = await api(`/api/podcast${S.week ? `?week=${S.week}` : ""}`); }
  catch (e) {
    $("#pcState").textContent = "";
    // "Not found" means the server process started before Podcast Studio was added.
    $("#pcError").textContent = e.message === "Not found"
      ? "The analyzer that's running is an older version without Podcast Studio. Close its window and start it again (start.bat), then reload this page."
      : e.message.includes("sync") ? `${e.message}. Open the analyzer and click Sync from Sleeper.` : e.message;
    $("#pcWeek").innerHTML = "<option>No weeks</option>";
    $("#pcError").classList.remove("hidden");
    return;
  }
  S.data = d;
  S.plan = mergePlan(S.plan || d.plan, d.segments);
  const wk = $("#pcWeek");
  wk.innerHTML = Array.from({ length: d.last_week }, (_, i) => d.last_week - i)
    .map((w) => `<option value="${w}" ${w === d.recap_week ? "selected" : ""}>Week ${w}${w === d.last_week ? " (latest)" : ""}</option>`).join("");
  $("#pcState").textContent = `${d.season} season · Week ${d.recap_week} recap${d.upcoming_week ? ` → Week ${d.upcoming_week} preview` : ""} · ${d.league || ""}${d.mode === "dynasty" ? " · Dynasty" : ""}`;
  renderMetrics();
  renderTitles();
  renderSegments();
  renderBuilder();
}

// The saved plan keeps your order, minutes and notes; segments new this week are added at the end.
function mergePlan(plan, segments) {
  const base = plan || { title: "", number: "", hosts: "", intro: "", segments: [] };
  const have = new Set(segments.map((s) => s.id));
  const kept = (base.segments || []).filter((s) => have.has(s.id));
  const keptIds = new Set(kept.map((s) => s.id));
  for (const s of segments) if (!keptIds.has(s.id)) kept.push({ id: s.id, on: true, minutes: s.minutes, notes: "" });
  // Saved plans can hold segments that aren't available this week (e.g. no upcoming week): keep them for later.
  const later = (base.segments || []).filter((s) => !have.has(s.id));
  return { ...base, segments: kept, _later: later };
}

function seg(id) { return S.data.segments.find((s) => s.id === id); }

// ---------- metrics and titles ----------
function renderMetrics() {
  $("#pcMetrics").innerHTML = S.data.metrics.map((m) =>
    `<div class="pc-metric"><div class="lbl">${esc(m.label)}</div><div class="val">${esc(m.value)}</div><div class="sub" title="${esc(m.sub)}">${esc(m.sub)}</div></div>`).join("");
}
function renderTitles() {
  $("#pcTitles").innerHTML = S.data.titles.map((t) => `<li><button type="button" data-title="${esc(t)}">${esc(t)}</button></li>`).join("")
    || "<li class='dim'>No storylines yet for this week.</li>";
}

// ---------- segments ----------
function groupTable(g) {
  if (!g.players.length) return `<div><h3>${esc(g.label)}</h3><p class="hint">Nobody fits this week.</p></div>`;
  const head = `<th class="l">Player</th>` + g.cols.map((c) => `<th class="${COLS[c]?.[2] === "l" || COLS[c]?.[2] === "note" ? "l" : ""}">${COLS[c]?.[0] || c}</th>`).join("");
  const body = g.players.map((p) => `<tr><td class="l">${posTag(p.position)} ${playerLink(p)} <span class="dim">${esc(p.team || "FA")}</span>${p.injury_status ? `<span class="inj">${esc(p.injury_status.slice(0, 3).toUpperCase())}</span>` : ""}</td>`
    + g.cols.map((c) => `<td class="${COLS[c]?.[2] === "note" ? "note" : COLS[c]?.[2] === "l" ? "l" : ""}">${COLS[c] ? COLS[c][1](p[c]) : esc(p[c])}</td>`).join("") + "</tr>").join("");
  return `<div><h3>${esc(g.label)}</h3><div class="table-wrap"><table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div></div>`;
}

function debatesHtml(list) {
  if (!list?.length) return "";
  const side = (p) => `<div class="side">${posTag(p.position)} ${playerLink(p)}
      <div>Proj ${fmt(p.proj)} · last 3: ${fmt(p.last3)}</div><div>vs ${esc(p.opp || "–")} (opp rank ${p.opp_rank ?? "–"})</div></div>`;
  return `<h3>Start/sit debates</h3><div class="debates">${list.map((d, i) => `<div class="debate">
      <div class="q">${esc(d.question)}</div>
      <div class="vs">${side(d.a)}<span class="mid">vs</span>${side(d.b)}</div>
      <button type="button" data-poll="${i}">Copy as listener poll</button></div>`).join("")}</div>`;
}

function standingsHtml(rows) {
  if (!rows?.length) return "";
  return `<h3>Standings</h3><div class="pc-groups"><div class="table-wrap"><table><thead><tr><th class="l">#</th><th class="l">Team</th><th class="l">Manager</th><th>W-L</th></tr></thead><tbody>
    ${rows.map((t, i) => `<tr class="${t.mine ? "mine-row" : ""}"><td class="l">${i + 1}</td><td class="l"><b>${esc(t.name)}</b>${t.mine ? " <span class='dim'>(you)</span>" : ""}</td><td class="l dim">${esc(t.owner || "")}</td><td>${t.wins}-${t.losses}${t.ties ? `-${t.ties}` : ""}</td></tr>`).join("")}
    </tbody></table></div></div>`;
}

function nuggetsHtml(list) {
  if (!list?.length) return "";
  return `<h3>All nuggets <span class="hint">(click one to add it to the cold open)</span></h3><div class="nuggets">${list.map((n, i) =>
    `<button type="button" class="nugget" data-nugget="${i}"><span class="k">${esc(n.kind)}</span>${esc(n.text)}</button>`).join("")}</div>`;
}

function renderSegments() {
  const on = new Set(S.plan.segments.filter((s) => s.on).map((s) => s.id));
  $("#pcSegments").innerHTML = S.data.segments.map((s) => `
    <section class="pc-card" id="seg-${esc(s.id)}">
      <div class="seg-head"><span class="emoji" aria-hidden="true">${s.emoji}</span>
        <div style="flex:1"><h2>${esc(s.title)}</h2><div class="pitch">${esc(s.pitch)}</div></div>
        <button type="button" class="seg-add ${on.has(s.id) ? "on" : ""}" data-toggle="${esc(s.id)}">${on.has(s.id) ? "✓ In episode" : "+ Add to episode"}</button>
      </div>
      ${s.talking_points.length ? `<ul class="tp">${s.talking_points.map((t) => `<li>${esc(t)}<button type="button" class="copy1" data-copy="${esc(t)}" title="Copy">⧉</button></li>`).join("")}</ul>` : ""}
      ${s.groups?.length ? `<div class="pc-groups">${s.groups.map(groupTable).join("")}</div>` : ""}
      ${debatesHtml(s.debates)}
      ${standingsHtml(s.standings)}
      ${nuggetsHtml(s.nuggets)}
    </section>`).join("");
}

// ---------- episode builder ----------
function renderBuilder() {
  const p = S.plan;
  $("#epTitle").value = p.title || "";
  $("#epNumber").value = p.number || "";
  $("#epHosts").value = p.hosts || "";
  $("#epIntro").value = p.intro || "";
  renderRundown();
}

function renderRundown() {
  const list = S.plan.segments;
  $("#epRundown").innerHTML = list.map((r, i) => {
    const s = seg(r.id);
    return `<li class="${r.on ? "" : "off"}" data-i="${i}">
      <div class="rd-top">
        <input type="checkbox" data-on ${r.on ? "checked" : ""} aria-label="Include ${esc(s.title)}">
        <span class="nm">${s.emoji} ${esc(s.title)}</span>
        <input type="number" min="0" max="120" value="${r.minutes}" data-min aria-label="Minutes"> <span class="dim">min</span>
        <button type="button" data-move="-1" ${i === 0 ? "disabled" : ""} aria-label="Move up">↑</button>
        <button type="button" data-move="1" ${i === list.length - 1 ? "disabled" : ""} aria-label="Move down">↓</button>
      </div>
      ${r.on ? `<textarea rows="2" data-notes placeholder="Your notes for this segment">${esc(r.notes)}</textarea>` : ""}
    </li>`;
  }).join("") || `<li class="empty-rd">No segments yet.</li>`;
  const total = list.filter((r) => r.on).reduce((a, r) => a + (Number(r.minutes) || 0), 0);
  $("#epRuntime").textContent = `${total} min`;
}

let saveTimer;
function save() {
  clearTimeout(saveTimer);
  $("#epSaved").textContent = "Saving…";
  saveTimer = setTimeout(async () => {
    const { _later, ...plan } = S.plan;
    try {
      await api("/api/podcast/plan", { plan: { ...plan, segments: [...plan.segments, ...(_later || [])] } });
      $("#epSaved").textContent = "Saved on this computer.";
    } catch (e) { $("#epSaved").textContent = "Couldn't save: " + e.message; }
  }, 500);
}

function toggleSegment(id) {
  const r = S.plan.segments.find((s) => s.id === id);
  if (!r) return;
  r.on = !r.on;
  renderSegments();
  renderRundown();
  save();
}

// ---------- exports ----------
const clock = (min) => `${String(Math.floor(min / 60)).padStart(2, "0")}:${String(min % 60).padStart(2, "0")}:00`;

function showNotes() {
  const p = S.plan, d = S.data;
  const lines = [];
  const head = [p.number ? `Episode ${p.number}` : "", p.title || `Week ${d.recap_week} recap`].filter(Boolean).join(": ");
  lines.push(`# ${head}`, "");
  lines.push(`${d.season} season · Week ${d.recap_week} recap${d.upcoming_week ? ` · Week ${d.upcoming_week} preview` : ""}${d.league ? ` · ${d.league}` : ""}`);
  if (p.hosts) lines.push(`Hosts: ${p.hosts}`);
  lines.push("");
  if (p.intro) lines.push("## Cold open", "", p.intro, "");
  lines.push("## Rundown", "");
  let t = 0;
  const on = p.segments.filter((r) => r.on);
  for (const r of on) {
    lines.push(`- ${clock(t)} ${seg(r.id).title} (${r.minutes} min)`);
    t += Number(r.minutes) || 0;
  }
  lines.push("", `Total runtime: about ${t} minutes`, "");
  t = 0;
  for (const r of on) {
    const s = seg(r.id);
    lines.push(`## ${clock(t)} ${s.title}`, "");
    t += Number(r.minutes) || 0;
    s.talking_points.forEach((tp) => lines.push(`- ${tp}`));
    if (r.notes) lines.push("", r.notes);
    for (const g of s.groups || []) {
      if (!g.players.length) continue;
      lines.push("", `**${g.label}:** ` + g.players.slice(0, 6).map((pl) => `${pl.name} (${pl.position}, ${pl.team || "FA"})`).join(", "));
    }
    for (const db of s.debates || []) lines.push(`- Poll: ${db.question}`);
    lines.push("");
  }
  return lines.join("\n");
}

function socialPosts() {
  const d = S.data;
  const tags = `#FantasyFootball #Week${d.upcoming_week || d.recap_week}`;
  const posts = [];
  if (S.plan.title) posts.push(`🎙️ New episode: ${S.plan.title}\n${tags}`);
  for (const r of S.plan.segments.filter((x) => x.on)) {
    const s = seg(r.id);
    if (s.talking_points[0]) posts.push(`${s.emoji} ${s.talking_points[0]}\n${tags}`);
  }
  const m = seg("matchups");
  if (m?.debates?.[0]) posts.push(`🗳️ ${m.debates[0].question}\nReply with your pick 👇\n${tags}`);
  return posts.join("\n\n---\n\n");
}

// ---------- events ----------
function bind() {
  $("#pcWeek").addEventListener("change", (e) => { S.week = Number(e.target.value); load(); });
  $("#pcRefresh").addEventListener("click", load);
  $("#pcTitles").addEventListener("click", (e) => {
    const b = e.target.closest("[data-title]");
    if (!b) return;
    S.plan.title = b.dataset.title;
    $("#epTitle").value = S.plan.title;
    save();
    toast("Title set");
  });
  $("#pcSegments").addEventListener("click", (e) => {
    const t = e.target.closest("[data-toggle]");
    if (t) return toggleSegment(t.dataset.toggle);
    const c = e.target.closest("[data-copy]");
    if (c) return copy(c.dataset.copy);
    const poll = e.target.closest("[data-poll]");
    if (poll) {
      const d = seg("matchups").debates[Number(poll.dataset.poll)];
      return copy(`🗳️ ${d.question}\n\n1️⃣ ${d.a.name}: proj ${fmt(d.a.proj)} vs ${d.a.opp}\n2️⃣ ${d.b.name}: proj ${fmt(d.b.proj)} vs ${d.b.opp}`, "Poll copied");
    }
    const n = e.target.closest("[data-nugget]");
    if (n) {
      const text = seg("nuggets").nuggets[Number(n.dataset.nugget)].text;
      S.plan.intro = (S.plan.intro ? S.plan.intro.trimEnd() + "\n" : "") + text;
      $("#epIntro").value = S.plan.intro;
      save();
      toast("Added to the cold open");
    }
  });
  for (const [sel, key] of [["#epTitle", "title"], ["#epNumber", "number"], ["#epHosts", "hosts"], ["#epIntro", "intro"]]) {
    $(sel).addEventListener("input", (e) => { S.plan[key] = e.target.value; save(); });
  }
  const rd = $("#epRundown");
  rd.addEventListener("change", (e) => {
    const li = e.target.closest("li[data-i]");
    if (!li) return;
    const r = S.plan.segments[Number(li.dataset.i)];
    if (e.target.matches("[data-on]")) { r.on = e.target.checked; renderSegments(); renderRundown(); }
    if (e.target.matches("[data-min]")) { r.minutes = Math.max(0, Math.min(120, Number(e.target.value) || 0)); renderRundown(); }
    save();
  });
  rd.addEventListener("input", (e) => {
    if (!e.target.matches("[data-notes]")) return;
    S.plan.segments[Number(e.target.closest("li").dataset.i)].notes = e.target.value;
    save();
  });
  rd.addEventListener("click", (e) => {
    const b = e.target.closest("[data-move]");
    if (!b) return;
    const i = Number(b.closest("li").dataset.i), j = i + Number(b.dataset.move);
    const list = S.plan.segments;
    [list[i], list[j]] = [list[j], list[i]];
    renderRundown();
    save();
  });
  $("#epCopy").addEventListener("click", () => copy(showNotes(), "Show notes copied"));
  $("#epSocial").addEventListener("click", () => copy(socialPosts(), "Social posts copied"));
  $("#epDownload").addEventListener("click", () => {
    const blob = new Blob([showNotes()], { type: "text/markdown" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `episode-${S.plan.number || `week-${S.data.recap_week}`}.md`.replace(/[^\w.-]+/g, "-");
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  });
  $("#epReset").addEventListener("click", () => {
    if (!confirm("Clear the episode title, hosts, cold open, notes and rundown order?")) return;
    S.plan = mergePlan(null, S.data.segments);
    renderBuilder();
    renderSegments();
    save();
  });
}

bind();
load();
