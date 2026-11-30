"use strict";

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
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

// Pieces and sound are chosen on /settings.
function setupPieceSets() {
  board.setPieceImages(PIECE_SETS[chosenPieceSet()].images);
}

// "Everyone's games" or "Your games": offered once the player has imported some.
let pool = new URLSearchParams(location.search).get("pool") === "mine" ? "mine" : null;
if (!pool) { try { pool = localStorage.getItem("dontblunder-pool"); } catch (_) {} }
pool = pool === "mine" ? "mine" : "all";

function showPool(me) {
  const n = me && me.your_puzzles;
  $("pool-wrap").hidden = !n;
  if (!n) return;
  $("pool").options[1].textContent = `Your games (${n})`;
  $("pool").value = pool;
}

// Clock mode: varied (teaches the time model most), fixed, or adaptive (aims for a
// ~60% pass chance). All rated: ratings are defined at a 15 s reference clock.
let clockMode = "varied";
function setupClock() {
  try { clockMode = localStorage.getItem("dontblunder-clock") || clockMode; } catch (_) {}
  if (![...$("clock-mode").options].some((o) => o.value === clockMode)) clockMode = "varied";
  $("clock-mode").value = clockMode;
  $("clock-mode").onchange = () => {
    clockMode = $("clock-mode").value;
    try { localStorage.setItem("dontblunder-clock", clockMode); } catch (_) {}
    if (state === "playing") loadNext();
  };
}

function setupPool() {
  $("pool").onchange = () => {
    pool = $("pool").value;
    try { localStorage.setItem("dontblunder-pool", pool); } catch (_) {}
    if (state === "playing") loadNext();
  };
}

