// The changelog page: releases from /api/changelog (the items are already safe HTML).
"use strict";

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);

function when(date) {
  return new Date(`${date}T12:00:00Z`).toLocaleDateString(undefined, { day: "numeric", month: "long", year: "numeric" });
}

Account.load().then((acct) => acct.render($("account")));

fetch("/api/changelog").then((r) => r.json()).then((d) => {
  $("current").textContent = `You're on version ${d.version}.`;
  $("releases").innerHTML = d.releases.map((r) => `
    <section class="release" id="v${esc(r.version)}">
      <h2><a href="#v${esc(r.version)}" class="version">${esc(r.version)}</a>${r.title ? ` <span>${esc(r.title)}</span>` : ""}</h2>
      <p class="small">${esc(when(r.date))}</p>
      ${r.sections.map((s) => `<h3 class="kind ${esc(s.name.toLowerCase())}">${esc(s.name)}</h3>
        <ul>${s.items.map((i) => `<li>${i}</li>`).join("")}</ul>`).join("")}
    </section>`).join("");
  if (location.hash) document.getElementById(location.hash.slice(1))?.scrollIntoView();
}).catch(() => { $("releases").textContent = "Couldn't load the changelog. Please try again."; });
