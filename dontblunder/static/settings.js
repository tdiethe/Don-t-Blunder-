// Settings: per-device preferences (pieces, sound) and account settings.
"use strict";

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const PROVIDER_LABELS = { lichess: "Lichess", google: "Google", apple: "Apple" };

const GLYPHS = { K: "♔♚", Q: "♕♛", R: "♖♜", B: "♗♝", N: "♘♞", P: "♙♟" };

function pieceHtml(set, p) {
  return set.images
    ? `<span class="pc img" style="background-image:url('${set.images[p]}')"></span>`
    : `<span class="pc ${p[0]}">${GLYPHS[p[1]][p[0] === "w" ? 0 : 1]}&#xFE0E;</span>`;
}

// A corner of a board in the chosen colours and pieces, updated as you choose.
const PREVIEW = [["bR", "bN", "bB", "bQ"], ["bP", "bP", "", ""], ["", "", "wP", "wP"], ["wQ", "wK", "wB", "wN"]];

function renderPreview() {
  const set = PIECE_SETS[chosenPieceSet()];
  $("board-preview").innerHTML = PREVIEW.map((row, r) => row.map((p, c) =>
    `<span class="sq ${(r + c) % 2 ? "d" : "l"}">${p ? pieceHtml(set, p) : ""}</span>`).join("")).join("");
}

function setupBoard() {
  const current = chosenBoardTheme();
  $("board-choices").innerHTML = Object.entries(BOARD_THEMES).map(([key, t]) =>
    `<label class="board-choice" title="${esc(t.name)}"><input type="radio" name="board" value="${key}"${key === current ? " checked" : ""}>` +
    `<span class="swatch theme-${key}"${t.light ? ` style="--sw-l:${t.light};--sw-d:${t.dark}"` : ""}><i></i><i></i><i></i><i></i></span>` +
    `<span class="label">${esc(t.name)}</span></label>`).join("");
  $("board-choices").addEventListener("change", (e) => {
    try { localStorage.setItem("dontblunder-board", e.target.value); } catch (_) {}
    applyBoardTheme(e.target.value);
  });
}

function setupBoardSize() {
  const auto = $("size-auto"), slider = $("board-size"), value = $("board-size-value");
  const show = () => {
    const px = chosenBoardSize();
    auto.checked = !px;
    slider.disabled = !px;
    slider.value = px || 560;
    value.textContent = px ? `${px} px` : "fits the screen";
  };
  auto.addEventListener("change", () => {
    saveBoardSize(auto.checked ? null : Number(slider.value));
    show();
  });
  slider.addEventListener("input", () => {
    saveBoardSize(Number(slider.value));
    value.textContent = `${slider.value} px`;
  });
  show();
}

function setupPieces() {
  const current = chosenPieceSet();
  const sample = ["wK", "wQ", "wN", "bK", "bQ", "bN"];
  $("piece-choices").innerHTML = Object.entries(PIECE_SETS).map(([key, set]) =>
    `<label class="piece-choice"><input type="radio" name="pieces" value="${key}"${key === current ? " checked" : ""}>` +
    `<span class="preview">` + sample.map((p) => pieceHtml(set, p)).join("") +
    `</span><span class="label">${esc(set.name)}${set.by ? ` <span class="small">by ${esc(set.by)}</span>` : ""}</span></label>`).join("");
  $("piece-choices").addEventListener("change", (e) => {
    try { localStorage.setItem("dontblunder-pieces", e.target.value); } catch (_) {}
    renderPreview();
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
    `<li><b>${esc(PROVIDER_LABELS[a.provider] || a.provider)}</b> ${esc(a.username || "")}` +
    (p.accounts.length > 1 ? ` <button type="button" class="linkish" data-unlink="${esc(a.provider)}">Unlink</button>` : "") +
    `</li>`).join("");
  for (const b of $("linked").querySelectorAll("[data-unlink]")) {
    b.onclick = async () => {
      const label = PROVIDER_LABELS[b.dataset.unlink] || b.dataset.unlink;
      if (!confirm(`Stop signing in with ${label}? You can link it again any time.`)) return;
      const res = await fetch("/api/account/unlink", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ provider: b.dataset.unlink }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) { $("link-msg").textContent = data.detail || "That didn't work."; return; }
      renderAccount(await (await fetch("/api/profile")).json(), acct);
      $("link-msg").textContent = `${label} unlinked.`;
    };
  }
  $("link-more").innerHTML = acct.linkPanel(p.accounts, "/settings");
}

