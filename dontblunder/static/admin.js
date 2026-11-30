// The admin area. Views live in the URL hash: #overview, #puzzles?sort=…,
// #puzzle/123, #users?q=…, #user/<public id>, #imports, #log.
"use strict";

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const PROVIDERS = { lichess: "Lichess", google: "Google", apple: "Apple" };
const n = (v) => (v ?? 0).toLocaleString();
const pct = (v) => (v === null || v === undefined ? "–" : `${Math.round(100 * v)}%`);

function ago(t) {
  if (!t) return "–";
  const s = Math.max(0, Date.now() / 1000 - t);
  return s < 90 ? "just now" : s < 5400 ? `${Math.round(s / 60)} min ago`
    : s < 129600 ? `${Math.round(s / 3600)} h ago` : `${Math.round(s / 86400)} days ago`;
}

function dur(s) {
  if (s === null || s === undefined) return "–";
  return s < 90 ? `${Math.round(s)} s` : s < 5400 ? `${Math.round(s / 60)} min` : `${(s / 3600).toFixed(1)} h`;
}

async function api(path, body) {
  const res = await fetch(path, body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : res.statusText);
  return data;
}

function flash(msg) {
  $("flash").textContent = msg;
  $("flash").hidden = !msg;
}

const mb = (bytes) => `${(bytes / 1e6).toFixed(bytes < 1e7 ? 1 : 0)} MB`;
function stat(value, label) { return `<div><b class="mono">${value}</b>${label}</div>`; }

function route() {
  const [path, query] = location.hash.slice(1).split("?");
  const [name, arg] = (path || "overview").split("/");
  return { name, arg: arg ? decodeURIComponent(arg) : null, params: new URLSearchParams(query || "") };
}

function setHash(name, params) {
  const q = new URLSearchParams([...params].filter(([, v]) => v !== "" && v !== null)).toString();
  location.hash = name + (q ? `?${q}` : "");
}

// --- Overview --------------------------------------------------------------

function wireSummary() {
  const b = $("send-summary");
  if (!b) return;
  b.onclick = async () => {
    b.disabled = true;
    try {
      const r = await api("/api/admin/summary", {});
      $("summary-msg").textContent = r.sent ? `Sent to ${r.to}.` : (r.error || "Not sent.");
    } catch (err) { $("summary-msg").textContent = err.message; }
    b.disabled = false;
  };
}

async function overview() {
  const o = await api("/api/admin/overview");
  const p = o.puzzles, u = o.players, a = o.activity, im = o.imports;
  return { after: wireSummary, html: `
    <section class="panel section"><h2>Puzzles</h2>
      <div class="stat-row">${stat(n(p.total), "puzzles")}${stat(n(p.active), "in play")}
        ${stat(n(p.disabled), "taken out")}${stat(n(p.unplayed), "never played")}
        ${stat(n(p.settled), "rating settled")}${stat(pct(p.pass_rate), "of attempts safe")}
        ${stat(n(p.added_day), "added today")}
        ${stat(mb(o.storage.bytes), "database size")}</div>
      <table><tr><td>Source</td><td class="num">Puzzles</td><td class="num">In play</td></tr>
        ${p.by_source.map((s) => `<tr><td><a href="#puzzles?source=${encodeURIComponent(s.source)}">${esc(s.source)}</a></td>
          <td class="num">${n(s.n)}</td><td class="num">${n(s.active)}</td></tr>`).join("")}</table>
    </section>
    <div class="two-col">
      <section class="panel section"><h2>Players</h2>
        <div class="stat-row compact">${stat(n(u.new_day), "new today")}${stat(n(u.signed_up_day), "signed up today")}
          ${stat(n(u.new_week), "new this week")}${stat(n(u.active_day), "active today")}</div>
        <div class="stat-row compact">${stat(n(u.total), "players")}${stat(n(u.signed_in), "signed in")}
          ${stat(n(u.active_week), "active this week")}${stat(n(u.blocked), `<a href="#users?status=blocked">blocked</a>`)}
          ${stat(n(u.supporters), "supporters")}${stat(n(u.clubs), "clubs")}${stat(n(u.in_clubs), "in a club")}</div>
      </section>
      <section class="panel section"><h2>Activity</h2>
        <div class="stat-row compact">${stat(n(a.attempts_day), "puzzles today")}${stat(n(a.attempts_week), "this week")}
          ${stat(n(a.attempts_total), "all time")}${stat(n(a.storm_day), "Storms today")}${stat(n(a.storm_week), "this week")}</div>
      </section>
    </div>
    <section class="panel section"><h2>Suggestions</h2>
      <p>${o.feedback_new ? `<b>${n(o.feedback_new)}</b> new. <a href="#feedback">Read them →</a>` : "No new suggestions."}</p></section>
    <section class="panel section"><h2>Import backlog</h2>${importCounts(im)}
      <p><a href="#imports">Manage imports and mining →</a></p></section>
    <section class="panel section"><h2>Daily summary email</h2>
      <p class="small">${o.summary.configured
        ? `This overview is emailed to <b>${esc(o.summary.to)}</b> each morning${o.summary.scheduled ? "" : " once CRON_SECRET is set in Vercel"}.
           ${o.summary.last_sent ? `Last sent ${esc(o.summary.last_sent)}.` : "Not sent yet."}`
        : "Set RESEND_API_KEY and NOTIFY_EMAIL (or SUMMARY_EMAIL), plus CRON_SECRET, in Vercel to get this overview by email each morning."}
        "Today" means the last 24 hours.</p>
      ${o.summary.configured ? `<button type="button" id="send-summary" class="btn secondary">Email me this summary now</button>
        <span id="summary-msg" class="small" aria-live="polite"></span>` : ""}
    </section>` };
}

// --- Puzzles ---------------------------------------------------------------

