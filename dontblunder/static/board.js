// Minimal dependency-free chessboard: renders a FEN, lets the user pick one of
// a supplied list of legal UCI moves (click-click or drag), draws arrows.
"use strict";

const GLYPH = { k: "♚", q: "♛", r: "♜", b: "♝", n: "♞", p: "♟" };
const FILES = "abcdefgh";

function sqName(i) { return FILES[i % 8] + (Math.floor(i / 8) + 1); }
function sqIndex(name) { return FILES.indexOf(name[0]) + 8 * (parseInt(name[1], 10) - 1); }

function parseFen(fen) {
  const [placement, turn] = fen.split(" ");
  const pos = new Array(64).fill(null);
  placement.split("/").forEach((row, r) => {
    let f = 0;
    for (const ch of row) {
      if (/\d/.test(ch)) { f += parseInt(ch, 10); continue; }
      pos[(7 - r) * 8 + f] = ch;
      f++;
    }
  });
  return { pos, turn };
}

function isWhite(p) { return p === p.toUpperCase(); }

class Board {
  constructor(el, { onMove, onPromotion }) {
    this.el = el;
    this.onMove = onMove;
    this.onPromotion = onPromotion; // async (choices) => piece letter
    this.pos = new Array(64).fill(null);
    this.legal = [];
    this.white = true;
    this.interactive = false;
    this.selected = null;
    this.lastMove = null;
    this.arrowList = [];
    this.pieceImages = null; // null: Unicode glyphs
    this.squares = [];
    for (let k = 0; k < 64; k++) {
      const div = document.createElement("div");
      div.className = "sq";
      this.squares.push(div);
      el.appendChild(div);
    }
    this.svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    this.svg.setAttribute("class", "arrows");
    this.svg.setAttribute("viewBox", "0 0 8 8");
    el.appendChild(this.svg);
    el.addEventListener("pointerdown", (e) => this._down(e));
    // Right-click cancels a piece you've picked up (as on lichess), so the
    // browser's menu stays out of the way on the board.
    el.addEventListener("contextmenu", (e) => e.preventDefault());
    // Mid-drag, the browser reports a right-click as part of the same pointer
    // (no new pointerdown), but it still sends a mousedown for it.
    window.addEventListener("mousedown", (e) => {
      if (e.button !== 0 && this.drag) { e.preventDefault(); this.cancel(); }
    });
    window.addEventListener("contextmenu", (e) => { if (this.drag) e.preventDefault(); });
    window.addEventListener("pointermove", (e) => this._dragMove(e));
    window.addEventListener("pointerup", (e) => this._up(e));
  }

  // lastUci: the move that led here (the opponent's), highlighted as in a game.
  // check: the side to move is in check (its king is marked red).
  set(fen, legal, lastUci = null, check = false) {
    const { pos, turn } = parseFen(fen);
    this.pos = pos;
    this.turn = turn;
    this.white = turn === "w"; // side to move at the bottom
    this.legal = legal || [];
    this.selected = null;
    this.lastMove = lastUci ? [sqIndex(lastUci.slice(0, 2)), sqIndex(lastUci.slice(2, 4))] : null;
    this.checkSq = check ? this.pos.findIndex((p) => p === (turn === "w" ? "K" : "k")) : -1;
    this.arrowList = [];
    this.render();
  }

  // images: {"wK": url, ...} or null for Unicode glyphs.
  setPieceImages(images) { this.pieceImages = images; this.render(); }

  _pieceHtml(p) {
    const key = (isWhite(p) ? "w" : "b") + p.toUpperCase();
    if (this.pieceImages && this.pieceImages[key]) {
      return `<span class="pc img" style="background-image:url('${this.pieceImages[key]}')"></span>`;
    }
    return `<span class="pc ${isWhite(p) ? "w" : "b"}">${GLYPH[p.toLowerCase()]}&#xFE0E;</span>`;
  }

  setInteractive(on) { this.interactive = on; this.selected = null; this.render(); }

  // Square index for the k-th grid cell, honouring orientation.
  _cellSq(k) {
    const row = Math.floor(k / 8), col = k % 8;
    return this.white ? (7 - row) * 8 + col : row * 8 + (7 - col);
  }

  _sqCenter(i) {
    const f = i % 8, r = Math.floor(i / 8);
    return this.white ? [f + 0.5, 7 - r + 0.5] : [7 - f + 0.5, r + 0.5];
  }

  render() {
    const dests = new Set(
      this.selected === null ? [] :
        this.legal.filter((m) => m.slice(0, 2) === sqName(this.selected)).map((m) => sqIndex(m.slice(2, 4)))
    );
    for (let k = 0; k < 64; k++) {
      const i = this._cellSq(k);
      const div = this.squares[k];
      const f = i % 8, r = Math.floor(i / 8);
      const cls = ["sq", (f + r) % 2 === 0 ? "d" : "l"];
      if (this.selected === i) cls.push("sel");
      if (this.lastMove && (this.lastMove[0] === i || this.lastMove[1] === i)) cls.push("last");
      if (i === this.checkSq) cls.push("check");
      if (dests.has(i)) cls.push("dest");
      if (dests.has(i) && this.pos[i]) cls.push("occ");
      div.className = cls.join(" ");
      div.dataset.sq = i;
      let html = "";
      const p = this.pos[i];
      if (p) html += this._pieceHtml(p);
      const bottomRow = k >= 56, leftCol = k % 8 === 0;
      if (bottomRow) html += `<span class="coord f">${FILES[f]}</span>`;
      if (leftCol) html += `<span class="coord r">${r + 1}</span>`;
      div.innerHTML = html;
    }
    this._renderArrows();
  }

