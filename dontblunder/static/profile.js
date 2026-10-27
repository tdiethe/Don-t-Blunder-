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

// Rating over time: the rating line inside TrueSkill's 95% band (rating ± 2σ),
// which narrows as the model becomes surer of the player's strength. Drawn at
// the container's pixel width (so text stays crisp) and redrawn on resize.
function drawChart(el, points) {
  const w = Math.max(el.clientWidth, 260), h = 220;
  const m = { l: 44, r: 10, t: 10, b: 24 };
  const elos = points.map((p) => p.elo);
  const now = points[points.length - 1];
  // Fit the rating line plus today's band; the early, wider band is clipped.
  let lo = Math.min(...elos) - 3 * now.sd, hi = Math.max(...elos) + 2 * now.sd;
  if (hi - lo < 200) { const mid = (hi + lo) / 2; lo = mid - 100; hi = mid + 100; }
  const n0 = points[0].n, n1 = Math.max(now.n, n0 + 1);
  const x = (n) => m.l + ((n - n0) * (w - m.l - m.r)) / (n1 - n0);
  const y = (v) => m.t + ((hi - v) * (h - m.t - m.b)) / (hi - lo);
  const xy = (p, v) => `${x(p.n).toFixed(1)},${y(v).toFixed(1)}`;
  const band = points.map((p) => xy(p, p.elo + 2 * p.sd)).concat(
    points.slice().reverse().map((p) => xy(p, p.elo - 2 * p.sd))).join(" ");
  const line = points.map((p) => xy(p, p.elo)).join(" ");
  const score = points.map((p) => xy(p, p.elo - 3 * p.sd)).join(" ");  // the leaderboard score
  const step = [50, 100, 200, 250, 500].find((s) => (hi - lo) / s <= 5) || 1000;
  let grid = "";
  for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) {
    grid += `<line x1="${m.l}" x2="${w - m.r}" y1="${y(v)}" y2="${y(v)}" class="grid"/>` +
      `<text x="${m.l - 6}" y="${y(v) + 4}" text-anchor="end">${v}</text>`;
  }
  el.innerHTML =
    `<svg class="chart" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" role="img" ` +
    `aria-label="Rating over ${points.length - 1} rated puzzles: from ${points[0].elo} ± ${2 * points[0].sd} to ${now.elo} ± ${2 * now.sd}">` +
    `<defs><clipPath id="plot"><rect x="${m.l}" y="${m.t}" width="${w - m.l - m.r}" height="${h - m.t - m.b}"/></clipPath></defs>` +
    grid +
    `<g clip-path="url(#plot)"><polygon points="${band}" class="band"/>` +
    `<polyline points="${score}" class="score"/><polyline points="${line}" class="line"/></g>` +
    `<text x="${m.l}" y="${h - 6}">${n0 ? `puzzle ${n0}` : "start"}</text>` +
    `<text x="${w - m.r}" y="${h - 6}" text-anchor="end">puzzle ${now.n}</text>` +
    `<g class="cursor" hidden><line class="cursor-line" y1="${m.t}" y2="${h - m.b}"/><circle r="4"/></g>` +
    `</svg><div class="chart-tip small" aria-live="polite"></div>`;

  // Hover or touch to read off any point.
  const svg = el.querySelector("svg"), cur = svg.querySelector(".cursor"), tip = el.querySelector(".chart-tip");
  const show = (ev) => {
    const px = ev.clientX - svg.getBoundingClientRect().left;
    const n = Math.round(n0 + ((px - m.l) * (n1 - n0)) / (w - m.l - m.r));
    const p = points[Math.max(0, Math.min(points.length - 1, n - n0))];
    cur.removeAttribute("hidden");
    cur.querySelector("line").setAttribute("x1", x(p.n));
    cur.querySelector("line").setAttribute("x2", x(p.n));
    cur.querySelector("circle").setAttribute("cx", x(p.n));
    cur.querySelector("circle").setAttribute("cy", y(p.elo));
    tip.innerHTML = `${p.n ? `After puzzle ${p.n}` : "Start"}: <b>${p.elo}</b>, 95% sure it's ` +
      `${p.elo - 2 * p.sd}–${p.elo + 2 * p.sd}; leaderboard score ${p.elo - 3 * p.sd}`;
  };
  svg.addEventListener("pointermove", show);
  svg.addEventListener("pointerdown", show);
  svg.addEventListener("pointerleave", () => { cur.setAttribute("hidden", ""); tip.textContent = ""; });
}

function chartSection(p) {
  const pts = p.history, first = pts[0], now = pts[pts.length - 1];
  const shrunk = first.sd ? Math.round(100 * (1 - now.sd / first.sd)) : 0;
  $("chart-stats").innerHTML =
    stat(`${now.elo}`, "now") +
    stat(p.rating.score, `leaderboard score <span class="small">(${now.elo} − 3×${now.sd})</span>`) +
    stat(p.peak, "peak") + stat(p.lowest, "lowest") +
    stat(`±${2 * now.sd}`, `95% range${first.n === 0 && shrunk > 0 ? ` <span class="small">(was ±${2 * first.sd}: ${shrunk}% narrower)</span>` : ""}`);
  drawChart($("chart"), pts);
  let width = $("chart").clientWidth;
  new ResizeObserver(() => {
    if ($("chart").clientWidth !== width) { width = $("chart").clientWidth; drawChart($("chart"), pts); }
  }).observe($("chart"));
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
    chartSection(p);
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
