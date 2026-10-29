"use strict";

const $ = (id) => document.getElementById(id);

// A static example of the idea: the blunder played (red) and a move that holds (green).
const example = new Board($("board"), { onMove() {}, onPromotion: async () => null });
let pieces = DEFAULT_PIECE_SET;
try { pieces = localStorage.getItem("dontblunder-pieces") || pieces; } catch (_) {}
example.setPieceImages((PIECE_SETS[pieces] || PIECE_SETS[DEFAULT_PIECE_SET]).images);
example.set("rn2k2r/p2qnp1p/1p4p1/3b2B1/8/P1bB1N1P/5PP1/R2QR1K1 w kq - 0 18", []);
example.arrows([{ uci: "g5e7", color: "#d23a2e" }, { uci: "e1e7", color: "#2a8a3c" }]);

const LOGIN_ERRORS = {
  cancelled: "Sign-in was cancelled.",
  expired: "That sign-in link expired. Please try again.",
  failed: "Sign-in didn't work. Please try again, or play as a guest.",
};
const params = new URLSearchParams(location.search);
const err = params.get("login_error");
if (err || params.has("deleted")) {
  $("login-error").textContent = err ? LOGIN_ERRORS[err] || LOGIN_ERRORS.failed
    : "Your data has been deleted.";
  $("login-error").hidden = false;
}

Account.load().then((acct) => {
  acct.render($("account"));
  const me = acct.me;
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
  if (me && me.signed_in) {
    $("sign-in").innerHTML = `<a class="btn" href="/play">Continue training →</a>` +
      `<a class="btn secondary" href="/storm">Puzzle Storm</a>` +
      `<a class="btn secondary" href="/import">Import your games</a>`;
    $("cta-note").textContent = `Signed in as ${me.name}. Rating ${acct.ratingText(me.rating)} after ${me.attempts} positions.`;
    return;
  }
  const next = params.get("next") || "/profile";  // the server only follows same-site paths
  const buttons = acct.providers.map((p) =>
    `<a class="btn" href="${acct.signInUrl(p.key, next)}"><span class="mark">${esc(p.label.slice(0, 1))}</span>Sign in with ${esc(p.label)}</a>`);
  buttons.push(`<a class="btn secondary" href="/play">${me ? "Continue as guest" : "Play as guest"} →</a>`);
  buttons.push(`<a class="btn secondary" href="/storm">Puzzle Storm</a>`);
  $("sign-in").innerHTML = buttons.join("");
  showSignIn();
  $("cta-note").textContent = me
    ? `You have a guest rating of ${acct.ratingText(me.rating)}. Sign in to keep it across devices.`
    : "No account needed to try it. Sign in any time and your progress comes with you.";
});

fetch("/api/stats").then((r) => r.json()).then((s) => {
  $("n-positions").textContent = s.positions.toLocaleString();
  $("n-attempts").textContent = s.attempts.toLocaleString();
}).catch(() => {});

// Arriving at /#sign-in: the browser jumps to the anchor before the buttons are
// drawn, then the page shifts. Once they're there, bring them into view: from the
// top of the page if they fit on screen (they do on a desktop), else centred.
function showSignIn() {
  if (location.hash !== "#sign-in") return;
  const el = $("sign-in");
  window.scrollTo(0, 0);
  if (el.getBoundingClientRect().bottom > window.innerHeight - 16) el.scrollIntoView({ block: "center" });
  el.querySelector("a")?.focus({ preventScroll: true });
}
window.addEventListener("hashchange", showSignIn);

$("share-site").innerHTML = Share.html({ text: "Chess puzzles from real blunders: find a move that doesn't lose. Free, no ads." });
Share.wire($("share-site"));
