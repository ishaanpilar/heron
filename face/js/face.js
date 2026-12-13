// The face: two capsule eyes with black "lids" that cut into them, a small mouth, cheeks.
// One requestAnimationFrame loop drives damped springs. The loop STOPS when everything has settled
// and restarts on the next event (blink, saccade, message), so an idle face costs ~nothing.
// All-day continuous motion (sleep breathing, burn-in drift) is plain CSS animation on wrapper divs.
//
// Coordinates: SVG user units, origin at the face centre, y down. The protocol's look.y is UP, so it
// is negated here.

const SVGNS = 'http://www.w3.org/2000/svg';

export const EXPRESSIONS = ['neutral', 'happy', 'thinking', 'listening', 'sleeping', 'surprised', 'alert', 'sad'];

// Eye geometry (SVG units). The viewBox is sized so 400 units = the short side of the screen.
const EYE_W = 92, EYE_H = 128, EYE_RX = 42, EYE_Y = -18, MOUTH_Y = 104;

// Expression targets. Anything missing falls back to NEUTRAL.
//  sx, sy   eye scale            lidL/lidR  top lid coverage 0..1    ang  top lid slant, deg (+ = inner corners down)
//  bot      lower lid (smile) 0..1          gx, gy  gaze bias (protocol units, +y up)
//  mw, mc, mo, mx   mouth width, curve (+ smile), open 0..1, x offset   tilt  head tilt, deg   cheek 0..1
const NEUTRAL = { sx: 1, sy: 1, lidL: 0, lidR: 0, ang: 0, bot: 0, gx: 0, gy: 0,
                  mw: 40, mc: 0.16, mo: 0, mx: 0, tilt: 0, cheek: 0 };
const PRESETS = {
  neutral:   {},
  happy:     { sy: 0.96, lidL: 0, lidR: 0, bot: 0.52, gy: 0.06, mw: 64, mc: 0.62, mo: 0.18, cheek: 1 },
  thinking:  { sx: 0.96, sy: 0.94, lidL: 0.3, lidR: 0.12, ang: 5, gx: -0.5, gy: 0.5,
               mw: 26, mc: -0.12, mx: 16, tilt: 4 },
  listening: { sx: 1.05, sy: 1.08, lidL: 0, lidR: 0, mw: 22, mc: 0.12, mo: 0.08, tilt: -6 },
  sleeping:  { sx: 1.04, sy: 0.075, lidL: 0, lidR: 0, gy: -0.25, mw: 18, mc: 0.12, cheek: 0.25 },
  surprised: { sx: 1.1, sy: 1.16, lidL: 0, lidR: 0, mw: 24, mc: 0, mo: 0.95 },
  alert:     { sx: 1.03, sy: 1.04, lidL: 0.12, lidR: 0.12, ang: 11, mw: 34, mc: -0.04, mo: 0.06 },
  sad:       { sx: 0.98, sy: 0.9, lidL: 0.26, lidR: 0.26, ang: -15, gy: -0.38, mw: 40, mc: -0.5 },
};

// Spring tuning per parameter group: [stiffness, damping ratio]
const TUNE = {
  shape: [150, 0.68],    // eye scale: a little overshoot gives life
  lid:   [170, 0.9],
  gaze:  [520, 0.95],    // eyes are quick
  mouth: [200, 0.8],
  head:  [60, 0.9],      // tilt is slow
  cheek: [40, 1],
};
const GROUP = { sx: 'shape', sy: 'shape', lidL: 'lid', lidR: 'lid', ang: 'lid', bot: 'lid',
                gx: 'gaze', gy: 'gaze', mw: 'mouth', mc: 'mouth', mo: 'mouth', mx: 'mouth',
                tilt: 'head', cheek: 'cheek' };

