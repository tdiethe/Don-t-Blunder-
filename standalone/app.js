"use strict";
// Browser port of dontblunder/{trueskill,grading,timemodel,service}.py.

// ---------- TrueSkill (two teams, weighted members, draws) ----------
const MU = 25, SIGMA = MU / 3, BETA = SIGMA / 2, TAU = SIGMA / 100;
const DRAW_MARGIN = 0.1777119809885155 * BETA; // inv_cdf((0.10 + 1) / 2) * sqrt(2) * BETA
const ELO_PER_MU = 200 / BETA;
const toElo = (mu) => Math.round(1500 + (mu - MU) * ELO_PER_MU);

function erfc(x) { // Numerical Recipes erfcc, fractional error < 1.2e-7
  const z = Math.abs(x), t = 1 / (1 + 0.5 * z);
  const r = t * Math.exp(-z * z - 1.26551223 + t * (1.00002368 + t * (0.37409196 + t * (0.09678418 +
    t * (-0.18628806 + t * (0.27886807 + t * (-1.13520398 + t * (1.48851587 + t * (-0.82215223 + t * 0.17087277)))))))));
  return x >= 0 ? r : 2 - r;
}
const pdf = (x) => Math.exp(-0.5 * x * x) / Math.sqrt(2 * Math.PI);
const cdf = (x) => 0.5 * erfc(-x / Math.SQRT2);
const clamp01 = (w) => Math.min(Math.max(w, 0), 1);

function vWin(t, e) { const x = t - e, d = cdf(x); return d < 1e-300 ? -x : pdf(x) / d; }
function wWin(t, e) { const v = vWin(t, e); return clamp01(v * (v + t - e)); }
function vDraw(t, e) {
  const a = -e - t, b = e - t, d = cdf(b) - cdf(a);
  if (d < 1e-300) return t > 0 ? -t - e : -t + e;
  return (pdf(a) - pdf(b)) / d;
}
function wDraw(t, e) {
  const a = -e - t, b = e - t, d = cdf(b) - cdf(a);
  if (d < 1e-300) return 1;
  const v = vDraw(t, e);
  return clamp01(v * v + (b * pdf(b) - a * pdf(a)) / d);
}

// winners/losers: [[{mu, sigma}, weight], ...]; dynamics already applied.
function rateTwoTeams(winners, losers, drawn) {
  const all = winners.concat(losers);
  const c2 = 2 * BETA * BETA + all.reduce((s, [r, w]) => s + w * w * r.sigma * r.sigma, 0);
  const c = Math.sqrt(c2);
  const sum = (team) => team.reduce((s, [r, w]) => s + w * r.mu, 0);
  const t = (sum(winners) - sum(losers)) / c, e = DRAW_MARGIN / c;
  const v = drawn ? vDraw(t, e) : vWin(t, e), w = drawn ? wDraw(t, e) : wWin(t, e);
  const upd = ([r, wt], sign) => {
    const varr = r.sigma * r.sigma;
    return { mu: r.mu + sign * wt * varr / c * v, sigma: Math.sqrt(varr * Math.max(1 - wt * wt * varr / c2 * w, 1e-6)) };
  };
  return [winners.map((m) => upd(m, 1)), losers.map((m) => upd(m, -1))];
}
const withDyn = (r, tau) => ({ mu: r.mu, sigma: Math.sqrt(r.sigma * r.sigma + tau * tau) });
function matchQuality(a, b) {
  const c2 = 2 * BETA * BETA + a.sigma ** 2 + b.sigma ** 2;
  return Math.sqrt(2 * BETA * BETA / c2) * Math.exp(-((a.mu - b.mu) ** 2) / (2 * c2));
}

// ---------- grading ----------
function classify(loss) {
  if (loss < 2) return "best";
  if (loss < 10) return "good";
  if (loss < 20) return "inaccuracy";
  if (loss < 30) return "mistake";
  return "blunder";
}
const outcomeFor = (cls) => (cls === "best" || cls === "good") ? "pass" : cls === "inaccuracy" ? "partial" : "fail";

