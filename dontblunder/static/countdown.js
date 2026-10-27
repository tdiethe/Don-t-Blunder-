// "3, 2, 1, Go!" over the board before the clock starts.
// Countdown.run(overlayEl, {onGo}) resolves when it's time to show the puzzle;
// onGo runs as "Go!" appears, so a puzzle can load while it's on screen.
"use strict";

const Countdown = (() => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  // Wait until the tab is visible: no counting down in a background tab.
  function visible() {
    if (!document.hidden) return Promise.resolve();
    return new Promise((resolve) => {
      const h = () => { if (!document.hidden) { document.removeEventListener("visibilitychange", h); resolve(); } };
      document.addEventListener("visibilitychange", h);
    });
  }

  async function run(el, { onGo } = {}) {
    await visible();
    el.hidden = false;
    for (const n of ["3", "2", "1"]) {
      el.innerHTML = `<div class="count" aria-live="assertive">${n}</div>`;
      if (window.Sounds) Sounds.play("tick");
      await sleep(700);
    }
    el.innerHTML = `<div class="count go" aria-live="assertive">Go!</div>`;
    if (window.Sounds) Sounds.play("go");
    const loading = onGo ? onGo() : null;
    await Promise.all([sleep(450), loading]);
    el.hidden = true;
    el.innerHTML = "";
    return loading;
  }

  return { run };
})();

window.Countdown = Countdown;