class Spring {
  constructor(v, [k, zeta]) { this.v = v; this.t = v; this.vel = 0; this.k = k; this.c = 2 * zeta * Math.sqrt(k); }
  step(dt) {
    const a = this.k * (this.t - this.v) - this.c * this.vel;
    this.vel += a * dt;
    this.v += this.vel * dt;
  }
  settled() {
    if (Math.abs(this.t - this.v) < 1e-3 && Math.abs(this.vel) < 1e-3) { this.v = this.t; this.vel = 0; return true; }
    return false;
  }
}

const rand = (a, b) => a + Math.random() * (b - a);
const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
const r2 = (v) => Math.round(v * 100) / 100;

function el(name, attrs, parent) {
  const e = document.createElementNS(SVGNS, name);
  for (const k in attrs) e.setAttribute(k, attrs[k]);
  parent?.appendChild(e);
  return e;
}

export class Face {
  constructor(svg, { onExpression } = {}) {
    this.svg = svg;
    this.onExpression = onExpression;
    this.expression = 'neutral';
    this.look = { x: 0, y: 0 };          // last gaze the hub asked for
    this.saccade = { x: 0, y: 0 };       // small automatic offsets
    this.glanceAt = null;                // {x, y} while glancing at a card
    this.spread = 78;                    // half the distance between eye centres
    this.blink = null;                   // {t0, dur, double}
    this.speech = null;                  // {t0, keys: [[t, amp]...], end}
    this.drowsy = false;                 // offline: lids droop a little
    this.running = false;
    this.last = 0;
    this.attrCache = new Map();

    this.p = {};
    for (const k in NEUTRAL) this.p[k] = new Spring(NEUTRAL[k], TUNE[GROUP[k]]);

    this.build();
    this.render(0);
    this.scheduleBlink();
    this.scheduleSaccade();
  }

  // ---------- DOM ----------

  build() {
    const s = this.svg;
    const defs = el('defs', {}, s);
    const clip = el('clipPath', { id: 'eyeclip', clipPathUnits: 'userSpaceOnUse' }, defs);
    // a little larger than the eye so the black lids also cover its anti-aliased edge
    el('rect', { x: -EYE_W / 2 - 3, y: -EYE_H / 2 - 3, width: EYE_W + 6, height: EYE_H + 6, rx: EYE_RX + 3 }, clip);

    this.head = el('g', { class: 'head' }, s);
    this.cheeks = [-1, 1].map((side) =>
      el('ellipse', { class: 'cheek', rx: 17, ry: 8, opacity: 0 }, this.head));

    this.eyes = [-1, 1].map((side) => {
      const g = el('g', { class: 'eye' }, this.head);
      const shape = el('g', {}, g);
      el('rect', { class: 'ink', x: -EYE_W / 2, y: -EYE_H / 2, width: EYE_W, height: EYE_H, rx: EYE_RX }, shape);
      const lids = el('g', { 'clip-path': 'url(#eyeclip)' }, shape);
      // top lid: a big black rect whose bottom edge starts at the top of the eye
      const top = el('rect', { class: 'lid', x: -EYE_W, y: -EYE_H / 2 - 2 * EYE_H, width: 2 * EYE_W, height: 2 * EYE_H }, lids);
      // lower lid: a black ellipse that rises from below to make the smiling "arch" eye
      const ry = EYE_H * 0.62;
      const bot = el('ellipse', { class: 'lid', cx: 0, cy: EYE_H / 2 + ry + 2, rx: EYE_W * 0.9, ry }, lids);
      return { side, g, shape, top, bot };
    });

    this.mouthG = el('g', { class: 'mouthg' }, this.head);
    this.mouth = el('path', { class: 'mouth', 'stroke-width': 7 }, this.mouthG);
  }

  // set an attribute only when its string value changes (no needless style/paint work)
  set(node, name, value) {
    let m = this.attrCache.get(node);
    if (!m) this.attrCache.set(node, (m = {}));
    if (m[name] !== value) { m[name] = value; node.setAttribute(name, value); }
  }

