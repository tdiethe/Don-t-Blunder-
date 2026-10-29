// On every page: the floating Suggestions button, the footer's Donate link (shown
// once DONATE_URL is set) and
// confirmations for forms marked data-confirm (no inline handlers: see the CSP
// in security.py).
"use strict";

(() => {
  fetch("/api/site").then((r) => (r.ok ? r.json() : null)).then((site) => {
    if (site && site.donate) document.querySelectorAll("[data-donate]").forEach((el) => { el.hidden = false; });
    // The footer's changelog link shows the version: "What's new · v0.12.0".
    if (site && site.version) {
      document.querySelectorAll("[data-version]").forEach((el) => { el.textContent = `What's new · v${site.version}`; });
    }
  }).catch(() => {});
  // A floating "Suggestions" button (desktop only: on phones it would cover the
  // board, so there the footer link does the job).
  if (!/^\/(feedback|admin)/.test(location.pathname)) {
    const a = document.createElement("a");
    a.href = "/feedback";
    a.className = "feedback-fab";
    a.innerHTML = '<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path fill="currentColor" ' +
      'd="M4 4h16a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H9l-5 4v-4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2zm3 6v2h2v-2H7zm4 0v2h2v-2h-2zm4 0v2h2v-2h-2z"/></svg>' +
      "<span>Suggestions</span>";
    document.body.appendChild(a);
  }
  document.addEventListener("submit", (e) => {
    const msg = e.target.dataset && e.target.dataset.confirm;
    if (msg && !confirm(msg)) e.preventDefault();
  });
})();
