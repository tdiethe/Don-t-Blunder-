// Leaderboards: rating, and Puzzle Storm (all time / week / today). Signed-in
// players only. The choice lives in the URL hash (#rating, #storm-week, ...).
"use strict";

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);

const TRUESKILL_URL = "https://en.wikipedia.org/wiki/TrueSkill";
const MBML_URL = "https://www.mbmlbook.com/TrueSkill.html";  // Model-Based Machine Learning, chapter 3

function state() {
  const [board, period] = location.hash.slice(1).split("-");
  return { board: ["storm", "streak"].includes(board) ? board : "rating",
           period: ["all", "week", "day"].includes(period) ? period : "all",
           club: new URLSearchParams(location.search).get("club") || "" };
}

// The rating range bar: rating ± 3σ on a scale shared by every row. Its left end
// is the leaderboard score.
function rangeBar(e, scale) {
  const pos = (v) => `${((100 * (v - scale.lo)) / (scale.hi - scale.lo)).toFixed(1)}%`;
  const hiEnd = e.elo + (e.elo - e.value);
  return `<div class="range" role="img" aria-label="Rating ${e.elo}, range ${e.value} to ${hiEnd}">` +
    `<span class="span" style="left:${pos(e.value)};right:calc(100% - ${pos(hiEnd)})"></span>` +
    `<span class="score-tick" style="left:${pos(e.value)}"></span>` +
    `<span class="dot" style="left:${pos(e.elo)}"></span></div>`;
}

function row(e, board, scale) {
  const name = `<a href="/player/${encodeURIComponent(e.player)}">${esc(e.name)}</a>${Account.badge(e)}` +
    (e.you ? ` <span class="small">(you)</span>` : "");
  if (board === "streak") {
    return `<tr class="${e.you ? "you" : ""}"><td class="num rank">${e.rank}</td><td>${name}</td>` +
      `<td class="num value">${e.value}</td>` +
      `<td class="num small">${e.current ? `${e.current === e.value ? "still going: " : "now "}${e.current}` : ""}</td></tr>`;
  }
  if (board === "storm") {
    return `<tr class="${e.you ? "you" : ""}"><td class="num rank">${e.rank}</td><td>${name}</td>` +
      `<td class="num value">${e.value}</td><td class="num small">${e.runs} run${e.runs === 1 ? "" : "s"}</td></tr>`;
  }
  return `<tr class="${e.you ? "you" : ""}"><td class="num rank">${e.rank}</td>` +
    `<td>${name}<div class="small mono sum">${e.elo} − 3×${e.sd}</div></td>` +
    `<td class="num value">${e.value}</td>` +
    `<td class="range-cell">${rangeBar(e, scale)}</td>` +
    `<td class="num small">${e.attempts} puzzles</td></tr>`;
}

function explain(data) {
  const e = data.entries[0];
  const example = e
    ? `<p class="small">For example, ${esc(e.name)} is rated ${e.elo} with σ = ${e.sd}, so their score is
       ${e.elo} − 3 × ${e.sd} = <b>${e.value}</b>.</p>` : "";
  return `<h2>How the ranking works</h2>
    <p>Every rating comes with an uncertainty, <b>σ</b>: how sure the rating system
      (<a href="${TRUESKILL_URL}" target="_blank" rel="noopener">TrueSkill</a>) is
      about it. The leaderboard ranks by a cautious score, <b>rating − 3σ</b>: a level you're
      almost certainly (99.9%) above. New players have a large σ, so their score starts low and
      climbs as their rating settles. A lucky streak can't put you on top; being consistently good
      does.</p>${example}
    <p class="small">How TrueSkill works:
      <a href="${MBML_URL}" target="_blank" rel="noopener">Chapter 3 of <i>Model-Based Machine Learning</i></a>
      (a gentle, worked introduction) or
      <a href="${TRUESKILL_URL}" target="_blank" rel="noopener">Wikipedia</a>.</p>
    <p class="small legend"><span class="range demo"><span class="span" style="left:10%;right:10%"></span>` +
    `<span class="score-tick" style="left:10%"></span><span class="dot" style="left:50%"></span></span>
      dot: rating · bar: rating ± 3σ · left end: score</p>`;
}

