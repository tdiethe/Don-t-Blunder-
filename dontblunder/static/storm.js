// Puzzle Storm: as many safe moves as you can before the clock runs out.
// The server owns the clock; this page counts down to the deadline it reports.
"use strict";

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
let rules = null;
let run = null;      // {id, remaining, solved, mistakes, streak, ended}
let puzzle = null;   // {id, fen, legal, rating}
let deadline = 0;    // performance.now() when the clock hits zero
let ticker = null;
let busy = false;

const board = new Board($("board"), {
  onMove: move,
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

function setupBoard() {
  board.setPieceImages(PIECE_SETS[chosenPieceSet()].images);  // chosen on /settings
}

async function api(path, body) {
  const res = await fetch(path, body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw Object.assign(new Error(data.detail || res.statusText), { status: res.status });
  return data;
}

function show(id) {
  for (const s of ["intro", "running", "done"]) $(s).hidden = s !== id;
}

function fmt(sec) {
  const s = Math.max(0, Math.ceil(sec));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

function showTurn(fen, check = false) {
  const white = fen.split(" ")[1] === "w";
  $("turn-dot").className = `turn-dot ${white ? "w" : "b"}`;
  $("turn-text").innerHTML = `${white ? "White" : "Black"} to move` +
    (check ? ` <span class="check-note">· in check</span>` : "");
  $("turn").hidden = false;
}

function renderRecords(rec) {
  if (!rec || !rec.runs) {
    $("records").innerHTML = "";
    return;
  }
  $("records").innerHTML =
    `<div><b class="mono">${rec.all_time}</b> best</div>` +
    `<div><b class="mono">${rec.today}</b> today</div>` +
    `<div><b class="mono">${rec.runs}</b> run${rec.runs === 1 ? "" : "s"}</div>`;
}

function syncClock(remaining) {
  deadline = performance.now() + remaining * 1000;
  tick();
}

function tick() {
  const left = (deadline - performance.now()) / 1000;
  $("storm-time").textContent = fmt(left);
  $("storm-time").classList.toggle("low", left < 20);
  if (left <= 0 && run && !run.ended) finish();
}

function popDelta(text, cls) {
  const el = $("storm-delta");
  el.textContent = text;
  el.className = `delta-pop ${cls}`;
  void el.offsetWidth;  // restart the animation
  el.classList.add("show");
}

function renderStats() {
  $("score").textContent = run.solved;
  $("streak").textContent = run.streak;
  const into = run.streak % rules.bonus_every;
  $("combo-bar").style.width = `${(100 * into) / rules.bonus_every}%`;
  $("combo-text").textContent = `${rules.bonus_every - into} more in a row for +${rules.bonus} s`;
}

function setPuzzle(p) {
  puzzle = p;
  board.arrows([]);
  board.set(p.fen, p.legal, p.last_move && p.last_move.uci, p.check);
  board.setInteractive(true);
  showTurn(p.fen, p.check);
}

async function start() {
  $("start").disabled = $("again").disabled = true;
  try {
    // The run (and the server's clock) starts as "Go!" shows.
    board.set("8/8/8/8/8/8/8/8 w - - 0 1", []);
    board.arrows([]);
    $("turn").hidden = true;
    const s = await Countdown.run($("overlay"), { onGo: () => api("/api/storm/start", {}) });
    run = s.run;
    show("running");
    $("flash").textContent = "";
    renderStats();
    setPuzzle(s.puzzle);
    Sounds.play("position");
    syncClock(run.remaining);
    clearInterval(ticker);
    ticker = setInterval(tick, 100);
  } catch (err) {
    $("flash").textContent = err.message;
    show("intro");
    $("records").innerHTML = `<p class="notice">${esc(err.message)}</p>`;
  } finally {
    $("start").disabled = $("again").disabled = false;
  }
}

async function move(uci) {
  if (busy || !run || run.ended) return;
  busy = true;
  board.setInteractive(false);
  $("promo").hidden = true;
  Sounds.play(board.play(uci));
  let r;
  try {
    r = await api(`/api/storm/${run.id}/move`, { position_id: puzzle.id, uci });
  } catch (err) {
    busy = false;
    // Time's up by the server's clock (or the run already ended): show the result.
    if (err.status === 409 && /time|ended/.test(err.message)) return finish();
    $("flash").textContent = err.message;
    board.set(puzzle.fen, puzzle.legal, puzzle.last_move && puzzle.last_move.uci, puzzle.check);
    board.setInteractive(true);
    return;
  }
  run = r.run;
  syncClock(run.remaining);
  renderStats();
  const bonus = r.correct && run.streak > 0 && run.streak % rules.bonus_every === 0;
  if (r.correct) {
    Sounds.play("pass");
    if (bonus) popDelta(`+${rules.bonus}s`, "up");
    $("flash").innerHTML = `<span class="ok">✓ ${esc(r.played)}</span>`;
  } else {
    Sounds.play("fail");
    popDelta(`−${rules.penalty}s`, "down");
    board.arrows([{ uci: r.best_uci, color: "#2e7d32" }]);
    $("flash").innerHTML = `<span class="bad">✗ ${esc(r.played)}</span> · safe was <b>${esc(r.best)}</b>`;
  }
  // A beat to see what happened (longer after a mistake), then the next one.
  await new Promise((res) => setTimeout(res, r.correct ? 250 : 900));
  busy = false;
  if (r.summary) return showSummary(r.summary);
  if (r.puzzle) {
    setPuzzle(r.puzzle);
    Sounds.play("position");
  }
}

async function finish() {
  if (!run || run.ended) return;
  run.ended = true;
  clearInterval(ticker);
  board.setInteractive(false);
  $("storm-time").textContent = "0:00";
  try {
    const r = await api(`/api/storm/${run.id}/end`, {});
    showSummary(r.summary);
  } catch (err) {
    $("flash").textContent = err.message;
  }
}

function showSummary(sm) {
  run.ended = true;
  clearInterval(ticker);
  board.setInteractive(false);
  Sounds.play(sm.new_best ? "pass" : "position");
  $("final").textContent = sm.solved;
  $("storm-share").innerHTML = sm.solved ? Share.html({
    label: "Share your score", collapsed: true, path: "/storm",
    text: `I solved ${sm.solved} puzzle${sm.solved === 1 ? "" : "s"} in a 3-minute Puzzle Storm on Don't Blunder??` +
      `${sm.new_best ? " (a new personal best!)" : ""}. Can you beat it?`,
  }) : "";
  Share.wire($("storm-share"));
  $("new-best").hidden = !sm.new_best;
  $("final-stats").innerHTML =
    `<div><b class="mono">${sm.mistakes}</b> mistake${sm.mistakes === 1 ? "" : "s"}</div>` +
    `<div><b class="mono">${sm.best_streak}</b> best streak</div>` +
    (sm.top_elo ? `<div><b class="mono">${sm.top_elo}</b> hardest solved</div>` : "") +
    `<div><b class="mono">${sm.records.all_time}</b> your best</div>`;
  $("missed").innerHTML = sm.missed.length
    ? `<h3>Your mistakes</h3><ol class="missed">` + sm.missed.map((m) =>
      `<li>#${m.n}: you played <b>${esc(m.played)}</b>, safe was <b>${esc(m.best)}</b>` +
      (m.url ? ` · <a href="${esc(m.url)}" target="_blank" rel="noopener">game</a>` : "") +
      ` · <a class="small" href="/feedback?puzzle=${encodeURIComponent(m.id)}">report a problem</a></li>`).join("") + `</ol>`
    : (sm.solved ? `<p>No mistakes. Clean run!</p>` : "");
  renderRecords(sm.records);
  show("done");
}

async function init() {
  setupBoard();
  Account.load().then((a) => a.render($("account")));
  const info = await api("/api/storm");
  rules = info.rules;
  $("rules").innerHTML =
    `<li><b>${fmt(rules.duration)}</b> on the clock. Puzzles get harder as you solve them.</li>` +
    `<li>A mistake costs <b>${rules.penalty} s</b>. An inaccuracy counts as a mistake here.</li>` +
    `<li>Every <b>${rules.bonus_every}</b> in a row earns <b>+${rules.bonus} s</b>.</li>`;
  renderRecords(info.records);
  $("start").onclick = start;
  $("again").onclick = start;
  $("stop").onclick = finish;
  // Show an empty board until the run starts.
  board.set("8/8/8/8/8/8/8/8 w - - 0 1", []);
}

init();
