// Shared by every page: the header (modes, who's playing, settings) and sign-in links.
"use strict";

const Account = {
  me: null,         // {rating, attempts, passes, name, signed_in, accounts} or null
  providers: [],    // [{key, label}]

  async load() {
    const get = (url) => fetch(url).then((r) => (r.ok ? r.json() : null)).catch(() => null);
    const [me, providers] = await Promise.all([get("/api/me"), get("/api/auth/providers")]);
    // The puzzle page may already have fresher data (showMe) by now: keep it.
    if (!this.me) this.me = me ? me.user : null;
    this.providers = providers || [];
    return this;
  },

  signInUrl(key, next = "/profile") {
    return `/auth/${encodeURIComponent(key)}/login?next=${encodeURIComponent(next)}`;
  },

  // Your ways of signing in, buttons to link the others, and how merging works.
  // Shared by the profile and Settings. ``accounts``: [{provider, username}].
  linkPanel(accounts, next) {
    const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
    const label = (key) => (this.providers.find((p) => p.key === key) || {}).label ||
      ({ lichess: "Lichess", google: "Google", chesscom: "Chess.com", apple: "Apple" }[key] || key);
    const linked = new Set(accounts.map((a) => a.provider));
    const more = this.providers.filter((p) => !linked.has(p.key));
    return `<p>You sign in with ${accounts.map((a) => `<b>${esc(label(a.provider))}</b>` +
        (a.username ? ` (${esc(a.username)})` : "")).join(" or ")}.</p>` +
      (more.length
        ? `<div class="cta">${more.map((p) => `<a class="btn secondary" href="${this.signInUrl(p.key, next)}">` +
            `Link ${esc(p.label)}</a>`).join("")}</div>
           <p class="small"><b>Got a second account?</b> If you've also played here with ${more.map((p) => esc(p.label)).join(" or ")}
             (say, on another device), use its button above: we'll spot the other account and offer to
             <b>merge</b> it into this one. Otherwise it's simply linked, so you can sign in with either.</p>`
        : `<p class="small">Every sign-in method is linked.</p>`);
  },

  ratingText(r) { return `${r.elo}${r.provisional ? "?" : ""}`; },

  // The supporter badge, for players who've donated (see /donate).
  badge(who) {
    return who && who.supporter
      ? ` <a class="supporter" href="/donate" title="Supporter: helps keep Don't Blunder?? running" ` +
        `aria-label="Supporter">♥</a>` : "";
  },

  // Header: the modes, then you (rating + name, linking to your profile) and settings.
  render(el) {
    const me = this.me;
    const esc = (s) => String(s).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
    const here = (href) => (location.pathname === href ? ' aria-current="page"' : "");
    let html = `<nav class="modes">` +
      [["/play", "Puzzles"], ["/storm", "Storm"], ["/leaderboard", "Leaderboard"], ["/clubs", "Clubs"]]
        .map(([href, label]) => `<a href="${href}"${here(href)}>${label}</a>`).join("") +
      `</nav>`;
    if (me) {
      html += `<a class="me" href="/profile"${here("/profile")} title="Your profile">` +
        `<b>${this.ratingText(me.rating)}</b><span>${esc(me.signed_in ? me.name : "Guest")}</span></a>`;
    }
    if (!(me && me.signed_in) && this.providers.length) html += `<a href="/#sign-in">Sign in</a>`;
    if (me && me.admin) html += `<a href="/admin"${here("/admin")}>Admin</a>`;
    // Gear: the Material Design "settings" icon (Apache-2.0).
    html += `<a class="gear" href="/settings"${here("/settings")} aria-label="Settings" title="Settings">` +
      `<svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true"><path fill="currentColor" d="M19.14 12.94c.04-.3.06-.61.06-.94 0-.32-.02-.64-.07-.94l2.03-1.58a.49.49 0 0 0 .12-.61l-1.92-3.32a.488.488 0 0 0-.59-.22l-2.39.96c-.5-.38-1.03-.7-1.62-.94l-.36-2.54a.484.484 0 0 0-.48-.41h-3.84c-.24 0-.43.17-.47.41l-.36 2.54c-.59.24-1.13.57-1.62.94l-2.39-.96c-.22-.08-.47 0-.59.22L2.74 8.87c-.12.21-.08.47.12.61l2.03 1.58c-.05.3-.09.63-.09.94s.02.64.07.94l-2.03 1.58a.49.49 0 0 0-.12.61l1.92 3.32c.12.22.37.29.59.22l2.39-.96c.5.38 1.03.7 1.62.94l.36 2.54c.05.24.24.41.48.41h3.84c.24 0 .44-.17.47-.41l.36-2.54c.59-.24 1.13-.56 1.62-.94l2.39.96c.22.08.47 0 .59-.22l1.92-3.32c.12-.22.07-.47-.12-.61l-2.01-1.58zM12 15.6c-1.98 0-3.6-1.62-3.6-3.6s1.62-3.6 3.6-3.6 3.6 1.62 3.6 3.6-1.62 3.6-3.6 3.6z"/></svg></a>`;
    el.innerHTML = html;
  },
};

window.Account = Account;