// ---------- thinking time ----------
const T_REF = 15, T_MIN = 5, T_MAX = 45, PASS_TIME_FLOOR = 3;
const GAMMA_PRIOR = { mu: BETA / 2, sigma: BETA / 2, n: 0 }, GAMMA_TAU = 0.002;
const timeWeight = (s) => Math.log2(s / T_REF);
const sampleTimeLimit = () => Math.round(Math.exp(Math.log(T_MIN) + Math.random() * (Math.log(T_MAX) - Math.log(T_MIN))));
const scoringTime = (outcome, limit, used) => outcome === "pass" ? Math.max(Math.min(used, limit), PASS_TIME_FLOOR) : limit;

function rateAttempt(user, puzzle, gamma, x, outcome) {
  const u = withDyn(user, TAU), p = withDyn(puzzle, TAU), g = withDyn(gamma, GAMMA_TAU);
  const team = [[u, 1], [g, x]];
  if (outcome === "pass") { const [[u2, g2], [p2]] = rateTwoTeams(team, [[p, 1]], false); return [u2, p2, g2]; }
  if (outcome === "fail") { const [[p2], [u2, g2]] = rateTwoTeams([[p, 1]], team, false); return [u2, p2, g2]; }
  const [[u2, g2], [p2]] = rateTwoTeams(team, [[p, 1]], true); return [u2, p2, g2];
}
function passProbability(user, puzzle, gamma, seconds) {
  const x = timeWeight(seconds);
  const c = Math.sqrt(2 * BETA * BETA + user.sigma ** 2 + puzzle.sigma ** 2 + x * x * gamma.sigma ** 2);
  return cdf((user.mu + x * gamma.mu - puzzle.mu - DRAW_MARGIN) / c);
}

// ---------- storage: shared db when available, else this device ----------
const LS_KEY = "dontblunder-v1";
const store = {
  mode: "device", db: null, uid: null,
  me: { mu: MU, sigma: SIGMA, attempts: 0, passes: 0, seen: [] },
  puzzles: {}, // id -> {mu, sigma, attempts, passes}
  gamma: { ...GAMMA_PRIOR },
  note: "",
};
const puzzleRating = (id) => store.puzzles[id] || { mu: MU, sigma: SIGMA, attempts: 0, passes: 0 };

function loadDevice() {
  try {
    const s = JSON.parse(localStorage.getItem(LS_KEY) || "null");
    if (s) Object.assign(store, { me: s.me, puzzles: s.puzzles || {}, gamma: s.gamma || { ...GAMMA_PRIOR } });
  } catch (_) { /* storage blocked: start fresh */ }
}
function saveDevice() {
  try { localStorage.setItem(LS_KEY, JSON.stringify({ me: store.me, puzzles: store.puzzles, gamma: store.gamma })); } catch (_) {}
}

async function initStore() {
  loadDevice();
  const withTimeout = (p, ms) => Promise.race([p, new Promise((r) => setTimeout(() => r(null), ms))]);
  try {
    const cl = window.claude;
    if (!cl || !cl.use) return;
    const [db, user] = await withTimeout(Promise.all([cl.use("db"), cl.use("user")]), 6000) || [];
    if (!db || !user) return;
    const uid = await user.id();
    const canWrite = await user.can("data.write");
    if (!uid || canWrite === false) return;
    const prof = await db.doc(`data/users/${uid}/profile`).get();
    const [ps, gs] = await Promise.all([db.collection("puzzles").get(), db.doc("model/gamma").get()]);
    const puzzles = {};
    ps.docs.forEach((d) => { puzzles[d.id] = { ...d.data() }; });
    Object.assign(store, {
      mode: "shared", db, uid, puzzles,
      gamma: gs.exists ? { ...gs.data() } : { ...GAMMA_PRIOR },
      me: prof.exists ? { ...prof.data() } : { mu: MU, sigma: SIGMA, attempts: 0, passes: 0, seen: [] },
    });
    // Keep shared ratings fresh while other people play.
    db.collection("puzzles").onSnapshot((snap) => {
      snap.docs.forEach((d) => { store.puzzles[d.id] = { ...d.data() }; });
    }, () => {});
    db.doc("model/gamma").onSnapshot((snap) => { if (snap.exists) { store.gamma = { ...snap.data() }; showStats(); } }, () => {});
  } catch (_) {
    store.mode = "device";
  }
}

