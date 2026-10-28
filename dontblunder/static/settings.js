// Settings: per-device preferences (pieces, sound) and account settings.
"use strict";

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const PROVIDER_LABELS = { lichess: "Lichess", google: "Google", chesscom: "Chess.com" };

function setupPieces() {
  const current = chosenPieceSet();
  const sample = ["wK", "wQ", "wN", "bK", "bQ", "bN"];
  const glyphs = { wK: "♔", wQ: "♕", wN: "♘", bK: "♚", bQ: "♛", bN: "♞" };
  $("piece-choices").innerHTML = Object.entries(PIECE_SETS).map(([key, set]) =>
    `<label class="piece-choice"><input type="radio" name="pieces" value="${key}"${key === current ? " checked" : ""}>` +
    `<span class="preview">` + sample.map((p) => set.images
      ? `<span class="pc img" style="background-image:url('${set.images[p]}')"></span>`
      : `<span class="pc ${p[0]}">${glyphs[p]}&#xFE0E;</span>`).join("") +
    `</span><span class="label">${esc(set.name)}</span></label>`).join("");
  $("piece-choices").addEventListener("change", (e) => {
    try { localStorage.setItem("dontblunder-pieces", e.target.value); } catch (_) {}
  });
}

function setupSound() {
  const samples = [["move", "Move"], ["capture", "Capture"], ["position", "New position"],
                   ["pass", "Safe"], ["partial", "Inaccurate"], ["fail", "Blunder"]];
  $("sound").checked = Sounds.enabled;
  $("sound").onchange = () => {
    Sounds.enabled = $("sound").checked;
    $("samples").hidden = !Sounds.enabled;
  };
  $("samples").hidden = !Sounds.enabled;
  $("samples").innerHTML = samples.map(([k, label]) =>
    `<button type="button" class="btn secondary" data-sound="${k}">▶ ${label}</button>`).join("");
  $("samples").onclick = (e) => {
    const k = e.target.closest("[data-sound]")?.dataset.sound;
    if (k) setTimeout(() => Sounds.play(k), 30);  // after the tap has unlocked audio
  };
}

async function saveSettings(body) {
  $("settings-msg").textContent = "";
  const res = await fetch("/api/settings", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    $("settings-msg").textContent = typeof data.detail === "string" ? data.detail : "That didn't save.";
    return null;
  }
  $("settings-msg").textContent = "Saved.";
  return data;
}

function renderAccount(p, acct) {
  if (!p.signed_in) {
    $("guest").hidden = false;
    $("sign-in-buttons").innerHTML = acct.providers.map((pr) =>
      `<a class="btn" href="${acct.signInUrl(pr.key, "/settings")}">Sign in with ${esc(pr.label)}</a>`).join("");
    return;
  }
  $("signed-in").hidden = false;
  $("display-name").value = p.display_name || "";
  $("display-name").placeholder = p.default_name;
  $("name-hint").textContent = `Leave it empty to use ${p.default_name}.`;
  $("leaderboard").checked = p.leaderboard;
  $("badge-wrap").hidden = !p.is_supporter;
  $("supporter-badge").checked = p.supporter_badge;
  $("linked").innerHTML = p.accounts.map((a) =>
    `<li><b>${esc(PROVIDER_LABELS[a.provider] || a.provider)}</b> ${esc(a.username || "")}</li>`).join("");
  const linked = new Set(p.accounts.map((a) => a.provider));
  $("link-more").innerHTML = acct.providers.filter((pr) => !linked.has(pr.key)).map((pr) =>
    `<a class="btn secondary" href="${acct.signInUrl(pr.key, "/settings")}">Link ${esc(pr.label)}</a>`).join("");
}

async function init() {
  setupPieces();
  setupSound();
  const acct = await Account.load();
  acct.render($("account"));
  const p = await (await fetch("/api/profile")).json();
  renderAccount(p, acct);
  $("name-form").onsubmit = async (e) => {
    e.preventDefault();
    const saved = await saveSettings({ display_name: $("display-name").value.trim() });
    if (saved) {
      Account.me = { ...Account.me, name: saved.name };
      Account.render($("account"));
    }
  };
  $("leaderboard").onchange = () => saveSettings({ leaderboard: $("leaderboard").checked });
  $("supporter-badge").onchange = () => saveSettings({ supporter_badge: $("supporter-badge").checked });
}

init();
