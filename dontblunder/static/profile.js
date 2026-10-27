// Profile: your own at /profile (everything), anyone's at /player/<id> (public parts).
"use strict";

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const PROVIDER_LABELS = { lichess: "Lichess", google: "Google", chesscom: "Chess.com" };
const CLOCK_LABELS = { varied: "Varied", adaptive: "Adaptive", 10: "10 s", 15: "15 s", 30: "30 s" };
const ACCOUNT_URLS = {
  lichess: (u) => `https://lichess.org/@/${encodeURIComponent(u)}`,
  chesscom: (u) => `https://www.chess.com/member/${encodeURIComponent(u)}`,
};

const publicId = location.pathname.startsWith("/player/")
  ? decodeURIComponent(location.pathname.slice("/player/".length)) : null;
const own = !publicId;

function stat(value, label) {
  return `<div><b class="mono">${value}</b>${label}</div>`;
}

function pct(n, d) { return d ? `${Math.round((100 * n) / d)}%` : "–"; }

// Rating over time as an inline SVG line (themed by CSS variables).
function chart(points) {
  const w = 600, h = 160, pad = 6;
  const lo = Math.min(...points) - 20, hi = Math.max(...points) + 20;
  const x = (i) => pad + (i * (w - 2 * pad)) / Math.max(points.length - 1, 1);
  const y = (v) => h - pad - ((v - lo) * (h - 2 * pad)) / (hi - lo);
  const line = points.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(" ");
  const last = points[points.length - 1];
  return `<svg class="chart" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" role="img" ` +
    `aria-label="Rating over the last ${points.length - 1} rated puzzles, from ${points[0]} to ${last}">` +
    `<polyline points="${line}" fill="none" stroke="var(--accent)" stroke-width="2.5" ` +
    `vector-effect="non-scaling-stroke" stroke-linejoin="round"/></svg>` +
    `<div class="chart-axis small"><span>${points.length - 1} rated puzzles ago</span>` +
    `<span>low ${Math.min(...points)} · high ${Math.max(...points)} · now <b>${last}</b></span></div>`;
}

function render(p) {
  document.title = `${p.name} · Don't Blunder??`;
  $("head").hidden = false;
  $("name").textContent = p.name;
  const accounts = p.accounts.map((a) => {
    const label = `${PROVIDER_LABELS[a.provider] || a.provider}${a.username ? `: ${esc(a.username)}` : ""}`;
    const url = ACCOUNT_URLS[a.provider] && a.username ? ACCOUNT_URLS[a.provider](a.username) : null;
    return url ? `<a href="${url}" target="_blank" rel="noopener">${label}</a>` : label;
  });
  $("sub").innerHTML = [...accounts, `playing since ${esc(p.since)}`].join(" · ");
  $("guest-note").hidden = !(own && !p.signed_in);

  const r = p.rating;
  const ranks = p.ranks || {};
  $("stats").innerHTML =
    stat(`${r.elo}${r.provisional ? "?" : ""}`, `rating <span class="small">± ${r.sigma_elo}</span>`) +
    stat(p.attempts, "rated puzzles") +
    stat(pct(p.passes, p.attempts), "safe") +
    stat(p.storm.all_time, "Storm best") +
    (ranks.rating ? stat(`#${ranks.rating}`, `<a href="/leaderboard">rating rank</a>`) : "") +
    (ranks.storm ? stat(`#${ranks.storm}`, `<a href="/leaderboard#storm">Storm rank</a>`) : "");

  if (p.history.length > 1) {
    $("chart-section").hidden = false;
    $("chart").innerHTML = chart(p.history);
  }

  const st = p.storm;
  $("storm").innerHTML = `<div class="stat-row compact">${stat(st.all_time, "best")}${stat(st.today, "today")}${stat(st.runs, "runs")}</div>` +
    (st.recent && st.recent.length
      ? `<table><tr><td>When</td><td class="num">Solved</td><td class="num">Mistakes</td><td class="num">Best streak</td></tr>` +
        st.recent.map((x) => `<tr><td>${new Date(x.started_at * 1000).toLocaleDateString()}</td>` +
          `<td class="num">${x.solved}</td><td class="num">${x.mistakes}</td><td class="num">${x.best_streak}</td></tr>`).join("") +
        `</table>`
      : (own ? `<p><a href="/storm">Play a Storm →</a></p>` : ""));

  if (!own) return;

  if (p.clocks.length) {
    $("clocks-section").hidden = false;
    $("clocks").innerHTML = `<tr><td>Clock</td><td class="num">Puzzles</td><td class="num">Safe</td><td class="num">Avg. solve</td></tr>` +
      p.clocks.map((c) => `<tr><td>${CLOCK_LABELS[c.mode] || esc(c.mode)}</td><td class="num">${c.n}</td>` +
        `<td class="num">${pct(c.passes, c.n)}</td><td class="num">${c.pass_time ?? "–"}${c.pass_time ? " s" : ""}</td></tr>`).join("");
  }
  if (p.recent.length) {
    $("recent-section").hidden = false;
    const result = (a) => a.timed_out ? ["fail", "time"] : a.outcome === "pass" ? ["pass", "safe"]
      : a.outcome === "partial" ? ["partial", "inaccurate"] : ["fail", "blunder"];
    $("recent").innerHTML = `<tr><td>Result</td><td>You</td><td>In the game</td><td class="num">Time</td><td></td></tr>` +
      p.recent.map((a) => {
        const [cls, label] = result(a);
        return `<tr><td><span class="status ${cls === "pass" ? "done" : cls === "partial" ? "running" : "failed"}">${label}</span></td>` +
          `<td>${esc(a.played || "–")}</td><td>${esc(a.blunder_san)}??</td>` +
          `<td class="num">${a.time_used.toFixed(1)} / ${Math.round(a.time_limit)} s</td>` +
          `<td>${a.game_url ? `<a href="${esc(a.game_url)}" target="_blank" rel="noopener">game</a>` : ""}</td></tr>`;
      }).join("");
  }
  if (p.signed_in) {
    $("games-section").hidden = false;
    $("games").innerHTML = p.your_puzzles
      ? `<b>${p.your_puzzles}</b> puzzles from your own games. <a href="/play?pool=mine">Practise them</a> · <a href="/import">Import more</a>`
      : `Turn the blunders in your own games into puzzles. <a href="/import">Import your games →</a>`;
  }
  $("own-links").hidden = false;
  $("own-links").innerHTML = `<a class="btn secondary" href="/settings">Settings</a>` +
    (p.player && p.leaderboard ? `<a class="btn secondary" href="/player/${encodeURIComponent(p.player)}">Your public page</a>` : "") +
    (p.signed_in ? `<form method="post" action="/auth/logout"><button class="btn secondary" type="submit">Sign out</button></form>` : "");
}

async function init() {
  Account.load().then((a) => a.render($("account")));
  const res = await fetch(own ? "/api/profile" : `/api/players/${encodeURIComponent(publicId)}`);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    $("error").hidden = false;
    $("error").textContent = data.detail || "Couldn't load this profile.";
    $("storm-section").hidden = true;
    return;
  }
  render(data);
}

init();