async function persist(pid) {
  if (store.mode === "shared") {
    try {
      await store.db.doc(`puzzles/${pid}`).set(store.puzzles[pid]);
      await store.db.doc("model/gamma").set(store.gamma);
      await store.db.doc(`data/users/${store.uid}/profile`).set(store.me);
      return;
    } catch (e) {
      store.mode = "device";
      store.note = "Shared ratings couldn't be saved, so this result was saved on this device instead.";
    }
  }
  saveDevice();
}

// ---------- puzzle selection ----------
function pickPuzzle() {
  const seen = new Set(store.me.seen);
  const target = { mu: store.me.mu - 0.35 * BETA, sigma: store.me.sigma };
  const unseen = PUZZLES.filter((p) => !seen.has(p.id))
    .map((p) => ({ p, r: puzzleRating(p.id), k: Math.random() }))
    .sort((a, b) => Math.abs(a.r.mu - target.mu) - Math.abs(b.r.mu - target.mu) || a.k - b.k)
    .slice(0, 60);
  if (!unseen.length) {
    // Everything seen: replay (unrated) the one seen longest ago.
    const id = store.me.seen[0];
    return PUZZLES.find((p) => p.id === id) || PUZZLES[0];
  }
  const weights = unseen.map(({ r }) => matchQuality(target, r) ** 2);
  let x = Math.random() * weights.reduce((a, b) => a + b, 0);
  for (let i = 0; i < unseen.length; i++) { x -= weights[i]; if (x <= 0) return unseen[i].p; }
  return unseen[unseen.length - 1].p;
}

function scoreAttempt(puzzle, uci, limit, used) {
  const move = uci ? puzzle.moves.find((m) => m.uci === uci) : null;
  const timedOut = !move || used > limit;
  const cls = move ? classify(move.loss) : "timeout";
  const outcome = timedOut ? "fail" : outcomeFor(cls);
  const rated = !store.me.seen.includes(puzzle.id);
  const userBefore = { mu: store.me.mu, sigma: store.me.sigma };
  const pr = puzzleRating(puzzle.id);
  const puzzleBefore = { mu: pr.mu, sigma: pr.sigma };
  const gammaBefore = { mu: store.gamma.mu, sigma: store.gamma.sigma };
  const expected = passProbability(userBefore, puzzleBefore, gammaBefore, limit);
  let userAfter = userBefore, puzzleAfter = puzzleBefore, gammaAfter = gammaBefore, scoredAt = null;
  if (rated) {
    scoredAt = scoringTime(outcome, limit, used);
    [userAfter, puzzleAfter, gammaAfter] = rateAttempt(userBefore, puzzleBefore, gammaBefore, timeWeight(scoredAt), outcome);
    const passed = outcome === "pass" ? 1 : 0;
    store.me = { ...store.me, ...userAfter, attempts: store.me.attempts + 1, passes: store.me.passes + passed,
                 seen: store.me.seen.concat(puzzle.id) };
    store.puzzles[puzzle.id] = { ...puzzleAfter, attempts: (pr.attempts || 0) + 1, passes: (pr.passes || 0) + passed };
    store.gamma = { ...gammaAfter, n: (store.gamma.n || 0) + 1 };
  } else {
    // Move a replayed puzzle to the back of the replay queue.
    store.me = { ...store.me, seen: store.me.seen.filter((id) => id !== puzzle.id).concat(puzzle.id) };
  }
  return { move, cls, outcome, rated, timedOut, used, limit, scoredAt, expected,
           userBefore, userAfter, puzzleBefore, puzzleAfter };
}