// Arriving from a sign-in whose account already belonged to another player:
// offer to merge that account into this one.
async function offerMerge(acct) {
  const token = new URLSearchParams(location.search).get("merge");
  if (!token) return;
  const box = $("merge");
  box.hidden = false;
  history.replaceState(null, "", "/settings");
  const res = await fetch(`/api/account/merge/${encodeURIComponent(token)}`);
  const d = await res.json().catch(() => ({}));
  if (!res.ok) {
    box.innerHTML = `<h2>Merge accounts</h2><p>${esc(d.detail || "That merge offer has expired.")}</p>`;
    return;
  }
  const card = (a, title) => `<div class="merge-card"><p class="small">${title}</p><b>${esc(a.name)}</b>
    <p class="small">${a.accounts.map((x) => `${esc(x.label)}${x.username ? ` ${esc(x.username)}` : ""}`).join(" · ")}</p>
    <p>${a.rating.elo}${a.rating.provisional ? "?" : ""} · ${a.attempts} rated puzzles · best streak ${a.best_streak}</p></div>`;
  box.innerHTML = `<h2>That ${esc(d.provider)} account already has its own Don't Blunder?? account</h2>
    <p>Merge it into the one you're signed in to? Everything moves across: puzzles played, Storm runs,
      imported games, clubs and supporter status. Ratings and streaks are then recomputed as if you'd
      played every puzzle on one account. You'll be able to sign in with either. This can't be undone.</p>
    <div class="merge-cards">${card(d.keep, "You're signed in as")}${card(d.other, `The ${esc(d.provider)} account's`)}</div>
    <div class="cta"><button id="merge-yes" type="button">Merge into ${esc(d.keep.name)}</button>
      <button id="merge-no" type="button" class="btn secondary">Not now</button></div>
    <p id="merge-msg" class="small" aria-live="polite"></p>`;
  $("merge-yes").onclick = async () => {
    $("merge-yes").disabled = true;
    const r = await fetch(`/api/account/merge/${encodeURIComponent(token)}`, { method: "POST" });
    const out = await r.json().catch(() => ({}));
    if (!r.ok) { $("merge-msg").textContent = out.detail || "That didn't work."; $("merge-yes").disabled = false; return; }
    box.innerHTML = `<h2>Merged</h2><p>One account now: rating ${out.you.rating.elo}, ${out.you.attempts} rated puzzles.
      You can sign in with ${out.you.accounts.map((x) => esc(x.label)).join(" or ")}.</p>`;
    acct.me = null;  // reload who's signed in for the header
    await acct.load();
    acct.render($("account"));
    renderAccount(await (await fetch("/api/profile")).json(), acct);
  };
  $("merge-no").onclick = async () => {
    await fetch(`/api/account/merge/${encodeURIComponent(token)}/cancel`, { method: "POST" });
    box.innerHTML = `<h2>Not merged</h2><p>Nothing changed. The ${esc(d.provider)} account still has its own
      Don't Blunder?? account; sign in with it to use that one.</p>`;
  };
}

async function init() {
  setupBoard();
  setupBoardSize();
  setupPieces();
  renderPreview();
  setupSound();
  const acct = await Account.load();
  acct.render($("account"));
  const p = await (await fetch("/api/profile")).json();
  renderAccount(p, acct);
  offerMerge(acct);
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
