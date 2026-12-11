/* The model view: the open weapon drawn live from its game model.

   codlab/games/iw5/weaponart.py extracts and reduces the model; this file only
   draws what it is handed, in plain WebGL 1 with no library, in one of two
   looks:

   scope     (Field Unit) -- traced by an electron beam on an oscilloscope.
     1. Fade the last frame's glow a little (phosphor persistence), into the
        other half of a ping-pong pair.
     2. Lay the triangles into the depth buffer only, so lines behind the gun
        can be told from lines on it.
     3. Draw the edges as beams. Each edge carries the normals of its two
        faces; the vertex shader keeps it only if it is the outline from this
        angle (one face toward the eye, one away) or a sharp fold. The outline
        is recomputed every frame, which is what lets a low-poly model sway and
        still read as a clean line drawing. Occluded lines are drawn too,
        faint, like a scope's ghost trace.
     4. Colour the result in the page's phosphor over a graticule.
     A mount can be put in focus (setFocus): the layer an edit lands in traces
     bright, the other mounts stay lit and the gun drops to ghost trace,
     fading between.

   In both, akimbo (setTwin) draws the gun and its mounts a second time, set
   back behind the first and given less light.

   halftone  (Acid) -- printed as a dot screen, in two misregistered inks.
     1. Shade the model into an offscreen buffer: smooth normals within a
        crease angle, a key light, a rim and a highlight.
     2. Darken the outline and the folds into that shading, so part
        boundaries print as lines of small dots.
     3. Once per model, read the shading back and take its 5th and 98th
        percentiles, so every gun uses the whole range of dot sizes.
     4. Print it: a hex grid of dots whose area follows the light, in the ink
        colour over a second, offset impression in the ghost colour, on a
        transparent canvas so the page shows through.

   Both sway a few degrees on their own, can be dragged, stop drawing when off
   screen or when the tab is hidden, and hold still under
   prefers-reduced-motion. An optional onFrame callback receives the weapon's
   tags projected to CSS pixels each frame, so a page can pin labels to them. */
