// On every page: the footer's Donate link (shown once DONATE_URL is set) and
// confirmations for forms marked data-confirm (no inline handlers: see the CSP
// in security.py).
"use strict";

(() => {
  fetch("/api/site").then((r) => (r.ok ? r.json() : null)).then((site) => {
    if (site && site.donate) document.querySelectorAll("[data-donate]").forEach((el) => { el.hidden = false; });
  }).catch(() => {});
  document.addEventListener("submit", (e) => {
    const msg = e.target.dataset && e.target.dataset.confirm;
    if (msg && !confirm(msg)) e.preventDefault();
  });
})();