  // ---------- public API ----------

  setLayout({ w, h }) {
    // viewBox: 400 units across the short side, centred on the face
    const u = Math.min(w, h) / 400;
    const vw = w / u, vh = h / u;
    this.svg.setAttribute('viewBox', `${r2(-vw / 2)} ${r2(-vh / 2)} ${r2(vw)} ${r2(vh)}`);
    this.spread = w > h ? 112 : 78;      // eyes sit wider apart in landscape
    this.kick();
  }

  setExpression(name, look) {
    if (look && typeof look.x === 'number' && typeof look.y === 'number') {
      this.look = { x: clamp(look.x, -1, 1), y: clamp(look.y, -1, 1) };
    }
    if (EXPRESSIONS.includes(name) && name !== this.expression) {
      const prev = this.expression;
      this.expression = name;
      this.applyTargets();
      this.onExpression?.(name, prev);
      if (name === 'sleeping') { this.blink = null; this.saccade = { x: 0, y: 0 }; }
      else if (prev === 'sleeping') { this.startBlink(true, 120); }          // wake: a fluttery double blink
      else if (Math.random() < 0.55) this.startBlink(false, 40);             // most changes come with a blink
      if (name === 'surprised') this.perk(1.6);
    }
    this.updateGaze();
    this.kick();
  }

  applyTargets() {
    const target = { ...NEUTRAL, ...PRESETS[this.expression] };
    if (this.drowsy && this.expression !== 'sleeping') {
      target.lidL = Math.max(target.lidL, 0.38); target.lidR = Math.max(target.lidR, 0.38);
      target.bot = 0; target.mc = Math.min(target.mc, 0.08); target.mo = 0;
    }
    for (const k in target) if (k !== 'gx' && k !== 'gy') this.p[k].t = target[k];
  }

  // offline: a sleepy, droopy-lidded version of the current expression
  setDrowsy(on) {
    if (on === this.drowsy) return;
    this.drowsy = on;
    this.applyTargets();
    this.kick();
  }

  setLook(x, y) { this.setExpression(this.expression, { x, y }); }

  // glance toward a point in content-frame gaze units (+y up) for `ms`, then back
  glance(x, y, ms = 1500) {
    if (this.expression === 'sleeping') return;
    this.glanceAt = { x: clamp(x, -1, 1), y: clamp(y, -1, 1) };
    this.updateGaze();
    clearTimeout(this._glanceT);
    this._glanceT = setTimeout(() => { this.glanceAt = null; this.updateGaze(); this.kick(); }, ms);
    this.kick();
  }

  // a quick "perk up": push the eye-scale springs
  perk(strength = 1) {
    if (this.expression === 'sleeping') return;
    this.p.sy.vel += 2.2 * strength;
    this.p.sx.vel += 1.0 * strength;
    this.kick();
  }

  // animate the mouth for ~len(text)/15 s with a syllable-ish envelope
  speak(text) {
    text = String(text || '').trim();
    if (!text) return;
    const total = clamp(text.length / 15, 0.6, 60);
    const keys = [[0, 0]];
    let t = 0;
    for (const word of text.split(/\s+/)) {
      const syl = Math.max(1, Math.round(word.replace(/[^\p{L}\p{N}]/gu, '').length / 3));
      for (let i = 0; i < syl; i++) {
        t += rand(0.07, 0.11); keys.push([t, rand(0.35, 0.9)]);
        t += rand(0.06, 0.1);  keys.push([t, rand(0.05, 0.2)]);
      }
      t += /[.,!?;:]$/.test(word) ? rand(0.18, 0.3) : rand(0.03, 0.08);
      keys.push([t, 0.02]);
    }
    const k = total / t;                       // stretch to the protocol's duration
    for (const kv of keys) kv[0] *= k;
    keys.push([total + 0.05, 0]);
    this.speech = { t0: performance.now() / 1000, keys, end: total + 0.05 };
    this.kick();
  }

