// Clubs: your clubs (invite link, members, owner tools), start one, join one.
// /join/CODE shows that club's invite first.
"use strict";

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const inviteCode = (location.pathname.match(/^\/join\/([^/]+)/) || [])[1] || "";
let open = new URLSearchParams(location.search).get("open") || "";  // a club to show expanded

async function api(url, body) {
  const res = await fetch(url, body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Something went wrong. Please try again.");
  return data;
}

const inviteUrl = (code) => `${location.origin}/join/${code.replace("-", "")}`;
const boardUrl = (id) => `/leaderboard?club=${encodeURIComponent(id)}`;

function signInButtons(acct, next) {
  return acct.providers.map((p) =>
    `<a class="btn" href="${acct.signInUrl(p.key, next)}">Sign in with ${esc(p.label)}</a>`).join("");
}

// --- The invite, from /join/CODE ---------------------------------------------

async function showInvite(acct, signedIn) {
  if (!inviteCode) return;
  const box = $("invite");
  box.hidden = false;
  let club;
  try {
    club = await api(`/api/clubs/invite/${encodeURIComponent(inviteCode)}`);
  } catch (e) {
    box.innerHTML = `<h2>Invite not found</h2><p>${esc(e.message)}</p>`;
    return;
  }
  const size = `${club.members} member${club.members === 1 ? "" : "s"}`;
  if (club.id) {
    box.innerHTML = `<h2>${esc(club.name)}</h2><p>You're already in this club (${size}).</p>
      <div class="cta"><a class="btn" href="${boardUrl(club.id)}">Club leaderboard →</a></div>`;
    return;
  }
  box.innerHTML = `<p class="small">You're invited to join</p><h2>${esc(club.name)}</h2><p>${size}</p>` +
    (signedIn
      ? `<div class="cta"><button id="accept">Join club</button></div><p id="accept-msg" class="small"></p>`
      : `<p>Sign in to join. Your rating and progress come with you.</p>
         <div class="cta">${signInButtons(acct, location.pathname)}</div>`);
  if (signedIn) {
    $("accept").onclick = async () => {
      $("accept").disabled = true;
      try {
        const c = await api("/api/clubs/join", { code: inviteCode });
        location.href = boardUrl(c.id);
      } catch (e) {
        $("accept-msg").textContent = e.message;
        $("accept").disabled = false;
      }
    };
  }
}

// --- Your clubs --------------------------------------------------------------

function clubCard(c) {
  const role = c.role === "owner" ? " · you run it" : "";
  return `<article class="panel club" data-club="${esc(c.id)}">
    <div class="club-head">
      <div><h3>${esc(c.name)}</h3><span class="small">${c.members} member${c.members === 1 ? "" : "s"}${role}</span></div>
      <a class="btn" href="${boardUrl(c.id)}">Leaderboard →</a>
    </div>
    <details${c.id === open ? " open" : ""}><summary>Invite &amp; members</summary><div class="club-body">Loading…</div></details>
  </article>`;
}

function clubBody(d) {
  const owner = d.role === "owner";
  const url = inviteUrl(d.code);
  const people = d.people.map((p) => `<li><a href="/player/${encodeURIComponent(p.player)}">${esc(p.name)}</a>${Account.badge(p)}` +
    (p.role === "owner" ? ` <span class="small">owner</span>` : "") + (p.you ? ` <span class="small">(you)</span>` : "") +
    (owner && !p.you ? ` <button class="linkish" data-remove="${esc(p.player)}" data-name="${esc(p.name)}">Remove</button>` : "") +
    `</li>`).join("");
  return `
    <h4>Invite link</h4>
    <div class="inline"><input readonly value="${esc(url)}" aria-label="Invite link" data-select>
      <button type="button" data-copy="${esc(url)}">Copy</button>
      ${navigator.share ? `<button type="button" class="btn secondary" data-share="${esc(url)}" data-name="${esc(d.name)}">Share</button>` : ""}</div>
    <p class="small">Code <b class="mono">${esc(d.code)}</b>. Anyone with the link or code can join.</p>
    <h4>Members</h4>
    <ul class="plain members">${people}</ul>
    ${owner ? `
      <h4>Manage</h4>
      <form class="inline" data-rename><input name="name" maxlength="40" minlength="3" required value="${esc(d.name)}" aria-label="Club name">
        <button type="submit" class="btn secondary">Rename</button></form>
      <div class="cta manage">
        <button type="button" class="btn secondary" data-new-code>New invite code</button>
        <button type="button" class="btn secondary" data-leave>Leave club</button>
        <button type="button" class="danger" data-delete>Delete club</button>
      </div>
      <p class="small">A new code stops the old link working. If you leave, the longest-standing member takes over.</p>`
    : `<div class="cta manage"><button type="button" class="btn secondary" data-leave>Leave club</button></div>`}
    <p class="small msg" aria-live="polite"></p>`;
}

async function loadBody(card) {
  const id = card.dataset.club;
  const body = card.querySelector(".club-body");
  try {
    const d = await api(`/api/clubs/${encodeURIComponent(id)}`);
    body.innerHTML = clubBody(d);
    wire(card, d);
  } catch (e) {
    body.textContent = e.message;
  }
}

function wire(card, d) {
  const id = encodeURIComponent(d.id);
  const msg = (t) => { card.querySelector(".msg").textContent = t; };
  const run = async (fn) => { try { await fn(); } catch (e) { msg(e.message); } };
  card.querySelector("[data-select]").onfocus = (e) => e.target.select();
  card.querySelector("[data-copy]").onclick = (e) => run(async () => {
    await navigator.clipboard.writeText(e.target.dataset.copy);
    msg("Link copied. Send it to your club.");
  });
  const share = card.querySelector("[data-share]");
  if (share) {
    share.onclick = () => navigator.share({
      title: share.dataset.name, text: `Join ${share.dataset.name} on Don't Blunder??`, url: share.dataset.share,
    }).catch(() => {});
  }
  card.querySelectorAll("[data-remove]").forEach((b) => {
    b.onclick = () => run(async () => {
      if (!confirm(`Remove ${b.dataset.name} from the club?`)) return;
      await api(`/api/clubs/${id}/remove`, { player: b.dataset.remove });
      await refresh(d.id);
    });
  });
  const rename = card.querySelector("[data-rename]");
  if (rename) {
    rename.onsubmit = (e) => {
      e.preventDefault();
      run(async () => { await api(`/api/clubs/${id}`, { name: rename.elements.name.value }); await refresh(d.id); });
    };
  }
  const newCode = card.querySelector("[data-new-code]");
  if (newCode) {
    newCode.onclick = () => run(async () => {
      if (!confirm("Make a new invite code? The old link and code will stop working.")) return;
      await api(`/api/clubs/${id}`, { new_code: true });
      await refresh(d.id);
    });
  }
  card.querySelector("[data-leave]").onclick = () => run(async () => {
    if (!confirm(`Leave ${d.name}?`)) return;
    await api(`/api/clubs/${id}/leave`, {});
    await refresh();
  });
  const del = card.querySelector("[data-delete]");
  if (del) {
    del.onclick = () => run(async () => {
      if (!confirm(`Delete ${d.name} for everyone? Members keep their ratings; the club leaderboard goes.`)) return;
      await api(`/api/clubs/${id}/delete`, {});
      await refresh();
    });
  }
}

async function refresh(openId) {
  if (openId !== undefined) open = openId;
  const data = await api("/api/clubs");
  $("club-list").innerHTML = data.clubs.map(clubCard).join("");
  $("no-clubs").hidden = data.clubs.length > 0;
  for (const card of $("club-list").querySelectorAll(".club")) {
    const details = card.querySelector("details");
    if (details.open) loadBody(card);
    details.addEventListener("toggle", () => { if (details.open && !details.dataset.loaded) loadBody(card); },
      { once: true });
  }
  return data;
}

async function init() {
  const acct = await Account.load();
  acct.render($("account"));
  const me = acct.me;
  const signedIn = !!(me && me.signed_in);
  showInvite(acct, signedIn);
  if (!signedIn) {
    $("need-sign-in").hidden = !!inviteCode;  // the invite box has its own sign-in buttons
    $("sign-in-buttons").innerHTML = signInButtons(acct, location.pathname);
    return;
  }
  $("signed-in").hidden = false;
  await refresh();
  $("create-form").onsubmit = async (e) => {
    e.preventDefault();
    $("create-msg").textContent = "";
    try {
      const c = await api("/api/clubs", { name: $("club-name").value });
      $("club-name").value = "";
      await refresh(c.id);
      $("club-list").querySelector(`[data-club="${CSS.escape(c.id)}"]`)?.scrollIntoView({ behavior: "smooth" });
    } catch (err) {
      $("create-msg").textContent = err.message;
    }
  };
  $("join-form").onsubmit = async (e) => {
    e.preventDefault();
    $("join-msg").textContent = "";
    try {
      const c = await api("/api/clubs/join", { code: $("join-code").value });
      location.href = boardUrl(c.id);
    } catch (err) {
      $("join-msg").textContent = err.message;
    }
  };
}

init();
