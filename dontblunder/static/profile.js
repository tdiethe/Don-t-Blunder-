// Profile: your own at /profile (everything), anyone's at /player/<id> (public parts).
"use strict";

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const PROVIDER_LABELS = { lichess: "Lichess", google: "Google", chesscom: "Chess.com", apple: "Apple" };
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

function chartSection(p) {
  const pts = p.history, first = pts[0], now = pts[pts.length - 1];
  const shrunk = first.sd ? Math.round(100 * (1 - now.sd / first.sd)) : 0;
  $("chart-stats").innerHTML =
    stat(`${now.elo}`, "now") +
    stat(p.rating.score, `leaderboard score <span class="small">(${now.elo} − 3×${now.sd})</span>`) +
    stat(p.peak, "peak") + stat(p.lowest, "lowest") +
    stat(`±${2 * now.sd}`, `95% range${first.n === 0 && shrunk > 0 ? ` <span class="small">(was ±${2 * first.sd}: ${shrunk}% narrower)</span>` : ""}`);
  RatingChart.attach($("chart"), pts);
}

function renderBadges(b) {
  if (!b) return;
  $("badges-section").hidden = !(b.earned.length || (own && b.next.length));
  $("badges").innerHTML = b.earned.length
    ? b.earned.map((x) => `<div class="badge" title="${esc(x.desc)}"><span class="icon" aria-hidden="true">${x.icon}</span>
        <span><b>${esc(x.name)}</b><span class="small">${esc(x.desc)}</span></span></div>`).join("")
    : `<p class="small">${own ? "No badges yet: they come with milestones, below." : "No badges yet."}</p>`;
  if (own && b.next.length) {
    $("next-badges").hidden = false;
    $("next-badges").innerHTML = `<h3>Next up</h3>` + b.next.map((x) => {
      const pct = Math.max(0, Math.min(100, Math.round((100 * x.have) / x.need)));
      return `<div class="next-badge"><span class="icon" aria-hidden="true">${x.icon}</span>
        <span class="what"><b>${esc(x.name)}</b>
          <span class="bar" role="img" aria-label="${pct}%"><span style="width:${pct}%"></span></span></span>
        <span class="small num">${x.have.toLocaleString()} / ${x.need.toLocaleString()}${x.unit ? ` ${esc(x.unit)}` : ""}</span></div>`;
    }).join("");
  }
}

function render(p) {
  document.title = `${p.name} · Don't Blunder??`;
  $("head").hidden = false;
  $("name").textContent = p.name;
  $("supporter").hidden = !p.supporter;
  const accounts = p.accounts.map((a) => {
    const label = `${PROVIDER_LABELS[a.provider] || a.provider}${a.username ? `: ${esc(a.username)}` : ""}`;
    const url = ACCOUNT_URLS[a.provider] && a.username ? ACCOUNT_URLS[a.provider](a.username) : null;
    return url ? `<a href="${url}" target="_blank" rel="noopener">${label}</a>` : label;
  });
  $("sub").innerHTML = [...accounts, `playing since ${esc(p.since)}`].join(" · ");
  $("guest-note").hidden = !(own && !p.signed_in);
  if (own && p.signed_in) {
    $("signins").innerHTML = Account.linkPanel(p.accounts, "/profile");
    $("signins-section").hidden = false;
  }

  const r = p.rating;
  const ranks = p.ranks || {};
  $("stats").innerHTML =
    stat(`${r.elo}${r.provisional ? "?" : ""}`, `rating <span class="small">± ${r.sigma_elo}</span>`) +
    stat(p.attempts, "rated puzzles") +
    stat(pct(p.passes, p.attempts), "safe") +
    stat(p.streak.best, "best streak") +
    (p.streak.current ? stat(p.streak.current, "current streak") : "") +
    stat(p.storm.all_time, "Storm best") +
    (ranks.rating ? stat(`#${ranks.rating}`, `<a href="/leaderboard">rating rank</a>`) : "") +
    (ranks.streak ? stat(`#${ranks.streak}`, `<a href="/leaderboard#streak">streak rank</a>`) : "") +
    (ranks.storm ? stat(`#${ranks.storm}`, `<a href="/leaderboard#storm">Storm rank</a>`) : "");

  renderBadges(p.badges);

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
    const result = (a) => a.outcome === "skip" ? ["skip", "paused"]
      : a.timed_out ? ["fail", "time"] : a.outcome === "pass" ? ["pass", "safe"]
      : a.outcome === "partial" ? ["partial", "inaccurate"] : ["fail", "blunder"];
    $("recent").innerHTML = `<tr><td>Result</td><td>You</td><td>In the game</td><td class="num">Time</td><td></td></tr>` +
      p.recent.map((a) => {
        const [cls, label] = result(a);
        return `<tr><td><span class="status ${cls === "pass" ? "done" : cls === "partial" ? "running" : cls === "skip" ? "" : "failed"}">${label}</span></td>` +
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
  if (p.player && p.leaderboard) {
    $("share-section").hidden = false;
    $("share-profile").innerHTML = Share.html({
      path: `/player/${encodeURIComponent(p.player)}`,
      text: `My Don't Blunder?? profile: rating ${p.rating.elo}, ${p.passes} puzzles solved` +
        `${p.streak.best ? `, best streak ${p.streak.best}` : ""}.`,
    });
    Share.wire($("share-profile"));
  }
  $("own-links").hidden = false;
  $("own-links").innerHTML = `<a class="btn secondary" href="/settings">Settings</a>` +
    (p.player && p.leaderboard ? `<a class="btn secondary" href="/player/${encodeURIComponent(p.player)}">Your public page</a>` : "") +
    (p.signed_in ? `<form method="post" action="/auth/logout"><button class="btn secondary" type="submit">Sign out</button></form>` : "");
}

async function init() {
  // Wait for both: the sign-in card needs the list of providers.
  const [acct, res] = await Promise.all([
    Account.load(), fetch(own ? "/api/profile" : `/api/players/${encodeURIComponent(publicId)}`)]);
  acct.render($("account"));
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