// Sortable columns: [sort key, label, first direction, numeric?]. The server sorts
// (the list is paged); clicking the current column flips its direction.
const PUZZLE_COLUMNS = [["id", "#", "desc", true], ["loss", "Blunder", "desc"], ["game", "Game", "asc"],
  ["source", "Source", "asc"], ["rating", "Rating", "desc", true], ["sd", "± (2σ)", "desc", true],
  ["low", "Rating − 2σ", "desc", true],
  ["played", "Played", "desc", true], ["safe", "Safe", "asc", true], ["status", "Status", "desc"]];

function sortHeader(name, params, columns) {
  const cur = params.get("sort") || columns[0][0];
  const curDir = params.get("dir") || columns.find((c) => c[0] === cur)?.[2] || "desc";
  return `<tr class="sortable">${columns.map(([key, label, first, num]) => {
    const active = key === cur;
    const dir = active ? (curDir === "asc" ? "desc" : "asc") : first;
    const p = new URLSearchParams(params);
    p.set("sort", key); p.set("dir", dir); p.delete("offset");
    const arrow = active ? (curDir === "asc" ? " ▲" : " ▼") : "";
    return `<td class="${num ? "num" : ""}" aria-sort="${active ? (curDir === "asc" ? "ascending" : "descending") : "none"}">` +
      `<a href="#${name}?${p}" title="Sort by ${esc(label)}">${esc(label)}${arrow}</a></td>`;
  }).join("")}</tr>`;
}

async function puzzles(params) {
  const d = await api(`/api/admin/puzzles?${params}`);
  const offset = Number(params.get("offset") || 0);
  const opt = (list, cur) => list.map(([v, l]) => `<option value="${esc(v)}"${v === cur ? " selected" : ""}>${esc(l)}</option>`).join("");
  return `
    <form id="filters" class="filters">
      <input name="q" placeholder="Puzzle id, player or game URL" value="${esc(params.get("q") || "")}">
      <select name="source">${opt([["", "All sources"], ...d.sources.map((s) => [s, s])], params.get("source") || "")}</select>
      <select name="status">${opt([["", "Any status"], ["active", "In play"], ["disabled", "Taken out"], ["unplayed", "Never played"]], params.get("status") || "")}</select>
      <input type="hidden" name="sort" value="${esc(params.get("sort") || "")}">
      <input type="hidden" name="dir" value="${esc(params.get("dir") || "")}">
      <button type="submit">Filter</button>
    </form>
    <p class="small">${n(d.total)} puzzles${d.total > d.rows.length ? `, showing ${offset + 1}–${offset + d.rows.length}` : ""}.
      Click a column heading to sort; click again to reverse.</p>
    <div class="panel board-table table-scroll"><table>
      ${sortHeader("puzzles", params, PUZZLE_COLUMNS)}
      ${d.rows.map((r) => `<tr class="${r.disabled ? "muted-row" : ""}">
        <td class="num"><a href="#puzzle/${r.id}">${r.id}</a></td>
        <td><a href="#puzzle/${r.id}">${esc(r.blunder_san)}??</a> <span class="small">−${Math.round(r.blunder_loss)}%</span></td>
        <td class="small">${esc(r.white || "?")} – ${esc(r.black || "?")}</td>
        <td class="small">${esc(r.source)}</td>
        <td class="num">${r.elo}</td><td class="num small">±${2 * r.sd}</td><td class="num">${r.elo - 2 * r.sd}</td>
        <td class="num">${r.attempts}</td><td class="num">${pct(r.pass_rate)}</td>
        <td>${r.disabled ? '<span class="status failed">out</span>' : '<span class="small">in play</span>'}</td></tr>`).join("")}
    </table></div>
    ${pager("puzzles", params, offset, d.rows.length, d.total)}`;
}

function pager(name, params, offset, count, total) {
  const go = (o) => { const p = new URLSearchParams(params); p.set("offset", o); return `#${name}?${p}`; };
  return `<p class="pager">${offset > 0 ? `<a href="${go(Math.max(0, offset - 50))}">← Previous</a>` : ""}
    ${offset + count < total ? `<a href="${go(offset + 50)}">Next →</a>` : ""}</p>`;
}

