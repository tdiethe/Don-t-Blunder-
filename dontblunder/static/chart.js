// Rating charts (players and puzzles): the rating line inside TrueSkill's 95% band.
// RatingChart.draw(el, [{n, elo, sd}], {score, unit}) — score: also draw rating − 3σ.
"use strict";

const RatingChart = (() => {
  let uid = 0;

  // Rating over time: the rating line inside TrueSkill's 95% band (rating ± 2σ),
  // which narrows as the model becomes surer of the player's strength. Drawn at
  // the container's pixel width (so text stays crisp) and redrawn on resize.
  function draw(el, points, { score: withScore = true, unit = "puzzle" } = {}) {
    const w = Math.max(el.clientWidth, 260), h = 220;
    const m = { l: 44, r: 10, t: 10, b: 24 };
    const elos = points.map((p) => p.elo);
    const now = points[points.length - 1];
    // Fit the rating line plus today's band; the early, wider band is clipped.
    let lo = Math.min(...elos) - (withScore ? 3 : 2) * now.sd, hi = Math.max(...elos) + 2 * now.sd;
    if (hi - lo < 200) { const mid = (hi + lo) / 2; lo = mid - 100; hi = mid + 100; }
    const n0 = points[0].n, n1 = Math.max(now.n, n0 + 1);
    const x = (n) => m.l + ((n - n0) * (w - m.l - m.r)) / (n1 - n0);
    const y = (v) => m.t + ((hi - v) * (h - m.t - m.b)) / (hi - lo);
    const xy = (p, v) => `${x(p.n).toFixed(1)},${y(v).toFixed(1)}`;
    const band = points.map((p) => xy(p, p.elo + 2 * p.sd)).concat(
      points.slice().reverse().map((p) => xy(p, p.elo - 2 * p.sd))).join(" ");
    const line = points.map((p) => xy(p, p.elo)).join(" ");
    const score = points.map((p) => xy(p, p.elo - 3 * p.sd)).join(" ");  // a player's leaderboard score
    const step = [50, 100, 200, 250, 500].find((s) => (hi - lo) / s <= 5) || 1000;
    let grid = "";
    for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) {
      grid += `<line x1="${m.l}" x2="${w - m.r}" y1="${y(v)}" y2="${y(v)}" class="grid"/>` +
        `<text x="${m.l - 6}" y="${y(v) + 4}" text-anchor="end">${v}</text>`;
    }
    el.innerHTML =
      `<svg class="chart" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" role="img" ` +
      `aria-label="Rating over ${points.length - 1} rated ${unit}s: from ${points[0].elo} ± ${2 * points[0].sd} to ${now.elo} ± ${2 * now.sd}">` +
      `<defs><clipPath id="plot-${++uid}"><rect x="${m.l}" y="${m.t}" width="${w - m.l - m.r}" height="${h - m.t - m.b}"/></clipPath></defs>` +
      grid +
      `<g clip-path="url(#plot-${uid})"><polygon points="${band}" class="band"/>` +
      (withScore ? `<polyline points="${score}" class="score"/>` : "") +
      `<polyline points="${line}" class="line"/></g>` +
      `<text x="${m.l}" y="${h - 6}">${n0 ? `${unit} ${n0}` : "start"}</text>` +
      `<text x="${w - m.r}" y="${h - 6}" text-anchor="end">${unit} ${now.n}</text>` +
      `<g class="cursor" hidden><line class="cursor-line" y1="${m.t}" y2="${h - m.b}"/><circle r="4"/></g>` +
      `</svg><div class="chart-tip small" aria-live="polite"></div>`;

    // Hover or touch to read off any point.
    const svg = el.querySelector("svg"), cur = svg.querySelector(".cursor"), tip = el.querySelector(".chart-tip");
    const show = (ev) => {
      const px = ev.clientX - svg.getBoundingClientRect().left;
      const n = Math.round(n0 + ((px - m.l) * (n1 - n0)) / (w - m.l - m.r));
      const p = points[Math.max(0, Math.min(points.length - 1, n - n0))];
      cur.removeAttribute("hidden");
      cur.querySelector("line").setAttribute("x1", x(p.n));
      cur.querySelector("line").setAttribute("x2", x(p.n));
      cur.querySelector("circle").setAttribute("cx", x(p.n));
      cur.querySelector("circle").setAttribute("cy", y(p.elo));
      tip.innerHTML = `${p.n ? `After ${unit} ${p.n}` : "Start"}: <b>${p.elo}</b>, 95% sure it's ` +
        `${p.elo - 2 * p.sd}–${p.elo + 2 * p.sd}` + (withScore ? `; leaderboard score ${p.elo - 3 * p.sd}` : "");
    };
    svg.addEventListener("pointermove", show);
    svg.addEventListener("pointerdown", show);
    svg.addEventListener("pointerleave", () => { cur.setAttribute("hidden", ""); tip.textContent = ""; });
  }

  // Draw, and redraw whenever the element's width changes.
  function attach(el, points, opts) {
    draw(el, points, opts);
    let width = el.clientWidth;
    new ResizeObserver(() => {
      if (el.clientWidth !== width) { width = el.clientWidth; draw(el, points, opts); }
    }).observe(el);
  }

  return { draw, attach };
})();

window.RatingChart = RatingChart;