  arrows(list) { this.arrowList = list; this._renderArrows(); }

  _renderArrows() {
    const parts = [];
    this.arrowList.forEach(({ uci, color }, n) => {
      const [x1, y1] = this._sqCenter(sqIndex(uci.slice(0, 2)));
      const [x2, y2] = this._sqCenter(sqIndex(uci.slice(2, 4)));
      const len = Math.hypot(x2 - x1, y2 - y1);
      const ux = (x2 - x1) / len, uy = (y2 - y1) / len;
      const hx = x2 - ux * 0.35, hy = y2 - uy * 0.35; // shaft stops at the head
      const id = `ah${n}`;
      parts.push(
        `<defs><marker id="${id}" markerWidth="4" markerHeight="4" refX="1.2" refY="2" orient="auto">` +
        `<path d="M0,0 L4,2 L0,4 z" fill="${color}"/></marker></defs>` +
        `<line x1="${x1}" y1="${y1}" x2="${hx}" y2="${hy}" stroke="${color}" stroke-width="0.17" ` +
        `stroke-linecap="round" marker-end="url(#${id})" opacity="0.85"/>`
      );
    });
    this.svg.innerHTML = parts.join("");
  }

  // Display a move on the board (no legality checks: moves come from the server).
  // Returns "capture" or "move" (for sounds), or null if there was no piece.
  play(uci) {
    const from = sqIndex(uci.slice(0, 2)), to = sqIndex(uci.slice(2, 4));
    const p = this.pos[from];
    if (!p) return null;
    const kind = p.toLowerCase();
    let capture = Boolean(this.pos[to]);
    if (kind === "k" && Math.abs((to % 8) - (from % 8)) === 2) {
      const rank = Math.floor(from / 8) * 8;
      const [rf, rt] = to % 8 === 6 ? [rank + 7, rank + 5] : [rank, rank + 3];
      this.pos[rt] = this.pos[rf]; this.pos[rf] = null;
    }
    if (kind === "p" && (to % 8) !== (from % 8) && !this.pos[to]) {
      this.pos[to + (isWhite(p) ? -8 : 8)] = null; // en passant
      capture = true;
    }
    this.pos[to] = uci.length > 4 ? (isWhite(p) ? uci[4].toUpperCase() : uci[4]) : p;
    this.pos[from] = null;
    this.lastMove = [from, to];
    this.selected = null;
    this.render();
    return capture ? "capture" : "move";
  }

  _sqFromEvent(e) {
    const t = document.elementFromPoint(e.clientX, e.clientY);
    const sq = t && t.closest && t.closest(".sq");
    return sq && this.el.contains(sq) ? parseInt(sq.dataset.sq, 10) : null;
  }

  _hasMovesFrom(i) { return this.legal.some((m) => m.slice(0, 2) === sqName(i)); }

  _down(e) {
    if (!this.interactive) return;
    if (e.button !== 0) {  // right (or middle) button: put the piece back
      e.preventDefault();
      this.cancel();
      return;
    }
    if (this.drag) this._dropGhost();  // a second touch mid-drag: start again cleanly
    const i = this._sqFromEvent(e);
    if (i === null) return;
    if (this.selected !== null && this._tryMove(this.selected, i)) return;
    if (this.pos[i] && this._hasMovesFrom(i)) {
      this.selected = i;
      this.render();
      this._startDrag(e, i);
    } else {
      this.selected = null;
      this.render();
    }
  }

  _startDrag(e, i) {
    const pc = this.squares.find((d) => parseInt(d.dataset.sq, 10) === i).querySelector(".pc");
    if (!pc) return;
    const ghost = pc.cloneNode(true);
    ghost.classList.add("drag");
    ghost.style.fontSize = getComputedStyle(pc).fontSize;
    ghost.style.width = pc.offsetWidth + "px";
    ghost.style.height = pc.offsetHeight + "px";
    document.body.appendChild(ghost);
    pc.style.opacity = "0.3";
    this.drag = { from: i, ghost, moved: false };
    this._dragMove(e);
  }

  _dragMove(e) {
    if (!this.drag) return;
    this.drag.moved = true;
    this.drag.ghost.style.left = e.clientX + "px";
    this.drag.ghost.style.top = e.clientY + "px";
  }

  _dropGhost() {
    this.drag.ghost.remove();
    this.drag = null;
  }

  // Drop whatever is picked up (dragged or selected) without moving it.
  cancel() {
    if (this.drag) this._dropGhost();
    this.selected = null;
    this.render();
  }

  _up(e) {
    if (!this.drag || e.button !== 0) return;
    const { from } = this.drag;
    this._dropGhost();
    const to = this._sqFromEvent(e);
    if (to !== null && to !== from && this._tryMove(from, to)) return;
    this.render(); // keep selection for click-click moving
  }

  _tryMove(from, to) {
    const prefix = sqName(from) + sqName(to);
    const matches = this.legal.filter((m) => m.slice(0, 4) === prefix);
    if (!matches.length) return false;
    this.selected = null;
    if (matches.length === 1) {
      this.onMove(matches[0]);
    } else {
      const white = isWhite(this.pos[from]);
      this.onPromotion(matches.map((m) => m[4]), white).then((piece) => {
        if (piece) this.onMove(prefix + piece); else this.render();
      });
    }
    return true;
  }
}

window.Board = Board;
window.BOARD_GLYPH = GLYPH;