function showTurn(fen, check = false) {
  const white = fen.split(" ")[1] === "w";
  $("turn-dot").className = `turn-dot ${white ? "w" : "b"}`;
  $("turn-text").innerHTML = `${white ? "White" : "Black"} to move` +
    (check ? ` <span class="check-note">· in check</span>` : "") + ` <small>· you're at the bottom</small>`;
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

// Update the header's account summary (rating, games played, sign in/out).
function showMe(me) {
  Account.me = { ...(Account.me || {}), ...me };
  Account.render($("account"));
  showPool(Account.me);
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

// The next puzzle from the server (this starts its clock there).
async function fetchPuzzle() {
  try {
    return await api(`/api/puzzle/next?pool=${pool}&clock=${clockMode}`);
  } catch (err) {
    if (pool !== "mine") throw err;
    pool = "all";  // nothing from your games (yet): everyone's instead
    return api(`/api/puzzle/next?clock=${clockMode}`);
  }
}

function clearResult() {
  $("result").hidden = true;
  $("next").hidden = true;
  $("moves-wrap").hidden = true;
  $("moves-wrap").open = false;
}

async function loadNext(next = null) {
  clearResult();
  try {
    puzzle = await (next || fetchPuzzle());
  } catch (err) {
    $("prompt").innerHTML = `<h2>Can't load a puzzle</h2><p>${esc(err.message)}</p>`;
    return;
  }
  board.set(puzzle.fen, puzzle.legal, puzzle.last_move && puzzle.last_move.uci, puzzle.check);
  Sounds.play("position");
  board.setInteractive(true);
  showTurn(puzzle.fen, puzzle.check);
  showMe(puzzle.me);
  startClock(puzzle.time_limit, puzzle.clock === "untimed");
  $("pause").hidden = false;
  const side = puzzle.fen.split(" ")[1] === "w" ? "White" : "Black";
  const solved = puzzle.attempts ? ` · ${Math.round((100 * puzzle.passes) / puzzle.attempts)}% of ${puzzle.attempts} got it` : "";
  const lm = puzzle.last_move;
  const lastLine = lm && lm.san
    ? `<p class="small last-move">${side === "White" ? "Black" : "White"} just played ` +
      `<b>${side === "White" ? "…" : ""}${esc(lm.san)}</b> (highlighted).</p>` : "";
  $("prompt").innerHTML =
    `<h2>${side} to play${puzzle.check ? ": you're in check" : ""}</h2>${lastLine}` +
    `<p>${puzzle.your_blunder ? "<b>From your game:</b> you blundered here. Find a move that doesn't."
      : puzzle.from_your_games ? "<b>From your game:</b> your opponent blundered here. Find a move that doesn't."
      : "In a real game, the player here blundered. Find a move that doesn't."}</p>` +
    `<p>Puzzle rating ${ratingText(puzzle.rating)}${solved}</p>`;
}

// --- Countdown and pause ---------------------------------------------------
// The board stays empty during "3, 2, 1, Go!", and the puzzle is only fetched as
// "Go!" shows, so neither clock starts early. Pausing mid-puzzle hides the board
// and sets that puzzle aside unrated (you've seen it, so it won't come back rated).

const EMPTY = "8/8/8/8/8/8/8/8 w - - 0 1";
let state = "starting";  // starting | playing | paused

function blankBoard() {
  board.set(EMPTY, []);
  board.arrows([]);
  board.setInteractive(false);
  $("turn").hidden = true;
  $("clock").hidden = true;
  $("promo").hidden = true;
}

async function countIn() {
  state = "starting";
  clearResult();
  blankBoard();
  $("pause").hidden = true;
  $("prompt").innerHTML = `<h2>Get ready…</h2><p>A position where someone blundered. Find a move that doesn't.</p>` +
    `<p class="small">New here? <a href="/#how-to-play">How to play</a></p>`;
  const next = await Countdown.run($("overlay"), { onGo: fetchPuzzle });
  state = "playing";
  await loadNext(Promise.resolve(next));
}

function pause() {
  if (state !== "playing") return;
  state = "paused";
  const live = clock !== null;  // the clock runs until the puzzle is answered
  stopClock();
  if (live) api(`/api/puzzle/${puzzle.id}/skip`, { ticket: puzzle.ticket }).catch(() => {});
  clearResult();
  blankBoard();
  $("pause").hidden = true;
  $("prompt").innerHTML = `<h2>Paused</h2><p>${live
    ? "That position is set aside: it won't count for your rating, but it does end your streak."
    : "Take your time."} Resume when you're ready: there's a countdown first.</p>`;
  $("overlay").hidden = false;
  $("overlay").innerHTML = `<div class="paused"><p>Paused</p><button id="resume" type="button">Resume</button></div>`;
  $("resume").onclick = () => countIn().catch((err) => {
    $("prompt").innerHTML = `<h2>Can't load a puzzle</h2><p>${esc(err.message)}</p>`;
  });
  $("resume").focus();
}

// untimed: no countdown and no timeout; the clock counts up instead.
function startClock(limit, untimed = false) {
  stopClock();
  clock = { start: performance.now(), limit };
  $("clock").hidden = false;
  if (untimed) {
    $("clock-bar").style.width = "100%";
    $("clock-bar").className = "untimed";
    const up = () => {
      const s = Math.floor((performance.now() - clock.start) / 1000);
      $("clock-text").textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
    };
    up();
    clock.timer = setInterval(up, 500);
    return;
  }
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
  if (uci) Sounds.play(board.play(uci));
  let r;
  try {
    r = await api(`/api/puzzle/${puzzle.id}/attempt`, { ticket: puzzle.ticket, uci, time_used: used });
  } catch (err) {
    $("result").hidden = false;
    $("result").className = "result fail";
    $("result").innerHTML = `<p>Error: ${esc(err.message)}</p>`;
    $("next").hidden = false;
    return;
  }
  const mine = r.moves.find((m) => m.uci === uci);
  const untimed = puzzle.clock === "untimed";
  const best = r.moves[0];
  const g = r.game;
  const arrows = [{ uci: g.blunder_uci, color: "#d32f2f" }];
  if (best.uci !== uci) arrows.push({ uci: best.uci, color: "#2e7d32" });
  board.arrows(arrows);

  const [title, sub] = r.time.timed_out ? HEADLINE.timeout
    : r.outcome === "pass" && r.classification === "best"
      ? ["Best move!", "That's the engine's top choice."] : HEADLINE[r.outcome];
  const who = g.your_blunder ? "you" : g.mover_elo ? `a ${g.mover_elo}-rated player` : "the player";
  const link = g.url ? ` (<a href="${esc(g.url)}" target="_blank" rel="noopener">game</a>)` : "";
  const seen = g.occurrences > 1 ? ` This exact blunder appears in ${g.occurrences} games.` : "";
  Sounds.play(r.time.timed_out ? "fail" : r.outcome);
  $("result").className = `result ${r.outcome}`;
  const st = r.streak;
  const streakLine = !st ? ""
    : st.current >= 2 ? `<p class="streak-line">🔥 <b>${st.current} in a row</b>${st.new_best ? " · new personal best!" : ` · best ${st.best}`}</p>`
    : st.ended >= 2 ? `<p class="streak-line small">That ends a streak of ${st.ended}. Best: ${st.best}.</p>` : "";
  const badgeLine = (r.new_badges || []).map((b) =>
    `<p class="badge-line"><span aria-hidden="true">${b.icon}</span> <b>New badge: ${esc(b.name)}</b>. ` +
    `${esc(b.desc)}. <a href="/profile">See your badges</a></p>`).join("");
  const brag = st && st.current >= 2 ? ` 🔥 ${st.current} in a row.` : "";
  const shareText = (r.new_badges || []).length
    ? `I just earned the ${r.new_badges[0].icon} ${r.new_badges[0].name} badge on Don't Blunder??: chess puzzles from real blunders.`
    : r.outcome === "pass"
      ? `A real player blundered here, and I found a move that doesn't lose.${brag} Try Don't Blunder??`
      : "Chess puzzles from real blunders: can you find a move that doesn't lose?";
  $("result").innerHTML =
    `<h2>${title}</h2><p>${sub}</p>${streakLine}${badgeLine}` +
    (mine
      ? `<p>You played <b>${mine.san}</b> (${fmtEval(mine)}, −${mine.loss.toFixed(1)}% win chance)` +
        ` in ${r.time.used.toFixed(1)}s${untimed ? "" : ` of ${r.time.limit}s`}.`
      : `<p>No move in ${r.time.limit}s.`) +
    (best.uci !== uci ? ` Best was <b>${best.san}</b> (${fmtEval(best)}).` : "") + `</p>` +
    `<p>In the game, ${who} played <b>${g.blunder_san}??</b>, ` +
    `throwing away ${g.blunder_loss.toFixed(0)}% win chance${link}.${seen}</p>` +
    (r.rated
      ? `<p>Your rating ${ratingText(r.user.after)} ${delta(r.user.before, r.user.after)} · ` +
        `puzzle ${ratingText(r.puzzle.after)} ${delta(r.puzzle.before, r.puzzle.after)}</p>` +
        (untimed
          ? `<p class="small">Untimed puzzles are rated as if you had ${r.time.limit / 60} minutes ` +
            `(predicted pass chance ${Math.round(100 * r.time.expected_pass)}%), so a pass counts for ` +
            `less than with a clock (<a href="/about#clock">why</a>).</p>`
          : `<p class="small">Predicted pass chance with ${r.time.limit}s: ` +
            `${Math.round(100 * r.time.expected_pass)}%. Rated at the ${r.time.limit}s you were given: ` +
            `a shorter clock counts for more (<a href="/about#clock">why</a>).</p>`)
      : `<p>Already attempted: not rated.</p>`) +
    Share.html({ text: shareText, collapsed: true }) +
    `<p class="small report"><a href="/feedback?puzzle=${puzzle.id}">Problem with this puzzle? Tell us</a></p>`;
  Share.wire($("result"));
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

$("next").onclick = () => loadNext();
$("pause").onclick = pause;
document.addEventListener("keydown", (e) => {
  if ((e.key === "Enter" || e.key === "ArrowRight") && !$("next").hidden) loadNext();
  if ((e.key === "Escape" || e.key === "p") && state === "playing" &&
      !(e.target instanceof HTMLInputElement || e.target instanceof HTMLSelectElement)) pause();
});

setupPieceSets();
setupPool();
setupClock();
Promise.all([api("/api/stats"), api("/api/model")]).then(([s, m]) => {
  const g = m.gamma;
  $("stats").textContent = `${s.positions} positions · ${s.attempts} attempts so far. ` +
    `Doubling your thinking time is currently worth ≈${g.elo_per_doubling} ± ${g.elo_per_doubling_sd} ` +
    `rating points (learned from ${g.n} attempt${g.n === 1 ? "" : "s"}).`;
});
Account.load().then(() => Account.render($("account")));  // sign-in options; puzzle data updates it
countIn().catch((err) => {
  $("prompt").innerHTML = `<h2>Can't load a puzzle</h2><p>${esc(err.message)}</p>`;
});