async function puzzle(id) {
  const p = await api(`/api/admin/puzzles/${encodeURIComponent(id)}`);
  const best = p.moves[0];
  const plays = p.moves.reduce((s, m) => s + m.played, 0);
  const html = `
    <p><a href="#puzzles">← All puzzles</a></p>
    <div class="admin-head"><h2>Puzzle ${p.id} ${p.disabled ? '<span class="status failed">taken out of play</span>' : ""}</h2>
      <button id="toggle" class="${p.disabled ? "" : "danger"}">${p.disabled ? "Put back in play" : "Take out of play"}</button></div>
    <div class="admin-puzzle">
      <div><div class="board-wrap"><div id="pboard" class="board"></div></div>
        <p class="small mono fen">${esc(p.fen)}</p></div>
      <div>
        <div class="stat-row compact">${stat(p.elo, `rating <span class="small">± ${2 * p.sd}</span>`)}
          ${stat(n(p.attempts), "rated attempts")}${stat(pct(p.attempts ? p.passes / p.attempts : null), "safe")}
          ${stat(n(p.timeouts), "timeouts")}${stat(n(p.skips), "skipped (paused)")}${stat(n(p.storm_seen), "Storm views")}</div>
        <table class="facts">
          <tr><td>Blunder</td><td><b>${esc(p.blunder_san)}??</b> threw away ${Math.round(p.blunder_loss)}% (red arrow); best ${esc(best.san)} (green)</td></tr>
          <tr><td>Game</td><td>${esc(p.white || "?")} – ${esc(p.black || "?")}${p.mover_elo ? ` · blunderer ${p.mover_elo}` : ""}
            ${p.time_control ? ` · ${esc(p.time_control)}` : ""}${p.game_url ? ` · <a href="${esc(p.game_url)}" target="_blank" rel="noopener">game</a>` : ""}</td></tr>
          <tr><td>Safe moves</td><td>${p.n_ok} of ${p.n_legal} legal moves</td></tr>
          <tr><td>Source</td><td>${esc(p.source)} · depth ${p.engine_depth} · added ${esc(p.created_at)}
            ${p.occurrences > 1 ? ` · seen in ${p.occurrences} games` : ""}${p.imported_by ? ` · in ${p.imported_by} players' imports` : ""}</td></tr>
        </table>
      </div>
    </div>
    <section class="panel section"><h2>Rating</h2>
      ${p.history.length > 1 ? `<div id="pchart" class="chart-wrap"></div>
        <p class="small chart-legend"><span class="key line-key"></span> puzzle rating
        <span class="key band-key"></span> 95% range (± 2σ). Every rated attempt updates the puzzle too.</p>`
        : "<p>No rated attempts yet.</p>"}
    </section>
    <section class="panel section"><h2>What players played</h2><div class="table-scroll"><table>
      <tr><td>Move</td><td class="num">Win%</td><td></td><td class="num">Played</td><td class="share"></td><td class="num">Avg. time</td></tr>
      ${p.moves.map((m) => `<tr class="${m.uci === p.blunder_uci ? "you" : ""}"><td>${esc(m.san)}${m.uci === p.blunder_uci ? " ⟵ game" : ""}</td>
        <td class="num">${Math.round(m.win)}</td><td><span class="tag ${m.classification}">${m.classification}</span></td>
        <td class="num">${m.played || ""}</td>
        <td class="share">${m.played ? `<span class="bar" style="width:${(100 * m.played) / Math.max(plays, 1)}%"></span>` : ""}</td>
        <td class="num">${m.avg_time ?? ""}${m.avg_time ? " s" : ""}</td></tr>`).join("")}
    </table></div></section>
    <section class="panel section"><h2>Recent attempts</h2>${p.recent.length ? `<div class="table-scroll"><table>
      <tr><td>When</td><td>Player</td><td class="num">Their rating</td><td>Move</td><td>Result</td><td class="num">Time</td><td>Clock</td></tr>
      ${p.recent.map((a) => `<tr><td class="small">${esc(a.created_at)}</td><td><a href="#user/${encodeURIComponent(a.player)}">${esc(a.name)}</a></td>
        <td class="num">${a.user_elo ?? "–"}</td><td>${esc(a.played || "–")}</td>
        <td>${a.timed_out ? "time" : esc(a.outcome)}${a.rated ? "" : " <span class=\"small\">(unrated)</span>"}</td>
        <td class="num">${a.time_used.toFixed(1)} / ${Math.round(a.time_limit)} s</td><td class="small">${esc(a.clock_mode || "")}</td></tr>`).join("")}
    </table></div>` : "<p>None yet.</p>"}</section>
    ${logSection(p.log)}`;
  return { html, after: () => {
    const board = new Board($("pboard"), { onMove: () => {} });
    board.setPieceImages(PIECE_SETS[chosenPieceSet()].images);
    board.set(p.fen, [], p.last_move && p.last_move.uci);
    board.setInteractive(false);
    board.arrows([{ uci: p.blunder_uci, color: "#d32f2f" }, { uci: best.uci, color: "#2e7d32" }]);
    if (p.history.length > 1) RatingChart.attach($("pchart"), p.history, { score: false, unit: "attempt" });
    $("toggle").onclick = async () => {
      const reason = p.disabled ? "" : prompt("Why take this puzzle out of play? (kept in the admin log)", "");
      if (reason === null) return;
      await api(`/api/admin/puzzles/${p.id}`, { disabled: !p.disabled, reason });
      show();
    };
  } };
}

// --- Players ---------------------------------------------------------------

async function users(params) {
  const d = await api(`/api/admin/users?${params}`);
  const offset = Number(params.get("offset") || 0);
  const opt = (list, cur) => list.map(([v, l]) => `<option value="${v}"${v === cur ? " selected" : ""}>${l}</option>`).join("");
  return `
    <form id="filters" class="filters">
      <input name="q" placeholder="Name, username or public id" value="${esc(params.get("q") || "")}">
      <select name="status">${opt([["", "Everyone"], ["signed_in", "Signed in"], ["guests", "Guests"], ["blocked", "Blocked"]], params.get("status") || "")}</select>
      <select name="sort">${opt([["newest", "Newest"], ["score", "Leaderboard score"], ["rating", "Rating"], ["attempts", "Most played"]], params.get("sort") || "newest")}</select>
      <button type="submit">Filter</button>
    </form>
    <p class="small">${n(d.total)} players${d.total > d.rows.length ? `, showing ${offset + 1}–${offset + d.rows.length}` : ""}</p>
    <div class="panel board-table table-scroll"><table>
      <tr><td>Player</td><td>Accounts</td><td class="num">Rating</td><td class="num">Score</td><td class="num">Played</td><td>Joined</td><td></td></tr>
      ${d.rows.map((r) => `<tr><td><a href="#user/${encodeURIComponent(r.player)}">${esc(r.name)}</a></td>
        <td class="small">${r.accounts.map((a) => `${PROVIDERS[a.provider] || a.provider}${a.provider === "google" ? "" : `: ${esc(a.username)}`}`).join("<br>") || "guest"}</td>
        <td class="num">${r.elo}<span class="small"> ±${2 * r.sd}</span></td><td class="num">${r.score}</td>
        <td class="num">${r.attempts}</td><td class="small">${esc(r.created_at)}</td>
        <td>${r.blocked ? '<span class="status failed">blocked</span>' : ""}</td></tr>`).join("")}
    </table></div>
    ${pager("users", params, offset, d.rows.length, d.total)}`;
}

async function user(pid) {
  const u = await api(`/api/admin/users/${encodeURIComponent(pid)}`);
  const s = u.signals;
  const html = `
    <p><a href="#users">← All players</a></p>
    <div class="admin-head"><h2>${esc(u.name)} ${u.blocked ? '<span class="status failed">blocked</span>' : ""}
      ${u.is_admin ? '<span class="status running">admin</span>' : ""}</h2>
      ${u.signed_in && u.leaderboard && !u.blocked ? `<a href="/player/${encodeURIComponent(pid)}" target="_blank">Public page ↗</a>` : ""}</div>
    <p class="small">${u.accounts.map((a) => `${PROVIDERS[a.provider] || a.provider}: ${esc(a.username || "")}`).join(" · ") || "Guest"} · playing since ${esc(u.since)}</p>
    ${u.blocked ? `<p class="notice">Blocked ${ago(u.blocked_at)}: ${esc(u.blocked_reason)}</p>` : ""}
    <div class="stat-row">${stat(`${u.rating.elo}`, `rating <span class="small">± ${2 * u.rating.sigma_elo}</span>`)}
      ${stat(u.rating.score, "leaderboard score")}${stat(n(u.attempts), "rated puzzles")}
      ${stat(u.storm.all_time, "Storm best")}${stat(n(u.your_puzzles), "puzzles from imports")}</div>
    <section class="panel section"><h2>Fair-play signals</h2>
      <div class="stat-row compact">${stat(pct(s.pass_rate), "safe")}${stat(s.median_pass_time ?? "–", "median solve (s)")}
        ${stat(n(s.fast_passes), "solves under 3 s")}${stat(s.storm_best, "Storm best")}${stat(n(s.skips), "skips (paused)")}${stat(n(s.imports), "imports")}</div>
      <p class="small">A high success rate with very fast solves on hard puzzles is worth a closer look; on its
        own it can just mean a strong player. Lots of skips can mean pausing to dodge hard positions.
        Check the puzzles played below.</p>
    </section>
    ${u.history.length > 1 ? `<section class="panel section"><h2>Rating</h2><div id="uchart" class="chart-wrap"></div>
      <p class="small chart-legend"><span class="key line-key"></span> rating <span class="key band-key"></span> 95% range
      <span class="key score-key"></span> leaderboard score</p></section>` : ""}
    <section class="panel section"><h2>Puzzles played</h2><div id="attempts">Loading…</div></section>
    <section class="panel section"><h2>Supporter</h2>
      <p class="small">${u.supporter_since ? `Marked as a supporter ${esc(new Date(u.supporter_since * 1000).toISOString().slice(0, 10))}:
        they get a <span class="supporter">♥</span> next to their name${u.supporter_badge ? "" : " (they've chosen to hide it)"}.`
        : "Donated? Mark them as a supporter: they get a ♥ next to their name on leaderboards, club pages and their profile."}</p>
      <form id="supporter-form" class="inline"><input id="supporter-note" placeholder="${u.supporter_since ? "Note (optional)" : "Note, e.g. Revolut 28 Oct, ref “tommydacat”"}">
        <button type="submit" class="${u.supporter_since ? "btn secondary" : ""}">${u.supporter_since ? "Remove badge" : "Mark as supporter"}</button></form>
    </section>
    <section class="panel section"><h2>${u.blocked ? "Unblock" : "Block this account"}</h2>
      ${u.is_admin ? "<p>Admins can't be blocked here: remove them from ADMINS first.</p>" : `
      <p class="small">${u.blocked ? "They'll be able to play again and reappear on leaderboards."
        : "They won't be able to play, import or change settings, and they disappear from leaderboards and their public page. They can still sign out and delete their data."}</p>
      <form id="block-form" class="inline"><input id="reason" placeholder="${u.blocked ? "Note (optional)" : "Reason, e.g. engine use reported by …"}" ${u.blocked ? "" : "required"}>
        <button type="submit" class="${u.blocked ? "" : "danger"}">${u.blocked ? "Unblock" : "Block"}</button></form>`}
    </section>
    ${logSection(u.log)}`;
  return { html, after: () => {
    if (u.history.length > 1) RatingChart.attach($("uchart"), u.history);
    loadAttempts(pid, 0);
    $("supporter-form").onsubmit = async (e) => {
      e.preventDefault();
      try {
        await api(`/api/admin/users/${encodeURIComponent(pid)}/supporter`,
          { supporter: !u.supporter_since, note: $("supporter-note").value });
        flash(u.supporter_since ? "Supporter badge removed." : "Marked as a supporter. Thank them!");
        show();
      } catch (err) { flash(err.message); }
    };
    const form = $("block-form");
    if (form) form.onsubmit = async (e) => {
      e.preventDefault();
      if (!u.blocked && !confirm(`Block ${u.name}?`)) return;
      try {
        await api(`/api/admin/users/${encodeURIComponent(pid)}/${u.blocked ? "unblock" : "block"}`, { reason: $("reason").value });
        flash(u.blocked ? "Unblocked." : "Blocked.");
        show();
      } catch (err) { flash(err.message); }
    };
  } };
}

// Every puzzle a player has tried, newest first, a page at a time.
async function loadAttempts(pid, offset) {
  const box = $("attempts");
  let d;
  try {
    d = await api(`/api/admin/users/${encodeURIComponent(pid)}/attempts?offset=${offset}`);
  } catch (err) { box.textContent = err.message; return; }
  if (!d.total) { box.innerHTML = `<p class="small">None yet.</p>`; return; }
  const result = (a) => (a.timed_out ? "time" : a.outcome) + (a.rated ? "" : " (unrated)");
  const last = Math.min(d.offset + d.rows.length, d.total);
  box.innerHTML = `<div class="table-scroll"><table>
      <tr><td>When</td><td>Puzzle</td><td>Played</td><td>Result</td><td class="num">Lost</td><td>Best</td><td class="num">Time</td></tr>
      ${d.rows.map((a) => `<tr><td class="small">${esc(a.created_at.slice(0, 16))}</td>
        <td><a href="#puzzle/${a.position_id}">${a.position_id}</a></td><td>${esc(a.played || "–")}</td>
        <td>${esc(result(a))}</td><td class="num">${a.loss ?? "–"}</td><td>${esc(a.best || "")}</td>
        <td class="num">${a.time_used == null ? "–" : a.time_used.toFixed(1)} / ${a.time_limit ? Math.round(a.time_limit) : "–"} s</td></tr>`).join("")}
    </table></div>
    <div class="cta"><span class="small">${d.offset + 1}–${last} of ${n(d.total)}</span>
      ${d.offset > 0 ? `<button type="button" class="btn secondary" id="att-newer">← Newer</button>` : ""}
      ${last < d.total ? `<button type="button" class="btn secondary" id="att-older">Older →</button>` : ""}</div>
    <p class="small">"Lost" is the win chance given up against the best move: under 10 passes, 10–20 is inaccurate.</p>`;
  if ($("att-newer")) $("att-newer").onclick = () => loadAttempts(pid, Math.max(d.offset - d.limit, 0));
  if ($("att-older")) $("att-older").onclick = () => loadAttempts(pid, d.offset + d.limit);
}

// --- Imports & mining ------------------------------------------------------

function importCounts(c) {
  return `<div class="stat-row compact">${stat(n(c.queued), "waiting")}${stat(n(c.running), "running")}
    ${stat(n(c.games_queued), "games in backlog")}${stat(c.oldest_wait ? dur(c.oldest_wait) : "–", "oldest wait")}
    ${stat(dur(c.typical_seconds), "typical run")}${stat(n(c.done), "done")}${stat(n(c.failed), "failed")}</div>
    <p class="small">${c.worker_on_demand ? "Imports start the worker straight away (GITHUB_DISPATCH_TOKEN is set)."
      : "No GITHUB_DISPATCH_TOKEN: imports wait for the daily import run (04:17 UTC). See docs/import-games.md."}</p>`;
}

async function importsView(params) {
  const d = await api(`/api/admin/imports?${params}`);
  const status = params.get("status") || "";
  return `
    <section class="panel section"><div class="admin-head"><h2>Players' imports</h2>
      <button id="start-worker" class="btn secondary">Start the worker now</button></div>
      ${importCounts(d.counts)}</section>
    <div class="tabs small-tabs">${[["", "All"], ["queued", "Waiting"], ["running", "Running"], ["failed", "Failed"], ["done", "Done"]].map(([v, l]) =>
      `<a href="#imports${v ? `?status=${v}` : ""}" class="tab${v === status ? " on" : ""}">${l}</a>`).join("")}</div>
    <div class="panel board-table table-scroll"><table>
      <tr><td class="num">#</td><td>Player</td><td>Account</td><td class="num">Games</td><td>Status</td><td class="num">Puzzles</td><td>Requested</td><td>Took</td><td></td></tr>
      ${d.rows.map((r) => `<tr><td class="num">${r.id}</td><td><a href="#user/${encodeURIComponent(r.player)}">${esc(r.name)}</a></td>
        <td>${PROVIDERS[r.provider] || r.provider}: ${esc(r.username)}</td>
        <td class="num">${r.games ? `${r.games}/` : ""}${r.max_games}</td>
        <td><span class="status ${r.status === "done" ? "done" : r.status === "failed" ? "failed" : r.status === "running" ? "running" : ""}">${r.status}</span>
          ${r.error ? `<div class="small">${esc(r.error)}</div>` : ""}</td>
        <td class="num">${r.puzzles}</td><td class="small">${ago(r.requested_at)}</td>
        <td class="small">${r.started_at && r.finished_at ? dur(r.finished_at - r.started_at) : r.started_at ? `running ${dur(Date.now() / 1000 - r.started_at)}` : ""}</td>
        <td>${r.status === "failed" ? `<button class="linkish" data-retry="${r.id}">Retry</button>` : ""}
          ${r.status === "queued" ? `<button class="linkish" data-cancel="${r.id}">Cancel</button>` : ""}</td></tr>`).join("") ||
        `<tr><td colspan="9">No imports${status ? ` with status ${esc(status)}` : ""}.</td></tr>`}
    </table></div>
    <section class="panel section"><h2>Background mining (lichess database)</h2>
      ${d.mining.length ? `<div class="table-scroll"><table><tr><td>File</td><td class="num">Games read</td><td class="num">Puzzles</td><td>Status</td><td>Updated</td></tr>
        ${d.mining.map((m) => `<tr><td class="small mono">${esc(m.source_file.replace(/^.*\//, ""))}</td><td class="num">${n(m.games_seen)}</td>
          <td class="num">${n(m.puzzles_added)}</td><td>${m.finished ? "finished" : "in progress"}</td><td class="small">${esc(m.updated_at)}</td></tr>`).join("")}</table></div>`
        : "<p>No mining runs yet. Start one from the “Mine lichess puzzles” GitHub Action (Actions → Run workflow).</p>"}
    </section>`;
}

function afterImports() {
  $("start-worker").onclick = async () => {
    const r = await api("/api/admin/imports/start-worker", {});
    flash(r.started ? "Worker started: it usually picks up within a minute." : "Couldn't start the worker (no GITHUB_DISPATCH_TOKEN, or GitHub refused).");
    show();
  };
  $("view").onclick = async (e) => {
    const retry = e.target.dataset.retry, cancel = e.target.dataset.cancel;
    if (!retry && !cancel) return;
    try {
      await api(`/api/admin/imports/${retry || cancel}/${retry ? "retry" : "cancel"}`, {});
      show();
    } catch (err) { flash(err.message); }
  };
}

// --- Model: calibration ------------------------------------------------------

// Reliability diagram: predicted pass chance (x) vs how often players actually
// passed (y), one dot per bin, sized by attempts, with 95% intervals.
function reliability(bins) {
  const size = 300, m = 34, left = 52, w = size - m - left;  // room on the left for the axis title
  const X = (v) => left + v * w, Y = (v) => size - m - v * w;
  const most = Math.max(1, ...bins.map((b) => b.n));
  let grid = "";
  for (const v of [0, 0.2, 0.4, 0.6, 0.8, 1]) {
    grid += `<line class="grid" x1="${X(0)}" x2="${X(1)}" y1="${Y(v)}" y2="${Y(v)}"/>` +
      `<line class="grid" y1="${Y(0)}" y2="${Y(1)}" x1="${X(v)}" x2="${X(v)}"/>` +
      `<text x="${left - 6}" y="${Y(v) + 4}" text-anchor="end">${v * 100}%</text>` +
      `<text x="${X(v)}" y="${size - m + 16}" text-anchor="middle">${v * 100}%</text>`;
  }
  const dots = bins.filter((b) => b.n).map((b) =>
    `<line class="err" x1="${X(b.predicted)}" x2="${X(b.predicted)}" y1="${Y(b.interval[0])}" y2="${Y(b.interval[1])}"/>` +
    `<circle class="dot" cx="${X(b.predicted)}" cy="${Y(b.observed)}" r="${(3 + 7 * Math.sqrt(b.n / most)).toFixed(1)}">` +
    `<title>${b.n} attempts predicted ${Math.round(100 * b.predicted)}%, passed ${Math.round(100 * b.observed)}%</title></circle>`).join("");
  return `<svg class="chart reliability" viewBox="0 0 ${size} ${size}" width="${size}" height="${size}" role="img"
      aria-label="Calibration: predicted versus observed pass rate">${grid}
    <line class="diag" x1="${X(0)}" y1="${Y(0)}" x2="${X(1)}" y2="${Y(1)}"/>${dots}
    <text x="${left + w / 2}" y="${size - 4}" text-anchor="middle">predicted pass chance</text>
    <text x="12" y="${Y(0.5)}" text-anchor="middle" transform="rotate(-90 12 ${Y(0.5)})">observed</text></svg>`;
}

function groupTable(title, groups, labels = {}) {
  const rows = Object.entries(groups);
  if (!rows.length) return "";
  return `<h3>${title}</h3><table><tr><td></td><td class="num">Attempts</td><td class="num">Predicted</td>
    <td class="num">Observed</td><td class="num">95% interval</td></tr>
    ${rows.map(([k, g]) => `<tr><td>${esc(labels[k] || k)}</td><td class="num">${n(g.n)}</td><td class="num">${pct(g.predicted)}</td>
      <td class="num">${pct(g.observed)}</td><td class="num small">${pct(g.interval[0])}–${pct(g.interval[1])}</td></tr>`).join("")}</table>`;
}

function timeModel(m) {
  return `<section class="panel section"><h2>Time model</h2>
    <div class="stat-row compact">${stat(`${m.gamma.elo_per_doubling > 0 ? "+" : ""}${m.gamma.elo_per_doubling}`,
      `rating points per doubling of time <span class="small">± ${m.gamma.elo_per_doubling_sd}</span>`)}
      ${stat(n(m.gamma.n), "timed attempts learned from")}</div>
    <p class="small">Every rated attempt is scored at the clock it was given. If the model changes, recompute
      replays every rated attempt in order with the current rules: all player and puzzle ratings, γ, rating
      graphs and this page's calibration are rebuilt. Outcomes and counts don't change. Best done when few
      people are playing.</p>
    <button type="button" id="rerate" class="btn secondary">Recompute all ratings</button>
    <p id="rerate-msg" class="small" aria-live="polite"></p></section>`;
}

// The puzzle-prior model (priors.py): learnt from puzzle features, so unplayed
// puzzles don't all start at 1500 ± 420.
function priorsPanel(p) {
  const r = p.report;
  const toggle = `<button type="button" id="priors-toggle" class="btn ${p.enabled ? "secondary" : ""}"
      data-on="${p.enabled ? 0 : 1}">${p.enabled ? "Switch off" : "Switch on"}</button>
    <p id="priors-msg" class="small" aria-live="polite">${p.enabled
      ? `On: ${n(p.applied)} puzzles have a feature prior.`
      : p.applied ? `Off: the next daily fit returns ${n(p.applied)} puzzles to the flat prior.` : "Off: every puzzle starts at 1500 ± 420."}
      Changes take effect at the next daily fit (the "Fit puzzle priors" workflow on GitHub; run it by hand to apply now).</p>`;
  const intro = `<p class="small">Most puzzles have never been played. Instead of starting them all at 1500 ± 420, this
    learns what makes a puzzle hard from the ones that have been played (how many moves are safe, how strong the
    blunderer was, whether other players blundered there too, ...) and gives every puzzle a prior from its features.
    The comparison below fits on 4/5 of the puzzles and predicts the <i>first</i> attempt at each of the rest:
    switch it on if the features predict better.</p>`;
  if (!r) return `<section class="panel section"><h2>Puzzle priors</h2>${intro}
    <p>No fit yet: the daily job hasn't run.</p>${toggle}</section>`;
  if (r.error) return `<section class="panel section"><h2>Puzzle priors</h2>${intro}
    <p>${esc(r.error)} (fitted ${ago(r.created_at)})</p>${toggle}</section>`;
  const ev = r.evaluation, fl = ev.flat, ft = ev.features;
  const better = ev.log_loss_gain > 0;
  return `<section class="panel section"><h2>Puzzle priors</h2>${intro}
    <div class="stat-row compact">${stat(n(r.attempts), "attempts fitted")}${stat(n(r.puzzles_played), "puzzles played")}
      ${stat(`± ${r.tau_elo}`, `unexplained spread <span class="small">(flat: ± ${r.flat_sigma_elo})</span>`)}
      ${stat(pct(r.explained), "of puzzle difficulty explained")}</div>
    <h3>First attempts at puzzles, predicted without their own data</h3>
    <table><tr><td></td><td class="num">Log loss</td><td class="num">Brier</td><td class="num">Attempts</td></tr>
      <tr><td>Flat prior (now${p.enabled ? ", before switching on" : ""})</td><td class="num">${fl.log_loss}</td><td class="num">${fl.brier}</td><td class="num">${n(fl.n)}</td></tr>
      <tr><td>Feature prior</td><td class="num"><b>${ft.log_loss}</b></td><td class="num">${ft.brier}</td><td class="num">${n(ft.n)}</td></tr></table>
    <p>${better ? `✅ The feature prior predicts fresh puzzles better (log loss ${ev.log_loss_gain} lower; lower is better).`
      : "⚠️ The feature prior doesn't predict fresh puzzles better yet: leave it off until there's more data."}</p>
    <h3>What makes a puzzle hard</h3>
    <p class="small">Rating points per unit of each feature (± standard error). Positive: harder. Baseline ${r.intercept_elo}.
      ${n(r.repeat_blunders)} puzzles were blundered in more than one game; ${n(r.tracked)} have a tracked blunder rate.</p>
    <div class="table-scroll"><table><tr><td>Feature</td><td class="num">Rating points</td><td class="num">±</td></tr>
      ${r.weights.map((w) => `<tr><td>${esc(w.desc)}</td><td class="num">${w.elo > 0 ? "+" : ""}${w.elo}</td>
        <td class="num small">${w.se_elo}</td></tr>`).join("")}</table></div>
    <p class="small">Fitted ${ago(r.created_at)} in ${r.seconds} s.</p>
    ${toggle}</section>`;
}

function wirePriors() {
  const b = $("priors-toggle");
  if (!b) return;
  b.onclick = async () => {
    const on = b.dataset.on === "1";
    if (!confirm(on ? "Use feature priors for unplayed puzzles from the next daily fit?"
      : "Go back to the flat prior (1500 ± 420) for unplayed puzzles from the next daily fit?")) return;
    b.disabled = true;
    try {
      await api("/api/admin/priors", { enabled: on });
      show();
    } catch (err) {
      $("priors-msg").textContent = err.message;
      b.disabled = false;
    }
  };
}

function wireRerate() {
  $("rerate").onclick = async () => {
    if (!confirm("Recompute every player's and puzzle's rating from all attempts so far?")) return;
    $("rerate").disabled = true;
    $("rerate-msg").textContent = "Recomputing…";
    try {
      const r = await api("/api/admin/rerate", {});
      flash(`Replayed ${n(r.attempts)} attempts (${n(r.players)} players, ${n(r.puzzles)} puzzles). ` +
        `Time per doubling: ${r.gamma_before.elo} → ${r.gamma_after.elo} ± ${r.gamma_after.sd}.`);
      show();
    } catch (err) {
      $("rerate-msg").textContent = err.message;
      $("rerate").disabled = false;
    }
  };
}

async function modelView(params) {
  const days = params.get("days") || "";
  const [d, m, pr] = await Promise.all([
    api(`/api/admin/calibration${days ? `?days=${encodeURIComponent(days)}` : ""}`), api("/api/model"),
    api("/api/admin/priors")]);
  const wire = () => { wireRerate(); wirePriors(); };
  const periods = [["", "All time"], ["30", "30 days"], ["7", "7 days"]].map(([v, l]) =>
    `<a href="#model${v ? `?days=${v}` : ""}" class="tab${v === days ? " on" : ""}">${l}</a>`).join("");
  if (!d.n) {
    return { html: `<div class="tabs small-tabs">${periods}</div><section class="panel section"><h2>Calibration</h2>
      <p>No rated attempts with full model data yet. This fills in as people play.</p></section>${timeModel(m)}${priorsPanel(pr)}`,
    after: wire };
  }
  const o = d.overall, mt = d.metrics;
  return { html: `<div class="tabs small-tabs">${periods}</div>
    <section class="panel section"><h2>Calibration: are predicted pass chances right?</h2>
      <p class="small">Each rated attempt's prediction is recomputed from the ratings, γ and clock stored
        <i>before</i> its outcome, so this is an honest out-of-sample check. Dots on the diagonal mean
        "predicted 70%" really does pass 70% of the time; bars show 95% intervals, dot size the number of attempts.
        Puzzles are picked to aim for a ${pct(d.target)} pass chance.</p>
      <div class="calibration">
        <div>${reliability(d.bins)}</div>
        <div>
          <div class="stat-row compact">${stat(n(d.n), "rated attempts")}${stat(pct(o.predicted), "predicted pass rate")}
            ${stat(pct(o.observed), "observed")}${stat(mt.ece.toFixed(3), "calibration error (ECE)")}
            ${stat(mt.brier.toFixed(3), "Brier score")}${stat(mt.brier_skill ?? "–", "Brier skill")}
            ${stat(mt.log_loss.toFixed(3), "log loss")}</div>
          <p class="small">ECE: the average gap between predicted and observed per bin (0 is perfect).
            Brier skill: 1 is perfect, 0 is no better than always predicting the overall pass rate.</p>
        </div>
      </div>
      ${groupTable("By how the puzzle was picked", d.by_selection,
        { match: "Matched to you (aiming for " + pct(d.target) + ")", explore: "Explore (most informative)",
          replay: "Replay", before: "Before this was recorded" })}
      ${groupTable("By clock", d.by_clock, { varied: "Varied", adaptive: "Adaptive", 10: "10 s", 15: "15 s", 30: "30 s" })}
      <h3>Bins</h3><div class="table-scroll"><table><tr><td>Predicted</td><td class="num">Attempts</td>
        <td class="num">Avg. predicted</td><td class="num">Observed</td><td class="num">95% interval</td></tr>
        ${d.bins.filter((b) => b.n).map((b) => `<tr><td>${Math.round(100 * b.from)}–${Math.round(100 * b.to)}%</td>
          <td class="num">${n(b.n)}</td><td class="num">${pct(b.predicted)}</td><td class="num">${pct(b.observed)}</td>
          <td class="num small">${pct(b.interval[0])}–${pct(b.interval[1])}</td></tr>`).join("")}</table></div>
    </section>${timeModel(m)}${priorsPanel(pr)}`, after: wire };
}

// --- Suggestions -----------------------------------------------------------

async function feedbackView(params) {
  const status = params.get("status") ?? "new";
  const d = await api(`/api/admin/feedback?status=${encodeURIComponent(status)}`);
  return `
    <div class="tabs small-tabs">${[["new", `New (${d.new})`], ["done", `Done (${d.done})`], ["all", "All"]].map(([v, l]) =>
      `<a href="#feedback?status=${v}" class="tab${v === status ? " on" : ""}">${l}</a>`).join("")}</div>
    ${d.rows.map((f) => `<section class="panel section feedback-item">
      <div class="admin-head"><span class="small">${ago(f.created_at)}${f.page ? ` · from ${/^\/puzzle\/\d+$/.test(f.page)
          ? `<a href="#puzzle/${f.page.split("/")[2]}">puzzle ${f.page.split("/")[2]}</a>`
          : `<span class="mono">${esc(f.page)}</span>`}` : ""}
        · ${f.player ? `<a href="#user/${encodeURIComponent(f.player)}">${esc(f.name)}</a>` : "no player"}
        ${f.contact ? ` · reply to <b>${esc(f.contact)}</b>` : ""}</span>
        <button class="btn secondary" data-feedback="${f.id}" data-status="${f.status === "new" ? "done" : "new"}">
          ${f.status === "new" ? "Mark done" : "Mark new"}</button></div>
      <p class="feedback-text">${esc(f.message)}</p></section>`).join("") || "<p>Nothing here.</p>"}`;
}

function afterFeedback() {
  $("view").onclick = async (e) => {
    const btn = e.target.closest("[data-feedback]");
    if (!btn) return;
    await api(`/api/admin/feedback/${btn.dataset.feedback}`, { status: btn.dataset.status });
    show();
  };
}

// --- Log -------------------------------------------------------------------

const ACTIONS = { block: "blocked", unblock: "unblocked", disable_puzzle: "took out of play",
  enable_puzzle: "put back in play", retry_import: "retried", cancel_import: "cancelled",
  start_worker: "started the import worker", feedback_done: "marked done", feedback_new: "marked new" };

function target(t) {
  const [kind, id] = t.split(":");
  if (kind === "player") return `<a href="#user/${encodeURIComponent(id)}">player ${esc(id)}</a>`;
  if (kind === "puzzle") return `<a href="#puzzle/${encodeURIComponent(id)}">puzzle ${esc(id)}</a>`;
  if (kind === "import") return `import ${esc(id)}`;
  if (kind === "feedback") return `<a href="#feedback?status=all">suggestion ${esc(id)}</a>`;
  return esc(t);
}

function logRows(rows) {
  return rows.map((e) => `<tr><td class="small">${ago(e.at)}</td><td>${esc(e.admin)}</td>
    <td>${ACTIONS[e.action] || esc(e.action)} ${e.target === "imports" ? "" : target(e.target)}</td>
    <td class="small">${esc(e.detail || "")}</td></tr>`).join("");
}

function logSection(rows) {
  return rows.length ? `<section class="panel section"><h2>Admin log</h2><table>${logRows(rows)}</table></section>` : "";
}

async function logView() {
  const rows = await api("/api/admin/log");
  return `<div class="panel board-table table-scroll"><table>
    <tr><td>When</td><td>Admin</td><td>Action</td><td>Note</td></tr>
    ${logRows(rows) || '<tr><td colspan="4">Nothing yet.</td></tr>'}</table></div>`;
}

// --- Routing ---------------------------------------------------------------

async function show() {
  const { name, arg, params } = route();
  const tab = { puzzle: "puzzles", user: "users" }[name] || name;
  for (const a of $("admin-tabs").querySelectorAll("a")) {
    a.setAttribute("aria-current", a.dataset.tab === tab ? "page" : "false");
  }
  const views = {
    overview: () => overview(), puzzles: () => puzzles(params), puzzle: () => puzzle(arg),
    users: () => users(params), user: () => user(arg), imports: () => importsView(params), log: () => logView(),
    feedback: () => feedbackView(params), model: () => modelView(params),
  };
  try {
    const out = await (views[name] || views.overview)();
    const { html, after } = typeof out === "string" ? { html: out } : out;
    $("view").innerHTML = html;
    if (after) after();
    if (name === "imports") afterImports();
    if (name === "feedback") afterFeedback();
    const filters = $("filters");
    if (filters) filters.onsubmit = (e) => {
      e.preventDefault();
      setHash(name, new FormData(filters));
    };
  } catch (err) {
    $("view").innerHTML = `<p class="notice">${esc(err.message)}</p>`;
  }
}

$("flash").onclick = () => flash("");
window.addEventListener("hashchange", () => { flash(""); show(); });
Account.load().then((a) => a.render($("account")));
show();
