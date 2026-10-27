// Leaderboards: rating, and Puzzle Storm (all time / week / today). Signed-in
// players only. The choice lives in the URL hash (#rating, #storm-week, ...).
"use strict";

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);

function state() {
  const [board, period] = location.hash.slice(1).split("-");
  return { board: board === "storm" ? "storm" : "rating",
           period: ["all", "week", "day"].includes(period) ? period : "all" };
}

function row(e, board) {
  const value = board === "rating" ? `${e.value}${e.provisional ? "?" : ""}` : e.value;
  const extra = board === "rating" ? `${e.attempts} puzzles` : `${e.runs} run${e.runs === 1 ? "" : "s"}`;
  return `<tr class="${e.you ? "you" : ""}"><td class="num rank">${e.rank}</td>` +
    `<td><a href="/player/${encodeURIComponent(e.player)}">${esc(e.name)}</a>${e.you ? " <span class=\"small\">(you)</span>" : ""}</td>` +
    `<td class="num value">${value}</td><td class="num small">${extra}</td></tr>`;
}

async function load() {
  const { board, period } = state();
  for (const b of ["rating", "storm"]) {
    $(`tab-${b}`).setAttribute("aria-selected", String(b === board));
  }
  $("periods").hidden = board !== "storm";
  for (const btn of $("periods").querySelectorAll("button")) {
    btn.setAttribute("aria-pressed", String(btn.dataset.period === period));
  }
  const data = await (await fetch(`/api/leaderboard?board=${board}&period=${period}`)).json();
  $("note").textContent = board === "rating"
    ? `Signed-in players with at least ${data.min_attempts} rated puzzles. “?” means the rating is still settling.`
    : "Best Storm score per signed-in player.";
  $("board").innerHTML = data.entries.length
    ? `<tr><td class="num">#</td><td>Player</td><td class="num">${board === "rating" ? "Rating" : "Best"}</td><td></td></tr>` +
      data.entries.map((e) => row(e, board)).join("") +
      (data.you ? `<tr class="gap"><td colspan="4">…</td></tr>` + row(data.you, board) : "")
    : "";
  $("empty").hidden = data.entries.length > 0;
  $("empty").textContent = board === "rating"
    ? "Nobody here yet. Sign in and play some rated puzzles to be first."
    : "No Storm scores here yet. Be the first!";
  const me = Account.me;
  $("you").innerHTML = !me || !me.signed_in
    ? `Only signed-in players appear here. <a href="/#sign-in">Sign in</a> to join.`
    : `Don't want to appear? Turn it off in <a href="/settings">Settings</a>.`;
}

async function init() {
  const acct = await Account.load();
  acct.render($("account"));
  for (const b of ["rating", "storm"]) {
    $(`tab-${b}`).onclick = () => { location.hash = b === "storm" ? `storm-${state().period}` : "rating"; };
  }
  $("periods").onclick = (e) => {
    const p = e.target.closest("[data-period]")?.dataset.period;
    if (p) location.hash = `storm-${p}`;
  };
  window.addEventListener("hashchange", load);
  load();
}

init();
