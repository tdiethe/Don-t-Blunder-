// The donate page: the payment link (DONATE_URL) as a button and a QR code.
"use strict";

const $ = (id) => document.getElementById(id);

Account.load().then((acct) => acct.render($("account")));

fetch("/api/site").then((r) => r.json()).then((site) => {
  if (!site.donate) {
    $("not-yet").hidden = false;
    return;
  }
  $("donate-link").href = site.donate_url;
  $("donate-link").textContent = `Donate with ${site.donate_via} →`;
  $("donate-note").textContent = `Payments are handled by ${site.donate_via}; we never see your card details.`;
  $("donate-qr").src = "/donate/qr.svg";
  $("donate-box").hidden = false;
}).catch(() => { $("not-yet").hidden = false; });
