/* Acid's moving print: the pieces of the Acid look that are animation rather
   than layout, kept out of app.js as the model view is (modelscope.js).

   HeroDress  the Weapons drawing's dressing (design canvas, "Weapons hero,
              dressed"): a ring of the gun's own numbers turning round it in
              3D, its far half under the gun and its near half over it, and a
              crosshair that walks the mount tags in order, locks on, holds
              and moves on. app.js hands it each frame of the model view and
              gets back the slot the crosshair has locked, so the callout and
              the leader can light.

   Printer    the Install sleeve's atom (design canvas, "Install, signal red /
              atom"), printed in two inks: the electrons lay halftone ink
              along their orbits as far as the install has got, the red plate
              drifts out of register and is pulled in as the reports climb,
              locking with one full impression when the install lands; a
              fault throws the electrons off the sheet and the ring runs
              down. It also feeds the receipt: one line per report.

   Both read prefers-reduced-motion and hold still under it. No library;
   plain 2D canvas. */
(function () {
  'use strict';

  const TAU = Math.PI * 2;
  const calm = () => { try { return matchMedia('(prefers-reduced-motion: reduce)').matches; } catch (e) { return false; } };
  const DISPLAY = "'Anton', 'Impact', sans-serif";

  /** Size a canvas's backing store to its box and hand back a context in CSS
   *  pixels, cleared. */
  function surface(cv) {
    const W = cv.clientWidth, H = cv.clientHeight;
    if (!W || !H) return null;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const pw = Math.round(W * dpr), ph = Math.round(H * dpr);
    if (cv.width !== pw || cv.height !== ph) { cv.width = pw; cv.height = ph; }
    const g = cv.getContext('2d');
    g.setTransform(1, 0, 0, 1, 0, 0);
    g.globalCompositeOperation = 'source-over';
    g.globalAlpha = 1;
    g.clearRect(0, 0, pw, ph);
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    return { g, W, H, dpr };
  }

  /* ── a ring of letters, in 3D ────────────────────────────────────
     Letters spaced by their real widths round a circle of radius R, each set
     once as a sprite at twice its size and then stamped with its own
     transform: the ring turns about its axis (angle), is tilted towards the
     eye and rolled in its plane, and seen in perspective. Drawn in two
     halves, far and near, so the thing inside it can sit between them. */
  class TextRing {
    constructor(text, R, sizes) {
      this.text = text;
      this.R = R;
      this.sizes = sizes;          // [min, max] letter size in px
      this.fit = null;
      this.sprites = new Map();    // key -> { ch: canvas }
    }

    layout(g) {
      const ready = !document.fonts || document.fonts.status === 'loaded';
      if (this.fit && (this.fit.ready || !ready)) return this.fit;
      const text = this.text.repeat(2), C = TAU * this.R;
      g.save();
      g.setTransform(1, 0, 0, 1, 0, 0);
      g.font = '40px ' + DISPLAY;
      const w = text.split('').map((ch) => g.measureText(ch).width);
      g.restore();
      const total = w.reduce((a, b) => a + b, 0) || 1;
      const size = Math.max(this.sizes[0], Math.min(this.sizes[1], 40 * C / total));
      let acc = 0;
      const letters = text.split('').map((ch, i) => { const a = (acc + w[i] / 2) / total * TAU; acc += w[i]; return { ch, a }; });
      this.fit = { ready, size, letters };
      this.sprites.clear();
      return this.fit;
    }

    /** One set of sprites: `paint(q, ch, w, h)` draws a letter centred. */
    set(key, paint) {
      let set = this.sprites.get(key);
      if (set) return set;
      set = {};
      const S = 2, px = this.fit.size * S, pad = 6 * S, font = px + 'px ' + DISPLAY;
      for (const L of this.fit.letters) {
        if (L.ch === ' ' || set[L.ch]) continue;
        const c = document.createElement('canvas');
        let q = c.getContext('2d');
        q.font = font;
        const w = Math.ceil(q.measureText(L.ch).width) + pad * 2, h = Math.ceil(px * 1.5) + pad * 2;
        c.width = Math.max(1, w); c.height = h;
        q = c.getContext('2d');
        q.font = font; q.textAlign = 'center'; q.textBaseline = 'middle';
        paint(q, L.ch, w, h, S);
        set[L.ch] = c;
      }
      this.sprites.set(key, set);
      return set;
    }

    /** The far (front=false) or near half. `pose` is {angle, tilt, roll};
     *  `draw(img, hw, hh, ch)` stamps a letter at the origin, already
     *  transformed; `rail` strokes the two guide lines. Only the letters
     *  before `show` are stamped (all when it is undefined), and letter
     *  `caret` is a lime block, the place the next one is typed. */
    half(g, cx, cy, front, pose, draw, rail, show, caret) {
      const fit = this.fit, F = this.F || 1100, R = this.R;
      const cT = Math.cos(pose.tilt), sT = Math.sin(pose.tilt), cR = Math.cos(pose.roll), sR = Math.sin(pose.roll);
      const proj = (x, y, z) => { const y1 = y * cT + z * sT, z1 = -y * sT + z * cT; return [x * cR - y1 * sR, x * sR + y1 * cR, z1]; };
      const h = fit.size * 0.62;
      g.save();
      g.translate(cx, cy);
      if (rail) {
        g.beginPath();
        [-h, h].forEach((yy) => {
          let pen = false;
          for (let j = 0; j <= 144; j++) {
            const f = pose.angle + j / 144 * TAU, sf = Math.sin(f), cf = Math.cos(f);
            if ((proj(R * sf, 0, R * cf)[2] > 0) !== front) { pen = false; continue; }
            const p = proj(R * sf, yy, R * cf), k = F / (F - p[2]);
            if (pen) g.lineTo(p[0] * k, p[1] * k); else { g.moveTo(p[0] * k, p[1] * k); pen = true; }
          }
        });
        rail(g);
      }
      const d = proj(0, 1, 0), n = show === undefined ? Infinity : show;
      for (let i = 0; i < fit.letters.length; i++) {
        const L = fit.letters[i], isCaret = i === caret;
        if (!isCaret && (i >= n || L.ch === ' ')) continue;
        const f = pose.angle + L.a, sf = Math.sin(f), cf = Math.cos(f);
        const p = proj(R * sf, 0, R * cf);
        if ((p[2] > 0) !== front) continue;
        const k = F / (F - p[2]), a = proj(cf, 0, -sf);
        g.save();
        g.transform(a[0] * k, a[1] * k, d[0] * k, d[1] * k, p[0] * k, p[1] * k);
        if (isCaret) { g.fillStyle = '#C6FF2E'; g.fillRect(-3.5, -fit.size * 0.42, 7, fit.size * 0.84); } else draw(g, L.ch);
        g.restore();
      }
      g.restore();
    }
  }

  /* ── HeroDress ─────────────────────────────────────────────────── */

  class HeroDress {
    constructor(back, front) {
      this.back = back;
      this.front = front;
      this.ring = null;
      this.spin = 0;
      this.osc = 0;
      this.last = 0;
      this.aim = null;
      this.still = calm();
    }

    /** How much of its tilt and roll (24 and 8 degrees at the most) a ring
     *  of radius R may use and keep its letters within `room` px of its
     *  centre, up and down, with the perspective F that brings its near side
     *  forward and letters reaching `glyph` px past the rail: 1 when there is
     *  room, less for a ring grown wider than the drawing is tall. Searched,
     *  round the ring at 90 points, since the highest letter is where tilt,
     *  roll and perspective meet. (Held to a radius the height allowed
     *  instead, a gun framed large had the ring shrink inside it, its words
     *  across the gun rather than round it.) */
    static tiltFor(R, room, F, glyph) {
      const reach = (t) => {
        const T = 24 * t * Math.PI / 180, Q = 8 * t * Math.PI / 180;
        const cT = Math.cos(T), sT = Math.sin(T), cR = Math.cos(Q), sR = Math.sin(Q);
        let m = 0;
        for (let j = 0; j < 90; j++) {
          const f = j / 90 * TAU, x = R * Math.sin(f), z = R * Math.cos(f);
          const k = F / (F - z * cT);
          m = Math.max(m, (Math.abs(x * sR + z * sT * cR) + glyph) * k);
        }
        return m;
      };
      if (reach(1) <= room) return 1;
      let lo = 0, hi = 1;
      for (let i = 0; i < 14; i++) { const mid = (lo + hi) / 2; if (reach(mid) <= room) lo = mid; else hi = mid; }
      return lo;
    }

    setText(text) {
      if (this.ring && this.ring.text === text) return;
      this.ring = new TextRing(text, this.ring ? this.ring.R : 200, [12, 17]);
    }

    /** A weapon switch begins: the words on the ring now are the ones rubbed
     *  out, while setText brings in the next gun's beside them. */
    beginSwitch() { this.oldRing = this.ring; }
    endSwitch() { this.oldRing = null; }

    /** One frame. `stage` is {cx, cy, R} in hero pixels; `anchors` the mount
     *  tags in hero pixels, [{key, tag, x, y}]. Returns the slot the
     *  crosshair holds locked, or ''. Through a weapon switch `sw` says
     *  where each part of it is: `ring` {erase: the share of the old words
     *  left} or {typed: the share of the new ones typed} or {} (empty);
     *  `aim` for crosshair(); `blade`, the squeegee, for blade(). */
    frame(stage, anchors, now, focus, sw) {
      const dt = this.last ? Math.min(0.05, Math.max(0, (now - this.last) / 1000)) : 0;
      this.last = now;
      if (!this.still) { this.spin -= 0.16 * dt; this.osc += dt; }
      const b = surface(this.back), f = surface(this.front);
      if (!b || !f || !stage) return '';
      // Under the ring's near half and the crosshair, as the board lays it
      // on the gun's own sheet.
      if (sw && sw.blade) this.blade(f.g, f.H, sw.blade, now / 1000);
      const sr = sw && sw.ring;
      const ring = sr && sr.erase !== undefined && this.oldRing ? this.oldRing : this.ring;
      if (ring) {
        // Past the size it was drawn at (R 283, the gun in the top-and-bottom
        // layout on a 2560 screen), the ring grows as a whole: its letters and
        // its perspective with it, so a bigger gun has the same ring, bigger.
        const s = Math.max(1, stage.R / 283);
        if (Math.abs(ring.R - stage.R) > 0.5) { ring.R = stage.R; ring.F = 1100 * s; ring.sizes = [12 * s, 17 * s]; ring.fit = null; }
        const tk = Math.round(stage.R) + '|' + Math.round(stage.room || 0);
        if (this.tiltKey !== tk) {
          this.tiltKey = tk;
          this.tiltK = stage.room ? HeroDress.tiltFor(ring.R, stage.room, ring.F, 11 * s) : 1;
        }
        ring.layout(b.g);
        let show, caret;
        if (sr) {
          const N = ring.fit.letters.length;
          if (sr.erase !== undefined) show = N * sr.erase;
          else if (sr.typed !== undefined) { show = Math.floor(N * sr.typed); caret = sr.typed < 1 ? show : -1; }
          else show = 0;
        }
        const P = 13, t = this.tiltK === undefined ? 1 : this.tiltK;
        const pose = {
          angle: this.spin,
          tilt: 24 * t * Math.sin(this.osc * TAU / P + 0.6) * Math.PI / 180,
          roll: 8 * t * Math.sin(this.osc * TAU * 1.618034 / P + 2.1) * Math.PI / 180,
        };
        const ink = ring.set('ink', (q, ch, w, h, S) => {
          q.fillStyle = '#FF3B1F'; q.fillText(ch, w / 2 + 1.6 * S, h / 2 + 1.2 * S);
          q.fillStyle = '#ECEAE3'; q.fillText(ch, w / 2, h / 2);
        });
        const halo = ring.set('halo', (q, ch, w, h, S) => {
          q.lineJoin = 'round'; q.lineWidth = 5 * S; q.strokeStyle = '#0B0B0C'; q.fillStyle = '#0B0B0C';
          q.strokeText(ch, w / 2, h / 2); q.fillText(ch, w / 2, h / 2);
        });
        const stamp = (withHalo) => (g, ch) => {
          const img = ink[ch];
          if (!img) return;
          const hw = img.width / 4, hh = img.height / 4;
          if (withHalo) g.drawImage(halo[ch], -hw, -hh, hw * 2, hh * 2);
          g.drawImage(img, -hw, -hh, hw * 2, hh * 2);
        };
        const rail = (g) => { g.strokeStyle = 'rgba(236,234,227,0.45)'; g.lineWidth = 1; g.stroke(); };
        b.g.globalAlpha = 0.34;
        ring.half(b.g, stage.cx, stage.cy, false, pose, stamp(false), rail, show, caret);
        ring.half(f.g, stage.cx, stage.cy, true, pose, stamp(true), rail, show, caret);
      }
      return this.crosshair(f.g, anchors, now, focus, sw && sw.aim);
    }

    /** The squeegee that prints a new gun (design canvas, "Switching
     *  weapons"): a rubber blade in a bone holder, leaning into its travel,
     *  with a bead of ink riding ahead of it. `b` is {x (hero px), dir (+1
     *  going right), ink ('red' or 'lime'), tremble, alpha}; H the drawing's
     *  height, t seconds, for the bead's wobble. */
    blade(g, H, b, t) {
      const x = b.x, dir = b.dir, top = 6, bot = H - 6, lean = 5 * dir, a = Math.max(0, Math.min(1, b.alpha));
      if (a <= 0) return;
      g.save();
      g.globalAlpha = 0.55 * a;
      g.fillStyle = 'rgba(0,0,0,0.6)';
      g.beginPath(); g.moveTo(x + 2, top + 8); g.lineTo(x + 12, top + 8); g.lineTo(x + 12 + lean, bot + 6); g.lineTo(x + 2 + lean, bot + 6); g.fill();
      g.globalAlpha = a;
      // the bead, ahead of the blade
      const bx = x + dir * 8, edge = (y, side) => {
        const w = 3.2 + 1.2 * Math.sin(y * 0.11 + t * 9) + (b.tremble ? 0.8 * Math.sin(t * 31 + y * 0.3) : 0);
        return bx + lean * (y - top) / (bot - top) + dir * 0.5 * Math.sin(y * 0.05 + t * 4) + side * w;
      };
      g.fillStyle = b.ink === 'lime' ? '#C6FF2E' : '#FF3B1F';
      g.beginPath();
      for (let y = top + 10; y <= bot - 10; y += 6) { if (y === top + 10) g.moveTo(edge(y, -1), y); else g.lineTo(edge(y, -1), y); }
      for (let y = bot - 10 - ((bot - top - 20) % 6); y >= top + 10; y -= 6) g.lineTo(edge(y, 1), y);
      g.closePath(); g.fill();
      // the holder (bone) behind, the blade (rubber) in front
      const hx = x - dir * 9;
      g.fillStyle = '#D9D6CC';
      g.beginPath(); g.moveTo(hx - 4, top); g.lineTo(hx + 4, top); g.lineTo(hx + 4 + lean, bot); g.lineTo(hx - 4 + lean, bot); g.fill();
      g.fillStyle = 'rgba(255,255,255,0.8)';
      g.fillRect(hx - 4, top, 1.2, 4);
      g.fillStyle = '#141414';
      g.beginPath(); g.moveTo(x - 5, top + 2); g.lineTo(x + 5, top + 2); g.lineTo(x + 5 + lean, bot - 2); g.lineTo(x - 5 + lean, bot - 2); g.fill();
      g.strokeStyle = '#4A4845'; g.lineWidth = 1;
      g.beginPath(); g.moveTo(x - dir * 4, top + 3); g.lineTo(x - dir * 4 + lean, bot - 3); g.stroke();
      // the grip at the top
      g.fillStyle = '#141414';
      g.fillRect(hx - 12, top - 6, 24, 10);
      g.fillStyle = '#C6FF2E';
      g.fillRect(hx - 9, top - 3, 18, 2);
      g.restore();
    }

    /** The crosshair walks the mount tags in the order `anchors` comes in
     *  (along the gun), dwelling on each; `focus`, a slot someone points
     *  at, tabs to or picks for, takes it there and holds it. It follows a
     *  slot, never a place in the list: turned end-on, the tags change order
     *  across the screen, and an index then named another tag every frame.
     *  Through a weapon switch `mode` is {hide}, {alpha} (fading on the old
     *  gun), or {sweep: seconds, alpha}: a fast pass over every new mount,
     *  0.36 s each, before the walk takes up again from the last. */
    crosshair(g, anchors, now, focus, mode) {
      if (mode && mode.hide) return '';
      if (!anchors.length) { this.aim = null; return ''; }
      const at = new Map(anchors.map((p) => [p.key, p]));
      const dwell = 1400, travel = this.still ? 0 : 750, lock = this.still ? 0 : 260, span = travel + lock + dwell;
      const io = (u) => (u < 0.5 ? 4 * u * u * u : 1 - Math.pow(-2 * u + 2, 3) / 2);
      let x, y, locked, arrived, q, sub;
      if (mode && mode.sweep !== undefined) {
        const step = 0.36, n = anchors.length, i = Math.min(n - 1, Math.floor(Math.max(0, mode.sweep) / step)), f = mode.sweep - i * step;
        const p = anchors[Math.max(0, i - 1)];
        q = anchors[i];
        const s = i === 0 ? 1 : io(Math.min(1, f / 0.16));
        x = p.x + (q.x - p.x) * s; y = p.y + (q.y - p.y) * s;
        locked = Math.max(0, Math.min(1, (f - 0.16) / 0.1));
        arrived = f >= 0.16;
        sub = 'ACQUIRED ' + (i + 1) + '/' + n;
        this.aim = { to: q.key, from: null, t0: now - travel - lock, held: false };
      } else {
        let a = this.aim;
        if (!a || !at.has(a.to)) a = this.aim = { to: anchors[0].key, from: null, t0: now - travel - lock, held: false };
        if (focus && at.has(focus)) {
          if (a.to !== focus) { a.from = this.pos ? { x: this.pos[0], y: this.pos[1] } : null; a.to = focus; a.t0 = now; }
          a.held = true;
        } else {
          // Let go: it dwells where it stands, then walks on from there.
          if (a.held) { a.held = false; a.t0 = now - travel - lock; }
          if (now - a.t0 > span * (anchors.length + 1)) a.t0 = now - travel - lock;
          while (!this.still && now - a.t0 > span) {
            const i = anchors.findIndex((p) => p.key === a.to);
            a.from = a.to;
            a.to = anchors[(i + 1) % anchors.length].key;
            a.t0 += span;
          }
        }
        const e = now - a.t0;
        q = at.get(a.to);
        const p = (typeof a.from === 'string' ? at.get(a.from) : a.from) || q;
        const s = travel ? io(Math.min(1, e / travel)) : 1;
        locked = e >= travel ? (lock ? Math.min(1, (e - travel) / lock) : 1) : 0;
        x = p.x + (q.x - p.x) * s; y = p.y + (q.y - p.y) * s; arrived = e >= travel;
        sub = 'LOCK ' + (locked >= 1 ? 'OK' : '..');
      }
      this.pos = [x, y];
      const alpha = mode && mode.alpha !== undefined ? Math.max(0, Math.min(1, mode.alpha)) : 1;
      if (alpha <= 0) return '';
      const r = 16 + 12 * (1 - locked), br = 24 + 12 * (1 - locked);
      const path = () => {
        g.beginPath();
        g.arc(0, 0, r, 0, TAU);
        for (let k = 0; k < 4; k++) {
          const ang = k * Math.PI / 2, ca = Math.cos(ang), sa = Math.sin(ang);
          g.moveTo(ca * (r + 3), sa * (r + 3)); g.lineTo(ca * (r + 10), sa * (r + 10));
          g.moveTo(ca * r * 0.35, sa * r * 0.35); g.lineTo(ca * r * 0.7, sa * r * 0.7);
        }
        for (const c of [[-1, -1], [1, -1], [-1, 1], [1, 1]]) {
          g.moveTo(c[0] * br, c[1] * (br - 6)); g.lineTo(c[0] * br, c[1] * br); g.lineTo(c[0] * (br - 6), c[1] * br);
        }
      };
      g.save();
      g.globalAlpha = alpha;
      g.translate(x, y);
      path(); g.strokeStyle = 'rgba(11,11,12,0.85)'; g.lineWidth = 3.5; g.stroke();
      path(); g.strokeStyle = '#ECEAE3'; g.lineWidth = 1.4; g.stroke();
      g.fillStyle = '#C6FF2E';
      g.beginPath(); g.arc(0, 0, 1.9, 0, TAU); g.fill();
      if (arrived) {
        const txt = q.tag.toUpperCase();
        g.font = "700 8px 'Space Mono', monospace";
        const w = Math.max(g.measureText(txt).width, g.measureText(sub).width) + 10;
        g.globalAlpha = alpha * locked;
        g.fillStyle = 'rgba(11,11,12,0.88)';
        g.fillRect(br + 6, 6, w, 24);
        g.fillStyle = '#C6FF2E'; g.fillText(txt, br + 11, 16);
        g.fillStyle = '#ECEAE3'; g.fillText(sub, br + 11, 26);
      }
      g.restore();
      return arrived ? q.key : '';
    }

  }

  /** The drawing's skeleton: a fixture the gun is clamped into, running round
   *  the edges of a W x H drawing (the design canvas's, scaled to fit). An
   *  incomplete frame: a full left side with an ear by the stock, a top bar
   *  that stops at a lug short of the title block, a bottom bar that stops
   *  short, and a loose corner piece; holes and windows cut through it. */
  function skeleton(W, H, blockW) {
    const rr = (x, y, w, h, r) => `M${x + r} ${y}H${x + w - r}A${r} ${r} 0 0 1 ${x + w} ${y + r}V${y + h - r}A${r} ${r} 0 0 1 ${x + w - r} ${y + h}H${x + r}A${r} ${r} 0 0 1 ${x} ${y + h - r}V${y + r}A${r} ${r} 0 0 1 ${x + r} ${y}Z `;
    const hole = (x, y, r) => `M${x + r} ${y}A${r} ${r} 0 1 0 ${x - r} ${y}A${r} ${r} 0 1 0 ${x + r} ${y}Z `;
    const disc = (x, y, r) => `M${x - r} ${y}a${r} ${r} 0 1 1 ${2 * r} 0a${r} ${r} 0 1 1 ${-2 * r} 0Z `;
    const top = Math.max(200, W - blockW - 44), bot = Math.round(W * 0.84), yb = H - 18;
    let solid = '';
    solid += rr(2, 2, 16, H - 4, 8);
    solid += rr(2, 2, top, 16, 8);
    solid += disc(top + 2, 12, 13);
    solid += rr(2, yb, bot, 16, 8);
    solid += 'M18 18H34A16 16 0 0 0 18 34Z ';
    solid += `M18 ${yb}V${yb - 16}A16 16 0 0 0 34 ${yb}Z `;
    const ear = Math.round(H * 0.43);
    solid += rr(8, ear, 34, 36, 9);
    const cy = Math.round(H * 0.61);
    solid += rr(W - 18, cy, 16, H - cy - 2, 8) + rr(W - 80, yb, 78, 16, 8);
    solid += `M${W - 18} ${yb}H${W - 34}A16 16 0 0 0 ${W - 18} ${yb - 16}Z `;
    let holes = '';
    for (let x = 44; x <= top - 40; x += 48) holes += hole(x, 10, 2.4);
    for (let x = 60; x <= bot - 20; x += 53) holes += hole(x, H - 10, 2.4);
    for (const y of [0.21, 0.34, 0.69, 0.82]) holes += hole(10, Math.round(H * y), 2.4);
    holes += hole(top + 2, 12, 5) + hole(29, ear + 18, 4.5) + hole(W - 10, cy + 34, 2.4) + hole(W - 10, cy + 70, 2.4);
    holes += rr(Math.round(top * 0.33), 7, 44, 6, 3) + rr(Math.round(bot * 0.39), H - 15, 44, 6, 3);
    const edge = `M10 26V${H - 24}M26 10H${top - 10}M26 ${H - 10}H${bot - 8}M${W - 10} ${cy + 8}V${H - 24}M${W - 72} ${H - 10}H${W - 26}`;
    const bolts = [[10, 10], [10, H - 10], [W - 10, H - 10], [W - 10, cy + 8], [bot - 8, H - 10]];
    // The solid parts overlap at every corner, so they are filled nonzero
    // (all drawn the same way round) and the holes are cut by a mask. Filled
    // even-odd, as the board has it, each overlap was a hole: the corner
    // bolts sat in squares of whatever was behind the frame.
    return { solid, holes, edge, bolts, ear };
  }

  /* ── Printer ───────────────────────────────────────────────────── */

  const G = 200;            // halftone dots per orbit

  let GEO = null;
  function geo() {
    if (GEO) return GEO;
    const RX = 250, RY = 80, D = 2000;
    const pts = [], cum = [0];
    for (let i = 0; i <= D; i++) {
      const a = i / D * TAU;
      pts.push([RX * Math.cos(a), RY * Math.sin(a)]);
      if (i) cum.push(cum[i - 1] + Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]));
    }
    // Dots evenly spaced along the orbit, not evenly in angle.
    const L = cum[D], dots = [];
    let j = 0;
    for (let i = 0; i < G; i++) {
      const want = i / G * L;
      while (cum[j + 1] < want) j++;
      const f = (want - cum[j]) / (cum[j + 1] - cum[j]);
      dots.push([pts[j][0] + (pts[j + 1][0] - pts[j][0]) * f, pts[j][1] + (pts[j + 1][1] - pts[j][1]) * f]);
    }
    const orbits = [0, TAU / 6, TAU / 3].map((r) => {
      const c = Math.cos(r), s = Math.sin(r);
      return dots.map((p) => [p[0] * c - p[1] * s, p[0] * s + p[1] * c]);
    });
    // Each ink its own screen angle, as on a press: black 45, red 15.
    const screen = (deg) => {
      const out = [], sp = 5.5, a = deg * Math.PI / 180, c = Math.cos(a), s = Math.sin(a);
      for (let u = -12; u <= 12; u++) for (let v = -12; v <= 12; v++) {
        const x = (u * c - v * s) * sp, y = (u * s + v * c) * sp, d = Math.hypot(x, y);
        if (d < 58) out.push([x, y, d / 58]);
      }
      return out;
    };
    GEO = { orbits, black: screen(45), red: screen(15) };
    return GEO;
  }

  function orbitAt(k, p) {
    const pts = geo().orbits[k];
    const q = ((p % G) + G) % G, i = Math.floor(q), f = q - i, a = pts[i], b = pts[(i + 1) % G];
    return [a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f];
  }

  class Printer {
    /** opts: {band: the ring's words, onRing(n, of): the badge's letters
     *  printed so far, receipt: {tape, stamp} elements, header: [lines]} */
    constructor(canvas, opts) {
      this.cv = canvas;
      this.opts = opts || {};
      this.still = calm();
      this.ring = new TextRing(this.opts.band || 'PLUTONIUM 94 · WEAPON LAB · ', 272, [24, 34]);
      this.plates = null;
      this.s = this.fresh();
      this.raf = 0;
      this.last = 0;
      this.lines = 0;
      this.loop = this.loop.bind(this);
      this.raf = requestAnimationFrame(this.loop);
    }

    fresh() {
      const row = () => { const a = new Float32Array(G); a.fill(0.22); return a; };
      return {
        phase: 'idle', g: 0, gs: 0, tick: 0, why: '', endAt: 0, impressed: false, t0: 0, lastText: '',
        ink: [row(), row(), row()], wet: [new Float32Array(G), new Float32Array(G), new Float32Array(G)],
        pos: [0, G / 3, 2 * G / 3], gone: [null, null, null], ejects: [], bandA: 0, oscT: 0,
        reg: { x: 10, y: -8, vx: 0, vy: 0, rot: 0, a0: -0.6 }, ringN: -1,
      };
    }

    /** Back to idle, keeping the atom's motion where it is. */
    reset() {
      const o = this.s, s = this.fresh();
      s.pos = o.pos.slice(); s.reg = Object.assign({}, o.reg); s.bandA = o.bandA; s.oscT = o.oscT;
      this.s = s;
      this.clearReceipt();
    }

    start() {
      this.reset();
      const s = this.s;
      s.phase = 'running';
      s.t0 = performance.now();
      for (const h of this.opts.header || []) this.line('head', h);
      this.line('rule', '- - - - - - - - - - - -');
    }

    /** A report from the installer: how far along (0..1) and what it says. */
    report(frac, text) {
      const s = this.s;
      if (s.phase !== 'running') return;
      const tick = Math.max(0, Math.min(10, Math.round(frac * 10)));
      s.tick = Math.max(s.tick, tick);
      s.g = s.tick / 10;
      if (text && text !== s.lastText) {
        s.lastText = text;
        this.line('msg', text.toUpperCase(), '', String(s.tick).padStart(2, '0') + '/10', this.clock());
        // Every report nudges the plates: activity, even when the count holds.
        if (!this.still) { s.reg.vx += (Math.random() - 0.5) * 70; s.reg.vy += (Math.random() - 0.5) * 70; }
      }
    }

    /** Each target's fate as the installer reports it ({path: state}): a
     *  receipt line the first time a file reaches a state, and every file
     *  put back after a fault throws an electron off. */
    fileStates(files) {
      const s = this.s;
      if (!files || s.phase === 'idle') return;
      for (const path of Object.keys(files)) this.fate(path, files[path], '');
    }

    fate(path, state, sub) {
      const s = this.s;
      if (!s.seen) s.seen = {};
      if (s.seen[path] === state) return;
      s.seen[path] = state;
      const WORD = { kept: 'KEPT', wrote: 'WROTE', failed: 'FAILED', back: 'PUT BACK', removed: 'REMOVED' };
      const name = String(path).split(/[\\/]/).pop().toUpperCase();
      this.line(state === 'failed' ? 'err' : 'file', '› ' + (WORD[state] || String(state).toUpperCase()) + ' ' + name,
                String(sub || '').toUpperCase());
      if (state === 'back' || state === 'removed') {
        s.restored = (s.restored || 0) + 1;
        if (s.restored <= 3) s.ejects.push({ k: 3 - s.restored, at: performance.now() });
      }
    }

    /** One of the installer's logged reports ({kind, text, sub, done, total,
     *  t, path}; InstallProgress on the server): a step with its count and
     *  time, a detail under it, or a file's fate. The ending is finish()'s. */
    event(e) {
      const s = this.s;
      if (s.phase !== 'running' || !e) return;
      const total = Math.max(1, Number(e.total) || 10);
      s.tick = Math.max(s.tick, Math.max(0, Math.min(10, Math.round((Number(e.done) || 0) / total * 10))));
      s.g = s.tick / 10;
      const up = (x) => String(x || '').toUpperCase();
      if (e.kind === 'step') {
        s.lastText = e.text;
        this.line('msg', up(e.text), up(e.sub), String(s.tick).padStart(2, '0') + '/10', this.clock(e.t));
        if (!this.still) { s.reg.vx += (Math.random() - 0.5) * 70; s.reg.vy += (Math.random() - 0.5) * 70; }
      } else if (e.kind === 'note') {
        this.line('file', '› ' + up(e.text), up(e.sub));
      } else if (e.kind === 'file' && e.path) {
        this.fate(e.path, e.text, e.sub);
      }
    }

    /** The finished print, standing: what the game already holds this way.
     *  No whip, no crop marks going down; they are down. */
    lock() {
      this.reset();
      const s = this.s;
      s.phase = 'done'; s.locked = true; s.endAt = performance.now() - 60000;
      s.impressed = true; s.tick = 10; s.g = 1; s.gs = 1;
      s.ink.forEach((row) => row.fill(1));
      Object.assign(s.reg, { x: 0, y: 0, vx: 0, vy: 0, rot: 0 });
    }

    /** The end: 'done', or 'failed' with what went wrong. */
    finish(kind, text) {
      const s = this.s, now = performance.now();
      if (s.phase === 'done' || s.phase === 'failed') return;
      const meta = String(s.tick).padStart(2, '0') + '/10';
      if (kind === 'done') {
        s.phase = 'done'; s.endAt = now; s.tick = 10; s.g = 1;
        this.line('end', 'INSTALLATION COMPLETE', '', meta, this.clock());
        const fates = Object.values(s.seen || {});
        const n = (w) => fates.filter((f) => f === w).length;
        if (fates.length) this.line('msg', `${n('wrote')} WRITTEN · ${n('kept')} KEPT`);
      } else {
        if (text) this.line('err', text.toUpperCase(), '', meta, this.clock());
        s.phase = 'failed'; s.endAt = now;
        const r = s.reg;
        r.a0 = Math.hypot(r.x, r.y) > 1 ? Math.atan2(r.y, r.x) : -0.6;
        [2, 1, 0].forEach((k, i) => s.ejects.push({ k, at: now + 300 + i * 140 }));
        this.line('end', 'INSTALLATION STOPPED', '', meta, this.clock());
      }
      this.line('rule', '- - - - - - - - - - - -');
      this.line('rule', '- - - TEAR HERE - - - -');
      const st = this.opts.receipt && this.opts.receipt.stamp;
      if (st) {
        st.textContent = kind === 'done' ? 'Passed' : s.restored ? 'Rolled back' : 'Not installed';
        st.hidden = false;
      }
    }

    /** Time into the run: the installer's own (`at`, seconds) when the
     *  report carries it, else this page's since start(). */
    clock(at) {
      if (this.still || !this.s.t0) return '';
      const el = typeof at === 'number' ? at : (performance.now() - this.s.t0) / 1000;
      // Padded after rounding: 9.98 is +10.0, not +010.0.
      return '+' + el.toFixed(1).padStart(4, '0');
    }

    line(kind, text, sub, meta, time) {
      const tape = this.opts.receipt && this.opts.receipt.tape;
      if (!tape) return;
      const row = document.createElement('div');
      row.className = 'ac-rl is-' + kind;
      if (meta || time) {
        const m = document.createElement('div');
        m.className = 'ac-rl-meta';
        const a = document.createElement('span'); a.textContent = meta || '';
        const b = document.createElement('span'); b.textContent = time || '';
        m.append(a, b);
        row.append(m);
      }
      const t = document.createElement('div');
      t.className = 'ac-rl-text';
      t.textContent = text;
      row.append(t);
      if (sub) { const u = document.createElement('div'); u.className = 'ac-rl-sub'; u.textContent = sub; row.append(u); }
      tape.prepend(row);
      this.lines++;
    }

    clearReceipt() {
      const r = this.opts.receipt;
      if (!r) return;
      if (r.tape) r.tape.replaceChildren();
      if (r.stamp) r.stamp.hidden = true;
      this.lines = 0;
    }

    eject(k, now) {
      const s = this.s;
      if (s.gone[k]) return;
      const p = s.pos[k], a = orbitAt(k, p - 1), b = orbitAt(k, p + 1), c = orbitAt(k, p);
      const n = Math.hypot(b[0] - a[0], b[1] - a[1]) || 1, rn = Math.hypot(c[0], c[1]) || 1;
      // It leaves along its orbit's tangent, flung outwards.
      s.gone[k] = { t0: now, x: c[0], y: c[1], vx: (b[0] - a[0]) / n * 560 + c[0] / rn * 260, vy: (b[1] - a[1]) / n * 560 + c[1] / rn * 260 };
    }

    physics(now, dt) {
      const s = this.s, t = now / 1000, still = this.still;
      const e = s.endAt ? (now - s.endAt) / 1000 : 0;
      const over = s.phase === 'failed';
      const tgt = s.phase === 'done' ? 1 : s.g;
      s.gs = still ? tgt : s.gs + (tgt - s.gs) * Math.min(1, dt * 2.6);
      s.ejects.forEach((q) => { if (!q.fired && now >= q.at) { q.fired = true; this.eject(q.k, now); } });
      // The press: each electron lays ink where it passes, up to the level
      // the install has reached, and leaves a wet trail that grows with it.
      let laps = s.phase === 'idle' ? 0.2 : s.phase === 'done' ? 0.3 : 0.26 + 0.95 * s.gs;
      if (over) laps *= Math.exp(-e * 2.2);
      if (still) laps = 0;
      const ceil = 0.22 + 0.78 * s.gs, fall = Math.exp(-dt / (0.18 + 0.9 * s.gs));
      for (let k = 0; k < 3; k++) {
        const ink = s.ink[k], wet = s.wet[k];
        for (let i = 0; i < G; i++) wet[i] *= fall;
        if (s.gone[k]) continue;
        const a = s.pos[k], b = a + laps * [1, 1.07, 0.94][k] * G * dt;
        for (let i = Math.ceil(a); i <= Math.floor(b); i++) {
          const j = ((i % G) + G) % G;
          if (ink[j] < ceil) ink[j] = ceil;
          wet[j] = 1;
        }
        s.pos[k] = b % G;
      }
      if (still && s.phase !== 'idle') s.ink.forEach((row) => row.fill(ceil));
      // The lock is one full impression: every ring prints solid at once.
      if (s.phase === 'done' && e > 0.42 && !s.impressed) { s.impressed = true; s.ink.forEach((row) => row.fill(1)); }
      // The ring turns faster as the install climbs, whips round at the lock,
      // and runs down to a stop on a fault.
      let w = s.phase === 'idle' ? 0.12 : s.phase === 'done' ? 0.1 + 15.7 * Math.exp(-e * 2.5) : 0.14 + 0.55 * s.gs;
      if (over) w = (0.14 + 0.55 * s.gs) * Math.exp(-e * 1.4);
      if (still) w = 0;
      s.bandA -= w * dt;
      s.oscT += still ? 0 : dt * (over ? Math.exp(-e * 1.4) : 1);
      // Registration: a spring pulls the red plate toward where it belongs.
      const r = s.reg, ang = -0.6 + 0.45 * Math.sin(t * 0.21);
      let tx, ty, k = 70, c = 9, rotT;
      if (s.phase === 'done') { tx = 0; ty = 0; k = 240; c = 17; rotT = 0; }
      else if (over) { tx = 38 * Math.cos(r.a0); ty = 38 * Math.sin(r.a0); k = 10; c = 5; rotT = 0.035; }
      else {
        const m = 14 * (1 - s.gs), wob = still ? 0 : 2.2 * (1 - s.gs);
        tx = m * Math.cos(ang) + wob * Math.sin(t * 1.9);
        ty = m * Math.sin(ang) + wob * Math.cos(t * 1.37);
        rotT = still ? 0 : (1 - s.gs) * 0.012 * Math.sin(t * 0.37);
      }
      if (still) { r.x = tx; r.y = ty; r.vx = 0; r.vy = 0; r.rot = rotT; }
      else {
        r.vx += (k * (tx - r.x) - c * r.vx) * dt;
        r.vy += (k * (ty - r.y) - c * r.vy) * dt;
        r.x += r.vx * dt; r.y += r.vy * dt;
        r.rot += (rotT - r.rot) * Math.min(1, dt * 3);
      }
      const N = 46;
      const want = s.phase === 'idle' || s.phase === 'done' ? N : Math.min(N, Math.floor(s.gs * N + 0.001));
      if (want !== s.ringN) { s.ringN = want; if (this.opts.onRing) this.opts.onRing(want, N, s.phase); }
    }

    band(g, front, isRed) {
      const s = this.s, ring = this.ring;
      ring.layout(g);
      const color = isRed ? '#E8412C' : '#141414';
      const set = ring.set(isRed ? 'red' : 'black', (q, ch, w, h) => { q.fillStyle = color; q.fillText(ch, w / 2, h / 2); });
      const halo = ring.set('halo', (q, ch, w, h, S) => {
        q.lineJoin = 'round'; q.lineWidth = 5 * S; q.strokeStyle = '#000'; q.fillStyle = '#000';
        q.strokeText(ch, w / 2, h / 2); q.fillText(ch, w / 2, h / 2);
      });
      const o = s.oscT, P = 13;
      const pose = { angle: s.bandA, tilt: 19 * Math.sin(o * TAU / P + 0.6) * Math.PI / 180,
                     roll: 5 * Math.sin(o * TAU * 1.618034 / P + 2.1) * Math.PI / 180 };
      g.save();
      g.globalAlpha = front ? 1 : 0.4;
      g.strokeStyle = color; g.lineWidth = 1.5;
      ring.half(g, 0, 0, front, pose, (q, ch) => {
        const img = set[ch];
        if (!img) return;
        const hw = img.width / 4, hh = img.height / 4;
        if (front) {
          q.globalCompositeOperation = 'destination-out';
          q.drawImage(halo[ch], -hw, -hh, hw * 2, hh * 2);
          q.globalCompositeOperation = 'source-over';
        }
        q.drawImage(img, -hw, -hh, hw * 2, hh * 2);
      }, (q) => q.stroke());
      g.restore();
    }

    plate(cv, ink, screen, now, cx, cy, scale, sq, pulse, ox, oy, rot, isRed) {
      const s = this.s, g = cv.getContext('2d'), gm = geo();
      g.setTransform(1, 0, 0, 1, 0, 0);
      g.globalCompositeOperation = 'source-over';
      g.globalAlpha = 1;
      g.clearRect(0, 0, cv.width, cv.height);
      g.setTransform(this.dpr * scale, 0, 0, this.dpr * scale, this.dpr * (cx + ox * scale), this.dpr * (cy + oy * scale));
      g.rotate(rot);
      g.fillStyle = ink;
      g.strokeStyle = ink;
      // Registration targets, printed by every plate.
      g.lineWidth = 1.5;
      g.beginPath();
      [[-294, 0], [294, 0], [0, 274]].forEach((p) => {
        g.moveTo(p[0] + 9, p[1]); g.arc(p[0], p[1], 9, 0, TAU);
        g.moveTo(p[0] - 15, p[1]); g.lineTo(p[0] + 15, p[1]);
        g.moveTo(p[0], p[1] - 15); g.lineTo(p[0], p[1] + 15);
      });
      g.stroke();
      this.band(g, false, isRed);
      // Orbits: halftone dots, the ink laid so far plus the wet trail.
      g.beginPath();
      for (let k = 0; k < 3; k++) {
        const pts = gm.orbits[k], row = s.ink[k], wet = s.wet[k];
        for (let i = 0; i < G; i++) {
          const v = Math.min(1, row[i] + 0.6 * wet[i]), rr = 3.1 * Math.pow(v, 0.75) * sq;
          if (rr < 0.35) continue;
          g.moveTo(pts[i][0] + rr, pts[i][1]);
          g.arc(pts[i][0], pts[i][1], rr, 0, TAU);
        }
      }
      g.fill();
      // Electrons, each knocked out of the rings it crosses; on a fault they
      // leave their orbits and fly off the sheet.
      const spots = [], streaks = [];
      for (let k = 0; k < 3; k++) {
        const f = s.gone[k];
        if (!f) { const p = orbitAt(k, s.pos[k]); spots.push([p[0], p[1], 8]); continue; }
        const tau = (now - f.t0) / 1000;
        if (tau > 1.4) continue;
        const q = tau + 0.6 * tau * tau, x = f.x + f.vx * q, y = f.y + f.vy * q, n = Math.hypot(f.vx, f.vy) || 1;
        spots.push([x, y, 8]);
        streaks.push([x, y, f.vx / n, f.vy / n]);
      }
      g.globalCompositeOperation = 'destination-out';
      g.beginPath();
      spots.forEach((p) => { g.moveTo(p[0] + p[2] + 3.5, p[1]); g.arc(p[0], p[1], p[2] + 3.5, 0, TAU); });
      g.fill();
      g.globalCompositeOperation = 'source-over';
      g.beginPath();
      spots.forEach((p) => { g.moveTo(p[0] + p[2], p[1]); g.arc(p[0], p[1], p[2], 0, TAU); });
      if (isRed) streaks.forEach((p) => {
        for (let q = 1; q <= 6; q++) {
          const x = p[0] - p[2] * q * 11, y = p[1] - p[3] * q * 11, rr = 8 * (1 - q / 7);
          g.moveTo(x + rr, y); g.arc(x, y, rr, 0, TAU);
        }
      });
      g.fill();
      // The nucleus: a halftone disc in a ring, the registration cross
      // knocked out of it; black knocks out the centre too, so the red plate
      // shows through as the red dot once the two are in register.
      const nk = 0.3 + 0.7 * s.gs;
      g.globalCompositeOperation = 'destination-out';
      g.beginPath(); g.arc(0, 0, 71 * pulse, 0, TAU); g.fill();
      g.globalCompositeOperation = 'source-over';
      g.lineWidth = 2;
      g.beginPath(); g.arc(0, 0, 67 * pulse, 0, TAU); g.stroke();
      g.beginPath();
      for (const d of screen) {
        const v = nk * (1 - 0.3 * d[2] * d[2]), rr = 4 * Math.pow(v, 0.75) * pulse * sq;
        g.moveTo(d[0] * pulse + rr, d[1] * pulse);
        g.arc(d[0] * pulse, d[1] * pulse, rr, 0, TAU);
      }
      g.fill();
      g.globalCompositeOperation = 'destination-out';
      g.lineWidth = 3;
      g.beginPath(); g.arc(0, 0, 34 * pulse, 0, TAU); g.stroke();
      g.beginPath();
      [[0, -1], [0, 1], [-1, 0], [1, 0]].forEach((u) => { g.moveTo(u[0] * 14 * pulse, u[1] * 14 * pulse); g.lineTo(u[0] * 52 * pulse, u[1] * 52 * pulse); });
      g.stroke();
      if (!isRed) { g.beginPath(); g.arc(0, 0, 5.5, 0, TAU); g.fill(); }
      g.globalCompositeOperation = 'source-over';
      this.band(g, true, isRed);
    }

    draw(now) {
      const cv = this.cv, W = cv.clientWidth, H = cv.clientHeight;
      if (!W || !H) return;
      const dpr = this.dpr = Math.min(2, window.devicePixelRatio || 1);
      const pw = Math.round(W * dpr), ph = Math.round(H * dpr);
      if (cv.width !== pw || cv.height !== ph) { cv.width = pw; cv.height = ph; }
      if (!this.plates || this.plates[0].width !== pw || this.plates[0].height !== ph) {
        this.plates = [0, 1].map(() => { const c = document.createElement('canvas'); c.width = pw; c.height = ph; return c; });
      }
      const s = this.s, gm = geo(), t = now / 1000, e = s.endAt ? (now - s.endAt) / 1000 : 0;
      // The design is a 636 x 816 panel with the atom at (318, 470); scale it
      // to whatever panel the sleeve has, keeping clear of its corners.
      const scale = Math.min(W / 640, (H - 120) / 700);
      const cx = W / 2, cy = Math.min(H * 0.575, H - 330 * scale);
      const sq = s.phase === 'done' && e > 0.3 && e < 0.8 ? 1 + 0.25 * Math.sin(Math.PI * (e - 0.3) / 0.5) : 1;
      const pulse = s.phase === 'running' && !this.still ? 1 + 0.035 * Math.sin(t * 11) : 1;
      this.plate(this.plates[0], '#E8412C', gm.red, now, cx, cy, scale, sq, pulse, s.reg.x, s.reg.y, s.reg.rot, true);
      this.plate(this.plates[1], '#141414', gm.black, now, cx, cy, scale, sq, pulse, 0, 0, 0, false);
      const ctx = cv.getContext('2d');
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.clearRect(0, 0, pw, ph);
      ctx.drawImage(this.plates[0], 0, 0);
      ctx.drawImage(this.plates[1], 0, 0);
      // In register: the crop marks go down round the finished print.
      if (s.phase === 'done' && e > 0.35) {
        const L = 20 * Math.min(1, (e - 0.35) / 0.3);
        const x0 = cx - 262 * scale, x1 = cx + 262 * scale, y0 = cy - 232 * scale, y1 = cy + 232 * scale;
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        ctx.strokeStyle = '#141414';
        ctx.lineWidth = 1.5;
        ctx.beginPath();
        [[x0, y0, -1, -1], [x1, y0, 1, -1], [x0, y1, -1, 1], [x1, y1, 1, 1]].forEach((p) => {
          ctx.moveTo(p[0] + p[2] * 6, p[1]); ctx.lineTo(p[0] + p[2] * (6 + L), p[1]);
          ctx.moveTo(p[0], p[1] + p[3] * 6); ctx.lineTo(p[0], p[1] + p[3] * (6 + L));
        });
        ctx.stroke();
      }
    }

    /** The registration error, in the plate's own pixels, for the panel's line. */
    get regError() { const r = this.s.reg; return Math.hypot(r.x, r.y); }
    get phase() { return this.s.phase; }
    get locked() { return Boolean(this.s.locked); }

    loop(now) {
      this.raf = 0;
      if (!this.cv.isConnected) return;
      if (!this.cv.getClientRects().length) { this.last = 0; return; }
      if (document.hidden || !document.hasFocus()) {
        this.last = 0;
        if (!this._onFocus) {
          this._onFocus = () => {
            if (!this.cv.isConnected || document.hidden || !document.hasFocus()) return;
            if (!this.raf && !this.nap) this.raf = requestAnimationFrame(this.loop);
          };
          window.addEventListener('focus', this._onFocus);
          document.addEventListener('visibilitychange', this._onFocus);
        }
        return;
      }
      const dt = this.last ? Math.min(0.05, Math.max(0, (now - this.last) / 1000)) : 0;
      this.last = now;
      this.physics(now, dt);
      this.draw(now);
      if (this.opts.onFrame) this.opts.onFrame(this);
      // Stop spinning once reduced-motion is set or the finished print has settled.
      const settled = this.still || (this.s.phase === 'done' && (now - this.s.phaseAt) / 1000 >= 0.7);
      if (!settled) this.later(14.7 - (performance.now() - now));
    }

    /** The next frame, after `ms`: a timer, then the refresh after it. */
    later(ms) {
      clearTimeout(this.nap);
      this.nap = setTimeout(() => { this.nap = 0; this.raf = requestAnimationFrame(this.loop); }, Math.max(0, ms));
    }

    destroy() {
      cancelAnimationFrame(this.raf);
      clearTimeout(this.nap);
      this.raf = 0;
      this.nap = 0;
      if (this._onFocus) {
        window.removeEventListener('focus', this._onFocus);
        document.removeEventListener('visibilitychange', this._onFocus);
        this._onFocus = null;
      }
    }
  }

  /* ── Figure: the soldier beside the hipfire cone ───────────────────
     The soldier the Lab reads from a map's zone (weaponart.FigureLibrary),
     standing, seen from the front, for the hipfire charts: a halftone print
     in Acid (image), a phosphor wireframe in Field Unit (wire). Each chart
     asks for him at its own height and ink and gets a picture of that size,
     kept, so a chart repainting sixty times a second only copies an image. */

  const unpack = (b64, Kind) => {
    const bin = atob(b64), u8 = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) u8[i] = bin.charCodeAt(i);
    return new Kind(u8.buffer);
  };

  class Figure {
    /** fig: {pos, idx, idxType, bounds}, as the server sends it. */
    constructor(fig) {
      const pos = unpack(fig.pos, Float32Array);
      const idx = unpack(fig.idx, fig.idxType === 'u32' ? Uint32Array : Uint16Array);
      const [, y0, z0, , y1, z1] = fig.bounds;
      this._pos = pos;
      this._idx = idx;
      this._frame = { y1, z1, span: y1 - y0 };
      // Width over height, as seen from the front.
      this.aspect = (z1 - z0) / (y1 - y0);
      const RH = 360, RW = Math.max(8, Math.round(RH * this.aspect));
      const k = RH / (y1 - y0);
      // He faces +X: looked at from +X, the screen's right is his left (-Z).
      const sx = (i) => (z1 - pos[i * 3 + 2]) * k, sy = (i) => (y1 - pos[i * 3 + 1]) * k;
      const L = [0.78, 0.52, -0.34];
      const ln = Math.hypot(L[0], L[1], L[2]);
      const tris = [];
      for (let t = 0; t < idx.length; t += 3) {
        const a = idx[t], b = idx[t + 1], c = idx[t + 2];
        const ux = pos[b * 3] - pos[a * 3], uy = pos[b * 3 + 1] - pos[a * 3 + 1], uz = pos[b * 3 + 2] - pos[a * 3 + 2];
        const vx = pos[c * 3] - pos[a * 3], vy = pos[c * 3 + 1] - pos[a * 3 + 1], vz = pos[c * 3 + 2] - pos[a * 3 + 2];
        let nx = uy * vz - uz * vy, ny = uz * vx - ux * vz, nz = ux * vy - uy * vx;
        const n = Math.hypot(nx, ny, nz) || 1;
        nx /= n; ny /= n; nz /= n;
        // Either winding: the side facing us is the one lit.
        if (nx < 0) { nx = -nx; ny = -ny; nz = -nz; }
        const lit = Math.max(0, (nx * L[0] + ny * L[1] + nz * L[2]) / ln);
        const depth = (pos[a * 3] + pos[b * 3] + pos[c * 3]) / 3;
        tris.push([depth, a, b, c, 0.18 + 0.82 * lit]);
      }
      // Far to near, so the nearer surface is painted last.
      tris.sort((p, q) => p[0] - q[0]);
      const cv = document.createElement('canvas');
      cv.width = RW; cv.height = RH;
      const g = cv.getContext('2d');
      g.lineJoin = 'round';
      g.lineWidth = 0.7;
      for (const [, a, b, c, v] of tris) {
        const s = Math.round(v * 255);
        g.fillStyle = g.strokeStyle = `rgb(${s},${s},${s})`;
        g.beginPath();
        g.moveTo(sx(a), sy(a)); g.lineTo(sx(b), sy(b)); g.lineTo(sx(c), sy(c));
        g.closePath();
        g.fill(); g.stroke();
      }
      this.raster = g.getImageData(0, 0, RW, RH);
      this.cache = new Map();
    }

    /** His lines, as a scope draws a model (Field Unit): the outline where
     *  the surface turns away from us, the creases on the side facing us,
     *  and the open edges of his parts -- not every triangle, which at
     *  13,000 fill in solid. Worked out once, as unit coordinates (x, y as
     *  fractions of his height). */
    lines() {
      if (this._lines) return this._lines;
      const pos = this._pos, idx = this._idx, { y1, z1, span } = this._frame;
      const N = pos.length / 3, F = idx.length / 3;
      const nrm = new Float32Array(F * 3);
      let vol = 0;
      for (let f = 0; f < F; f++) {
        const a = idx[f * 3] * 3, b = idx[f * 3 + 1] * 3, c = idx[f * 3 + 2] * 3;
        const ux = pos[b] - pos[a], uy = pos[b + 1] - pos[a + 1], uz = pos[b + 2] - pos[a + 2];
        const vx = pos[c] - pos[a], vy = pos[c + 1] - pos[a + 1], vz = pos[c + 2] - pos[a + 2];
        const nx = uy * vz - uz * vy, ny = uz * vx - ux * vz, nz = ux * vy - uy * vx;
        const n = Math.hypot(nx, ny, nz) || 1;
        nrm[f * 3] = nx / n; nrm[f * 3 + 1] = ny / n; nrm[f * 3 + 2] = nz / n;
        vol += pos[a] * nx + pos[a + 1] * ny + pos[a + 2] * nz;
      }
      // Which way is out: the mesh's signed volume says how it is wound, so
      // "facing us" (toward +X, where the viewer stands) is not guessed.
      const out = vol >= 0 ? 1 : -1;
      const faces = new Map();
      for (let f = 0; f < F; f++) {
        for (let e = 0; e < 3; e++) {
          const p = idx[f * 3 + e], q = idx[f * 3 + (e + 1) % 3];
          const k = p < q ? p * N + q : q * N + p;
          const had = faces.get(k);
          if (had) had.push(f); else faces.set(k, [f]);
        }
      }
      const crease = Math.cos(40 * Math.PI / 180);
      const facing = (f) => nrm[f * 3] * out > 0;
      const seg = [];
      for (const [k, fs] of faces) {
        let draw;
        if (fs.length !== 2) draw = facing(fs[0]);
        else {
          const f1 = fs[0], f2 = fs[1], a = facing(f1), b = facing(f2);
          const dot = nrm[f1 * 3] * nrm[f2 * 3] + nrm[f1 * 3 + 1] * nrm[f2 * 3 + 1] + nrm[f1 * 3 + 2] * nrm[f2 * 3 + 2];
          draw = a !== b || (a && dot < crease);
        }
        if (!draw) continue;
        const p = Math.floor(k / N), q = k % N;
        seg.push((z1 - pos[p * 3 + 2]) / span, (y1 - pos[p * 3 + 1]) / span,
                 (z1 - pos[q * 3 + 2]) / span, (y1 - pos[q * 3 + 1]) / span);
      }
      this._lines = new Float32Array(seg);
      return this._lines;
    }

    /** The wire print, `h` CSS px tall: lines in `ink` at `alpha`, glowing
     *  `glow` CSS px as the scope's own traces do. {canvas, w, h, url()}. */
    wire(h, ink, glow, alpha) {
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      const key = 'w' + Math.round(h * 2) + '|' + ink + '|' + glow + '|' + alpha + '|' + dpr;
      const hit = this.cache.get(key);
      if (hit) return hit;
      const H = Math.max(4, Math.round(h * dpr)), W = Math.max(2, Math.round(H * this.aspect));
      const cv = document.createElement('canvas');
      cv.width = W; cv.height = H;
      const g = cv.getContext('2d');
      const L = this.lines();
      g.globalAlpha = alpha === undefined ? 1 : alpha;
      g.strokeStyle = ink;
      g.lineCap = 'round';
      g.lineWidth = Math.max(0.6, Math.min(1.2, h / 240)) * dpr;
      if (glow) { g.shadowColor = ink; g.shadowBlur = glow * dpr; }
      g.beginPath();
      for (let i = 0; i < L.length; i += 4) {
        g.moveTo(L[i] * H, L[i + 1] * H);
        g.lineTo(L[i + 2] * H, L[i + 3] * H);
      }
      g.stroke();
      let url = '';
      const res = { canvas: cv, w: W / dpr, h: H / dpr, url: () => url || (url = cv.toDataURL()) };
      if (this.cache.size > 24) this.cache.delete(this.cache.keys().next().value);
      this.cache.set(key, res);
      return res;
    }

    /** The print, `h` CSS px tall, in `ink`: {canvas, w, h, url()}. On a
     *  dark ground the lit parts print, on a light one the shadows. */
    image(h, ink, dark) {
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      const key = Math.round(h * 2) + '|' + ink + '|' + (dark ? 1 : 0) + '|' + dpr;
      const hit = this.cache.get(key);
      if (hit) return hit;
      const H = Math.max(4, Math.round(h * dpr)), W = Math.max(2, Math.round(H * this.aspect));
      const cv = document.createElement('canvas');
      cv.width = W; cv.height = H;
      const g = cv.getContext('2d');
      g.fillStyle = ink;
      const R = this.raster, RW = R.width, RH = R.height, px = R.data;
      // The dots stay a print's size as he shrinks, until too few would be
      // left to make him out.
      const pitch = Math.max(1.4, Math.min(3.4, h / 38)) * dpr;
      for (let row = 0, y = pitch / 2; y < H; y += pitch * 0.866, row++) {
        for (let x = (row % 2 ? pitch : pitch / 2); x < W; x += pitch) {
          const i = (Math.min(RH - 1, Math.floor(y / H * RH)) * RW + Math.min(RW - 1, Math.floor(x / W * RW))) * 4;
          if (px[i + 3] < 128) continue;
          const v = px[i] / 255, tone = dark ? v : 1 - v;
          g.beginPath();
          g.arc(x, y, pitch * 0.5 * (0.3 + 0.7 * tone), 0, TAU);
          g.fill();
        }
      }
      let url = '';
      const out = { canvas: cv, w: W / dpr, h: H / dpr, url: () => url || (url = cv.toDataURL()) };
      if (this.cache.size > 24) this.cache.delete(this.cache.keys().next().value);
      this.cache.set(key, out);
      return out;
    }
  }

  window.AcidFx = { HeroDress, Printer, skeleton, Figure };
})();
