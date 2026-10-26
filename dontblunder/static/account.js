// Shared by both pages: who's playing, sign-in options, sign-out.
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

  signInUrl(key, next = "/play") {
    return `/auth/${encodeURIComponent(key)}/login?next=${encodeURIComponent(next)}`;
  },

  ratingText(r) { return `${r.elo}${r.provisional ? "?" : ""}`; },

  // Header summary: rating + who you are + sign in/out.
  render(el) {
    const me = this.me;
    const esc = (s) => String(s).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
    // Modes, with the current page's left out.
    let html = [["/play", "Puzzles"], ["/storm", "Storm"]]
      .filter(([href]) => location.pathname !== href)
      .map(([href, label]) => `<a href="${href}">${label}</a>`).join("");
    if (me) {
      html += `<span>Rating <b>${this.ratingText(me.rating)}</b></span>`;
      html += `<span class="mono">${me.attempts} played</span>`;
    }
    if (me && me.signed_in) {
      html += `<a href="/import">Import games</a><span>${esc(me.name || "Signed in")}</span>` +
        `<form method="post" action="/auth/logout"><button class="linkish" type="submit">Sign out</button></form>`;
    } else {
      html += `<span>${me ? "Playing as guest" : ""}</span>` +
        (this.providers.length ? `<a href="/#sign-in">Sign in</a>` : "");
    }
    el.innerHTML = html;
  },
};

window.Account = Account;