  stopSpeaking() { this.speech = null; this.live = null; this.kick(); }

  // live mouth level from the hub while real audio plays (hub → face `mouth {level}`, ~25/s).
  // Smoothed toward the target; closes by itself if no level arrives for 0.2 s.
  mouthLevel(level) {
    const now = performance.now() / 1000;
    this.live = { target: clamp(Number(level) || 0, 0, 1), t: now, v: this.live ? this.live.v : 0 };
    this.kick();
  }

  // ---------- automatic behaviour ----------

  scheduleBlink() {
    clearTimeout(this._blinkT);
    // natural-ish: mostly 2.5–6 s, sometimes longer
    const wait = Math.random() < 0.15 ? rand(6, 9) : rand(2.5, 6);
    this._blinkT = setTimeout(() => {
      if (this.expression !== 'sleeping' && !document.hidden) this.startBlink(Math.random() < 0.14);
      this.scheduleBlink();
    }, wait * 1000);
  }

  startBlink(double = false, delayMs = 0) {
    const go = () => { this.blink = { t0: performance.now() / 1000, dur: 0.2, double }; this.kick(); };
    delayMs ? setTimeout(go, delayMs) : go();
  }

  scheduleSaccade() {
    clearTimeout(this._sacT);
    const thinking = this.expression === 'thinking';
    this._sacT = setTimeout(() => {
      if (this.expression !== 'sleeping' && !document.hidden) {
        const big = Math.random() < (thinking ? 0.35 : 0.16);
        const m = big ? 0.32 : 0.09;
        this.saccade = { x: rand(-m, m), y: rand(-m * 0.7, m * 0.7) };
        if (!big && Math.random() < 0.3) this.saccade = { x: 0, y: 0 };     // drift back to centre
        this.updateGaze();
        this.kick();
      }
      this.scheduleSaccade();
    }, rand(thinking ? 900 : 1300, thinking ? 2600 : 4800));
  }

  updateGaze() {
    const preset = { ...NEUTRAL, ...PRESETS[this.expression] };
    let x, y;
    if (this.glanceAt) { x = this.glanceAt.x; y = this.glanceAt.y; }
    else {
      x = this.look.x + preset.gx + this.saccade.x;
      y = this.look.y + preset.gy + this.saccade.y;
    }
    this.p.gx.t = clamp(x, -1, 1);
    this.p.gy.t = clamp(y, -1, 1);
  }

  // ---------- animation loop ----------

  kick() {
    if (this.running) return;
    this.running = true;
    this.last = performance.now();
    requestAnimationFrame((t) => this.frame(t));
  }

  frame(now) {
    const dt = Math.min(0.034, Math.max(0.001, (now - this.last) / 1000));
    this.last = now;
    let settled = true;
    for (const k in this.p) {
      // two half-steps keep the stiff gaze spring stable at low frame rates
      this.p[k].step(dt / 2); this.p[k].step(dt / 2);
      if (!this.p[k].settled()) settled = false;
    }
    const busy = this.render(now / 1000);
    if (settled && !busy && !document.hidden) { this.running = false; return; }
    requestAnimationFrame((t) => this.frame(t));
  }

  blinkAmount(t) {
    if (!this.blink) return 0;
    const { t0, dur, double } = this.blink;
    let u = (t - t0) / dur;
    if (double && u > 1 && u < 2.15) u = u - 1.15;   // second blink right after the first
    if (u >= 1 && !(double && (t - t0) / dur < 2.15)) { this.blink = null; return 0; }
    if (u < 0) return 0;
    // fast close (35%), slower open
    return u < 0.35 ? Math.sin((u / 0.35) * Math.PI / 2) : Math.cos(((u - 0.35) / 0.65) * Math.PI / 2);
  }

