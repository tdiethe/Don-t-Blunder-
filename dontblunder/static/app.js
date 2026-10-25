"use strict";

const $ = (id) => document.getElementById(id);
let puzzle = null;

const board = new Board($("board"), {
  onMove: submit,
  onPromotion: (choices, white) => new Promise((resolve) => {
    const el = $("promo");
    el.innerHTML = "";
    for (const c of ["q", "r", "b", "n"].filter((p) => choices.includes(p))) {
      const b = document.createElement("button");
      b.textContent = BOARD_GLYPH[c] + "︎";
      b.onclick = () => { el.hidden = true; resolve(c); };
      el.appendChild(b);
    }
    el.onclick = (e) => { if (e.target === el) { el.hidden = true; resolve(null); } };
    el.hidden = false;
  }),
});

async function api(path, body) {
  const res = await fetch(path, body ? {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  } : {});
  if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || res.statusText);
  return res.json();
}

function ratingText(r) { return `${r.elo}${r.provisional ? "?" : ""}`; }

function showMe(me) {
  const pct = me.attempts ? Math.round((100 * me.passes) / me.attempts) : 0;
  $("me").innerHTML = `Rating <b>${ratingText(me.rating)}</b> · ±${Math.round(me.rating.sigma * 48)}` +
    ` · ${me.attempts} attempt${me.attempts === 1 ? "" : "s"}${me.attempts ? ` (${pct}% safe)` : ""}`;
}

function fmtEval(m) {
  if (m.mate !== null && m.mate !== undefined) return m.mate > 0 ? `#${m.mate}` : `#-${Math.abs(m.mate)}`;
  const v = m.cp / 100;
  return (v > 0 ? "+" : "") + v.toFixed(2);
}

function delta(before, after) {
  const d = after.elo - before.elo;
  const cls = d > 0 ? "up" : d < 0 ? "down" : "";
  return `<span class="delta ${cls}">${d > 0 ? "+" : ""}${d}</span>`;
}

async function loadNext() {
  $("result").hidden = true;
  $("next").hidden = true;
  $("moves-wrap").hidden = true;
  $("moves-wrap").open = false;
  try {
    puzzle = await api("/api/puzzle/next");
  } catch (err) {
    $("prompt").innerHTML = `<h2>No puzzles</h2><p>${err.message}</p>`;
    return;
  }
  board.set(puzzle.fen, puzzle.legal);
  board.setInteractive(true);
  showMe(puzzle.me);
  const side = puzzle.fen.split(" ")[1] === "w" ? "White" : "Black";
  const solved = puzzle.attempts ? ` · ${Math.round((100 * puzzle.passes) / puzzle.attempts)}% of ${puzzle.attempts} got it` : "";
  $("prompt").innerHTML =
    `<h2>${side} to play</h2>` +
    `<p>In a real game, the player here blundered. Find a move that doesn't.</p>` +
    `<p>Puzzle rating ${ratingText(puzzle.rating)}${solved}</p>`;
}

const HEADLINE = {
  pass: ["Safe!", "That holds the position."],
  partial: ["Inaccurate", "Not a disaster, but you let some of the advantage slip."],
  fail: ["Blunder??", "That throws the position away."],
};

async function submit(uci) {
  board.setInteractive(false);
  board.play(uci);
  let r;
  try {
    r = await api(`/api/puzzle/${puzzle.id}/attempt`, { uci });
  } catch (err) {
    $("result").hidden = false;
    $("result").className = "result fail";
    $("result").innerHTML = `<p>Error: ${err.message}</p>`;
    $("next").hidden = false;
    return;
  }
  const mine = r.moves.find((m) => m.uci === uci);
  const best = r.moves[0];
  const g = r.game;
  const arrows = [{ uci: g.blunder_uci, color: "#d32f2f" }];
  if (best.uci !== uci) arrows.push({ uci: best.uci, color: "#2e7d32" });
  board.arrows(arrows);

  const [title, sub] = r.outcome === "pass" && r.classification === "best"
    ? ["Best move!", "That's the engine's top choice."] : HEADLINE[r.outcome];
  const who = g.mover_elo ? `a ${g.mover_elo}-rated player` : "the player";
  const link = g.url ? ` (<a href="${g.url}" target="_blank" rel="noopener">game</a>)` : "";
  const seen = g.occurrences > 1 ? ` This exact blunder appears in ${g.occurrences} games.` : "";
  $("result").className = `result ${r.outcome}`;
  $("result").innerHTML =
    `<h2>${title}</h2><p>${sub}</p>` +
    `<p>You played <b>${mine.san}</b> (${fmtEval(mine)}, −${mine.loss.toFixed(1)}% win chance).` +
    (best.uci !== uci ? ` Best was <b>${best.san}</b> (${fmtEval(best)}).` : "") + `</p>` +
    `<p>In the game, ${who} played <b>${g.blunder_san}??</b>, ` +
    `throwing away ${g.blunder_loss.toFixed(0)}% win chance${link}.${seen}</p>` +
    (r.rated
      ? `<p>Your rating ${ratingText(r.user.after)} ${delta(r.user.before, r.user.after)} · ` +
        `puzzle ${ratingText(r.puzzle.after)} ${delta(r.puzzle.before, r.puzzle.after)}</p>`
      : `<p>Already attempted: not rated.</p>`);
  $("result").hidden = false;

  $("moves").innerHTML = "<tr><td>Move</td><td class=num>Eval</td><td class=num>Win%</td><td></td></tr>" +
    r.moves.map((m) => {
      const cls = m.classification;
      const mark = m.uci === g.blunder_uci ? " ⟵ played in game" : m.uci === uci ? " ⟵ you" : "";
      return `<tr class="${m.uci === uci ? "you" : ""}"><td>${m.san}${mark}</td><td class=num>${fmtEval(m)}</td>` +
        `<td class=num>${m.win.toFixed(0)}</td><td><span class="tag ${cls}">${cls}</span></td></tr>`;
    }).join("");
  $("moves-wrap").hidden = false;
  $("next").hidden = false;
  showMe({ rating: r.user.after, attempts: puzzle.me.attempts + (r.rated ? 1 : 0),
           passes: puzzle.me.passes + (r.rated && r.outcome === "pass" ? 1 : 0) });
}

$("next").onclick = loadNext;
document.addEventListener("keydown", (e) => {
  if ((e.key === "Enter" || e.key === "ArrowRight") && !$("next").hidden) loadNext();
});

api("/api/stats").then((s) => { $("stats").textContent = `${s.positions} positions · ${s.attempts} attempts so far.`; });
loadNext();
