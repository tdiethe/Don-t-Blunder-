// The "Import your games" page: queue an import, then watch it progress.
"use strict";

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
let state = null;
let poll = null;

const STATUS = {
  queued: "Waiting to start",
  running: "Analysing…",
  done: "Done",
  failed: "Didn't work",
};

function ago(t) {
  const s = Math.max(0, Date.now() / 1000 - t);
  if (s < 90) return "just now";
  if (s < 5400) return `${Math.round(s / 60)} min ago`;
  if (s < 129600) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} days ago`;
}

function provider() {
  const el = document.querySelector('input[name="provider"]:checked');
  return el ? el.value : "lichess";
}

// Prefill the username from a linked account on the chosen site (but never
// overwrite one the player typed).
function suggest() {
  const s = state.suggested.find((a) => a.provider === provider());
  if ($("username").value && $("username").dataset.auto !== "1") return;
  $("username").value = s ? s.username : "";
  $("username").dataset.auto = s ? "1" : "";
}

function renderHistory() {
  const list = state.imports;
  $("history").hidden = !list.length;
  const n = state.your_puzzles;
  $("pool-note").innerHTML = n
    ? `<b>${n}</b> puzzle${n === 1 ? "" : "s"} from your games. <a class="btn" href="/play?pool=mine">Practise them →</a>`
    : "";
  $("import-list").innerHTML = list.map((i) => {
    const site = state.providers.find((p) => p.key === i.provider)?.label || i.provider;
    let detail = "";
    if (i.status === "done") {
      detail = `${i.games} games analysed, ${i.puzzles} new puzzle${i.puzzles === 1 ? "" : "s"}`;
    } else if (i.status === "failed") {
      detail = esc(i.error || "");
    } else if (i.status === "queued") {
      detail = state.starts_immediately ? "Usually starts within a couple of minutes."
        : "Imports are processed once a day.";
    } else {
      detail = i.games ? `${i.games} games so far` : "Fetching and analysing games. This takes a few minutes.";
    }
    return `<li class="${i.status}"><div><b>${esc(i.username)}</b> on ${esc(site)} · last ${i.max_games} games` +
      `<span class="small"> · ${ago(i.requested_at)}</span></div>` +
      `<div><span class="status ${i.status}">${STATUS[i.status] || i.status}</span> ${detail}</div></li>`;
  }).join("");
  const busy = list.some((i) => i.status === "queued" || i.status === "running");
  $("submit").disabled = busy;
  $("submit").textContent = busy ? "Import in progress…" : "Import games";
  clearTimeout(poll);
  if (busy) poll = setTimeout(refresh, 10000);
}

async function refresh() {
  try {
    state = await (await fetch("/api/imports")).json();
  } catch (_) {
    poll = setTimeout(refresh, 30000);
    return;
  }
  renderHistory();
}

async function init() {
  Account.load().then((a) => a.render($("account")));
  state = await (await fetch("/api/imports")).json();
  if (!state.signed_in) {
    $("need-sign-in").hidden = false;
    return;
  }
  const preferred = state.suggested[0]?.provider || "lichess";
  $("providers").innerHTML = state.providers.map((p) =>
    `<label><input type="radio" name="provider" value="${p.key}"${p.key === preferred ? " checked" : ""}>` +
    `<span>${esc(p.label)}</span></label>`).join("");
  $("max-games").innerHTML = state.game_choices.map((n) =>
    `<option value="${n}"${n === 100 ? " selected" : ""}>${n}</option>`).join("");
  $("timing").textContent = state.starts_immediately
    ? "Analysis runs in the background and usually takes a few minutes. You can keep playing meanwhile."
    : "Analysis runs in the background once a day. You can keep playing meanwhile.";
  document.querySelectorAll('input[name="provider"]').forEach((el) => el.addEventListener("change", suggest));
  $("username").addEventListener("input", () => { $("username").dataset.auto = ""; });
  suggest();
  $("import-form").hidden = false;
  renderHistory();

  $("import-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    $("form-error").hidden = true;
    $("submit").disabled = true;
    const res = await fetch("/api/imports", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ provider: provider(), username: $("username").value.trim(),
                             max_games: Number($("max-games").value), agree: $("agree").checked }),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      $("form-error").textContent = typeof err.detail === "string" ? err.detail : "That didn't work. Please try again.";
      $("form-error").hidden = false;
      $("submit").disabled = false;
      return;
    }
    await refresh();
  });
}

init();