  liveAmount(t) {
    const L = this.live;
    if (!L) return 0;
    const target = (t - L.t > 0.2) ? 0 : L.target;
    L.v += (target - L.v) * 0.45;              // per frame: quick but not jittery
    if (target === 0 && L.v < 0.01) { this.live = null; return 0; }
    return L.v;
  }

  speechAmount(t) {
    const live = this.liveAmount(t);
    if (live > 0 || this.live) return live;
    if (!this.speech) return 0;
    const s = (t - this.speech.t0);
    if (s >= this.speech.end) { this.speech = null; return 0; }
    const keys = this.speech.keys;
    let i = 1;
    while (i < keys.length - 1 && keys[i][0] < s) i++;
    const [ta, a] = keys[i - 1], [tb, b] = keys[i];
    const f = tb > ta ? clamp((s - ta) / (tb - ta), 0, 1) : 1;
    return a + (b - a) * (0.5 - 0.5 * Math.cos(f * Math.PI));
  }

  // returns true while a blink / speech is in progress (keeps the loop alive)
  render(t) {
    const p = Object.fromEntries(Object.entries(this.p).map(([k, s]) => [k, s.v]));
    const b = this.blinkAmount(t);
    const talk = this.speechAmount(t);

    // head: tilt + a little parallax with the gaze
    const hx = p.gx * 9, hy = -p.gy * 7;
    this.set(this.head, 'transform', `translate(${r2(hx)} ${r2(hy)}) rotate(${r2(p.tilt)})`);

    for (const e of this.eyes) {
      const cx = e.side * this.spread + p.gx * 26;
      const cy = EYE_Y - p.gy * 20;
      // the eye on the side we look toward grows a touch (cheap perspective)
      const persp = 1 + 0.07 * p.gx * e.side;
      const sx = p.sx * persp;
      const sy = Math.max(0.04, p.sy * persp * (1 - 0.94 * b));
      this.set(e.g, 'transform', `translate(${r2(cx)} ${r2(cy)})`);
      this.set(e.shape, 'transform', `scale(${r2(sx * 100) / 100} ${Math.round(sy * 1000) / 1000})`);
      const lid = e.side < 0 ? p.lidL : p.lidR;
      const ang = p.ang * -e.side;       // left eye: +ang tips the inner (right) end down
      this.set(e.top, 'transform', `translate(0 ${r2(lid * EYE_H)}) rotate(${r2(ang)} 0 ${-EYE_H / 2})`);
      this.set(e.bot, 'transform', `translate(0 ${r2(-p.bot * EYE_H * 0.92)})`);
    }

    // cheeks sit under the outer half of each eye
    for (let i = 0; i < 2; i++) {
      const side = i ? 1 : -1;
      const c = this.cheeks[i];
      this.set(c, 'cx', r2(side * (this.spread + 16) + p.gx * 20));
      this.set(c, 'cy', r2(EYE_Y + EYE_H / 2 + 20 - p.gy * 14));
      this.set(c, 'opacity', r2(clamp(p.cheek, 0, 1) * 0.32));
    }

    // mouth: a closed cubic "lens". Open = top and bottom curves part.
    const w = Math.max(6, p.mw + talk * 8);
    const open = clamp(p.mo + talk * 0.75, 0, 1.2);
    const bend = p.mc * w * 0.5;
    const up = bend - open * 15, dn = bend + open * 21;
    const hw = w / 2, k = hw * 0.55;
    const d = `M${r2(-hw)} 0C${r2(-k)} ${r2(up)} ${r2(k)} ${r2(up)} ${r2(hw)} 0C${r2(k)} ${r2(dn)} ${r2(-k)} ${r2(dn)} ${r2(-hw)} 0Z`;
    this.set(this.mouth, 'd', d);
    this.set(this.mouthG, 'transform', `translate(${r2(p.mx + p.gx * 14)} ${r2(MOUTH_Y - p.gy * 10)})`);

    return !!this.blink || !!this.speech || !!this.live;
  }
}