(function () {
  'use strict';

  const LINE_VS = `
attribute vec3 aA; attribute vec3 aB; attribute vec3 aN1; attribute vec3 aN2; attribute vec2 aCorner;
uniform mat4 uModel; uniform mat4 uViewProj; uniform vec3 uCam; uniform vec2 uRes;
uniform float uHalf; uniform float uCrease; uniform float uBias;
varying float vSide; varying float vSil; varying float vAcross; varying float vAlong; varying float vLen;
void main() {
  vec4 wa = uModel * vec4(aA, 1.0);
  vec4 wb = uModel * vec4(aB, 1.0);
  vec3 v = normalize(uCam - 0.5 * (wa.xyz + wb.xyz));
  vec3 n1 = normalize((uModel * vec4(aN1, 0.0)).xyz);
  vec3 n2 = normalize((uModel * vec4(aN2, 0.0)).xyz);
  float d1 = dot(n1, v), d2 = dot(n2, v);
  float sil = step(d1 * d2, 0.0);
  float crease = step(dot(n1, n2), uCrease);
  vec4 ca = uViewProj * wa;
  vec4 cb = uViewProj * wb;
  vec2 d = (cb.xy / cb.w - ca.xy / ca.w) * uRes;
  float l = length(d);
  vec2 dir = l > 0.0001 ? d / l : vec2(1.0, 0.0);
  vec2 nrm = vec2(-dir.y, dir.x);
  vec4 c = mix(ca, cb, aCorner.x);
  vec2 off = (nrm * aCorner.y + dir * (aCorner.x * 2.0 - 1.0) * 0.6) * uHalf * 2.0 / uRes;
  c.xy += off * c.w;
  c.z -= uBias * c.w;
  gl_Position = max(sil, crease) > 0.5 ? c : vec4(2.0, 2.0, 2.0, 1.0);
  vSide = aCorner.y;
  vSil = sil;
  // Pixels across the edge, and along it from its first end (d is in
  // half-pixels), for a beam that rounds off past its ends rather than running
  // on to the strip's. In pixels here: a uniform shared with the fragment
  // shader must match its precision there, which WebGL 1 cannot promise.
  vAcross = aCorner.y * uHalf;
  vLen = 0.5 * l;
  vAlong = mix(-0.6 * uHalf, vLen + 0.6 * uHalf, aCorner.x);
}`;
  // The beam: a sharp core and a narrow halo, by distance from the edge as a
  // capsule so it rounds off past the ends. uCore and uHalo are widths in
  // pixels; the strip (uHalf) is wide enough for the halo to die out. The
  // glow is not drawn here: see BLUR_FS.
  const BEAM_FS = `
precision mediump float;
varying float vSil; varying float vAcross; varying float vAlong; varying float vLen;
uniform float uGain; uniform float uCore; uniform float uHalo; uniform float uHaloGain;
void main() {
  float past = max(0.0, max(-vAlong, vAlong - vLen));
  float d2 = vAcross * vAcross + past * past;
  float line = exp(-d2 / (uCore * uCore)) + exp(-d2 / (uHalo * uHalo)) * uHaloGain;
  float i = line * uGain * (0.72 + 0.28 * vSil);
  gl_FragColor = vec4(i, i, i, 1.0);
}`;
  // Contours for the halftone: coverage only, blended so it darkens the shading.
  const INKLINE_FS = `
precision mediump float;
varying float vSide; varying float vSil;
uniform float uGain;
void main() { float a = exp(-vSide * vSide * 4.0) * uGain * (0.6 + 0.4 * vSil); gl_FragColor = vec4(a); }`;
  const DEPTH_VS = `
attribute vec3 aPos; uniform mat4 uModel; uniform mat4 uViewProj;
void main() { gl_Position = uViewProj * uModel * vec4(aPos, 1.0); }`;
  const DEPTH_FS = `precision mediump float; void main() { gl_FragColor = vec4(0.0); }`;
  const SHADE_VS = `
attribute vec3 aPos; attribute vec3 aNrm; uniform mat4 uModel; uniform mat4 uViewProj;
varying vec3 vN; varying vec3 vW;
void main() {
  vec4 w = uModel * vec4(aPos, 1.0);
  vW = w.xyz;
  vN = (uModel * vec4(aNrm, 0.0)).xyz;
  gl_Position = uViewProj * w;
}`;
  const SHADE_FS = `
precision mediump float;
varying vec3 vN; varying vec3 vW; uniform vec3 uCam; uniform float uDim;
void main() {
  vec3 n = normalize(vN);
  vec3 v = normalize(uCam - vW);
  if (dot(n, v) < 0.0) n = -n;
  vec3 L = normalize(vec3(-0.45, 0.8, 0.4));
  float wrap = max(0.0, (dot(n, L) + 0.35) / 1.35);
  float spec = pow(max(0.0, dot(n, normalize(L + v))), 28.0);
  float rim = pow(1.0 - max(0.0, dot(n, v)), 2.2) * 0.5;
  float s = 0.08 + 0.6 * wrap + 0.4 * spec + rim;
  gl_FragColor = vec4(s * uDim / 1.6, 0.0, 0.0, 1.0);
}`;
  const QUAD_VS = `
attribute vec2 aXY; varying vec2 vUV;
void main() { vUV = aXY * 0.5 + 0.5; gl_Position = vec4(aXY, 0.0, 1.0); }`;
  const FADE_FS = `
precision mediump float; varying vec2 vUV; uniform sampler2D uPrev; uniform float uDecay;
void main() { vec3 c = texture2D(uPrev, vUV).rgb * uDecay - 0.006; gl_FragColor = vec4(max(c, 0.0), 1.0); }`;
  // The glow, as a bloom: the finished line image blurred at half size, one
  // direction a pass, and added back over it (SHOW_FS). Drawn around each edge
  // instead, the glow was stored 8-bit and trimmed by the fade every frame, so
  // it stopped at an edge of its own and read as a ghost outline. Thirteen
  // taps; uK shapes the Gaussian over them: 1/8 when they are half a sigma
  // apart (three sigmas either way), 1/18 at a third (two, for the wide one).
  const BLUR_FS = `
precision mediump float; varying vec2 vUV;
uniform sampler2D uSrc; uniform vec2 uStep; uniform float uK;
void main() {
  float s = 0.0, n = 0.0;
  for (int k = -6; k <= 6; k++) {
    float w = exp(-float(k * k) * uK);
    s += texture2D(uSrc, vUV + uStep * float(k)).r * w;
    n += w;
  }
  gl_FragColor = vec4(vec3(s / n), 1.0);
}`;
  const SHOW_FS = `
precision mediump float; varying vec2 vUV;
uniform sampler2D uGlow; uniform vec3 uInk; uniform vec3 uBg; uniform vec3 uGrid; uniform vec2 uRes; uniform float uCell;
uniform sampler2D uBloomTex; uniform float uBloom; uniform float uBloomK;
uniform sampler2D uWideTex; uniform float uWide; uniform float uWideK; uniform float uHot;
void main() {
  float i = texture2D(uGlow, vUV).r;
  vec2 p = vUV * uRes;
  vec2 cell = mod(p - 0.5 * uRes + 0.5 * uCell, uCell);
  float g = (step(cell.x, 1.0) + step(cell.y, 1.0));
  vec2 mid = abs(p - 0.5 * uRes);
  float axis = step(mid.x, 0.75) + step(mid.y, 0.75);
  vec2 tick = mod(p - 0.5 * uRes, uCell * 0.2);
  float ticks = (step(tick.x, 1.0) * step(mid.y, 3.0) + step(tick.y, 1.0) * step(mid.x, 3.0));
  vec3 col = uBg + uGrid * clamp(g * 0.55 + axis * 0.5 + ticks * 0.6, 0.0, 1.0);
  float glow = 1.0 - exp(-i * 1.7);
  col = mix(col, uInk, glow);
  // A lit line's core runs white-hot, as the wave concept's carrier line does,
  // with the green in its glow: a tight pale bloom and a wide green haze.
  // Ghost lines behind the gun and ghosted parts never persist this bright
  // (about 0.7 at most), so they stay green.
  vec3 hot = vec3(0.94, 1.0, 0.84);
  col = mix(col, hot, uHot * smoothstep(0.75, 1.0, i));
  col += mix(uInk, hot, 0.3) * uBloom * (1.0 - exp(-texture2D(uBloomTex, vUV).r * uBloomK));
  col += uInk * uWide * (1.0 - exp(-texture2D(uWideTex, vUV).r * uWideK));
  float r = length((vUV - 0.5) * vec2(1.0, uRes.y / uRes.x) * 1.8);
  col *= 1.0 - 0.35 * smoothstep(0.55, 1.1, r);
  gl_FragColor = vec4(col, 1.0);
}`;
  // The dot screen. Nine neighbouring dot centres are tested per pixel, each
  // sized by the shading under its own centre, so dots never tear at a cell
  // edge. Premultiplied alpha: the canvas is transparent where no dot lands.
  const DOTS_FS = `
#ifdef GL_FRAGMENT_PRECISION_HIGH
precision highp float;
#else
precision mediump float;
#endif
varying vec2 vUV;
uniform sampler2D uShade; uniform vec2 uRes; uniform float uPitch; uniform vec2 uLevels;
uniform vec3 uInk; uniform vec3 uGhost; uniform vec2 uGhostOff;
// A weapon switch prints one ink at a time, the second out of register at
// first (uInkOff), and makes the dots of a coarse screen breathe: uAlpha is
// (ink, ghost), uBreath (amount, phase, 1 / device pixel ratio).
uniform vec2 uInkOff; uniform vec2 uAlpha; uniform vec3 uBreath;
float inkAt(vec2 c) {
  vec4 s = texture2D(uShade, c / uRes);
  if (s.a < 0.5) return 0.0;
  float t = clamp((s.r - uLevels.x) / max(0.0001, uLevels.y - uLevels.x), 0.0, 1.0);
  return 0.1 + 0.9 * pow(t, 1.35);
}
float cover(vec2 p) {
  float h = uPitch * 0.8660254;
  float row = floor(p.y / h);
  float rmax = uPitch * 0.62;
  float cov = 0.0;
  for (int dr = -1; dr <= 1; dr++) {
    float r = row + float(dr);
    float y = (r + 0.5) * h;
    float off = mod(r, 2.0) * 0.5 * uPitch;
    float cx = (floor((p.x - off) / uPitch) + 0.5) * uPitch + off;
    for (int dc = -1; dc <= 1; dc++) {
      vec2 c = vec2(cx + float(dc) * uPitch, y);
      float v = inkAt(c);
      float rad = rmax * sqrt(v);
      if (uBreath.x > 0.0) rad *= 1.0 + uBreath.x * sin(uBreath.y + (c.x * 0.013 + c.y * 0.021) * uBreath.z);
      cov = max(cov, clamp(rad - length(p - c) + 0.5, 0.0, 1.0) * step(0.001, v));
    }
  }
  return cov;
}
void main() {
  vec2 p = vUV * uRes;
  float ci = cover(p - uInkOff) * uAlpha.x;
  float cg = cover(p - uGhostOff) * 0.85 * uAlpha.y * (1.0 - ci);
  gl_FragColor = vec4(uInk * ci + uGhost * cg, ci + cg);
}`;
  // A weapon switch draws into the phosphor like everything else, so it gets
  // the persistence, the blooms and the white-hot cores for nothing: the old
  // picture as it was (SNAP_FS on a full quad), the waves as ribbons, and the
  // sparks and the net as points and lines, all in pixels from the top left.
  const SNAP_FS = `
precision mediump float; varying vec2 vUV; uniform sampler2D uTex; uniform float uGain;
void main() { gl_FragColor = vec4(texture2D(uTex, vUV).rgb * uGain, 1.0); }`;
  const RIBBON_VS = `
attribute vec2 aPos; attribute float aSide; attribute float aGain; uniform vec2 uRes;
varying float vSide; varying float vGain;
void main() {
  vSide = aSide; vGain = aGain;
  vec2 p = aPos / uRes * 2.0 - 1.0;
  gl_Position = vec4(p.x, -p.y, 0.0, 1.0);
}`;
  const RIBBON_FS = `
precision mediump float; varying float vSide; varying float vGain;
void main() { float i = exp(-vSide * vSide * 2.5) * vGain; gl_FragColor = vec4(i, i, i, 1.0); }`;
  const SPARK_VS = `
attribute vec2 aPos; attribute float aSize; attribute float aGain; uniform vec2 uRes;
varying float vGain;
void main() {
  vGain = aGain;
  vec2 p = aPos / uRes * 2.0 - 1.0;
  gl_Position = vec4(p.x, -p.y, 0.0, 1.0);
  gl_PointSize = aSize;
}`;
  const SPARK_FS = `
precision mediump float; varying float vGain; uniform float uPoint;
void main() {
  vec2 d = gl_PointCoord - 0.5;
  float i = (uPoint > 0.5 ? exp(-dot(d, d) * 18.0) : 1.0) * vGain;
  gl_FragColor = vec4(i, i, i, 1.0);
}`;

  const rad = (d) => d * Math.PI / 180;

  // A scope with a mount in focus: that mount's beam gain, and the gun's.
  const FOCUS_LIT = 1.15;
  const FOCUS_GHOST = 0.14;
  // Akimbo (setTwin): where the second gun sits, as shares of the first one's
  // own length, height and depth -- along the barrel, up, and behind it -- and
  // how much of the first one's light it gets, so it reads as the one further
  // away: its beam's gain on the scope, its shading in the halftone.
  const TWIN = { along: 0.27, up: 0.33, back: 1.5, gain: 0.5, dim: 0.55 };
  // The beam: the line's core and narrow halo in CSS pixels (as drawn before
  // any glow was asked for), and its bloom: the blur's sigma in CSS pixels,
  // how hard the blurred light is pushed (bloomK: a lone line's blur is faint,
  // a crowded patch's is not, and 1 - exp(-b * k) lifts the one and caps the
  // other), and how bright a full bloom shows as a share of the ink.
  // hot is how white a lit line's core runs (0 keeps it ink), and the wide
  // bloom is a second, broader blur of the tight one, laid on in the ink.
  const BEAM = { core: 0.7, halo: 1.4, haloGain: 0.28, hot: 0.85,
                 sigma: 2.5, bloomK: 4, bloom: 0.45, wideSigma: 10, wideK: 6, wide: 0.3 };

  // Weapon switch transition (scope only): burst into gather. In
  // seconds from the moment the page asks (beginSwitch): the waves come up
  // (IN); at BURST the gun flashes and is sparks at once; they hang (HOVER),
  // and from then over SPREAD, nearest the line first, FALL into the waves
  // and ride them; from RISE0 (later if the new gun is still loading) over
  // RISE they CLIMB onto the new gun in no order, which comes on with a
  // flash once most have landed; DOWN after RISE0 the waves go down over OUT.
  // N sparks; WAVES as the board's Tweaks were left (12, 0.35, 0.35).
  const SW = { N: 1100, IN: 0.4, BURST: 0.3, FLASH: 0.15, HOVER: 0.15, SPREAD: 0.4, FALL: 0.35,
               RISE0: 1.3, RISE: 0.6, CLIMB: 0.45, LAND: 0.3, DOWN: 0.85, OUT: 0.55 };
  const WAVES = { K: 12, calm: 0.35, inten: 0.35 };

  // A weapon switch (halftone), from the Acid canvas's "Switching weapons"
  // board, in seconds from the moment the page asks (beginSwitch): over
  // COARSE the old print's screen opens up to COARSE_PX a dot, and its dots
  // breathe while the next gun loads; then a squeegee lays the new gun's red
  // left to right (PASS), its lime right to left (PASS) landing LAND off
  // register, and the lime jolts into register over REG. The blade parks
  // PARK px left of the drawing, and comes in from there once IN has passed.
  const PR = { COARSE: 0.7, COARSE_PX: 28, BREATH: 0.11, BREATH_T: 1.6, PASS: 0.55, REG: 0.34,
               EXIT: 0.3, PARK: 24, IN: 0.25, LAND: [4, 3] };
  const easeOut = (q) => { q = Math.max(0, Math.min(1, q)); return 1 - Math.pow(1 - q, 3); };
  const easeIO = (q) => { q = Math.max(0, Math.min(1, q)); return q < 0.5 ? 4 * q * q * q : 1 - Math.pow(-2 * q + 2, 3) / 2; };

  const hash = (n) => { const x = Math.sin(n * 12.9898 + 78.233) * 43758.5453; return x - Math.floor(x); };
  const ease = (q) => { q = Math.max(0, Math.min(1, q)); return q * q * (3 - 2 * q); };

  // Each wave: three sines across the screen at their own speeds, under an
  // envelope that drifts along the line; the haze, two slow wide ones.
  const WAVE_SET = Array.from({ length: WAVES.K }, (_, k) => {
    const h = (i) => hash(k * 131 + i * 17 + 3);
    return {
      comps: [0, 1, 2].map((i) => ({ c: 1.5 + 9 * h(i), w: (h(i + 3) - 0.5) * 3.4, p: h(i + 6) * 6.283, b: 1 / (1 + i) })),
      amp: 0.3 + 0.7 * h(9), drift: 0.05 + 0.1 * h(10), off: h(11) * 6.283, width: 0.1 + 0.22 * h(12),
      bright: h(13) < 0.4, alpha: 0.3 + 0.5 * h(14), lw: 0.9 + 0.7 * h(15),
    };
  });
  const HAZE_SET = Array.from({ length: 5 }, (_, k) => {
    const h = (i) => hash(k * 71 + i * 29 + 11);
    return { comps: [0, 1].map((i) => ({ c: 0.6 + 2.2 * h(i), w: (h(i + 2) - 0.5) * 1.2, p: h(i + 4) * 6.283, b: 1 })),
             amp: 0.6 + 0.8 * h(7), lw: 18 + 34 * h(8), alpha: 0.05 + 0.04 * h(9) };
  });
  const taper = (u) => Math.exp(-Math.pow((u - 0.5) / 0.46, 4));

  /** How much the peaks rolling through lift the waves at u (0-1 across). */
  function burstAt(bursts, u, t) {
    let m = 1;
    for (const b of bursts) {
      const e = t - b.t0;
      if (e < 0) continue;
      const life = e < 0.15 ? e / 0.15 : Math.exp(-(e - 0.15) / 0.45);
      m += b.a * life * Math.exp(-Math.pow((u - b.x) / b.w, 2));
    }
    return m;
  }

  /** A wave's height at u, t seconds in, A tall. */
  function waveY(wv, u, t, A, withEnv, bursts) {
    let s = 0, n = 0;
    for (const c of wv.comps) { s += c.b * Math.sin(u * c.c * 6.283 + c.p + c.w * t); n += c.b; }
    const env = withEnv ? 0.22 + Math.exp(-Math.pow((u - (0.5 + 0.3 * Math.sin(t * wv.drift + wv.off))) / wv.width, 2)) : 1;
    return A * wv.amp * taper(u) * env * burstAt(bursts, u, t) * s / n;
  }

  function hexRgb(s, fallback) {
    const m = /#?([0-9a-f]{6})/i.exec(String(s || '').trim());
    const h = m ? m[1] : fallback;
    return [parseInt(h.slice(0, 2), 16) / 255, parseInt(h.slice(2, 4), 16) / 255, parseInt(h.slice(4, 6), 16) / 255];
  }

  function b64(s, Type) {
    const bin = atob(s);
    const u8 = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) u8[i] = bin.charCodeAt(i);
    return new Type(u8.buffer);
  }

  // 4x4 matrices, column-major as WebGL wants them.
  const M4 = {
    mul(a, b) {
      const o = new Array(16);
      for (let c = 0; c < 4; c++) for (let r = 0; r < 4; r++) {
        let s = 0;
        for (let k = 0; k < 4; k++) s += a[k * 4 + r] * b[c * 4 + k];
        o[c * 4 + r] = s;
      }
      return o;
    },
    apply(m, p) {
      return [0, 1, 2, 3].map((r) => m[r] * p[0] + m[4 + r] * p[1] + m[8 + r] * p[2] + m[12 + r] * (p.length > 3 ? p[3] : 1));
    },
    rotX(t) { const c = Math.cos(t), s = Math.sin(t); return [1, 0, 0, 0, 0, c, s, 0, 0, -s, c, 0, 0, 0, 0, 1]; },
    rotY(t) { const c = Math.cos(t), s = Math.sin(t); return [c, 0, -s, 0, 0, 1, 0, 0, s, 0, c, 0, 0, 0, 0, 1]; },
    rotZ(t) { const c = Math.cos(t), s = Math.sin(t); return [c, s, 0, 0, -s, c, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]; },
    trans(x, y, z) { return [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, x, y, z, 1]; },
    // Row-major 3x3 (the server's basis) into a column-major 4x4.
    fromBasis(b) { return [b[0], b[3], b[6], 0, b[1], b[4], b[7], 0, b[2], b[5], b[8], 0, 0, 0, 0, 1]; },
    // Row-major 3x4 (a tag mount) into a column-major 4x4.
    fromMount(m) { return [m[0], m[4], m[8], 0, m[1], m[5], m[9], 0, m[2], m[6], m[10], 0, m[3], m[7], m[11], 1]; },
    perspective(fovy, aspect, near, far) {
      const f = 1 / Math.tan(fovy / 2), nf = 1 / (near - far);
      return [f / aspect, 0, 0, 0, 0, f, 0, 0, 0, 0, (far + near) * nf, -1, 0, 0, 2 * far * near * nf, 0];
    },
  };

  class ModelScope {
    /**
     * @param {HTMLCanvasElement} canvas
     * @param {{mode?: 'scope'|'halftone', onFrame?: Function, pitch?: number, maxFps?: number,
     *          pace?: {add: Function, drop: Function}}} [opts]
     */
    constructor(canvas, opts) {
      const o = opts || {};
      this.canvas = canvas;
      this.mode = o.mode === 'halftone' ? 'halftone' : 'scope';
      this.onFrame = o.onFrame || null;
      this.pitch = o.pitch || 3.6;
      // The most pictures a second it draws, none if unset. A frame is asked
      // for at the screen's rate, and a 240 Hz screen would otherwise pay for
      // four pictures of a slow sway where one does.
      this.minGap = o.maxFps ? 1000 / o.maxFps : 0;
      // A clock the page shares (add(fn, hz), drop(fn)): drawn on its frames,
      // this picture lands on the same ones as the page's other motion
      // instead of adding its own.
      this.pace = o.pace || null;
      this._paced = (now) => {
        if (!this.ok || !this.visible || document.hidden) { this.pace.drop(this._paced); return; }
        // Park continuous sway when unfocused (after phosphor warm-up / active transitions).
        const warming = this.mode === 'scope' ? (this.warmFrames || 0) < 15 : (this.warmFrames || 0) < 2;
        if (!document.hasFocus() && !warming && !this.sw && !this.pr && !this.drag) {
          this.pace.drop(this._paced);
          return;
        }
        if (!this.raf) this._frame(now);
      };
      const halftone = this.mode === 'halftone';
      const gl = canvas.getContext('webgl', {
        antialias: false, alpha: halftone, premultipliedAlpha: true, preserveDrawingBuffer: false,
      });
      this.ok = !!gl;
      if (!gl) return;
      this.gl = gl;
      this.depth = this._program(DEPTH_VS, DEPTH_FS);
      if (halftone) {
        this.shade = this._program(SHADE_VS, SHADE_FS);
        this.inkline = this._program(LINE_VS, INKLINE_FS);
        this.dots = this._program(QUAD_VS, DOTS_FS);
      } else {
        this.line = this._program(LINE_VS, BEAM_FS);
        this.fade = this._program(QUAD_VS, FADE_FS);
        this.show = this._program(QUAD_VS, SHOW_FS);
        this.blur = this._program(QUAD_VS, BLUR_FS);
        this.snap = this._program(QUAD_VS, SNAP_FS);
        this.ribbon = this._program(RIBBON_VS, RIBBON_FS);
        this.spark = this._program(SPARK_VS, SPARK_FS);
        this.swBuf = gl.createBuffer();
      }
      this.quad = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, this.quad);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, -1, 1, 1, -1, 1, 1]), gl.STATIC_DRAW);
      this.parts = [];          // [{name, token, lines, count, tris, nrms, triCount, mount, gain}]
      this.focus = null;        // scope: the mount token traced bright, null for all
      this.twin = false;        // akimbo: the gun drawn twice, the second behind the first
      this.twinT = 0;           // how far out the second has slid, 0 to 1
      this.model = null;        // {B, basis, tags, box}
      this.fbo = [];
      this.half = [];           // scope: the blooms' three half-size targets
      this.levels = null;       // halftone: [lo, hi] of the shading, measured per model
      this.measure = 0;         // frames until the next measurement, 0 = none due
      this.drag = null;
      this.off = { yaw: 0, pitch: 0 };
      this.swayT = 0;           // the sway's clock, which stands still through a switch
      this.sw = null;           // scope: a weapon switch under way (beginSwitch)
      this.pr = null;           // halftone: a weapon switch under way, printed (_printBegin)
      this.modelGain = 1;       // the model's beam, dimmed and flashed by a switch
      this.last = 0;
      this.visible = true;
      this.still = !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
      this._frame = this._frame.bind(this);
      this._wire();
      this.readColours();
    }

    // -- building ----------------------------------------------------------------

    _program(vs, fs) {
      const gl = this.gl;
      const sh = (type, src) => {
        const s = gl.createShader(type);
        gl.shaderSource(s, src);
        gl.compileShader(s);
        if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error('model view shader: ' + gl.getShaderInfoLog(s));
        return s;
      };
      const p = gl.createProgram();
      const vsh = sh(gl.VERTEX_SHADER, vs);
      const fsh = sh(gl.FRAGMENT_SHADER, fs);
      gl.attachShader(p, vsh);
      gl.attachShader(p, fsh);
      gl.linkProgram(p);
      gl.deleteShader(vsh);
      gl.deleteShader(fsh);
      if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error('model view link: ' + gl.getProgramInfoLog(p));
      const u = {}, a = {};
      for (let i = 0; i < gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS); i++) {
        const n = gl.getActiveUniform(p, i).name;
        u[n] = gl.getUniformLocation(p, n);
      }
      for (let i = 0; i < gl.getProgramParameter(p, gl.ACTIVE_ATTRIBUTES); i++) {
        const n = gl.getActiveAttrib(p, i).name;
        a[n] = gl.getAttribLocation(p, n);
      }
      return { p, u, a };
    }

    /** One processed mesh (weaponart.process_model) into GPU buffers. */
    _upload(mesh) {
      const gl = this.gl;
      const pos = b64(mesh.pos, Float32Array);
      const Idx = mesh.idxType === 'u32' ? Uint32Array : Uint16Array;
      const idx = b64(mesh.idx, Idx);
      const edges = b64(mesh.edges, Idx);
      const en = b64(mesh.edgeNormals, Float32Array);
      // Triangles, flattened: WebGL 1 has no 32-bit indices without an extension.
      const tri = new Float32Array(idx.length * 3);
      for (let i = 0; i < idx.length; i++) {
        tri[i * 3] = pos[idx[i] * 3]; tri[i * 3 + 1] = pos[idx[i] * 3 + 1]; tri[i * 3 + 2] = pos[idx[i] * 3 + 2];
      }
      // Each edge as two triangles: A, B, both face normals, and which corner.
      const E = edges.length / 2, F = 14;
      const line = new Float32Array(E * 6 * F);
      const corners = [[0, -1], [1, -1], [0, 1], [0, 1], [1, -1], [1, 1]];
      let o = 0;
      for (let e = 0; e < E; e++) {
        const a = edges[e * 2] * 3, b = edges[e * 2 + 1] * 3;
        for (const [cx, cy] of corners) {
          line[o++] = pos[a]; line[o++] = pos[a + 1]; line[o++] = pos[a + 2];
          line[o++] = pos[b]; line[o++] = pos[b + 1]; line[o++] = pos[b + 2];
          for (let k = 0; k < 6; k++) line[o++] = en[e * 6 + k];
          line[o++] = cx; line[o++] = cy;
        }
      }
      const buf = (data) => {
        const b = gl.createBuffer();
        gl.bindBuffer(gl.ARRAY_BUFFER, b);
        gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
        return b;
      };
      const part = { tris: buf(tri), triCount: idx.length, lines: buf(line), count: E * 6, nrms: null };
      if (this.mode === 'halftone') part.nrms = buf(this._smoothNormals(pos, idx));
      return part;
    }

    /** Per-corner normals, averaged over the faces round a vertex that bend
     *  less than 40 degrees from this one: round things shade round, a fold
     *  stays a fold. */
    _smoothNormals(pos, idx) {
      const T = idx.length / 3;
      const fn = new Float32Array(T * 3);
      const around = new Map();
      for (let t = 0; t < T; t++) {
        const a = idx[t * 3] * 3, b = idx[t * 3 + 1] * 3, c = idx[t * 3 + 2] * 3;
        const ux = pos[b] - pos[a], uy = pos[b + 1] - pos[a + 1], uz = pos[b + 2] - pos[a + 2];
        const vx = pos[c] - pos[a], vy = pos[c + 1] - pos[a + 1], vz = pos[c + 2] - pos[a + 2];
        // Unnormalised: bigger faces weigh more.
        fn[t * 3] = uy * vz - uz * vy; fn[t * 3 + 1] = uz * vx - ux * vz; fn[t * 3 + 2] = ux * vy - uy * vx;
        for (let k = 0; k < 3; k++) {
          const v = idx[t * 3 + k];
          if (!around.has(v)) around.set(v, []);
          around.get(v).push(t);
        }
      }
      const unit = (x, y, z) => { const l = Math.hypot(x, y, z) || 1; return [x / l, y / l, z / l]; };
      const out = new Float32Array(idx.length * 3);
      const cos = Math.cos(rad(40));
      for (let t = 0; t < T; t++) {
        const n0 = unit(fn[t * 3], fn[t * 3 + 1], fn[t * 3 + 2]);
        for (let k = 0; k < 3; k++) {
          let x = 0, y = 0, z = 0;
          for (const g of around.get(idx[t * 3 + k])) {
            const n = unit(fn[g * 3], fn[g * 3 + 1], fn[g * 3 + 2]);
            if (n[0] * n0[0] + n[1] * n0[1] + n[2] * n0[2] < cos) continue;
            x += fn[g * 3]; y += fn[g * 3 + 1]; z += fn[g * 3 + 2];
          }
          const n = unit(x, y, z);
          out.set(n, (t * 3 + k) * 3);
        }
      }
      return out;
    }

    _drop(part) {
      if (!part) return;
      this.gl.deleteBuffer(part.tris);
      this.gl.deleteBuffer(part.lines);
      if (part.nrms) this.gl.deleteBuffer(part.nrms);
    }

    /** The weapon: a plan from /api/weaponart/<game>/weapon/<name>, or null to clear. */
    setModel(plan) {
      if (!this.ok) return;
      for (const p of this.parts) this._drop(p);
      this.parts = [];
      this.model = null;
      if (this.sw) {
        // Mid-switch: the next gun is sampled on the next frame and formed; with
        // none to form, the sparks fade and the waves go down.
        const e = (performance.now() - this.sw.t0) / 1000;
        if (plan && plan.mesh) Object.assign(this.sw, { needNew: true, toPts: null, rise0: Infinity, none: false });
        else Object.assign(this.sw, { none: true, noneE: e });
      }
      if (this.pr) {
        // Mid-print: the next gun is printed once it is measured; with none,
        // the coarse print of the old one fades.
        const e = (performance.now() - this.pr.t0) / 1000;
        if (plan && plan.mesh) Object.assign(this.pr, { readyE: e, none: false });
        else if (this.pr.T1 === null) Object.assign(this.pr, { none: true, noneE: e });
        else this.pr = null;
      }
      if (!plan || !plan.mesh) { this._kick(); return; }
      const mesh = plan.mesh;
      const B = plan.basis || [1, 0, 0, 0, 1, 0, 0, 0, 1];
      this.model = { B, basis: M4.fromBasis(B), tags: mesh.tags || {}, box: this._box(mesh.bounds, null, B), bounds: mesh.bounds };
      this.parts.push(Object.assign(this._upload(mesh), { name: mesh.name, token: null, mount: null, gain: 1 }));
      // A new weapon has its second gun out at once; only a change of akimbo slides.
      this.twinT = this.twin ? 1 : 0;
      this.box0 = this.model.box;
      this._reframe(true);
      this.levels = null;
      this.measure = 3;
      this.readColours();
      this._kick();
    }

    /** Attachments shown mounted: [{token, tag, mesh}], replacing any before. */
    setMounts(list) {
      if (!this.ok || !this.model) return;
      const keep = [this.parts[0]];
      for (const p of this.parts.slice(1)) this._drop(p);
      const box = this.model.box.map((v) => v.slice());
      for (const m of list || []) {
        const t = this.model.tags[m.tag];
        if (!t || !m.mesh) continue;
        keep.push(Object.assign(this._upload(m.mesh), { name: m.mesh.name, token: m.token || null, mount: M4.fromMount(t), gain: 1 }));
        const mb = this._box(m.mesh.bounds, t, this.model.B);
        for (let r = 0; r < 3; r++) { box[0][r] = Math.min(box[0][r], mb[0][r]); box[1][r] = Math.max(box[1][r], mb[1][r]); }
      }
      this.parts = keep;
      // A mount arrives at its own brightness; only the gun fades.
      const focused = this._focused();
      for (const p of keep.slice(1)) p.gain = this._gainFor(p, focused);
      this.box0 = box;
      this._reframe(false);
      // Mid-switch and not forming yet: sample the gun again, mounts and all.
      if (this.sw && this.sw.toPts && (performance.now() - this.sw.t0) / 1000 < this.sw.rise0) this.sw.needNew = true;
      this.measure = 3;
      this._kick();
    }

    /** Akimbo: the gun and its mounts drawn twice, the second behind the first.
     *  It slides out from behind it and back; a new weapon has it out at once
     *  (call this before setModel). */
    setTwin(on) {
      on = !!on;
      if (!this.ok || on === this.twin) return;
      this.twin = on;
      if (this.still) this.twinT = on ? 1 : 0;
      if (this.model) {
        this._reframe(false);
        if (this.sw && this.sw.toPts && (performance.now() - this.sw.t0) / 1000 < this.sw.rise0) this.sw.needNew = true;
        this.measure = 3;
      }
      this._kick();
    }

    /** The second gun's offset in the view basis, `t` of the way out. */
    _twinOff(t) {
      const [lo, hi] = this.model.box;
      return [TWIN.along * (hi[0] - lo[0]) * t, TWIN.up * (hi[1] - lo[1]) * t, -TWIN.back * (hi[2] - lo[2]) * t];
    }

    /** Aim at the gun and its mounts, and at the second gun too when there is one. */
    _reframe(now) {
      let box = this.box0;
      if (this.twin) {
        const o = this._twinOff(1);
        box = [box[0].map((v, r) => Math.min(v, v + o[r])), box[1].map((v, r) => Math.max(v, v + o[r]))];
      }
      this._frameTo(box, now);
    }

    /** The mount an edit lands in, by attachment token, or null for the whole
     *  weapon. Scope only; a token with nothing mounted focuses nothing. */
    setFocus(token) {
      this.focus = token || null;
      this._kick();
    }

    _focused() {
      return this.mode === 'scope' && !!this.focus && this.parts.some((p) => p.token === this.focus);
    }

    // Only the gun drops to ghost trace. Every mount stays lit: ghosting the
    // mounts that were not in focus darkened the first attachment the moment
    // a second one was added, since the edit then lands in the newer one.
    _gainFor(p, focused) {
      return !focused ? 1 : p.token === this.focus ? FOCUS_LIT : p.mount ? 1 : FOCUS_GHOST;
    }

    // -- the weapon switch --------------------------------------------------------

    /** The page is about to change the weapon: bring the waves up and burst
     *  the gun on screen into sparks now, and form the next one when setModel
     *  hands it over; until then the sparks ride the waves, which is also the
     *  wait while it loads. Scope only, and not under reduced motion. */
    beginSwitch() {
      this.warmFrames = 0;
      if (this.mode === 'halftone') return this._printBegin();
      if (!this.ok || this.mode !== 'scope' || this.still || !this.model || !this.fbo.length
          || !this.visible || document.hidden) return;
      const now = performance.now();
      if (this.sw) {
        // Another gun asked for mid-switch: before the forming, just wait for
        // that one instead; once forming, burst what has formed so far.
        if ((now - this.sw.t0) / 1000 < this.sw.rise0) {
          Object.assign(this.sw, { toPts: null, rise0: Infinity, needNew: false, none: false });
        } else if (this.sw.toPts) {
          this.sw = this._swNew(now - SW.BURST * 1000, this.sw.toPts, false);
        }
        return;
      }
      const pts = this._swSnapshot();
      if (!pts) return;
      this.sw = this._swNew(now, pts, true);
      this._kick();
    }

    /** The halftone's switch: the shading on screen now is kept, to be
     *  printed coarse until the next gun is in and measured, and then printed
     *  over, ink by ink. True when it began (or one under way takes this gun
     *  instead); false when there is nothing on screen to switch from, or no
     *  motion is wanted. */
    _printBegin() {
      if (!this.ok || this.still || !this.model || !this.fbo.length || !this.visible || document.hidden) return false;
      // Still waiting for the gun asked for before: wait for this one instead.
      if (this.pr && this.pr.T1 === null) { Object.assign(this.pr, { readyE: null, none: false }); return true; }
      const gl = this.gl, src = this.fbo[0];
      if (!this.prOld || this.prOld.w !== src.w || this.prOld.h !== src.h) {
        if (this.prOld) gl.deleteTexture(this.prOld.tex);
        const tex = gl.createTexture();
        gl.bindTexture(gl.TEXTURE_2D, tex);
        for (const [k, v] of [[gl.TEXTURE_MIN_FILTER, gl.NEAREST], [gl.TEXTURE_MAG_FILTER, gl.NEAREST],
                              [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, k, v);
        this.prOld = { tex, w: src.w, h: src.h };
      }
      gl.bindFramebuffer(gl.FRAMEBUFFER, src.fb);
      gl.bindTexture(gl.TEXTURE_2D, this.prOld.tex);
      gl.copyTexImage2D(gl.TEXTURE_2D, 0, gl.RGBA, 0, 0, src.w, src.h, 0);
      gl.bindFramebuffer(gl.FRAMEBUFFER, null);
      this.pr = { t0: performance.now(), oldLevels: (this.levels || [0.06, 0.62]).slice(), readyE: null, T1: null,
                  none: false, noneE: 0, blade: null, e: 0 };
      this._kick();
      return true;
    }

    _swNew(t0, fromPts, snap) {
      return { t0, fromPts, snap, toPts: null, rise0: Infinity, readyE: 0, needNew: false,
               none: false, noneE: 0, wt: 0, bursts: [] };
    }

    /** The picture on screen, kept (swOld) to be shown until the burst, and
     *  sampled for the sparks it becomes. */
    _swSnapshot() {
      const gl = this.gl;
      const last = this.flip ? this.fbo[1] : this.fbo[0];
      const { w, h } = last;
      gl.bindFramebuffer(gl.FRAMEBUFFER, last.fb);
      if (!this.swOld || this.swOld.w !== w || this.swOld.h !== h) {
        if (this.swOld) gl.deleteTexture(this.swOld.tex);
        const tex = gl.createTexture();
        gl.bindTexture(gl.TEXTURE_2D, tex);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
        this.swOld = { tex, w, h };
      }
      gl.bindTexture(gl.TEXTURE_2D, this.swOld.tex);
      gl.copyTexImage2D(gl.TEXTURE_2D, 0, gl.RGBA, 0, 0, w, h, 0);
      const pts = this._swSample(w, h);
      gl.bindFramebuffer(gl.FRAMEBUFFER, null);
      return pts;
    }

    /** SW.N points on the bright lines of the bound target, in its pixels
     *  from the top left, in order along x: a spark leaving one gun lands near
     *  where it is needed on the next and mostly travels up and down. A fixed
     *  shuffle, so a switch looks the same every time. */
    _swSample(w, h) {
      const gl = this.gl;
      const px = new Uint8Array(w * h * 4);
      gl.readPixels(0, 0, w, h, gl.RGBA, gl.UNSIGNED_BYTE, px);
      const step = Math.max(1, Math.round(Math.min(w, h) / 340));
      const lit = [];
      for (let y = 0; y < h; y += step) {
        for (let x = 0; x < w; x += step) if (px[(y * w + x) * 4] > 170) lit.push(x, h - 1 - y);
      }
      const n = lit.length / 2;
      if (!n) return null;
      let s = 7;
      const rnd = () => (s = (s * 16807) % 2147483647) / 2147483647;
      const order = Array.from({ length: n }, (_, i) => i);
      for (let i = n - 1; i > 0; i--) { const j = Math.floor(rnd() * (i + 1)); [order[i], order[j]] = [order[j], order[i]]; }
      const out = [];
      for (let i = 0; i < SW.N; i++) { const k = order[i % n]; out.push({ x: lit[k * 2], y: lit[k * 2 + 1] }); }
      return out.sort((a, b) => a.x - b.x);
    }

    /** The new gun drawn once, alone and at full beam, into a scratch target,
     *  for the points its sparks land on. */
    _swSampleNew(pose, w, h, dpr) {
      const gl = this.gl;
      if (!this.scratch || this.scratch.w !== w || this.scratch.h !== h) {
        if (this.scratch) { gl.deleteFramebuffer(this.scratch.fb); gl.deleteTexture(this.scratch.tex); }
        this.scratch = this._target(w, h, true, gl.LINEAR);
      }
      gl.bindFramebuffer(gl.FRAMEBUFFER, this.scratch.fb);
      gl.viewport(0, 0, w, h);
      gl.clearColor(0, 0, 0, 1);
      gl.depthMask(true);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
      gl.enable(gl.DEPTH_TEST);
      gl.depthFunc(gl.LESS);
      this._depthPass(pose.vp, pose.draws);
      gl.depthMask(false);
      gl.enable(gl.BLEND);
      gl.blendFunc(gl.ONE, gl.ONE);
      const keep = this.modelGain;
      this.modelGain = 1;
      this._linePass(this.line, pose.vp, pose.cam, pose.draws, w, h, BEAM.halo * 3 * dpr, [[gl.LEQUAL, 1]],
                     { core: BEAM.core * dpr, halo: BEAM.halo * dpr, haloGain: BEAM.haloGain });
      this.modelGain = keep;
      gl.disable(gl.BLEND);
      gl.disable(gl.DEPTH_TEST);
      return this._swSample(w, h);
    }

    /** A mesh's box after an optional tag mount (row-major 3x4) and the view basis: [lo, hi]. */
    _box(bn, mount, B) {
      const lo = [Infinity, Infinity, Infinity], hi = [-Infinity, -Infinity, -Infinity];
      for (let i = 0; i < 8; i++) {
        let p = [bn[i & 1 ? 3 : 0], bn[i & 2 ? 4 : 1], bn[i & 4 ? 5 : 2]];
        if (mount) p = [0, 1, 2].map((r) => mount[r * 4] * p[0] + mount[r * 4 + 1] * p[1] + mount[r * 4 + 2] * p[2] + mount[r * 4 + 3]);
        for (let r = 0; r < 3; r++) {
          const v = B[r * 3] * p[0] + B[r * 3 + 1] * p[1] + B[r * 3 + 2] * p[2];
          lo[r] = Math.min(lo[r], v); hi[r] = Math.max(hi[r], v);
        }
      }
      return [lo, hi];
    }

    /** Aim the camera at a box: at once for a new weapon, eased when parts come and go. */
    _frameTo(box, now) {
      const [lo, hi] = box;
      this.target = { centre: [0, 1, 2].map((r) => (lo[r] + hi[r]) / 2), size: [0, 1, 2].map((r) => hi[r] - lo[r]) };
      if (now || !this.view) this.view = { centre: this.target.centre.slice(), size: this.target.size.slice() };
    }

    /** Take the colours from the page, so a theme change recolours it. */
    readColours() {
      const cs = getComputedStyle(this.canvas);
      if (this.mode === 'halftone') {
        this.ink = hexRgb(cs.getPropertyValue('--model-ink'), 'C6FF2E');
        this.ghost = hexRgb(cs.getPropertyValue('--model-ghost'), 'FF3B1F');
        return;
      }
      this.ink = hexRgb(cs.getPropertyValue('--chart-accent') || cs.getPropertyValue('--fu-phosphor'), '9FE22E');
      this.bg = hexRgb(cs.getPropertyValue('--chart-inset'), '050805');
      this.grid = hexRgb(cs.getPropertyValue('--chart-line'), '1B3510');
    }

    // -- running -----------------------------------------------------------------

    _wire() {
      const c = this.canvas;
      c.style.touchAction = 'none';
      c.addEventListener('pointerdown', (e) => {
        c.setPointerCapture(e.pointerId);
        this.drag = { x: e.clientX, y: e.clientY, yaw: this.off.yaw, pitch: this.off.pitch };
        this._kick();
      });
      // Sideways turns the muzzle toward you; up and down rolls the gun about
      // its barrel, to show its top or its belly.
      c.addEventListener('pointermove', (e) => {
        if (!this.drag) return;
        this.off.yaw = this.drag.yaw + (e.clientX - this.drag.x) * 0.45;
        this.off.pitch = Math.max(-80, Math.min(80, this.drag.pitch + (e.clientY - this.drag.y) * 0.5));
      });
      const up = () => { this.drag = null; };
      c.addEventListener('pointerup', up);
      c.addEventListener('pointercancel', up);
      c.addEventListener('webglcontextlost', (e) => { e.preventDefault(); this.ok = false; this.stop(); });
      c.addEventListener('webglcontextrestored', () => {
        this.fbo = [];
        this.half = [];
        this.scratch = null;
        this.depthRb = null;
        this.ok = !!this.gl;
        if (this.ok) { this.warmFrames = 0; this._kick(); }
      });
      if ('IntersectionObserver' in window) {
        this.io = new IntersectionObserver((es) => {
          this.visible = es.some((x) => x.isIntersecting);
          if (this.visible) this._kick();
        });
        this.io.observe(c);
      }
      this._onVis = () => { if (!document.hidden) this._kick(); };
      document.addEventListener('visibilitychange', this._onVis);
      window.addEventListener('focus', this._onVis);
    }

    _kick() {
      if (!this.ok || this.raf || !this.visible || document.hidden) return;
      this.raf = requestAnimationFrame(this._frame);
    }

    stop() {
      if (this.raf) cancelAnimationFrame(this.raf);
      clearTimeout(this.nap);
      if (this.pace) this.pace.drop(this._paced);
      this.raf = 0;
      this.nap = 0;
    }

    destroy() {
      this.stop();
      if (this.io) this.io.disconnect();
      document.removeEventListener('visibilitychange', this._onVis);
      window.removeEventListener('focus', this._onVis);
      if (this.ok) {
        for (const p of this.parts) this._drop(p);
        const lose = this.gl.getExtension('WEBGL_lose_context');
        if (lose) lose.loseContext();
      }
      this.ok = false;
    }

    _targets(w, h) {
      const gl = this.gl;
      const want = this.mode === 'halftone' ? 1 : 2;
      if (this.fbo.length === want && this.fbo[0].w === w && this.fbo[0].h === h) return;
      for (const f of this.fbo.concat(this.half)) { gl.deleteFramebuffer(f.fb); gl.deleteTexture(f.tex); }
      if (this.scratch) { gl.deleteFramebuffer(this.scratch.fb); gl.deleteTexture(this.scratch.tex); this.scratch = null; }
      // A switch's points are in the old size's pixels: it ends, the gun shown.
      this.sw = null;
      this.pr = null;
      this.modelGain = 1;
      if (this.depthRb) gl.deleteRenderbuffer(this.depthRb);
      this.depthRb = gl.createRenderbuffer();
      gl.bindRenderbuffer(gl.RENDERBUFFER, this.depthRb);
      gl.renderbufferStorage(gl.RENDERBUFFER, gl.DEPTH_COMPONENT16, w, h);
      // Nearest for the halftone: its shader samples dot centres, and blending
      // across the silhouette would print half-dots in the air.
      const filter = this.mode === 'halftone' ? gl.NEAREST : gl.LINEAR;
      this.fbo = Array.from({ length: want }, () => this._target(w, h, true, filter));
      const hw = Math.max(1, Math.ceil(w / 2)), hh = Math.max(1, Math.ceil(h / 2));
      this.half = this.mode === 'halftone' ? [] : [0, 1, 2].map(() => this._target(hw, hh, false, filter));
      gl.bindFramebuffer(gl.FRAMEBUFFER, null);
      this.measure = Math.max(this.measure, 2);
    }

    /** A texture and a framebuffer onto it, cleared; with the shared depth
     *  buffer if asked (which is the full size, so only at the full size). */
    _target(tw, th, depth, filter) {
      const gl = this.gl;
      const tex = gl.createTexture();
      gl.bindTexture(gl.TEXTURE_2D, tex);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, tw, th, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, filter);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, filter);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      const fb = gl.createFramebuffer();
      gl.bindFramebuffer(gl.FRAMEBUFFER, fb);
      gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, tex, 0);
      if (depth) gl.framebufferRenderbuffer(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.RENDERBUFFER, this.depthRb);
      gl.clearColor(0, 0, 0, this.mode === 'halftone' ? 0 : 1);
      gl.clear(gl.COLOR_BUFFER_BIT);
      return { fb, tex, w: tw, h: th };
    }

    _quad(prog) {
      const gl = this.gl;
      gl.bindBuffer(gl.ARRAY_BUFFER, this.quad);
      gl.enableVertexAttribArray(prog.a.aXY);
      gl.vertexAttribPointer(prog.a.aXY, 2, gl.FLOAT, false, 0, 0);
      gl.drawArrays(gl.TRIANGLES, 0, 6);
      gl.disableVertexAttribArray(prog.a.aXY);
    }

    /** Depth-only pass of every part's triangles. `draws` is the pose's list:
     *  [part, its model matrix, its gain], a part twice when the gun is. */
    _depthPass(vp, draws) {
      const gl = this.gl;
      gl.colorMask(false, false, false, false);
      gl.useProgram(this.depth.p);
      gl.uniformMatrix4fv(this.depth.u.uViewProj, false, vp);
      gl.enableVertexAttribArray(this.depth.a.aPos);
      for (const [p, m] of draws) {
        gl.uniformMatrix4fv(this.depth.u.uModel, false, m);
        gl.bindBuffer(gl.ARRAY_BUFFER, p.tris);
        gl.vertexAttribPointer(this.depth.a.aPos, 3, gl.FLOAT, false, 0, 0);
        gl.drawArrays(gl.TRIANGLES, 0, p.triCount);
      }
      gl.disableVertexAttribArray(this.depth.a.aPos);
      gl.colorMask(true, true, true, true);
    }

    /** Every part's edges through a line program, at the given gains per
     *  depth test. The beam program also takes its core and halo (beam). */
    _linePass(L, vp, cam, draws, w, h, half, passes, beam) {
      const gl = this.gl;
      gl.useProgram(L.p);
      gl.uniformMatrix4fv(L.u.uViewProj, false, vp);
      gl.uniform3fv(L.u.uCam, cam);
      gl.uniform2f(L.u.uRes, w, h);
      gl.uniform1f(L.u.uHalf, half);
      if (beam) {
        gl.uniform1f(L.u.uCore, beam.core);
        gl.uniform1f(L.u.uHalo, beam.halo);
        gl.uniform1f(L.u.uHaloGain, beam.haloGain);
      }
      gl.uniform1f(L.u.uCrease, Math.cos(rad(38)));
      gl.uniform1f(L.u.uBias, 0.0006);
      const F = 14 * 4;
      const attrs = [['aA', 3, 0], ['aB', 3, 12], ['aN1', 3, 24], ['aN2', 3, 36], ['aCorner', 2, 48]];
      for (const [n] of attrs) gl.enableVertexAttribArray(L.a[n]);
      for (const [fn, gain] of passes) {
        gl.depthFunc(fn);
        for (const [p, m, k] of draws) {
          gl.uniform1f(L.u.uGain, gain * p.gain * k * this.modelGain);
          gl.uniformMatrix4fv(L.u.uModel, false, m);
          gl.bindBuffer(gl.ARRAY_BUFFER, p.lines);
          for (const [n, size, off] of attrs) gl.vertexAttribPointer(L.a[n], size, gl.FLOAT, false, F, off);
          gl.drawArrays(gl.TRIANGLES, 0, p.count);
        }
      }
      for (const [n] of attrs) gl.disableVertexAttribArray(L.a[n]);
    }

    _frame(now) {
      this.raf = 0;
      if (!this.ok) return;
      this.drawn = now;
      const gl = this.gl, c = this.canvas;
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      const w = Math.max(2, Math.round(c.clientWidth * dpr)), h = Math.max(2, Math.round(c.clientHeight * dpr));
      if (c.width !== w || c.height !== h) { c.width = w; c.height = h; }
      this._targets(w, h);
      const dt = Math.min(0.1, this.last ? (now - this.last) / 1000 : 0.016);
      this.last = now;
      // The sway's clock stands still through a weapon switch, so the new gun
      // is where its sparks were aimed when it comes on, and a print's two
      // inks land on a gun that holds still.
      if (!this.sw && !this.pr) this.swayT += dt;
      const t = this.swayT;

      // The pose: a slow sway, plus whatever the pointer adds, easing home.
      if (!this.drag) {
        const k = 1 - Math.exp(-dt * 2.2);
        this.off.yaw -= this.off.yaw * k;
        this.off.pitch -= this.off.pitch * k;
      }
      const sway = this.still ? 0 : 1;
      const yaw = rad(9 * Math.sin(t * 2 * Math.PI / 9) * sway + this.off.yaw);
      const roll = rad(6 * Math.sin(t * 2 * Math.PI / 13 + 1) * sway + this.off.pitch);
      const pitch = rad(2 * Math.sin(t * 2 * Math.PI / 11 + 2) * sway);

      // Each part's brightness, eased, so a change of layer fades in and out.
      const focused = this._focused(), kg = 1 - Math.exp(-dt * 7);
      let fading = false;
      for (const p of this.parts) {
        const to = this._gainFor(p, focused);
        p.gain += (to - p.gain) * kg;
        if (Math.abs(to - p.gain) > 0.004) fading = true; else p.gain = to;
      }
      // The second gun slides out from behind the first, and back.
      const tw = this.twin ? 1 : 0;
      if (this.twinT !== tw) {
        this.twinT += (tw - this.twinT) * (1 - Math.exp(-dt * 6));
        if (Math.abs(tw - this.twinT) < 0.004) this.twinT = tw; else fading = true;
      }

      let pose = null;
      if (this.model && this.parts.length) {
        const k = 1 - Math.exp(-dt * 5);
        for (const f of ['centre', 'size']) for (let r = 0; r < 3; r++) this.view[f][r] += (this.target[f][r] - this.view[f][r]) * k;
        const m = { basis: this.model.basis, centre: this.view.centre, size: this.view.size };
        const fit = this.mode === 'halftone' ? 1.04 : 1.12;
        const aspect = w / h;
        const fov = rad(16);
        const half = Math.tan(fov / 2);
        const dist = Math.max(m.size[1] * fit / 2 / half, m.size[0] * fit / 2 / (half * aspect)) + m.size[2] / 2;
        const radius = 0.6 * Math.hypot(m.size[0], m.size[1], m.size[2]);
        const proj = M4.perspective(fov, aspect, Math.max(0.05, dist - radius), dist + radius);
        const vp = M4.mul(proj, M4.trans(0, 0, -dist));
        // After the basis X runs along the barrel, Y is up and Z faces us:
        // yaw about Y, the muzzle's dip about Z, roll about the barrel.
        const turn = M4.mul(M4.rotY(yaw), M4.mul(M4.rotZ(pitch), M4.rotX(roll)));
        const model = M4.mul(turn, M4.mul(M4.trans(-m.centre[0], -m.centre[1], -m.centre[2]), m.basis));
        const draws = this.parts.map((p) => [p, p.mount ? M4.mul(model, p.mount) : model, 1]);
        if (this.twinT > 0) {
          // Akimbo's second gun: the same parts again, set back in the view
          // basis before the sway, so the pair turns as one.
          const o = this._twinOff(this.twinT);
          const far = M4.mul(turn, M4.mul(M4.trans(o[0] - m.centre[0], o[1] - m.centre[1], o[2] - m.centre[2]), m.basis));
          const k = 1 + ((this.mode === 'scope' ? TWIN.gain : TWIN.dim) - 1) * this.twinT;
          for (const p of this.parts) draws.push([p, p.mount ? M4.mul(far, p.mount) : far, k]);
        }
        pose = { vp, cam: [0, 0, dist], model, draws };
      }

      if (this.mode === 'halftone') this._drawHalftone(pose, w, h, dpr);
      else this._drawScope(pose, w, h, dpr, dt);

      if (this.onFrame) this._report(pose, w / dpr, h / dpr);

      // Keep going while anything moves; a still, settled picture stops.
      // With no model and no switch, the last phosphor trace needs a moment
      // to fade, but an empty scope has nothing to redraw after that.
      this.warmFrames = (this.warmFrames || 0) + 1;
      const warming = this.mode === 'scope' ? this.warmFrames < 15 : this.warmFrames < 2;
      const unfocusedPark = !document.hasFocus() && !warming && !this.sw && !this.pr && !this.drag;
      const empty = !this.model && !this.sw && !this.pr;
      this.emptySince = empty ? (this.emptySince || now) : 0;
      const emptySettled = empty && now - this.emptySince >= 500;
      const easing = this.view && this.target && Math.abs(this.view.size[0] - this.target.size[0]) > 0.01;
      const settled = this.still && !this.drag && !easing && !fading && !this.measure
        && Math.abs(this.off.yaw) + Math.abs(this.off.pitch) < 0.01;
      this.settleFrames = emptySettled ? 90 : settled ? (this.settleFrames || 0) + 1 : 0;
      if (this.visible && !document.hidden && !unfocusedPark && this.settleFrames < 90) this._next();
      else if (this.pace) this.pace.drop(this._paced);
    }

    /** The next picture: at once, or with a cap (opts.maxFps) asleep until it
     *  is nearly due and then on the refresh after. Waking at every refresh
     *  to find it was not due yet cost a frame of the page's each time. */
    _next() {
      if (this.pace) { this.pace.add(this._paced, this.minGap ? 1000 / this.minGap : 60); return; }
      if (!this.minGap) { this._kick(); return; }
      clearTimeout(this.nap);
      const wait = this.minGap - 2 - (performance.now() - this.drawn);
      this.nap = setTimeout(() => { this.nap = 0; this._kick(); }, Math.max(0, wait));
    }

    _drawScope(pose, w, h, dpr, dt) {
      const gl = this.gl;
      // 0. a switch whose next gun has just been handed over: where its sparks land
      if (this.sw && this.sw.needNew && pose) {
        const sw = this.sw, e = (performance.now() - sw.t0) / 1000;
        const pts = this._swSampleNew(pose, w, h, dpr);
        sw.needNew = false;
        if (pts) {
          sw.toPts = pts;
          if (sw.rise0 === Infinity) { sw.readyE = e; sw.rise0 = Math.max(SW.RISE0, e + 0.15); }
        } else Object.assign(sw, { none: true, noneE: e });
      }
      const [src, dst] = this.flip ? [this.fbo[1], this.fbo[0]] : [this.fbo[0], this.fbo[1]];
      this.flip = !this.flip;

      // 1. the old glow, a little dimmer
      gl.bindFramebuffer(gl.FRAMEBUFFER, dst.fb);
      gl.viewport(0, 0, w, h);
      gl.disable(gl.DEPTH_TEST);
      gl.disable(gl.BLEND);
      gl.useProgram(this.fade.p);
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, src.tex);
      gl.uniform1i(this.fade.u.uPrev, 0);
      gl.uniform1f(this.fade.u.uDecay, Math.exp(-dt / 0.09));
      this._quad(this.fade);
      if (this.sw) this._swDraw(w, h, dpr, dt);

      if (pose) {
        // 2. depth only
        gl.enable(gl.DEPTH_TEST);
        gl.depthMask(true);
        gl.clear(gl.DEPTH_BUFFER_BIT);
        gl.depthFunc(gl.LESS);
        this._depthPass(pose.vp, pose.draws);
        // 3. the beam: ghost lines behind, then the lines in front
        gl.depthMask(false);
        gl.enable(gl.BLEND);
        gl.blendFunc(gl.ONE, gl.ONE);
        this._linePass(this.line, pose.vp, pose.cam, pose.draws, w, h, BEAM.halo * 3 * dpr,
                       [[gl.GREATER, 0.09], [gl.LEQUAL, 0.34]],
                       { core: BEAM.core * dpr, halo: BEAM.halo * dpr, haloGain: BEAM.haloGain });
        gl.disable(gl.BLEND);
        gl.disable(gl.DEPTH_TEST);
      }

      // 4. the blooms: the picture so far, blurred across into one half-size
      // target and down into the next (tight, hb), then that blurred again,
      // wider, through the first into the third (wide, hc). Steps are in UV.
      const [ha, hb, hc] = this.half;
      const tight = BEAM.sigma * dpr / 2, wide = BEAM.wideSigma * dpr / 3;
      const B = this.blur;
      gl.useProgram(B.p);
      gl.activeTexture(gl.TEXTURE0);
      gl.uniform1i(B.u.uSrc, 0);
      gl.viewport(0, 0, ha.w, ha.h);
      for (const [from, to, sx, sy, k] of [[dst, ha, tight / w, 0, 1 / 8], [ha, hb, 0, tight / h, 1 / 8],
                                          [hb, ha, wide / w, 0, 1 / 18], [ha, hc, 0, wide / h, 1 / 18]]) {
        gl.bindFramebuffer(gl.FRAMEBUFFER, to.fb);
        gl.bindTexture(gl.TEXTURE_2D, from.tex);
        gl.uniform2f(B.u.uStep, sx, sy);
        gl.uniform1f(B.u.uK, k);
        this._quad(B);
      }

      // 5. onto the glass
      gl.bindFramebuffer(gl.FRAMEBUFFER, null);
      gl.viewport(0, 0, w, h);
      const S = this.show;
      gl.useProgram(S.p);
      gl.activeTexture(gl.TEXTURE1);
      gl.bindTexture(gl.TEXTURE_2D, hb.tex);
      gl.uniform1i(S.u.uBloomTex, 1);
      gl.uniform1f(S.u.uBloomK, BEAM.bloomK);
      gl.activeTexture(gl.TEXTURE2);
      gl.bindTexture(gl.TEXTURE_2D, hc.tex);
      gl.uniform1i(S.u.uWideTex, 2);
      gl.uniform1f(S.u.uWideK, BEAM.wideK);
      gl.uniform1f(S.u.uWide, BEAM.wide);
      gl.uniform1f(S.u.uHot, BEAM.hot);
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, dst.tex);
      gl.uniform1i(S.u.uGlow, 0);
      gl.uniform3fv(S.u.uInk, this.ink);
      gl.uniform3fv(S.u.uBg, this.bg);
      gl.uniform3fv(S.u.uGrid, this.grid);
      gl.uniform2f(S.u.uRes, w, h);
      gl.uniform1f(S.u.uCell, Math.round(h / 4));
      gl.uniform1f(S.u.uBloom, BEAM.bloom);
      this._quad(S);
    }

    /** Where a spark from the burst has wandered by time e: it shivers in
     *  place and the cloud spreads a little, from nothing at the burst. */
    _swDrift(e, j, j2, x, y, w, h, dpr) {
      const q = Math.max(0, e - SW.BURST);
      const amp = Math.min(1, q / 0.25) * dpr;
      const out = 1 + 0.06 * Math.min(1, q / 0.5);
      // Slow enough that the persistence keeps a spark a spark, not a smear.
      return [w / 2 + (x - w / 2) * out + Math.sin(e * 9 + j * 40) * 1.5 * amp,
              h / 2 + (y - h / 2) * out + Math.cos(e * 7 + j2 * 37) * 1.5 * amp - 5 * amp * j2];
    }

    /** One frame of a switch into the bound phosphor target, in its pixels:
     *  the old picture until the burst, the waves, the net, the sparks; and
     *  the new gun's beam (modelGain) for the line pass after it. Steady
     *  things are laid down at k a frame, which the persistence brings to
     *  their full brightness; moving sparks at full, so they leave trails. */
    _swDraw(w, h, dpr, dt) {
      const gl = this.gl, sw = this.sw;
      const e = (performance.now() - sw.t0) / 1000;
      sw.wt += dt;
      const k = 1 - Math.exp(-dt / 0.09);
      const rise0 = sw.rise0, formEnd = rise0 + SW.RISE + SW.CLIMB;
      const out0 = sw.none ? Math.max(sw.noneE, SW.BURST + SW.HOVER + SW.SPREAD + SW.FALL) : rise0 + SW.DOWN;
      if (e >= out0 + SW.OUT) { this.sw = null; this.modelGain = 1; return; }
      const env = e < SW.IN ? ease(e / SW.IN) : e < out0 ? 1 : 1 - ease((e - out0) / SW.OUT);
      const surge = 1 + 0.6 * Math.exp(-Math.pow((e - 1.1) / 0.32, 2));
      // Now and then a peak rolls through, as in the intro.
      if (env > 0.05 && Math.random() < dt * 0.9) {
        sw.bursts.push({ x: 0.18 + 0.64 * Math.random(), t0: sw.wt, a: 0.8 + 1.6 * Math.random(), w: 0.035 + 0.08 * Math.random() });
      }
      sw.bursts = sw.bursts.filter((b) => sw.wt - b.t0 < 3.5);
      const y0 = h / 2, amp = env * surge, A = h * 0.3 * WAVES.calm * amp, I = WAVES.inten * env;
      gl.enable(gl.BLEND);
      gl.blendFunc(gl.ONE, gl.ONE);

      // the old gun as the switch found it: itself until the burst, a flash, gone
      if (sw.snap && e < SW.BURST + SW.FLASH) {
        const q = (e - SW.BURST) / SW.FLASH, P = this.snap;
        gl.useProgram(P.p);
        gl.activeTexture(gl.TEXTURE0);
        gl.bindTexture(gl.TEXTURE_2D, this.swOld.tex);
        gl.uniform1i(P.u.uTex, 0);
        gl.uniform1f(P.u.uGain, (q < 0 ? 1 : 2.5 * (1 - q)) * k);
        this._quad(P);
      }

      // the waves: ribbons, the haze wide and dim, the lines thin, and the
      // carrier drawn out from the middle as they come up, pulled in as they go
      const verts = [], runs = [];
      const ribbon = (p, hw, gain) => {
        const first = verts.length / 4;
        for (let i = 0; i < p.length; i += 2) {
          const a = Math.max(0, i - 2), b = Math.min(p.length - 2, i + 2);
          const tx = p[b] - p[a], ty = p[b + 1] - p[a + 1], l = Math.hypot(tx, ty) || 1;
          const nx = -ty / l * hw, ny = tx / l * hw;
          verts.push(p[i] + nx, p[i + 1] + ny, 1, gain, p[i] - nx, p[i + 1] - ny, -1, gain);
        }
        runs.push([first, verts.length / 4 - first]);
      };
      const trace = (wv, height, withEnv, step, t) => {
        const p = [];
        for (let x = 0; x < w + step; x += step) { const xx = Math.min(x, w); p.push(xx, y0 + waveY(wv, xx / w, t, height, withEnv, sw.bursts)); }
        return p;
      };
      // Gains are well under the board's alphas: the scope's blooms lift faint
      // light a long way (1 - exp(-b * k)), and at the board's values the
      // surge filled the screen with haze.
      if (I > 0.001) {
        for (const hz of HAZE_SET) ribbon(trace(hz, A * 0.8, false, 8 * dpr, sw.wt * 0.5), hz.lw / 2 * (0.3 + 0.7 * amp) * dpr, hz.alpha * I * 0.9 * k);
        for (const wv of WAVE_SET) ribbon(trace(wv, A, true, 4 * dpr, sw.wt), wv.lw * 1.2 * dpr, wv.alpha * I * (wv.bright ? 1.0 : 0.6) * k);
        const half = w / 2 * (e < 0.3 ? ease(e / 0.3) : e < out0 + 0.05 ? 1 : 1 - ease((e - out0 - 0.05) / 0.4));
        if (half > 1) {
          const lift = env * (0.5 + WAVES.inten), c = [w / 2 - half, y0, w / 2 + half, y0];
          ribbon(c, 4 * dpr, 0.25 * lift * k);
          ribbon(c, 1.3 * dpr, 1.4 * lift * k);
        }
      }
      if (runs.length) {
        const R = this.ribbon;
        gl.useProgram(R.p);
        gl.uniform2f(R.u.uRes, w, h);
        gl.bindBuffer(gl.ARRAY_BUFFER, this.swBuf);
        gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(verts), gl.DYNAMIC_DRAW);
        const at = [['aPos', 2, 0], ['aSide', 1, 8], ['aGain', 1, 12]];
        for (const [n, size, off] of at) { gl.enableVertexAttribArray(R.a[n]); gl.vertexAttribPointer(R.a[n], size, gl.FLOAT, false, 16, off); }
        for (const [first, count] of runs) gl.drawArrays(gl.TRIANGLE_STRIP, first, count);
        for (const [n] of at) gl.disableVertexAttribArray(R.a[n]);
      }

      // the net: dots in perspective under the line, rippling with the waves
      const dots = [], segs = [];
      if (I > 0.001) {
        const NX = 110, NZ = 15, grid = [];
        for (let j = 0; j < NZ; j++) {
          const d = j / (NZ - 1), row = [];
          for (let i = 0; i < NX; i++) {
            const u = i / (NX - 1);
            const s = Math.sin(u * 9 + d * 5 - sw.wt * 1.1) * 0.6 + Math.sin(u * 17 - d * 3 + sw.wt * 1.7) * 0.3 + Math.sin(u * 4 + sw.wt * 0.6) * 0.4;
            row.push(w / 2 + (u - 0.5) * w * (0.95 + 0.55 * d),
                     y0 + 6 * dpr + h * 0.3 * Math.pow(d, 1.4) * (0.4 + 0.6 * amp)
                       + A * 0.55 * taper(u) * burstAt(sw.bursts, u, sw.wt) * s / 1.3 * (0.35 + 0.65 * d));
          }
          grid.push(row);
        }
        for (let j = 0; j < NZ; j++) {
          const g = I * (0.03 + 0.08 * j / (NZ - 1)) * 1.2 * k, r = grid[j];
          for (let i = 1; i < NX; i++) segs.push(r[i * 2 - 2], r[i * 2 - 1], 0, g, r[i * 2], r[i * 2 + 1], 0, g);
        }
        for (let i = 0; i < NX; i += 2) {
          const g = I * 0.05 * taper(i / (NX - 1)) * 1.2 * k;
          for (let j = 1; j < NZ; j++) segs.push(grid[j - 1][i * 2], grid[j - 1][i * 2 + 1], 0, g, grid[j][i * 2], grid[j][i * 2 + 1], 0, g);
        }
        for (let j = 0; j < NZ; j++) {
          const d = j / (NZ - 1);
          for (let i = 0; i < NX; i++) {
            const g = I * (0.08 + 0.4 * d) * taper(i / (NX - 1)) * 1.0 * k;
            if (g > 0.0005) dots.push(grid[j][i * 2], grid[j][i * 2 + 1], Math.max(1, (0.6 + 1.2 * d) * 2 * dpr), g);
          }
        }
      }

      // the sparks
      let arrived = 0;
      const from = sw.fromPts, to = sw.toPts, K = WAVE_SET.length;
      if (e >= SW.BURST) {
        for (let i = 0; i < SW.N; i++) {
          const po = from[i], pn = to ? to[i] : null;
          const j = hash(i * 7 + 1), j2 = hash(i * 13 + 5);
          // the line takes the sparks nearest it first, the rest in a loose order after
          const near = Math.min(1, Math.abs(po.y - y0) / (h * 0.35));
          const dOut = SW.BURST + SW.HOVER + SW.SPREAD * (0.6 * near + 0.4 * j);
          const land = dOut + SW.FALL;
          const dIn = Math.max(rise0 + SW.RISE * (0.88 * j2 + 0.12 * j), land + 0.02);
          const wv = WAVE_SET[i % K];
          const lineY = (x) => y0 + waveY(wv, x / w, sw.wt, A, true, sw.bursts);
          const fade = sw.none ? env : 1;
          // Small and not too hot: a moving spark leaves a phosphor trail, and
          // eleven hundred big bright ones ran together into one smear.
          if (e < dOut) {
            const [x, y] = this._swDrift(e, j, j2, po.x, po.y, w, h, dpr);
            dots.push(x, y, 3.5 * dpr, 0.7 * fade);
            continue;
          }
          const [sx, sy] = this._swDrift(dOut, j, j2, po.x, po.y, w, h, dpr);
          if (e < land) {
            const q = (e - dOut) / SW.FALL;
            dots.push(sx + Math.sin(q * 7 + j * 6.283) * 8 * dpr * q, sy + (lineY(sx) - sy) * q * q, 4 * dpr, 0.6 * fade);
          } else if (!pn || e < dIn) {
            // riding the waves, toward where the next gun needs it once that is known
            const start = Math.max(land, sw.readyE);
            const m = pn ? ease((e - start) / Math.max(0.01, dIn - start)) : 0;
            const x = sx + ((pn ? pn.x : sx) - sx) * m;
            dots.push(x, lineY(x), 3 * dpr, 0.45 * Math.max(0.4, env) * fade);
          } else if (e < dIn + SW.CLIMB) {
            const q = (e - dIn) / SW.CLIMB, kk = 1 - Math.pow(1 - q, 3), ys = lineY(pn.x);
            dots.push(pn.x + Math.sin(q * 9 + j2 * 6.283) * 10 * dpr * (1 - q), ys + (pn.y - ys) * kk, 4 * dpr, 0.6);
          } else {
            arrived++;
            const f = 1 - (e - dIn - SW.CLIMB) / SW.LAND;
            if (f > 0) dots.push(pn.x, pn.y, (2.5 + 3.5 * f) * dpr, 0.8 * f);
          }
        }
      }
      const P = this.spark;
      gl.useProgram(P.p);
      gl.uniform2f(P.u.uRes, w, h);
      gl.bindBuffer(gl.ARRAY_BUFFER, this.swBuf);
      const at = [['aPos', 2, 0], ['aSize', 1, 8], ['aGain', 1, 12]];
      for (const [arr, mode, point] of [[segs, gl.LINES, 0], [dots, gl.POINTS, 1]]) {
        if (!arr.length) continue;
        gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(arr), gl.DYNAMIC_DRAW);
        gl.uniform1f(P.u.uPoint, point);
        for (const [n, size, off] of at) { gl.enableVertexAttribArray(P.a[n]); gl.vertexAttribPointer(P.a[n], size, gl.FLOAT, false, 16, off); }
        gl.drawArrays(mode, 0, arr.length / 4);
        for (const [n] of at) gl.disableVertexAttribArray(P.a[n]);
      }
      gl.disable(gl.BLEND);

      // The next gun comes on once most sparks have landed, with a flash.
      if (!to || sw.none) this.modelGain = 0;
      else {
        const frac = arrived / SW.N;
        this.modelGain = ease((frac - 0.7) / 0.3) + 1.2 * ease((frac - 0.85) / 0.15) * (1 - ease((e - formEnd) / 0.3));
      }
    }

    _drawHalftone(pose, w, h, dpr) {
      const gl = this.gl;
      const target = this.fbo[0];
      gl.bindFramebuffer(gl.FRAMEBUFFER, target.fb);
      gl.viewport(0, 0, w, h);
      gl.clearColor(0, 0, 0, 0);
      gl.depthMask(true);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
      if (pose) {
        // 1. the light on the model
        gl.enable(gl.DEPTH_TEST);
        gl.depthFunc(gl.LESS);
        gl.disable(gl.BLEND);
        const S = this.shade;
        gl.useProgram(S.p);
        gl.uniformMatrix4fv(S.u.uViewProj, false, pose.vp);
        gl.uniform3fv(S.u.uCam, pose.cam);
        gl.enableVertexAttribArray(S.a.aPos);
        gl.enableVertexAttribArray(S.a.aNrm);
        for (const [p, m, k] of pose.draws) {
          gl.uniform1f(S.u.uDim, k);
          gl.uniformMatrix4fv(S.u.uModel, false, m);
          gl.bindBuffer(gl.ARRAY_BUFFER, p.tris);
          gl.vertexAttribPointer(S.a.aPos, 3, gl.FLOAT, false, 0, 0);
          gl.bindBuffer(gl.ARRAY_BUFFER, p.nrms);
          gl.vertexAttribPointer(S.a.aNrm, 3, gl.FLOAT, false, 0, 0);
          gl.drawArrays(gl.TRIANGLES, 0, p.triCount);
        }
        gl.disableVertexAttribArray(S.a.aPos);
        gl.disableVertexAttribArray(S.a.aNrm);

        // 2. the folds and the outline, darkened into it; alpha kept as coverage
        gl.depthMask(false);
        gl.enable(gl.BLEND);
        gl.blendFuncSeparate(gl.ZERO, gl.ONE_MINUS_SRC_ALPHA, gl.ZERO, gl.ONE);
        this._linePass(this.inkline, pose.vp, pose.cam, pose.draws, w, h, 1.1 * dpr, [[gl.LEQUAL, 0.85]]);
        gl.disable(gl.BLEND);
        gl.disable(gl.DEPTH_TEST);
        gl.depthMask(true);

        // Avoid synchronous gl.readPixels() GPU stalls: use fixed halftone
        // levels immediately so weapon switches never wait on readback.
        if (this.measure > 0) { this.measure = 0; this.levels = [0.06, 0.62]; }
      }

      // 4. print
      gl.bindFramebuffer(gl.FRAMEBUFFER, null);
      gl.viewport(0, 0, w, h);
      gl.clearColor(0, 0, 0, 0);
      gl.clear(gl.COLOR_BUFFER_BIT);
      if (this.pr) { this._printSwitch(target.tex, pose, w, h, dpr); return; }
      if (!pose) return;
      this._dots(target.tex, this.levels || [0.06, 0.62], this.pitch, w, h, dpr, {});
    }

    /** One impression of the dot screen, from shading `tex`, `pitch` CSS px a
     *  dot. `o`: inkOff and ghostOff in CSS px (y up), alpha [ink, ghost],
     *  breath [amount, phase], and x0..x1, the CSS px across it lands on. */
    _dots(tex, levels, pitch, w, h, dpr, o) {
      const gl = this.gl, D = this.dots;
      if (o.x0 !== undefined) {
        const a = Math.max(0, Math.round(o.x0 * dpr)), b = Math.min(w, Math.round(o.x1 * dpr));
        if (b <= a) return;
        gl.enable(gl.SCISSOR_TEST);
        gl.scissor(a, 0, b - a, h);
      }
      const io = o.inkOff || [0, 0], go = o.ghostOff || [2.2, -1.6], al = o.alpha || [1, 1], br = o.breath || [0, 0];
      gl.useProgram(D.p);
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, tex);
      gl.uniform1i(D.u.uShade, 0);
      gl.uniform2f(D.u.uRes, w, h);
      gl.uniform1f(D.u.uPitch, pitch * dpr);
      gl.uniform2fv(D.u.uLevels, levels);
      gl.uniform3fv(D.u.uInk, this.ink);
      gl.uniform3fv(D.u.uGhost, this.ghost);
      gl.uniform2f(D.u.uInkOff, io[0] * dpr, io[1] * dpr);
      gl.uniform2f(D.u.uGhostOff, go[0] * dpr, go[1] * dpr);
      gl.uniform2f(D.u.uAlpha, al[0], al[1]);
      gl.uniform3f(D.u.uBreath, br[0], br[1], 1 / dpr);
      this._quad(D);
      gl.disable(gl.SCISSOR_TEST);
    }

    /** A weapon switch, printed (PR): the old gun's shading, kept at the
     *  switch, printed coarse and breathing until the next gun is in and
     *  measured; then its red laid by a blade going right, its lime by the
     *  blade coming back, off register, and the jolt into register. Where the
     *  blade is goes to the page (_report), which draws it. */
    _printSwitch(live, pose, w, h, dpr) {
      const gl = this.gl, pr = this.pr, e = (performance.now() - pr.t0) / 1000, W = w / dpr;
      pr.e = e;
      if (pr.T1 === null && e >= PR.COARSE && pr.readyE !== null && this.levels && pose && !pr.none) pr.T1 = e;
      const T1 = pr.T1 === null ? Infinity : pr.T1, T2 = T1 + PR.PASS, T3 = T2 + PR.PASS;
      if (e >= T3 + PR.REG) { this.pr = null; if (pose) this._dots(live, this.levels || [0.06, 0.62], this.pitch, w, h, dpr, {}); return; }
      const fade = pr.none ? 1 - (e - pr.noneE) / 0.3 : 1;
      if (fade <= 0) { this.pr = null; return; }
      const q = easeOut(e / PR.COARSE), k = 1 + 1.8 * q;
      const coarse = (x0, x1) => this._dots(this.prOld.tex, pr.oldLevels, this.pitch + (PR.COARSE_PX - this.pitch) * q, w, h, dpr, {
        ghostOff: [2.2 * k, -1.6 * k], alpha: [fade, fade], x0, x1,
        breath: e > PR.COARSE ? [PR.BREATH, (e - PR.COARSE) * 2 * Math.PI / PR.BREATH_T] : [0, 0] });
      const levels = this.levels || [0.06, 0.62], park = -PR.PARK;
      gl.enable(gl.BLEND);
      gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      pr.blade = null;
      if (e < T1) {
        coarse();
        if (e > PR.IN && !pr.none) pr.blade = { x: park - 80 * (1 - easeOut((e - PR.IN) / 0.35)), dir: 1, ink: 'red', tremble: e > PR.COARSE, alpha: 1 };
      } else if (e < T2) {
        const x = park + (W + 2 * PR.PARK) * easeIO((e - T1) / PR.PASS);
        coarse(x, W);
        this._dots(live, levels, this.pitch, w, h, dpr, { alpha: [0, 1], x0: 0, x1: x - 4 });
        pr.blade = { x, dir: 1, ink: 'red', tremble: false, alpha: 1 };
      } else if (e < T3) {
        const x = W + PR.PARK - (W + 2 * PR.PARK) * easeIO((e - T2) / PR.PASS);
        this._dots(live, levels, this.pitch, w, h, dpr, { alpha: [0, 1] });
        this._dots(live, levels, this.pitch, w, h, dpr, { alpha: [1, 0], inkOff: PR.LAND, x0: x + 4, x1: W });
        pr.blade = { x, dir: -1, ink: 'lime', tremble: false, alpha: 1 };
      } else {
        // In register: the lime comes to rest on the red with a jolt.
        const u = Math.min(1, (e - T3) / PR.REG), j = Math.exp(-5 * u) * Math.cos(3 * Math.PI * u);
        this._dots(live, levels, this.pitch, w, h, dpr, { inkOff: [PR.LAND[0] * j, PR.LAND[1] * j] });
        if (e < T3 + PR.EXIT) pr.blade = { x: park - 90 * easeOut((e - T3) / PR.EXIT), dir: -1, ink: 'lime', tremble: false, alpha: 1 - (e - T3) / PR.EXIT };
      }
      gl.disable(gl.BLEND);
    }

    /** The 5th and 98th percentile of the shading under the model. */
    _measure(w, h) {
      const gl = this.gl;
      const px = new Uint8Array(w * h * 4);
      gl.readPixels(0, 0, w, h, gl.RGBA, gl.UNSIGNED_BYTE, px);
      const hist = new Uint32Array(256);
      let n = 0;
      for (let i = 0; i < px.length; i += 4) {
        if (px[i + 3] < 128) continue;
        hist[px[i]]++;
        n++;
      }
      if (n < 50) { this.measure = 2; return; }
      const at = (q) => {
        let s = 0;
        for (let v = 0; v < 256; v++) { s += hist[v]; if (s >= q * n) return v / 255; }
        return 1;
      };
      const lo = at(0.05), hi = Math.max(at(0.98), lo + 0.05);
      this.levels = [lo, hi];
    }

    /** Hand the page the tags and the model's box, in CSS pixels. */
    _report(pose, cw, ch) {
      if (!pose) { this.onFrame(null); return; }
      const toCss = (p) => {
        const c = M4.apply(pose.vp, p);
        return [(c[0] / c[3] * 0.5 + 0.5) * cw, (0.5 - c[1] / c[3] * 0.5) * ch];
      };
      const tags = {};
      for (const [name, t] of Object.entries(this.model.tags)) tags[name] = toCss(M4.apply(pose.model, [t[3], t[7], t[11]]));
      const bn = this.model.bounds, xs = [], ys = [];
      for (let i = 0; i < 8; i++) {
        const q = toCss(M4.apply(pose.model, [bn[i & 1 ? 3 : 0], bn[i & 2 ? 4 : 1], bn[i & 4 ? 5 : 2]]));
        xs.push(q[0]); ys.push(q[1]);
      }
      // A print under way: where it is on its own clock (seconds from the
      // switch), when its passes begin once known, and where the blade is.
      const pr = this.pr;
      const print = !pr ? null : { e: pr.e, T1: pr.T1, T2: pr.T1 === null ? null : pr.T1 + PR.PASS,
                                   T3: pr.T1 === null ? null : pr.T1 + 2 * PR.PASS, blade: pr.blade };
      this.onFrame({ tags, box: [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)], width: cw, height: ch, print });
    }
  }

  window.ModelScope = ModelScope;
  // The switch's waves, for the install atom's flash (app.js drawAtomWaves):
  // one set of waves in the app, as the canvas board's Tweaks left them.
  ModelScope.waves = { WAVES, WAVE_SET, HAZE_SET, waveY, burstAt, taper };
})();