// ---------- UI ----------
const $ = (id) => document.getElementById(id);
let current = null; // { puzzle, limit }
let clock = null;

const board = new Board($("board"), {
  onMove: submit,
  onPromotion: (choices) => new Promise((resolve) => {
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

const ratingText = (r) => `${toElo(r.mu)}${r.sigma > 4 ? "?" : ""}`;
function delta(a, b) {
  const d = toElo(b.mu) - toElo(a.mu);
  return `<span class="mono ${d > 0 ? "up" : d < 0 ? "down" : ""}">${d > 0 ? "+" : ""}${d}</span>`;
}
function fmtEval(m) {
  if (m.mate !== null && m.mate !== undefined) return m.mate > 0 ? `#${m.mate}` : `#-${Math.abs(m.mate)}`;
  const v = m.cp / 100;
  return (v > 0 ? "+" : "") + v.toFixed(2);
}

function showMe() {
  const m = store.me;
  const pct = m.attempts ? Math.round((100 * m.passes) / m.attempts) : null;
  $("me").innerHTML = `<span>Your rating <b>${ratingText(m)}</b></span>` +
    `<span class="mono">±${Math.round(m.sigma * ELO_PER_MU)}</span>` +
    `<span>${m.attempts} attempt${m.attempts === 1 ? "" : "s"}${pct === null ? "" : ` · ${pct}% safe`}</span>`;
}
function showStats() {
  const g = store.gamma;
  const where = store.mode === "shared"
    ? "Puzzle ratings and the time effect are shared with everyone who has this page; your own rating is private to you."
    : "Ratings are saved on this device only.";
  $("stats").textContent = `Doubling your thinking time is currently worth about ${Math.round(g.mu * ELO_PER_MU)} ± ` +
    `${Math.round(g.sigma * ELO_PER_MU)} rating points (learned from ${g.n || 0} attempt${g.n === 1 ? "" : "s"}). ${where}`;
}

function startClock(limit) {
  stopClock();
  clock = { start: performance.now(), limit };
  $("clock").hidden = false;
  const tick = () => {
    if (!clock) return;
    const left = Math.max(0, limit - (performance.now() - clock.start) / 1000);
    $("clock-bar").style.width = `${(100 * left) / limit}%`;
    $("clock-bar").className = left < Math.min(5, limit / 3) ? "low" : "";
    $("clock-text").textContent = left.toFixed(left < 10 ? 1 : 0) + "s";
    if (left <= 0) submit(null);
  };
  tick();
  clock.timer = setInterval(tick, 100);
}
function stopClock() {
  if (!clock) return null;
  clearInterval(clock.timer);
  const used = (performance.now() - clock.start) / 1000;
  clock = null;
  return used;
}

function loadNext() {
  $("result").hidden = true;
  $("next").hidden = true;
  $("moves-wrap").hidden = true;
  $("moves-wrap").open = false;
  const puzzle = pickPuzzle();
  const limit = sampleTimeLimit();
  current = { puzzle, limit };
  board.set(puzzle.fen, puzzle.moves.map((m) => m.uci));
  board.setInteractive(true);
  showTurn(puzzle.fen);
  const r = puzzleRating(puzzle.id);
  const solved = r.attempts ? `${Math.round((100 * r.passes) / r.attempts)}% of ${r.attempts} passed` : "not tried yet";
  const replay = store.me.seen.includes(puzzle.id) ? `<span class="chip">replay, unrated</span>` : "";
  $("prompt").innerHTML =
    `<h2>Find a move that doesn't blunder</h2>` +
    `<p class="sub">In the game, the player to move here threw the position away. Find any move that doesn't.</p>` +
    `<div class="chips"><span class="chip">puzzle ${ratingText(r)}</span><span class="chip">${solved}</span>` +
    `<span class="chip">${limit}s on the clock</span>${replay}</div>`;
  showMe();
  startClock(limit);
}

const HEADLINE = {
  timeout: ["Time!", "The clock ran out. In a real game that's a loss too."],
  pass: ["Safe!", "That holds the position."],
  partial: ["Inaccurate", "Not a disaster, but you let some of the advantage slip."],
  fail: ["Blunder??", "That throws the position away."],
};

async function submit(uci) {
  const used = stopClock();
  if (used === null || !current) return;
  board.setInteractive(false);
  $("promo").hidden = true;
  if (uci) board.play(uci);
  const { puzzle, limit } = current;
  const r = scoreAttempt(puzzle, uci, limit, used);
  const best = puzzle.moves[0];
  const arrows = [{ uci: puzzle.blunder_uci, color: "#d23a2e" }];
  if (best.uci !== uci) arrows.push({ uci: best.uci, color: "#2a8a3c" });
  board.arrows(arrows);

  const [title, sub] = r.timedOut ? HEADLINE.timeout
    : r.cls === "best" ? ["Best move!", "That's the engine's top choice."] : HEADLINE[r.outcome];
  const late = r.timedOut && r.move ? " That move came after the flag fell." : "";
  const who = puzzle.mover_elo ? `a ${puzzle.mover_elo}-rated player` : "the player";
  $("result").className = `result ${r.outcome}`;
  $("result").innerHTML =
    `<h2>${title}</h2><p>${sub}${late}</p>` +
    (r.move
      ? `<p>You played <b>${r.move.san}</b> <span class="mono">(${fmtEval(r.move)}, ${r.move.loss < 0.05 ? "no loss" : "−" + r.move.loss.toFixed(1) + "% win chance"})</span>` +
        ` in <span class="mono">${used.toFixed(1)}s</span> of ${limit}s.`
      : `<p>No move in ${limit}s.`) +
    (best.uci !== uci ? ` Best was <b>${best.san}</b> <span class="mono">(${fmtEval(best)})</span>.` : "") + `</p>` +
    `<p>In the game, ${who} played <b>${puzzle.blunder_san}??</b>, throwing away ${puzzle.blunder_loss.toFixed(0)}% win chance.</p>` +
    (r.rated
      ? `<p>Your rating ${ratingText(r.userAfter)} ${delta(r.userBefore, r.userAfter)} · ` +
        `puzzle ${ratingText(r.puzzleAfter)} ${delta(r.puzzleBefore, r.puzzleAfter)}</p>` +
        `<p class="small">Predicted pass chance with ${limit}s: ${Math.round(100 * r.expected)}%. Scored at ` +
        `${r.scoredAt.toFixed(1)}s${r.outcome === "pass" ? " (the time you used: fast solves count for more)" : " (the full time available)"}.</p>`
      : `<p class="small">Replay: not rated.</p>`);
  $("result").hidden = false;

  $("moves").innerHTML = "<tr><td>Move</td><td class=num>Eval</td><td class=num>Win%</td><td></td></tr>" +
    puzzle.moves.map((m) => {
      const cls = classify(m.loss);
      const mark = m.uci === puzzle.blunder_uci ? " ← played in game" : m.uci === uci ? " ← you" : "";
      return `<tr class="${m.uci === uci ? "you" : ""}"><td>${m.san}${mark}</td><td class=num>${fmtEval(m)}</td>` +
        `<td class=num>${m.win.toFixed(0)}</td><td><span class="tag ${cls}">${cls}</span></td></tr>`;
    }).join("");
  $("moves-wrap").hidden = false;
  $("next").hidden = false;
  showMe();
  await persist(puzzle.id);
  if (store.note) { $("result").insertAdjacentHTML("beforeend", `<p class="small">${store.note}</p>`); store.note = ""; }
  showStats();
}

$("next").onclick = loadNext;
document.addEventListener("keydown", (e) => {
  if ((e.key === "Enter" || e.key === "ArrowRight") && !$("next").hidden) loadNext();
});

setupPieceSets();
initStore().then(() => { showMe(); showStats(); loadNext(); });