async function load() {
  const { board, period } = state();
  for (const b of ["rating", "streak", "storm"]) {
    $(`tab-${b}`).setAttribute("aria-selected", String(b === board));
  }
  $("periods").hidden = board !== "storm";
  for (const btn of $("periods").querySelectorAll("button")) {
    btn.setAttribute("aria-pressed", String(btn.dataset.period === period));
  }
  const { club } = state();
  const res = await fetch(`/api/leaderboard?board=${board}&period=${period}` +
    (club ? `&club=${encodeURIComponent(club)}` : ""));
  if (!res.ok && club) {  // not a member (any more): back to everyone
    history.replaceState(null, "", `/leaderboard${location.hash}`);
    return load();
  }
  const data = await res.json();
  $("scope").value = club;
  $("club-link").hidden = !club;
  $("club-link").href = `/clubs?open=${encodeURIComponent(club)}`;
  document.title = `${data.club ? `${data.club.name} · ` : ""}Leaderboard · Don't Blunder??`;
  const who = data.club ? `member of ${data.club.name}` : "signed-in player";
  $("note").textContent = board === "streak"
    ? `Most rated puzzles in a row without an inaccuracy, blunder or timeout, per ${who}. Pausing mid-puzzle ends a streak.`
    : data.club
      ? (board === "rating" ? `Members of ${data.club.name} who have played a rated puzzle.`
                            : `Best Storm score per member of ${data.club.name}.`)
      : board === "rating"
        ? `Signed-in players with at least ${data.min_attempts} rated puzzles.`
        : "Best Storm score per signed-in player.";
  $("explain").hidden = board !== "rating";
  if (board === "rating") $("explain").innerHTML = explain(data);
  const all = data.entries.concat(data.you ? [data.you] : []);
  const scale = { lo: Math.min(...all.map((e) => e.value ?? 0)),
                  hi: Math.max(...all.map((e) => (e.elo ?? 0) * 2 - (e.value ?? 0))) };
  if (!(scale.hi > scale.lo)) scale.hi = scale.lo + 1;
  const cols = board === "rating" ? 5 : 4;
  $("board").className = board;
  $("board").innerHTML = data.entries.length
    ? (board === "rating"
      ? `<tr><td class="num">#</td><td>Player</td><td class="num"><a href="${TRUESKILL_URL}" target="_blank" rel="noopener" ` +
        `title="TrueSkill on Wikipedia: rating − 3σ">TrueSkill</a></td><td class="range-cell">Rating ± 3σ</td><td></td></tr>`
      : board === "streak"
        ? `<tr><td class="num">#</td><td>Player</td><td class="num">Best streak</td><td class="num">Current</td></tr>`
        : `<tr><td class="num">#</td><td>Player</td><td class="num">Best</td><td></td></tr>`) +
      data.entries.map((e) => row(e, board, scale)).join("") +
      (data.you ? `<tr class="gap"><td colspan="${cols}">…</td></tr>` + row(data.you, board, scale) : "")
    : "";
  $("empty").hidden = data.entries.length > 0;
  $("empty").textContent = board === "streak"
    ? "No streaks yet. Get a few puzzles right in a row to be first!"
    : data.club
    ? (board === "rating" ? "Nobody in this club has played a rated puzzle yet. Share the invite link and get going!"
                          : "No Storm scores in this club yet. Be the first!")
    : board === "rating"
      ? "Nobody here yet. Sign in and play some rated puzzles to be first."
      : "No Storm scores here yet. Be the first!";
  const me = Account.me;
  $("you").innerHTML = data.club
    ? `Club leaderboards show every member. <a href="/clubs?open=${encodeURIComponent(data.club.id)}">Invite people or leave the club</a>.`
    : !me || !me.signed_in
      ? `Only signed-in players appear here. <a href="/#sign-in">Sign in</a> to join.
         Playing with friends? <a href="/clubs">Start a club</a>.`
      : `Don't want to appear? Turn it off in <a href="/settings">Settings</a>.
         Playing with friends? <a href="/clubs">Start or join a club</a>.`;
}

async function init() {
  const acct = await Account.load();
  acct.render($("account"));
  for (const b of ["rating", "streak", "storm"]) {
    $(`tab-${b}`).onclick = () => { location.hash = b === "storm" ? `storm-${state().period}` : b; };
  }
  $("periods").onclick = (e) => {
    const p = e.target.closest("[data-period]")?.dataset.period;
    if (p) location.hash = `storm-${p}`;
  };
  window.addEventListener("hashchange", load);
  const mine = acct.me && acct.me.signed_in
    ? await fetch("/api/clubs").then((r) => r.json()).catch(() => ({ clubs: [] })) : { clubs: [] };
  if (mine.clubs.length) {
    $("scope").innerHTML += mine.clubs.map((c) => `<option value="${esc(c.id)}">${esc(c.name)}</option>`).join("");
    $("scope-wrap").hidden = false;
    $("scope").onchange = () => {
      const club = $("scope").value;
      history.replaceState(null, "", `/leaderboard${club ? `?club=${encodeURIComponent(club)}` : ""}${location.hash}`);
      load();
    };
  }
  load();
}

init();
