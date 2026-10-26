"use strict";

const $ = (id) => document.getElementById(id);
let puzzle = null;
let clock = null; // { start, limit, timer }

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

// Piece set choice is a per-device preference.
function setupPieceSets() {
  const sel = $("piece-set");
  let chosen = DEFAULT_PIECE_SET;
  try { chosen = localStorage.getItem("dontblunder-pieces") || chosen; } catch (_) {}
  if (!PIECE_SETS[chosen]) chosen = DEFAULT_PIECE_SET;
  sel.innerHTML = Object.entries(PIECE_SETS)
    .map(([k, v]) => `<option value="${k}"${k === chosen ? " selected" : ""}>${v.name}</option>`).join("");
  board.setPieceImages(PIECE_SETS[chosen].images);
  sel.onchange = () => {
    board.setPieceImages(PIECE_SETS[sel.value].images);
    try { localStorage.setItem("dontblunder-pieces", sel.value); } catch (_) {}
  };
}

function showTurn(fen) {
  const white = fen.split(" ")[1] === "w";
  $("turn-dot").className = `turn-dot ${white ? "w" : "b"}`;
  $("turn-text").innerHTML = `${white ? "White" : "Black"} to move <small>· you're at the bottom</small>`;
  $("turn").hidden = false;
}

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
    $("prompt").innerHTML = `<h2>Can't load a puzzle</h2><p>${err.message}</p>`;
    return;
  }
  board.set(puzzle.fen, puzzle.legal);
  board.setInteractive(true);
  showTurn(puzzle.fen);
  showMe(puzzle.me);
  startClock(puzzle.time_limit);
  const side = puzzle.fen.split(" ")[1] === "w" ? "White" : "Black";
  const solved = puzzle.attempts ? ` · ${Math.round((100 * puzzle.passes) / puzzle.attempts)}% of ${puzzle.attempts} got it` : "";
  $("prompt").innerHTML =
    `<h2>${side} to play</h2>` +
    `<p>In a real game, the player here blundered. Find a move that doesn't.</p>` +
    `<p>Puzzle rating ${ratingText(puzzle.rating)}${solved}</p>`;
}

function startClock(limit) {
  stopClock();
  clock = { start: performance.now(), limit };
  $("clock").hidden = false;
  const tick = () => {
    const left = Math.max(0, limit - (performance.now() - clock.start) / 1000);
    $("clock-bar").style.width = `${(100 * left) / limit}%`;
    $("clock-bar").className = left < Math.min(5, limit / 3) ? "low" : "";
    $("clock-text").textContent = left.toFixed(left < 10 ? 1 : 0) + "s";
    if (left <= 0) submit(null);
  };
  tick();
  clock.timer = setInterval(tick, 100);
}

// Returns seconds used, or null if no clock was running.
function stopClock() {
  if (!clock) return null;
  clearInterval(clock.timer);
  const used = (performance.now() - clock.start) / 1000;
  clock = null;
  return used;
}

const HEADLINE = {
  timeout: ["Time!", "The clock ran out. In a real game, that's a loss too."],
  pass: ["Safe!", "That holds the position."],
  partial: ["Inaccurate", "Not a disaster, but you let some of the advantage slip."],
  fail: ["Blunder??", "That throws the position away."],
};

async function submit(uci) {
  const used = stopClock();
  if (used === null) return; // already submitted
  board.setInteractive(false);
  $("promo").hidden = true;
  if (uci) board.play(uci);
  let r;
  try {
    r = await api(`/api/puzzle/${puzzle.id}/attempt`, { ticket: puzzle.ticket, uci, time_used: used });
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

  const [title, sub] = r.time.timed_out ? HEADLINE.timeout
    : r.outcome === "pass" && r.classification === "best"
      ? ["Best move!", "That's the engine's top choice."] : HEADLINE[r.outcome];
  const who = g.mover_elo ? `a ${g.mover_elo}-rated player` : "the player";
  const link = g.url ? ` (<a href="${g.url}" target="_blank" rel="noopener">game</a>)` : "";
  const seen = g.occurrences > 1 ? ` This exact blunder appears in ${g.occurrences} games.` : "";
  $("result").className = `result ${r.outcome}`;
  $("result").innerHTML =
    `<h2>${title}</h2><p>${sub}</p>` +
    (mine
      ? `<p>You played <b>${mine.san}</b> (${fmtEval(mine)}, −${mine.loss.toFixed(1)}% win chance)` +
        ` in ${r.time.used.toFixed(1)}s of ${r.time.limit}s.`
      : `<p>No move in ${r.time.limit}s.`) +
    (best.uci !== uci ? ` Best was <b>${best.san}</b> (${fmtEval(best)}).` : "") + `</p>` +
    `<p>In the game, ${who} played <b>${g.blunder_san}??</b>, ` +
    `throwing away ${g.blunder_loss.toFixed(0)}% win chance${link}.${seen}</p>` +
    (r.rated
      ? `<p>Your rating ${ratingText(r.user.after)} ${delta(r.user.before, r.user.after)} · ` +
        `puzzle ${ratingText(r.puzzle.after)} ${delta(r.puzzle.before, r.puzzle.after)}</p>` +
        `<p class="small">Predicted pass chance with ${r.time.limit}s: ` +
        `${Math.round(100 * r.time.expected_pass)}%. Scored at ${r.time.scored_at.toFixed(1)}s` +
        `${r.outcome === "pass" ? " (time used: fast solves count for more)" : " (full time available)"}.</p>`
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

setupPieceSets();
Promise.all([api("/api/stats"), api("/api/model")]).then(([s, m]) => {
  const g = m.gamma;
  $("stats").textContent = `${s.positions} positions · ${s.attempts} attempts so far. ` +
    `Doubling your thinking time is currently worth ≈${g.elo_per_doubling} ± ${g.elo_per_doubling_sd} ` +
    `rating points (learned from ${g.n} attempt${g.n === 1 ? "" : "s"}).`;
});
loadNext();
