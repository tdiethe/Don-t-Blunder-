// Game sounds, synthesised with the Web Audio API: no audio files to download
// or license. Sounds.play("move" | "capture" | "position" | "pass" | "partial" | "fail"
// | "tick" | "go").
"use strict";

const Sounds = (() => {
  const KEY = "dontblunder-sound";
  let ctx = null;
  let on = true;
  try { on = localStorage.getItem(KEY) !== "off"; } catch (_) {}

  // Browsers (iOS Safari especially) only start audio from a user gesture.
  function unlock() {
    if (!window.AudioContext && !window.webkitAudioContext) return;
    if (!ctx) ctx = new (window.AudioContext || window.webkitAudioContext)();
    if (ctx.state === "suspended") ctx.resume();
  }
  for (const ev of ["pointerdown", "keydown", "touchend"]) {
    window.addEventListener(ev, unlock, { capture: true, passive: true });
  }

  // A pitched note with a quick attack and exponential decay.
  function tone(freq, start, dur, { type = "sine", gain = 0.2, slideTo = null } = {}) {
    const t = ctx.currentTime + start;
    const osc = ctx.createOscillator();
    const g = ctx.createGain();
    osc.type = type;
    osc.frequency.setValueAtTime(freq, t);
    if (slideTo) osc.frequency.exponentialRampToValueAtTime(slideTo, t + dur);
    g.gain.setValueAtTime(0.0001, t);
    g.gain.exponentialRampToValueAtTime(gain, t + 0.008);
    g.gain.exponentialRampToValueAtTime(0.0001, t + dur);
    osc.connect(g).connect(ctx.destination);
    osc.start(t);
    osc.stop(t + dur + 0.02);
  }

  // A short filtered noise burst: the "knock" of a piece on a wooden board.
  function knock(start, { freq = 1400, gain = 0.5, dur = 0.07 } = {}) {
    const t = ctx.currentTime + start;
    const len = Math.ceil(ctx.sampleRate * dur);
    const buf = ctx.createBuffer(1, len, ctx.sampleRate);
    const data = buf.getChannelData(0);
    for (let i = 0; i < len; i++) data[i] = (Math.random() * 2 - 1) * (1 - i / len) ** 4;
    const src = ctx.createBufferSource();
    src.buffer = buf;
    const filter = ctx.createBiquadFilter();
    filter.type = "bandpass";
    filter.frequency.value = freq;
    filter.Q.value = 1.2;
    const g = ctx.createGain();
    g.gain.value = gain;
    src.connect(filter).connect(g).connect(ctx.destination);
    src.start(t);
  }

  const SOUNDS = {
    move() {
      knock(0);
      tone(190, 0, 0.06, { gain: 0.25 });
    },
    capture() {
      knock(0, { freq: 1800, gain: 0.7 });
      tone(150, 0, 0.08, { gain: 0.3 });
      knock(0.045, { freq: 900, gain: 0.45 });
    },
    tick() {  // countdown: 3, 2, 1
      tone(784, 0, 0.12, { type: "triangle", gain: 0.12 });
    },
    go() {  // countdown: Go!
      tone(1047, 0, 0.25, { type: "triangle", gain: 0.14 });
      tone(1568, 0.06, 0.3, { type: "triangle", gain: 0.08 });
    },
    position() {  // a new puzzle: soft two-note chime
      tone(659, 0, 0.25, { gain: 0.1 });
      tone(988, 0.09, 0.35, { gain: 0.09 });
    },
    pass() {  // rising major arpeggio
      [523, 659, 784, 1047].forEach((f, i) => tone(f, 0.12 + i * 0.075, 0.3, { type: "triangle", gain: 0.13 }));
    },
    partial() {  // two level notes: "hmm"
      tone(587, 0.12, 0.2, { type: "triangle", gain: 0.11 });
      tone(554, 0.3, 0.3, { type: "triangle", gain: 0.1 });
    },
    fail() {  // falling, buzzier
      tone(330, 0.12, 0.28, { type: "sawtooth", gain: 0.1, slideTo: 300 });
      tone(165, 0.12, 0.28, { gain: 0.15 });
      tone(233, 0.36, 0.5, { type: "sawtooth", gain: 0.11, slideTo: 196 });
      tone(117, 0.36, 0.5, { gain: 0.18, slideTo: 98 });
    },
  };

  return {
    get enabled() { return on; },
    set enabled(v) {
      on = Boolean(v);
      try { localStorage.setItem(KEY, on ? "on" : "off"); } catch (_) {}
      if (on) unlock();
    },
    play(name) {
      // Never queue sounds before audio is allowed: they'd all burst out on the first tap.
      if (!on || !ctx || ctx.state !== "running" || !SOUNDS[name]) return;
      try { SOUNDS[name](); } catch (_) {}
    },
  };
})();

window.Sounds = Sounds;
