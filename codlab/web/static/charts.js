/* Minimal canvas charting, hand-rolled.
 *
 * The app has to work from a folder with no internet and no npm, so there is no
 * charting library. What it needs is narrow anyway: line plots, step plots, a
 * scatter with a hull around it, and one bespoke crosshair widget. Doing it by
 * hand also means the recoil plot can look the way it should rather than the
 * way a generic chart library wants it to.
 */
(function (global) {
  'use strict';

  const PALETTE = [
    '#f0a04b', '#4b9ef0', '#56c271', '#b07ff0', '#e2585f',
    '#e0b33c', '#4bd0d0', '#f07fb0', '#9ab04b', '#8f9bb0',
  ];

  const css = (name, fallback) => {
    const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
    return v || fallback;
  };

  // A theme may give charts a palette of their own through --chart-*: the
  // Field Unit theme draws every chart on a black scope screen inside a light
  // grey chassis, so the page's own --text (near black there) would vanish on
  // the plot. Unset, each falls back to exactly the variable it read before,
  // so a theme that does not set them draws charts as it always did.
  let _themeCacheKey = null;
  let _themeCache = null;

  function theme() {
    const root = document.documentElement;
    const key = (root.dataset.theme || '') + '|' + (root.dataset.crt || '');
    if (_themeCache && _themeCacheKey === key) return _themeCache;
    const st = getComputedStyle(root);
    const val = (name, fallback) => st.getPropertyValue(name).trim() || fallback;
    _themeCacheKey = key;
    _themeCache = {
      text: val('--chart-text', val('--text', '#dfe6ef')),
      dim: val('--chart-dim', val('--text-dim', '#8d9aab')),
      faint: val('--chart-faint', val('--text-faint', '#5d6878')),
      line: val('--chart-line', val('--line', '#232c37')),
      lineSoft: val('--chart-line-soft', val('--line-soft', '#1a2029')),
      inset: val('--chart-inset', val('--bg-inset', '#0a0d11')),
      plot: val('--chart-plot', val('--chart-inset', val('--bg-inset', '#0a0d11'))),
      tipBg: val('--chart-tip-bg', 'rgba(14,17,22,.94)'),
      tipBorder: val('--chart-tip-border', val('--chart-line', val('--line', '#232c37'))),
      tipText: val('--chart-tip-text', val('--chart-text', val('--text', '#dfe6ef'))),
      tipDim: val('--chart-tip-dim', val('--chart-dim', val('--text-dim', '#8d9aab'))),
      accent: val('--chart-accent', val('--accent', '#f0a04b')),
      mono: '11px ' + val('--mono', 'monospace'),
      inside: val('--chart-labels', '') === 'inside',
      glow: parseFloat(val('--chart-glow', '0')) || 0,
      hot: parseFloat(val('--chart-hot', '0')) || 0,
    };
    return _themeCache;
  }

  /** Light a trace's glow before it is drawn (color), or put it out (none).
   *  shadowBlur is in device pixels, so it is scaled by the surface's dpr. */
  function glow(s, t, color) {
    s.ctx.shadowBlur = color && t.glow ? t.glow * s.dpr : 0;
    s.ctx.shadowColor = color && t.glow ? color : 'transparent';
  }

  /** A '#rrggbb' or '#rgb' colour taken k of the way toward a warm white;
   *  anything else comes back as it was. */
  function towardWhite(color, k) {
    let h = String(color).trim().replace('#', '');
    if (/^[0-9a-f]{3}$/i.test(h)) h = h.replace(/./g, '$&$&');
    if (!/^[0-9a-f]{6}$/i.test(h)) return color;
    const to = [246, 255, 228];
    const c = [0, 2, 4].map((i, j) => Math.round(parseInt(h.slice(i, i + 2), 16) * (1 - k) + to[j] * k));
    return `rgb(${c[0]},${c[1]},${c[2]})`;
  }

  /** A live trace's white-hot core: the path just stroked, stroked again
   *  thinner in its colour taken toward white, with a tight glow in the
   *  colour, so the colour sits around it. Needs --chart-hot; call it before
   *  anything else touches the path. */
  function hotCore(s, t, color, width) {
    if (!t.hot) return;
    const ctx = s.ctx;
    ctx.save();
    ctx.strokeStyle = towardWhite(color, t.hot);
    ctx.lineWidth = Math.max(0.9, width * 0.55);
    ctx.shadowColor = color;
    ctx.shadowBlur = 3 * s.dpr;
    ctx.stroke();
    ctx.restore();
  }

  const _boxHeight = new WeakMap();
  const _boxRO = typeof ResizeObserver === 'function'
    ? new ResizeObserver((entries) => {
        for (const e of entries) _boxHeight.set(e.target, Math.floor(e.contentRect.height));
      })
    : null;

  /** Set up a HiDPI canvas and return its 2d context plus CSS-pixel size. */
  function surface(canvas, cssHeight) {
    const dpr = global.devicePixelRatio || 1;
    const w = canvas.clientWidth || (canvas.parentElement && canvas.parentElement.clientWidth) || 400;
    let h = cssHeight || canvas.clientHeight || 220;
    const box = canvas.parentElement;
    if (box && box.classList.contains('chart-fill')) {
      if (box.style.minHeight !== h + 'px') box.style.minHeight = h + 'px';
      let bhCached = _boxHeight.get(box);
      if (bhCached === undefined) {
        bhCached = Math.floor(box.getBoundingClientRect().height);
        _boxHeight.set(box, bhCached);
        if (_boxRO) _boxRO.observe(box);
      }
      h = Math.max(h, bhCached);
    }
    // Assigning either bitmap dimension clears the canvas and reallocates its
    // backing store. Hover redraws keep the same size, even under the CRT
    // filter, so only do that work when the layout or pixel ratio changes.
    const bw = Math.round(w * dpr), bh = Math.round(h * dpr);
    if (canvas.width !== bw) canvas.width = bw;
    if (canvas.height !== bh) canvas.height = bh;
    if (canvas.style.height !== h + 'px') canvas.style.height = h + 'px';
    const ctx = canvas.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    return { ctx, w, h, dpr };
  }

  /** "Nice" axis ticks: 1/2/5 x 10^n covering [lo, hi]. */
  function ticks(lo, hi, target) {
    if (!isFinite(lo) || !isFinite(hi) || hi <= lo) return [lo || 0];
    const raw = (hi - lo) / Math.max(2, target || 5);
    const mag = Math.pow(10, Math.floor(Math.log10(raw)));
    const norm = raw / mag;
    const step = (norm >= 5 ? 10 : norm >= 2 ? 5 : norm >= 1 ? 2 : 1) * mag;
    const out = [];
    for (let v = Math.ceil(lo / step) * step; v <= hi + step * 1e-9; v += step) {
      out.push(Math.abs(v) < step * 1e-9 ? 0 : v);
    }
    return out;
  }

  const fmtNum = (v, digits) => {
    if (v === null || v === undefined || !isFinite(v)) return '-';
    const a = Math.abs(v);
    if (digits !== undefined) return v.toFixed(digits);
    if (a >= 1000) return Math.round(v).toLocaleString();
    if (a >= 100) return v.toFixed(0);
    if (a >= 10) return v.toFixed(1);
    if (a >= 1) return v.toFixed(2);
    if (a === 0) return '0';
    return v.toFixed(3);
  };

  /** Draw order for a highlighted series.
   *
   * Overlapping series are a real problem on the crosshair and the recoil
   * cone: whatever happens to be drawn last wins, and the one you are trying
   * to read is usually underneath. Hovering its legend entry lifts it to the
   * top and mutes the rest, so comparing five guns stops being guesswork.
   * Keeps each series' original index so palette fallbacks stay stable.
   */
  function order(series, highlight) {
    const rows = series.map((s, i) => ({
      s, i,
      lit: !!highlight && s.label === highlight,
      dim: !!highlight && s.label !== highlight,
    }));
    return rows.filter((r) => !r.lit).concat(rows.filter((r) => r.lit));
  }

  /* ── linked hover ────────────────────────────────────────────── */

  /**
   * Charts that answer the same question along the same axis.
   *
   * Damage, shots-to-kill and time-to-kill are all read at a range; the recoil
   * plots are all read at a shot number. Asking "and what happens at 21 m"
   * should be one gesture, not three, so hovering any member marks the same
   * place on the rest. Membership is keyed by mount as well as subject, so the
   * compact copies beside the stat rows do not answer the tab's pointer.
   */
  const _groups = new Map();

  function joinGroup(chart, name) {
    if (chart._group === name) return;
    if (chart._group && _groups.has(chart._group)) _groups.get(chart._group).delete(chart);
    chart._group = name || null;
    if (!name) return;
    if (!_groups.has(name)) _groups.set(name, new Set());
    const group = _groups.get(name);
    // Whatever a rebuild threw away goes as its replacement arrives, so a
    // group nobody hovers does not hold every old canvas's bitmap either.
    for (const other of group) if (!other.canvas.isConnected) { group.delete(other); other._group = null; }
    group.add(chart);
  }

  function broadcast(chart, value) {
    if (!chart._group || !_groups.has(chart._group)) return;
    const group = _groups.get(chart._group);
    for (const other of Array.from(group)) {
      // The stat drawers rebuild their charts on every comparison change and
      // gun switch, and nothing else ever took the old ones out of here: each
      // pointer move over a drawer's chart repainted detached charts from prior
      // rebuilds off-DOM, causing noticeable lag when comparing multiple guns. A
      // chart that is drawn again rejoins through configure().
      if (!other.canvas.isConnected) { group.delete(other); other._group = null; continue; }
      if (other === chart || other._linked === value) continue;
      other._linked = value;
      if (other._redraw) other._redraw();
    }
  }

  /* ── shared plot frame ───────────────────────────────────────── */

  class Plot {
    /**
     * @param {HTMLCanvasElement} canvas
     * @param {object} opt  {height, pad, xLabel, yLabel, xFormat, yFormat,
     *                       xMin,xMax,yMin,yMax, yZero, grid}
     */
    constructor(canvas, opt) {
      this.canvas = canvas;
      this.hover = null;
      this.configure(opt);
      this._bindHover();
    }

    /** Re-arm an existing instance for a fresh draw.
     *
     * Charts are redrawn on every edit, and a new instance per redraw would
     * bind another pair of mouse listeners to the same canvas each time --
     * after an afternoon's tuning a single mousemove would repaint the thing
     * fifty times over. So the instance is kept and reconfigured instead, and
     * the options are rebuilt from scratch because _paint writes derived
     * limits back into them.
     */
    configure(opt) {
      this.t = theme();
      // The margins exist to hold the axis numbers; with the numbers inside the
      // plot they shrink to a hairline. A chart that asks for its own keeps it.
      const pads = this.t.inside ? { padL: 2, padR: 2, padT: 2, padB: 2 }
                                 : { padL: 52, padR: 12, padT: 10, padB: 34 };
      this.opt = Object.assign({
        height: 220, xLabel: '', yLabel: '', grid: true, yZero: true,
      }, pads, opt || {});
      joinGroup(this, this.opt.sync);
      return this;
    }

    /** Every chart can be told to stop animating, whether or not it does --
     *  callers park a whole mount at once and should not have to know which of
     *  its panels happens to have a loop running. */
    stopAnim() { return this; }

    /** What this chart's pointer means to the rest of its group. Overridden
     *  where the x axis is not the shared quantity. */
    _syncValue() {
      const h = this.hover, b = this.box;
      if (!h || !b || h.x < b.x0 || h.x > b.x1) return null;
      return this.ux(h.x);
    }

    _bindHover() {
      if (this._bound) return;
      this._bound = true;
      let timer = null, raf = null, last = 0;
      const paint = () => {
        last = performance.now();
        if (!this.canvas.isConnected) return;
        if (this._redraw) this._redraw();
        broadcast(this, this._syncValue());
      };
      const schedule = () => {
        if (timer !== null || raf !== null) return;
        // A fast pointer can deliver several moves per refresh, especially on
        // high-rate mice. One paint updates this chart and every linked chart.
        const wait = Math.max(0, 1000 / 60 - (performance.now() - last));
        timer = setTimeout(() => {
          timer = null;
          raf = global.requestAnimationFrame(() => { raf = null; paint(); });
        }, wait);
      };
      const move = (e) => {
        const r = this.canvas.getBoundingClientRect();
        this.hover = { x: e.clientX - r.left, y: e.clientY - r.top };
        this._linked = null;
        schedule();
      };
      this.canvas.addEventListener('mousemove', move);
      this.canvas.addEventListener('mouseleave', () => {
        if (timer !== null) { clearTimeout(timer); timer = null; }
        if (raf !== null) { global.cancelAnimationFrame(raf); raf = null; }
        this.hover = null;
        this._linked = null;
        paint();
      });
    }

    _frame(cssHeight) {
      const s = surface(this.canvas, cssHeight || this.opt.height);
      const o = this.opt;
      this.s = s;
      // The traces' runs, which the words on the plot keep off; a line chart
      // sets them once it has its scales (LineChart._paint).
      this._runs = null;
      this.box = {
        x0: o.padL, y0: o.padT,
        x1: s.w - o.padR, y1: s.h - o.padB,
        get w() { return this.x1 - this.x0; },
        get h() { return this.y1 - this.y0; },
      };
      return s;
    }

    _scales(xs, ys) {
      const o = this.opt;
      let xMin = o.xMin !== undefined ? o.xMin : Math.min(...xs);
      let xMax = o.xMax !== undefined ? o.xMax : Math.max(...xs);
      let yMin = o.yMin !== undefined ? o.yMin : Math.min(...ys);
      let yMax = o.yMax !== undefined ? o.yMax : Math.max(...ys);
      if (o.yZero && o.yMin === undefined) yMin = Math.min(0, yMin);
      if (!isFinite(xMin) || !isFinite(xMax)) { xMin = 0; xMax = 1; }
      if (!isFinite(yMin) || !isFinite(yMax)) { yMin = 0; yMax = 1; }
      if (xMax === xMin) xMax = xMin + 1;
      if (yMax === yMin) yMax = yMin + 1;
      if (o.yMax === undefined) yMax += (yMax - yMin) * 0.08;
      this.xMin = xMin; this.xMax = xMax; this.yMin = yMin; this.yMax = yMax;
      const b = this.box;
      this.px = (v) => b.x0 + (v - xMin) / (xMax - xMin) * b.w;
      this.py = (v) => b.y1 - (v - yMin) / (yMax - yMin) * b.h;
      this.ux = (p) => xMin + (p - b.x0) / b.w * (xMax - xMin);
    }

    _axes() {
      const { ctx } = this.s, b = this.box, t = this.t, o = this.opt;
      this._axisRects = [];
      ctx.save();
      ctx.fillStyle = t.plot;
      ctx.fillRect(b.x0, b.y0, b.w, b.h);

      const xt = ticks(this.xMin, this.xMax, Math.max(3, Math.round(b.w / 78)));
      // With the numbers on the glass a short plot asks for one more: at 3,
      // a 100 px plot of 0-60 damage got its lines at 0 and 50 and no number
      // anywhere clear to print.
      const yt = ticks(this.yMin, this.yMax, Math.max(t.inside ? 4 : 3, Math.round(b.h / 42)));
      ctx.font = t.mono;
      ctx.strokeStyle = t.lineSoft;
      ctx.lineWidth = 1;

      if (o.grid) {
        ctx.beginPath();
        for (const v of xt) { const x = Math.round(this.px(v)) + .5; ctx.moveTo(x, b.y0); ctx.lineTo(x, b.y1); }
        for (const v of yt) { const y = Math.round(this.py(v)) + .5; ctx.moveTo(b.x0, y); ctx.lineTo(b.x1, y); }
        ctx.stroke();
      }

      ctx.strokeStyle = t.line;
      ctx.beginPath();
      ctx.moveTo(b.x0 + .5, b.y0); ctx.lineTo(b.x0 + .5, b.y1); ctx.lineTo(b.x1, b.y1 + .5);
      ctx.stroke();

      if (t.inside) {
        this._insideLabels(xt, yt);
        ctx.restore();
        return;
      }
      ctx.fillStyle = t.faint;
      ctx.textAlign = 'center'; ctx.textBaseline = 'top';
      for (const v of xt) ctx.fillText((o.xFormat || fmtNum)(v), this.px(v), b.y1 + 6);
      ctx.textAlign = 'right'; ctx.textBaseline = 'middle';
      for (const v of yt) ctx.fillText((o.yFormat || fmtNum)(v), b.x0 - 7, this.py(v));

      ctx.fillStyle = t.dim;
      if (o.xLabel) { ctx.textAlign = 'center'; ctx.textBaseline = 'bottom'; ctx.fillText(o.xLabel, (b.x0 + b.x1) / 2, this.s.h - 1); }
      if (o.yLabel) {
        ctx.save(); ctx.translate(10, (b.y0 + b.y1) / 2); ctx.rotate(-Math.PI / 2);
        ctx.textAlign = 'center'; ctx.textBaseline = 'top'; ctx.fillText(o.yLabel, 0, 0); ctx.restore();
      }
      ctx.restore();
    }

    /** The numbers on the glass: x values along the bottom (the last one with
     *  its unit), the x axis's name above them on the right (else the left),
     *  the y axis's in
     *  the top-left corner, y values along the left edge just above their
     *  gridlines. Each but the x values goes where it is clear of the traces
     *  and of the words already set -- the y axis's name a row or two lower,
     *  a y value under its gridline -- else it is left out so labels never
     *  overlap a plotted curve or become illegible. */
    _insideLabels(xt, yt) {
      const { ctx } = this.s, b = this.box, t = this.t, o = this.opt, runs = this._runs || [];
      const taken = this._axisRects;
      // The first of `spots` ([x, y, align, baseline]) that is clear; `must`
      // takes the first regardless.
      const put = (text, spots, must) => {
        for (const [x, y, align, base] of spots) {
          const w = ctx.measureText(text).width;
          const l = align === 'left' ? x : align === 'right' ? x - w : x - w / 2, top = base === 'top' ? y : y - 12;
          const r = { x0: l - 2, x1: l + w + 2, y0: top, y1: top + 12 };
          if (!must && (r.y0 < b.y0 + 1 || r.y1 > b.y1 - 1 || taken.some((q) => meets(r, q))
              || runs.some((g) => segHits(g, r.x0, r.y0 - 2, r.x1, r.y1 + 2)))) continue;
          taken.push(r);
          ctx.textAlign = align; ctx.textBaseline = base;
          ctx.fillText(text, x, y);
          return;
        }
      };
      ctx.font = t.mono;
      ctx.fillStyle = t.faint;
      xt.forEach((v, i) => {
        const x = this.px(v);
        const text = (o.xFormat || fmtNum)(v) + (i === xt.length - 1 && o.xUnit ? o.xUnit : '');
        const w = ctx.measureText(text).width;
        const a = x - w / 2 < b.x0 + 4 ? 'left' : x + w / 2 > b.x1 - 4 ? 'right' : 'center';
        put(text, [[a === 'left' ? Math.max(x, b.x0) + 4 : a === 'right' ? Math.min(x, b.x1) - 4 : x, b.y1 - 3, a, 'bottom']], true);
      });
      ctx.fillStyle = t.dim;
      if (o.xLabel) put(o.xLabel, [[b.x1 - 4, b.y1 - 17, 'right', 'bottom'], [b.x0 + 4, b.y1 - 17, 'left', 'bottom']]);
      if (o.yLabel) put(o.yLabel, [4, 18, 32].map((dy) => [b.x0 + 4, b.y0 + dy, 'left', 'top']));
      ctx.fillStyle = t.faint;
      for (const v of yt) {
        const y = this.py(v);
        put((o.yFormat || fmtNum)(v), [[b.x0 + 4, y - 2, 'left', 'bottom'], [b.x0 + 4, y + 2, 'left', 'top']]);
      }
    }

    _tooltip(lines, x, y) {
      if (!lines.length) return;
      const { ctx } = this.s, b = this.box, t = this.t;
      ctx.save();
      ctx.font = t.mono;
      const wid = Math.max(...lines.map((l) => ctx.measureText(l.text).width + (l.color ? 28 : 16)));
      const hei = lines.length * 14 + 10;
      let bx = x + 12, by = y - hei - 8;
      if (bx + wid > b.x1) bx = x - wid - 12;
      if (by < b.y0) by = y + 12;
      // Above the pointer, else below it -- but on a short chart with several
      // weapons compared the box fits neither, and it used to be drawn off the
      // bottom edge with the last rows simply missing. Five series make a
      // taller tooltip than a 140px chart in a stat drawer is tall. Clamp it
      // into the canvas: covering some of the plot loses nothing, and losing
      // rows off the edge silently answers the wrong question.
      const s = this.s;
      bx = Math.max(2, Math.min(bx, s.w - wid - 2));
      by = Math.max(2, Math.min(by, s.h - hei - 2));
      ctx.fillStyle = t.tipBg;
      ctx.strokeStyle = t.tipBorder;
      ctx.beginPath();
      if (ctx.roundRect) ctx.roundRect(bx, by, wid, hei, 5); else ctx.rect(bx, by, wid, hei);
      ctx.fill(); ctx.stroke();
      ctx.textAlign = 'left'; ctx.textBaseline = 'middle';
      lines.forEach((l, i) => {
        const ly = by + 12 + i * 14;
        if (l.color) { ctx.fillStyle = l.color; ctx.fillRect(bx + 7, ly - 4, 7, 7); }
        ctx.fillStyle = l.color ? t.tipText : t.tipDim;
        ctx.fillText(l.text, bx + (l.color ? 19 : 8), ly);
      });
      ctx.restore();
    }
  }

  /* ── line / step chart ───────────────────────────────────────── */

  class LineChart extends Plot {
    /** A read head at x: the trace drawn lit up to there and faint after it,
     *  with a dot at the head, and repainted now. null takes it away. Set per
     *  animation frame by whatever owns the clock (the bloom, for the Field
     *  Unit's spread-while-firing scope). */
    setPlayhead(x) {
      const v = x === null || x === undefined ? null : x;
      if (v === this._play) return this;
      this._play = v;
      if (this.series) this._paint();
      return this;
    }

    /** series: [{label, color, points:[{x,y}], step, dashed, fill, width}] */
    draw(series) {
      this.series = series.filter((s) => s.points && s.points.length);
      this._redraw = () => this._paint();
      this._paint();
      return this;
    }

    _paint() {
      const vis = this.series.filter((s) => !s.hidden);
      this._frame();
      const xs = [], ys = [];
      for (const s of vis) {
        for (const p of s.points) { xs.push(p.x); ys.push(p.y); }
        // A band must fit inside the axes or it gets clipped and reads as a
        // narrower spread than it is.
        for (const p of (s.band || [])) { xs.push(p.x); ys.push(p.lo); ys.push(p.hi); }
      }
      if (!xs.length) { this._scales([0, 1], [0, 1]); this._axes(); return; }
      this._scales(xs, ys);
      this._runs = traceRuns(vis, this.px, this.py);
      this._axes();

      const { ctx } = this.s, b = this.box;
      ctx.save();
      ctx.beginPath(); ctx.rect(b.x0, b.y0, b.w, b.h); ctx.clip();

      // Bands first, all of them, so no series' spread hides another's line.
      order(vis, this.opt.highlight).forEach(({ s, i, dim }) => {
        if (!s.band || s.band.length < 2) return;
        const color = s.color || PALETTE[i % PALETTE.length];
        ctx.save();
        ctx.globalAlpha = dim ? 0.05 : 0.13;
        ctx.fillStyle = color;
        ctx.beginPath();
        s.band.forEach((p, j) => {
          const x = this.px(p.x), y = this.py(p.hi);
          j ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
        });
        for (let j = s.band.length - 1; j >= 0; j--) {
          ctx.lineTo(this.px(s.band[j].x), this.py(s.band[j].lo));
        }
        ctx.closePath();
        ctx.fill();
        ctx.restore();
      });

      // The path of a series, optionally only as far as x = upto (interpolated
      // into the segment it ends in). Returns the last point drawn.
      const path = (s, upto) => {
        ctx.beginPath();
        let last = null;
        for (let j = 0; j < s.points.length; j++) {
          const p = s.points[j];
          if (upto !== undefined && p.x > upto) {
            if (last) {
              const f = s.step ? 0 : (upto - last.x) / ((p.x - last.x) || 1);
              const yv = last.y + (p.y - last.y) * f;
              ctx.lineTo(this.px(upto), this.py(yv));
              last = { x: upto, y: yv };
            }
            break;
          }
          const x = this.px(p.x), y = this.py(p.y);
          if (j === 0) ctx.moveTo(x, y);
          else if (s.step) { ctx.lineTo(x, this.py(s.points[j - 1].y)); ctx.lineTo(x, y); }
          else ctx.lineTo(x, y);
          last = p;
        }
        return last;
      };
      const play = this._play;
      if (play !== null && play !== undefined) {
        // the read head: a faint vertical line where "now" is
        const hx = Math.round(this.px(Math.min(play, this.xMax))) + .5;
        ctx.strokeStyle = this.t.line; ctx.lineWidth = 1;
        ctx.beginPath(); ctx.moveTo(hx, b.y0); ctx.lineTo(hx, b.y1); ctx.stroke();
      }

      order(vis, this.opt.highlight).forEach(({ s, i, lit, dim }) => {
        const color = s.color || PALETTE[i % PALETTE.length];
        ctx.globalAlpha = dim ? 0.28 : 1;
        ctx.strokeStyle = color;
        ctx.lineWidth = (s.width || 2) + (lit ? 1.4 : 0);
        ctx.setLineDash(s.dashed ? [5, 4] : []);
        ctx.lineJoin = 'round';
        if (play !== null && play !== undefined) {
          // Played back: the whole trace faint, the part already fired lit and
          // glowing, a bright dot where the cone is now.
          ctx.globalAlpha = (dim ? 0.28 : 1) * 0.3;
          path(s); ctx.stroke();
          ctx.globalAlpha = dim ? 0.28 : 1;
          ctx.save();
          ctx.shadowColor = color; ctx.shadowBlur = 6;
          const head = path(s, play); ctx.stroke();
          if (!dim && !s.dashed) hotCore(this.s, this.t, color, ctx.lineWidth);
          ctx.restore();
          if (head) {
            ctx.fillStyle = '#E6FFB0';
            ctx.beginPath(); ctx.arc(this.px(head.x), this.py(head.y), 3.2, 0, 7); ctx.fill();
          }
          ctx.globalAlpha = 1;
          return;
        }
        glow(this.s, this.t, color);
        path(s);
        ctx.stroke();
        // Stock lines are dashed and faded ones are compared-away: those stay
        // coloured, as the scope's ghost lines stay green.
        if (!dim && !s.dashed) hotCore(this.s, this.t, color, ctx.lineWidth);
        glow(this.s, this.t, null);
        if (s.fill) {
          ctx.lineTo(this.px(s.points[s.points.length - 1].x), this.py(this.yMin));
          ctx.lineTo(this.px(s.points[0].x), this.py(this.yMin));
          ctx.closePath();
          ctx.globalAlpha = 0.10; ctx.fillStyle = color; ctx.fill(); ctx.globalAlpha = 1;
        }
        if (s.markers) {
          ctx.fillStyle = color;
          glow(this.s, this.t, color);
          for (const p of s.points) { ctx.beginPath(); ctx.arc(this.px(p.x), this.py(p.y), lit ? 3.2 : 2.4, 0, 7); ctx.fill(); }
          glow(this.s, this.t, null);
        }
        ctx.globalAlpha = 1;
      });
      ctx.setLineDash([]);
      ctx.restore();

      // Vertical marker lines (damage-range breakpoints and the like). Every
      // line is drawn, in its gun's colour; a label only where it fits. With
      // a few guns compared the labels all landed on one row and printed
      // over each other until none could be read. Now each tries a row, then
      // the next, left of its line if not right, and gives up rather than
      // overprint -- the pointer on a line names it (_hoverReadout). The
      // highlighted gun's labels go first, then the ones the caller marked
      // primary (the gun in the editor), then the rest in order.
      if (this.opt.marks) {
        const hl = this.opt.highlight;
        const muted = (m) => !!hl && !!m.key && m.key !== hl;
        ctx.save();
        ctx.setLineDash([3, 3]);
        for (const m of this.opt.marks) {
          const x = Math.round(this.px(m.x)) + .5;
          if (x < b.x0 || x > b.x1) continue;
          ctx.globalAlpha = muted(m) ? 0.3 : 0.85;
          ctx.strokeStyle = m.color || this.t.faint;
          ctx.beginPath(); ctx.moveTo(x, b.y0); ctx.lineTo(x, b.y1); ctx.stroke();
        }
        ctx.restore();
        if (b.w >= 300) {
          const pri = (m) => (hl && m.key === hl ? 0 : m.primary ? 1 : 2);
          const order = this.opt.marks.map((m, n) => ({ m, n }))
            .sort((a, c) => pri(a.m) - pri(c.m) || a.n - c.n);
          // With guns compared, one gun's lines are named: the one lifted from
          // the legend, else the one in the editor, else the first. Every gun
          // naming its own stacked colliding labels over each other's curves;
          // the rest are named under the pointer. Each name is set on a patch of the plot's ground, so the
          // dashed lines do not run through its letters.
          const keys = new Set(this.opt.marks.map((m) => m.key).filter(Boolean));
          const named = keys.size < 2 ? null
            : hl && keys.has(hl) ? hl : (this.opt.marks.find((m) => m.primary) || this.opt.marks.find((m) => m.key)).key;
          // Rows along the top, then along the foot above the numbers. A spot
          // is taken only clear of the names already placed, of the numbers
          // on the glass and of every trace, so a label patch never obscures
          // the curve it names.
          const lh = 13, foot = b.h - (this.t.inside ? 17 : 4) - lh;
          const rows = (this.t.inside ? [18, 32, 46] : [2, 16, 30]).concat([foot, foot - 14])
            .filter((dy) => dy >= 0 && dy + lh <= b.h);
          const runs = this._runs || [], taken = this._axisRects || [];
          const placed = [];
          ctx.save();
          ctx.font = this.t.mono; ctx.textBaseline = 'top'; ctx.textAlign = 'left';
          for (const { m } of order) {
            const x = this.px(m.x);
            if (!m.label || x < b.x0 || x > b.x1) continue;
            if (named && m.key !== named) continue;
            const w = ctx.measureText(m.label).width;
            let spot = null;
            for (const dy of rows) {
              for (const lx of [x + 3, x - 3 - w]) {
                if (lx < b.x0 + 2 || lx + w > b.x1 - 2) continue;
                const r = { x0: lx - 3, x1: lx + w + 3, y0: b.y0 + dy, y1: b.y0 + dy + lh };
                if (placed.some((q) => meets(r, q)) || taken.some((q) => meets(r, q))
                    || runs.some((g) => segHits(g, r.x0, r.y0 - 3, r.x1, r.y1 + 2))) continue;
                spot = { lx, r };
                break;
              }
              if (spot) break;
            }
            if (!spot) continue;
            placed.push(spot.r);
            ctx.globalAlpha = 0.85;
            ctx.fillStyle = this.t.inset;
            ctx.fillRect(spot.r.x0, spot.r.y0 - 1, spot.r.x1 - spot.r.x0, spot.r.y1 - spot.r.y0 + 1);
            ctx.globalAlpha = muted(m) ? 0.35 : 1;
            ctx.fillStyle = m.color || this.t.faint;
            ctx.fillText(m.label, spot.lx, spot.r.y0);
          }
          ctx.restore();
          this._markLabels = placed.length;
        }
      }

      this._hoverReadout(vis);
      this._linkedReadout(vis);
    }

    /** The same marker the pointer would draw, at a place another chart in the
     *  group is pointing at. Same code path, so the two always agree. */
    _linkedReadout(vis) {
      if (this.hover || this._linked === null || this._linked === undefined) return;
      const b = this.box, x = this.px(this._linked);
      if (!(x >= b.x0 && x <= b.x1)) return;
      this.hover = { x, y: b.y0 + 14 };
      this._hoverReadout(vis);
      this.hover = null;
    }

    _hoverReadout(vis) {
      const h = this.hover, b = this.box;
      if (!h || h.x < b.x0 || h.x > b.x1 || h.y < b.y0 || h.y > b.y1) return;
      const { ctx } = this.s;
      const xv = this.ux(h.x);
      const lines = [{ text: (this.opt.xFormat || fmtNum)(xv) + (this.opt.xUnit || '') }];
      // A marker line under the pointer is named here, whether or not its
      // label found room on the plot.
      for (const m of (this.opt.marks || [])) {
        if (!m.label || Math.abs(this.px(m.x) - h.x) > 5) continue;
        lines.push({ color: m.color, text: `${m.key ? m.key + ' \u00b7 ' : ''}${m.label} `
          + `${(this.opt.xFormat || fmtNum)(m.x)}${this.opt.xUnit || ''}` });
      }
      ctx.save();
      ctx.strokeStyle = this.t.line; ctx.setLineDash([2, 3]);
      ctx.beginPath(); ctx.moveTo(h.x, b.y0); ctx.lineTo(h.x, b.y1); ctx.stroke();
      ctx.setLineDash([]);
      vis.forEach((s, i) => {
        const color = s.color || PALETTE[i % PALETTE.length];
        const p = nearestByX(s.points, xv, s.step);
        if (!p) return;
        ctx.fillStyle = color;
        ctx.beginPath(); ctx.arc(this.px(p.x), this.py(p.y), 3.2, 0, 7); ctx.fill();
        const bp = s.band && nearestByX(s.band, xv, false);
        const spread = bp ? `  (${(this.opt.yFormat || fmtNum)(bp.lo)}…`
          + `${(this.opt.yFormat || fmtNum)(bp.hi)})` : '';
        lines.push({ color, text: `${s.label}  ${(this.opt.yFormat || fmtNum)(p.y)}`
          + `${this.opt.yUnit || ''}${spread}` });
      });
      ctx.restore();
      this._tooltip(lines, h.x, h.y);
    }
  }

  function nearestByX(points, xv, step) {
    if (!points.length) return null;
    if (step) {
      let best = points[0];
      for (const p of points) if (p.x <= xv) best = p;
      return best;
    }
    let best = points[0], bd = Infinity;
    for (const p of points) { const d = Math.abs(p.x - xv); if (d < bd) { bd = d; best = p; } }
    return best;
  }

  /** The runs each series is drawn along, in pixels: [x1, y1, x2, y2], a
   *  step series as its flats and its risers. */
  function traceRuns(series, px, py) {
    const runs = [];
    for (const s of series) {
      let a = null;
      for (const p of s.points) {
        const q = [px(p.x), py(p.y)];
        if (a && s.step) runs.push([a[0], a[1], q[0], a[1]], [q[0], a[1], q[0], q[1]]);
        else if (a) runs.push([a[0], a[1], q[0], q[1]]);
        a = q;
      }
    }
    return runs;
  }

  /** Whether two boxes {x0, x1, y0, y1} overlap. */
  const meets = (r, q) => r.x0 < q.x1 && r.x1 > q.x0 && r.y0 < q.y1 && r.y1 > q.y0;

  /** Whether run g passes through the box l, t, r, b (Liang-Barsky). */
  function segHits(g, l, t, r, b) {
    const dx = g[2] - g[0], dy = g[3] - g[1];
    let u0 = 0, u1 = 1;
    for (const [p, q] of [[-dx, g[0] - l], [dx, r - g[0]], [-dy, g[1] - t], [dy, b - g[1]]]) {
      if (p === 0) { if (q < 0) return false; continue; }
      const u = q / p;
      if (p < 0) { if (u > u1) return false; if (u > u0) u0 = u; }
      else { if (u < u0) return false; if (u < u1) u1 = u; }
    }
    return true;
  }

  /* ── scatter with envelope (the recoil plot) ─────────────────── */

  class ScatterChart extends Plot {
    /**
     * Play the pattern back at the rate it was fired, on a loop.
     *
     * A recoil trace read all at once is a diagram. Watched at the gun's own
     * rate it is the thing you are actually trying to control -- you can see
     * the first three rounds land together and the rest walk away. Points need
     * a `t`; the axes are always scaled to the whole burst so the frame does
     * not jump around underneath the animation.
     */
    play(cycle, resume) {
      this._cycle = Math.max(0.2, cycle || 1);
      if (!resume || this._upTo === null || this._upTo === undefined) this._upTo = 0;
      this._t0 = now() - this._upTo * 1000;
      this.stopAnim();
      // Each loop carries the generation it was started in. Cancelling by
      // frame handle alone is not enough: a tick stores its next handle over
      // whatever is there, so two loops running at once erase each other's
      // handle and neither can be stopped again. An orphan then survives every
      // redraw, and with several of them the wrap test misfires and the burst
      // re-rolls part way through its own animation.
      const gen = ++this._gen;
      const tick = () => {
        if (gen !== this._gen) return;
        if (!this.canvas.isConnected) { this.stopAnim(); return; }
        if (document.hidden || !document.hasFocus()) {
          this._raf = null;
          if (!this._onFocus) {
            this._onFocus = () => {
              if (gen !== this._gen || !this.canvas.isConnected) return;
              if (document.hidden || !document.hasFocus()) return;
              this._raf = global.requestAnimationFrame(tick);
            };
            global.addEventListener('focus', this._onFocus);
            document.addEventListener('visibilitychange', this._onFocus);
          }
          return;
        }
        const t = ((now() - this._t0) / 1000) % this._cycle;
        const looped = t < this._upTo - this._cycle * 0.5;
        this._upTo = t;
        this._paint();
        this._raf = global.requestAnimationFrame(tick);
        if (looped && this.opt.onLoop) this.opt.onLoop();
      };
      this._raf = global.requestAnimationFrame(tick);
      return this;
    }

    stopAnim() {
      this._gen = (this._gen || 0) + 1;
      if (this._raf !== null && this._raf !== undefined) global.cancelAnimationFrame(this._raf);
      this._raf = null;
      if (this._onFocus) {
        global.removeEventListener('focus', this._onFocus);
        document.removeEventListener('visibilitychange', this._onFocus);
        this._onFocus = null;
      }
      return this;
    }

    /** Stop animating and show the whole pattern again. */
    showAll() {
      this.stopAnim();
      this._upTo = null;
      this._paint();
      return this;
    }

    get playing() { return this._raf !== null && this._raf !== undefined; }

    /** series: [{label, color, points, cloud, envelope, path}] */
    draw(series) {
      this.series = series.filter((s) => (s.points && s.points.length)
        || (s.cloud && s.cloud.length) || (s.envelope && s.envelope.length));
      this._redraw = () => this._paint();
      this._paint();
      return this;
    }

    _paint() {
      const vis = this.series.filter((s) => !s.hidden);
      this._frame();
      const xs = [], ys = [];
      for (const s of vis) {
        for (const p of (s.points || [])) { xs.push(p.x); ys.push(p.y); }
        for (const p of (s.envelope || [])) { xs.push(p.x); ys.push(p.y); }
      }
      // The cloud is deliberately not allowed to set the scale: a handful of
      // freak samples would zoom the whole plot out and flatten the pattern.
      if (!xs.length) { this._scales([0, 1], [0, 1]); this._axes(); return; }

      let xMin = xs[0], xMax = xs[0], yMin = ys[0], yMax = ys[0];
      for (let i = 1; i < xs.length; i++) {
        if (xs[i] < xMin) xMin = xs[i];
        if (xs[i] > xMax) xMax = xs[i];
        if (ys[i] < yMin) yMin = ys[i];
        if (ys[i] > yMax) yMax = ys[i];
      }
      const xr = Math.max(Math.abs(xMin), Math.abs(xMax)) * 1.15 || 1;
      this.opt.xMin = -xr; this.opt.xMax = xr;
      this.opt.yMin = Math.min(0, yMin) - 0.05 * Math.abs(yMax || 1);
      this._scales(xs, ys);
      // The words on the plot keep off the shot paths and the shots: all of
      // the burst, so they hold still while it plays.
      this._runs = traceRuns(vis.filter((s) => s.path), this.px, this.py);
      for (const s of vis) for (const p of (s.points || [])) { const x = this.px(p.x), y = this.py(p.y); this._runs.push([x, y, x, y]); }
      this._axes();

      const { ctx } = this.s, b = this.box;
      ctx.save();
      ctx.beginPath(); ctx.rect(b.x0, b.y0, b.w, b.h); ctx.clip();

      // centre crosshair at the true aim point
      ctx.strokeStyle = this.t.line;
      ctx.setLineDash([2, 4]);
      const cx = Math.round(this.px(0)) + .5, cy = Math.round(this.py(0)) + .5;
      ctx.beginPath();
      ctx.moveTo(cx, b.y0); ctx.lineTo(cx, b.y1);
      ctx.moveTo(b.x0, cy); ctx.lineTo(b.x1, cy);
      ctx.stroke();
      ctx.setLineDash([]);

      order(vis, this.opt.highlight).forEach(({ s, i, lit, dim }) => {
        const color = s.color || PALETTE[i % PALETTE.length];
        const mute = dim ? 0.3 : 1;

        if (s.cloud && s.cloud.length) {
          ctx.fillStyle = color;
          ctx.globalAlpha = mute * Math.max(0.03, Math.min(0.22, 40 / s.cloud.length));
          for (const p of s.cloud) {
            ctx.fillRect(this.px(p.x) - 0.75, this.py(p.y) - 0.75, 1.5, 1.5);
          }
          ctx.globalAlpha = 1;
        }

        if (s.envelope && s.envelope.length > 2) {
          ctx.beginPath();
          s.envelope.forEach((p, j) => {
            const x = this.px(p.x), y = this.py(p.y);
            j ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
          });
          ctx.closePath();
          ctx.globalAlpha = mute * 0.11; ctx.fillStyle = color; ctx.fill();
          ctx.globalAlpha = mute * 0.55; ctx.strokeStyle = color; ctx.lineWidth = 1.2;
          ctx.setLineDash([4, 3]); ctx.stroke(); ctx.setLineDash([]);
          ctx.globalAlpha = 1;
        }

        const all = s.points || [];
        // Scales come from the whole burst above; only the drawing is clipped
        // to the clock, so the frame holds still while the pattern fills in.
        const pts = (this._upTo === null || this._upTo === undefined) ? all
          : all.filter((p) => p.t === undefined || p.t <= this._upTo);
        if (s.path && pts.length > 1) {
          ctx.strokeStyle = color; ctx.globalAlpha = mute * 0.75;
          ctx.lineWidth = lit ? 2.6 : 1.5;
          glow(this.s, this.t, color);
          ctx.beginPath();
          pts.forEach((p, j) => { const x = this.px(p.x), y = this.py(p.y); j ? ctx.lineTo(x, y) : ctx.moveTo(x, y); });
          ctx.stroke();
          if (!dim) hotCore(this.s, this.t, color, ctx.lineWidth);
          ctx.globalAlpha = 1;
        }
        ctx.fillStyle = color;
        glow(this.s, this.t, color);
        pts.forEach((p, j) => {
          ctx.globalAlpha = mute;
          const last = this._upTo !== null && this._upTo !== undefined
            && j === pts.length - 1 && pts.length < all.length;
          ctx.beginPath();
          ctx.arc(this.px(p.x), this.py(p.y), last ? 5 : (j === 0 ? 4 : 2.8), 0, 7);
          ctx.fill();
        });
        glow(this.s, this.t, null);
        // Numbers help with one or two guns, but crowd the pattern when more
        // are visible. The hover readout still names the nearest shot.
        if (vis.length <= 2 && pts.length > 2 && !dim) {
          ctx.font = this.t.mono; ctx.fillStyle = this.t.dim;
          ctx.textAlign = 'left'; ctx.textBaseline = 'bottom';
          const every = Math.max(1, Math.round(pts.length / 6));
          pts.forEach((p, j) => {
            if (j !== 0 && j !== pts.length - 1 && j % every) return;
            ctx.fillText(String(p.shot === undefined ? j + 1 : p.shot), this.px(p.x) + 5, this.py(p.y) - 3);
          });
        }
        ctx.globalAlpha = 1;
      });
      ctx.restore();

      if (this._upTo !== null && this._upTo !== undefined) {
        const bx0 = b.x0, bx1 = b.x1, by = b.y1 + 20;
        ctx.save();
        ctx.lineCap = 'butt'; ctx.lineWidth = 3;
        ctx.strokeStyle = this.t.line;
        ctx.beginPath(); ctx.moveTo(bx0, by); ctx.lineTo(bx1, by); ctx.stroke();
        ctx.strokeStyle = this.t.accent;
        ctx.beginPath(); ctx.moveTo(bx0, by);
        ctx.lineTo(bx0 + (bx1 - bx0) * Math.min(1, this._upTo / this._cycle), by);
        ctx.stroke();
        ctx.restore();
      }

      this._hoverReadout(vis);
      this._linkedReadout(vis);
    }

    /** A recoil plot is read at a shot number, not at an x position -- its x
     *  axis is degrees of drift -- so that is what it shares. */
    _syncValue() {
      const best = this._nearest();
      return best ? best.p.shot : null;
    }

    _nearest() {
      const h = this.hover, b = this.box;
      if (!h || h.x < b.x0 || h.x > b.x1 || h.y < b.y0 || h.y > b.y1) return null;
      let best = null, bd = 15 * 15;
      (this.series || []).filter((s) => !s.hidden).forEach((s, i) => {
        const color = s.color || PALETTE[i % PALETTE.length];
        for (const p of (s.points || [])) {
          const dx = this.px(p.x) - h.x, dy = this.py(p.y) - h.y;
          const d = dx * dx + dy * dy;
          if (d < bd) { bd = d; best = { p, s, color }; }
        }
      });
      return best;
    }

    _linkedReadout(vis) {
      if (this.hover || this._linked === null || this._linked === undefined) return;
      const want = Math.round(this._linked);
      const { ctx } = this.s;
      ctx.save();
      ctx.lineWidth = 1.5;
      vis.forEach((s, i) => {
        const p = (s.points || []).find((q) => q.shot === want);
        if (!p) return;
        ctx.strokeStyle = s.color || PALETTE[i % PALETTE.length];
        ctx.beginPath(); ctx.arc(this.px(p.x), this.py(p.y), 6, 0, 7); ctx.stroke();
      });
      ctx.restore();
    }

    _hoverReadout(vis) {
      const h = this.hover, b = this.box;
      if (!h || h.x < b.x0 || h.x > b.x1 || h.y < b.y0 || h.y > b.y1) return;
      let best = null, bd = 15 * 15;
      vis.forEach((s, i) => {
        const color = s.color || PALETTE[i % PALETTE.length];
        for (const p of (s.points || [])) {
          const dx = this.px(p.x) - h.x, dy = this.py(p.y) - h.y;
          const d = dx * dx + dy * dy;
          if (d < bd) { bd = d; best = { p, s, color }; }
        }
      });
      if (!best) return;
      const { ctx } = this.s;
      ctx.save();
      ctx.strokeStyle = best.color; ctx.lineWidth = 1.5;
      ctx.beginPath(); ctx.arc(this.px(best.p.x), this.py(best.p.y), 6, 0, 7); ctx.stroke();
      ctx.restore();
      this._tooltip([
        { color: best.color, text: best.s.label },
        { text: 'shot ' + (best.p.shot === undefined ? '-' : best.p.shot)
          + (best.p.t === undefined ? '' : `  ·  ${Math.round(best.p.t * 1000)} ms`) },
        { text: `${fmtNum(best.p.x)}° right, ${fmtNum(best.p.y)}° up` },
      ], h.x, h.y);
    }
  }

  /* ── crosshair widget ────────────────────────────────────────── */

  /** Shared furniture for the two reticle-shaped views: background, reference
   *  grid, the player-sized box, and the centre dot. */
  function reticleFrame(s, t, spec, scale) {
    const { ctx, w, h } = s;
    // padBottom reserves a strip the reticle must stay out of -- the bloom
    // chart puts its timeline there, and a cone drawn over it is unreadable.
    const cx = w / 2, cy = (h - (spec.padBottom || 0)) / 2;

    ctx.fillStyle = t.plot;
    ctx.fillRect(0, 0, w, h);

    ctx.strokeStyle = t.lineSoft;
    ctx.lineWidth = 1;
    ctx.beginPath();
    for (let x = cx % 40; x < w; x += 40) { ctx.moveTo(x + .5, 0); ctx.lineTo(x + .5, h); }
    for (let y = cy % 40; y < h; y += 40) { ctx.moveTo(0, y + .5); ctx.lineTo(w, y + .5); }
    ctx.stroke();

    // A human-scale reference: how big a player is at the quoted distance.
    // This is the thing every cone on the chart is judged against, so it has to
    // read at a glance. Outlined in --line it did not: that is a shade off the
    // grid it sits on. A wash of fill gives the eye a body rather than four
    // faint lines, and corner ticks mark it as a target without a heavy border
    // that would compete with the reticle drawn over it.
    if (spec.reference) {
      const rh = spec.reference.height * scale;
      // A figure to print instead of the box, where the look has one (Acid's
      // halftone soldier): the box's height, his own width.
      const fig = spec.reference.figure ? spec.reference.figure(rh, t) : null;
      const rw = fig ? fig.w : spec.reference.width * scale;
      const x = cx - rw / 2, y = cy - rh / 2;
      if (fig) {
        ctx.drawImage(fig.canvas, x, y, fig.w, rh);
      } else {
        ctx.save();
        ctx.globalAlpha = 0.09;
        ctx.fillStyle = t.dim;
        ctx.fillRect(x, y, rw, rh);
        ctx.globalAlpha = 0.75;
        ctx.strokeStyle = t.dim;
        ctx.lineWidth = 1;
        ctx.setLineDash([5, 4]);
        ctx.strokeRect(Math.round(x) + .5, Math.round(y) + .5, Math.round(rw), Math.round(rh));

        // Ticks are sized off the box and dropped once it is small: a wide cone
        // shrinks the whole picture to fit, and at twenty-odd pixels a corner
        // tick reaches most of the way to the next corner and reads as clutter.
        // The fill carries it from there.
        const tick = Math.min(13, rw * 0.3, rh * 0.3);
        if (rw >= 24 && rh >= 24) {
          ctx.setLineDash([]);
          ctx.globalAlpha = 1;
          ctx.lineWidth = 2;
          ctx.beginPath();
          for (const [sx, ex] of [[x, 1], [x + rw, -1]]) {
            for (const [sy, ey] of [[y, 1], [y + rh, -1]]) {
              ctx.moveTo(sx + ex * tick, sy); ctx.lineTo(sx, sy);
              ctx.lineTo(sx, sy + ey * tick);
            }
          }
          ctx.stroke();
        }
        ctx.restore();
      }

      // Under the box rather than over it. The series keys stack down the
      // top-left corner, and in a 250px card beside the stat rows a centred
      // label above the box lands straight on top of them -- which is where
      // this chart is now drawn as well as full size. Above is the fallback,
      // for a reference box too tall to have anything below it.
      ctx.font = t.mono; ctx.fillStyle = t.dim;
      ctx.textAlign = 'center';
      const below = y + rh + 5;
      if (below + 12 <= h - (spec.padBottom || 0)) {
        ctx.textBaseline = 'top';
        ctx.fillText(spec.reference.label, cx, below);
      } else {
        ctx.textBaseline = 'bottom';
        ctx.fillText(spec.reference.label, cx, Math.max(12, y - 5));
      }
    }
    return { cx, cy };
  }

  /** How much to shrink so the widest ring still fits inside the canvas.
   *
   * Reticle sizes arrive in real screen pixels for the chosen resolution, and
   * a bloomed shotgun at 1080p is wider than this card ever is. Clipping the
   * one series you are looking at is worse than drawing the lot smaller, so
   * everything shrinks together and the corner says by how much.
   */
  function fitScale(s, spec, maxSize) {
    const room = Math.min(s.w, s.h - (spec.padBottom || 0)) / 2 - 14;
    const want = spec.scale || 1;
    if (!(maxSize > 0) || spec.fit === false) return want;
    return Math.min(want, room / maxSize);
  }

  /** The scale a reticle chart would pick on this canvas, without drawing:
   *  fitScale at the canvas's width and the spec's height. Lets two charts
   *  agree on one scale before either paints (the crosshair and the bloom). */
  function reticleFit(canvas, spec, maxSize) {
    if (!canvas) return spec.scale || 1;
    const w = canvas.clientWidth || (canvas.parentElement && canvas.parentElement.clientWidth) || 400;
    return fitScale({ w, h: spec.height || 300 }, spec, maxSize);
  }

  /** A stack of keyed labels down the top-left corner, one per series. */
  function cornerLabels(s, t, rows) {
    const { ctx } = s;
    ctx.font = t.mono;
    ctx.textAlign = 'left'; ctx.textBaseline = 'top';
    let ly = 8;
    for (const r of rows) {
      if (!r.label) continue;
      ctx.globalAlpha = r.dim ? 0.4 : 1;
      ctx.fillStyle = r.color || t.accent;
      ctx.fillRect(8, ly + 3, 8, 8);
      ctx.fillStyle = r.lit ? t.text : t.dim;
      ctx.fillText(r.label, 22, ly);
      ly += 15;
      if (ly > s.h - 26) break;
    }
    ctx.globalAlpha = 1;
  }

  /**
   * A literal picture of the hipfire reticle: the resting gap, the fully-bloomed
   * gap, and where it sits after a given burst. Sizes come in already converted
   * to screen pixels by the backend so this stays dumb.
   *
   * ``spec.highlight`` names one series (matched against each ring's ``key``);
   * its rings are drawn last, over everything else, and the rest are muted.
   * Returns the scale actually applied.
   */
  function drawCrosshair(canvas, spec) {
    if (!canvas) return 1;
    const s = surface(canvas, spec.height || 300);
    const { ctx } = s;
    const t = theme();
    const all = spec.rings || [];
    const scale = fitScale(s, spec, Math.max(0, ...all.map((r) => r.gap)));
    const { cx, cy } = reticleFrame(s, t, spec, scale);

    // Widest first, so a tight reticle is never buried inside a wide one; then
    // the highlighted weapon's rings on top of the lot.
    const lit = (r) => !!spec.highlight && r.key === spec.highlight;
    const dimmed = (r) => !!spec.highlight && r.key !== spec.highlight;
    const rings = all.slice().sort((a, b) => (lit(a) - lit(b)) || (b.gap - a.gap));

    for (const r of rings) {
      const gap = r.gap * scale;
      const len = r.len !== undefined ? r.len * scale : Math.max(6, gap * 0.42);
      ctx.strokeStyle = r.color || t.accent;
      ctx.globalAlpha = (r.alpha !== undefined ? r.alpha : 1) * (dimmed(r) ? 0.25 : 1);
      ctx.lineWidth = (r.width || 2) + (lit(r) ? 1.4 : 0);
      ctx.setLineDash(r.dashed ? [4, 4] : []);
      glow(s, t, r.color || t.accent);
      ctx.beginPath();
      ctx.moveTo(cx, cy - gap); ctx.lineTo(cx, cy - gap - len);
      ctx.moveTo(cx, cy + gap); ctx.lineTo(cx, cy + gap + len);
      ctx.moveTo(cx - gap, cy); ctx.lineTo(cx - gap - len, cy);
      ctx.moveTo(cx + gap, cy); ctx.lineTo(cx + gap + len, cy);
      ctx.stroke();
      if (!dimmed(r) && !r.dashed) hotCore(s, t, r.color || t.accent, ctx.lineWidth);
      glow(s, t, null);
      ctx.setLineDash([]);
      ctx.globalAlpha = 1;
    }

    // centre dot
    ctx.fillStyle = t.dim;
    ctx.beginPath(); ctx.arc(cx, cy, 1.6, 0, 7); ctx.fill();

    cornerLabels(s, t, all.map((r) => ({
      label: r.label, color: r.color, lit: lit(r), dim: dimmed(r),
    })));
    if (scale < 0.995) {
      ctx.font = t.mono; ctx.fillStyle = t.faint;
      ctx.textAlign = 'right'; ctx.textBaseline = 'bottom';
      ctx.fillText('shown at ' + Math.round(scale * 100) + '% to fit', s.w - 8, s.h - 6);
    }
    return scale;
  }

  /* ── animated bloom ──────────────────────────────────────────── */

  const now = () => (global.performance ? global.performance.now() : Date.now());

  /** Linear read of a {t, px, deg} track at an arbitrary instant. */
  function sampleAt(points, t) {
    if (t <= points[0].t) return points[0];
    const last = points[points.length - 1];
    if (t >= last.t) return last;
    let lo = 0, hi = points.length - 1;
    while (hi - lo > 1) {
      const mid = (lo + hi) >> 1;
      if (points[mid].t <= t) lo = mid; else hi = mid;
    }
    const a = points[lo], b = points[hi];
    const f = b.t === a.t ? 0 : (t - a.t) / (b.t - a.t);
    return { t, px: a.px + (b.px - a.px) * f, deg: a.deg + (b.deg - a.deg) * f };
  }

  /** True for the brief window after a round goes off, for the muzzle flash. */
  function justFired(series, clock) {
    for (const st of (series.shots || [])) {
      if (clock >= st && clock < st + 0.04) return true;
    }
    return false;
  }

  /**
   * The cone as a growing circle, played in real time.
   *
   * The crosshair picture answers "how wide does it get"; this answers "how
   * fast", which is the question that actually decides whether a gun can be
   * held on a target. One instance owns the animation frame for its canvas, so
   * redrawing replaces the loop rather than stacking another one on top of it.
   */
  class BloomChart {
    constructor(canvas) {
      this.canvas = canvas;
      this.spec = null;
      this.cycle = 1;
      this._raf = null;
      this._t0 = 0;
      this._clock = 0;
      // Called with each series' cone at the instant just painted, for anything
      // that wants to follow the animation (the Field Unit look's meter).
      this.onFrame = null;
    }

    configure() { return this; }

    stopAnim() { this.stop(); return this; }

    /** spec: {height, series:[{label,color,cycle,shots,points:[{t,px,deg}]}],
     *         reference, highlight, firing, playing, resume} */
    draw(spec) {
      const keep = this.spec && spec.resume;
      this.spec = spec;
      this.cycle = Math.max(0.2, ...spec.series.map((x) => x.cycle || 0));
      if (!keep) this._clock = 0;
      this._clock = Math.min(this._clock, this.cycle);
      this._t0 = now() - this._clock * 1000;
      this.stop();
      this._paint();
      if (spec.playing !== false) this._loop();
      return this;
    }

    stop() {
      this._gen = (this._gen || 0) + 1;
      if (this._raf !== null) global.cancelAnimationFrame(this._raf);
      this._raf = null;
      if (this._onFocus) {
        global.removeEventListener('focus', this._onFocus);
        document.removeEventListener('visibilitychange', this._onFocus);
        this._onFocus = null;
      }
    }

    get clock() { return this._clock; }

    setPlaying(on) {
      if (!this.spec) return;
      this.spec.playing = on;
      if (on) { this._t0 = now() - this._clock * 1000; this._loop(); }
      else { this.stop(); this._paint(); }
    }

    seek(t) {
      this._clock = Math.max(0, Math.min(this.cycle, t));
      this._t0 = now() - this._clock * 1000;
      this._paint();
    }

    _loop() {
      this.stop();
      const gen = ++this._gen;          // see ScatterChart.play for why
      const tick = () => {
        if (gen !== this._gen) return;
        if (!this.canvas.isConnected) { this.stop(); return; }
        if (document.hidden || !document.hasFocus()) {
          this._raf = null;
          if (!this._onFocus) {
            this._onFocus = () => {
              if (gen !== this._gen || !this.canvas.isConnected) return;
              if (document.hidden || !document.hasFocus()) return;
              this._raf = global.requestAnimationFrame(tick);
            };
            global.addEventListener('focus', this._onFocus);
            document.addEventListener('visibilitychange', this._onFocus);
          }
          return;
        }
        this._clock = ((now() - this._t0) / 1000) % this.cycle;
        this._paint();
        this._raf = global.requestAnimationFrame(tick);
      };
      this._raf = global.requestAnimationFrame(tick);
    }

    _paint() {
      const spec = this.spec;
      if (!spec) return;
      const series = spec.series.filter((x) => x.points && x.points.length);
      const s = surface(this.canvas, spec.height || 300);
      const { ctx } = s;
      const t = theme();
      const clock = this._clock;

      const scale = fitScale(s, spec, Math.max(0,
        ...series.map((x) => Math.max(...x.points.map((p) => p.px)))));
      const { cx, cy } = reticleFrame(s, t, spec, scale);

      const rows = order(series, spec.highlight);
      const readouts = [];
      for (const row of rows) {
        const x = row.s;
        const color = x.color || PALETTE[row.i % PALETTE.length];
        const cur = sampleAt(x.points, clock);
        const rest = Math.max(1, x.points[x.points.length - 1].px * scale);
        const r = Math.max(1, cur.px * scale);

        // where it settles, as a faint floor for the live ring to grow out of
        ctx.save();
        ctx.globalAlpha = row.dim ? 0.12 : 0.3;
        ctx.strokeStyle = color; ctx.lineWidth = 1;
        ctx.setLineDash([2, 4]);
        ctx.beginPath(); ctx.arc(cx, cy, rest, 0, 7); ctx.stroke();
        ctx.restore();

        ctx.save();
        ctx.globalAlpha = row.dim ? 0.05 : 0.1;
        ctx.fillStyle = color;
        ctx.beginPath(); ctx.arc(cx, cy, r, 0, 7); ctx.fill();
        ctx.restore();

        ctx.save();
        ctx.globalAlpha = row.dim ? 0.28 : 1;
        ctx.strokeStyle = color; ctx.lineWidth = row.lit ? 3 : 2;
        glow(s, t, color);
        ctx.beginPath(); ctx.arc(cx, cy, r, 0, 7); ctx.stroke();
        if (!row.dim) hotCore(s, t, color, ctx.lineWidth);
        ctx.restore();

        readouts.push({ row, color, deg: cur.deg });
      }
      if (this.onFrame) {
        this.onFrame(series.map((x) => ({ label: x.label, deg: sampleAt(x.points, clock).deg })), clock);
      }

      // centre dot, flashing on the frames a round leaves the barrel
      const firing = series.some((x) => justFired(x, clock));
      ctx.fillStyle = firing ? t.accent : t.dim;
      ctx.beginPath(); ctx.arc(cx, cy, firing ? 3.4 : 1.6, 0, 7); ctx.fill();

      cornerLabels(s, t, readouts.map((d) => ({
        label: `${d.row.s.label} · ${fmtNum(d.deg)}°`,
        color: d.color, lit: d.row.lit, dim: d.row.dim,
      })));

      // timeline: how far through the fire-and-recover cycle we are
      const bx0 = 8, bx1 = s.w - 8, by = s.h - 12;
      ctx.lineCap = 'butt'; ctx.lineWidth = 3;
      ctx.strokeStyle = t.line;
      ctx.beginPath(); ctx.moveTo(bx0, by); ctx.lineTo(bx1, by); ctx.stroke();
      const held = bx0 + (bx1 - bx0) * Math.min(1, (spec.firing || 0) / this.cycle);
      ctx.strokeStyle = t.faint;
      ctx.beginPath(); ctx.moveTo(bx0, by); ctx.lineTo(held, by); ctx.stroke();
      ctx.fillStyle = t.accent;
      ctx.beginPath();
      ctx.arc(bx0 + (bx1 - bx0) * (clock / this.cycle), by, 4, 0, 7);
      ctx.fill();

      ctx.font = t.mono; ctx.fillStyle = t.faint;
      ctx.textAlign = 'right'; ctx.textBaseline = 'bottom';
      ctx.fillText(clock.toFixed(2) + 's · '
        + (clock <= (spec.firing || 0) ? 'firing' : 'recovering'), bx1, by - 7);
      if (scale < 0.995) {
        ctx.textAlign = 'left';
        ctx.fillText('shown at ' + Math.round(scale * 100) + '%', bx0, by - 7);
      }
    }
  }

  /* ── legend ──────────────────────────────────────────────────── */

  function legend(container, series, onToggle, onHover) {
    container.innerHTML = '';
    const el = document.createElement('div');
    el.className = 'legend';
    series.forEach((s, i) => {
      const item = document.createElement('span');
      item.className = 'legend-item' + (s.hidden ? ' is-off' : '');
      const sw = document.createElement('span');
      sw.className = 'legend-swatch';
      sw.style.background = s.color || PALETTE[i % PALETTE.length];
      item.append(sw, document.createTextNode(s.label));
      item.onclick = () => { s.hidden = !s.hidden; onToggle && onToggle(); };
      if (onHover) {
        item.onmouseenter = () => onHover(s.label);
        item.onmouseleave = () => onHover(null);
      }
      el.append(item);
    });
    container.append(el);
  }

  /* ── animated first-person sight / visual recoil simulator ───── */

  /** Interpolate a compact [t, vx, vy, vr, gx, gy] trace at time `t`. */
  function sampleTrace(trace, t) {
    if (!trace || !trace.length) return { t, vx: 0, vy: 0, vr: 0, gx: 0, gy: 0 };
    if (t <= trace[0][0]) {
      const r = trace[0];
      return { t, vx: r[1], vy: r[2], vr: r[3], gx: r[4], gy: r[5] };
    }
    const last = trace[trace.length - 1];
    if (t >= last[0]) {
      return { t, vx: last[1], vy: last[2], vr: last[3], gx: last[4], gy: last[5] };
    }
    let lo = 0, hi = trace.length - 1;
    while (hi - lo > 1) {
      const mid = (lo + hi) >> 1;
      if (trace[mid][0] <= t) lo = mid; else hi = mid;
    }
    const a = trace[lo], b = trace[hi];
    const f = b[0] === a[0] ? 0 : (t - a[0]) / (b[0] - a[0]);
    return {
      t,
      vx: a[1] + (b[1] - a[1]) * f,
      vy: a[2] + (b[2] - a[2]) * f,
      vr: a[3] + (b[3] - a[3]) * f,
      gx: a[4] + (b[4] - a[4]) * f,
      gy: a[5] + (b[5] - a[5]) * f,
    };
  }

  /** Smooth average view-kick offset at `t`, for "Hold on target" mode. */
  function sampleHoldComp(item, t) {
    const pts = (item.burst && item.burst.points) || [];
    if (!pts.length) return { x: 0, y: 0 };
    const mean = item.viewMean || item.mean || [];
    const lastShotT = pts[pts.length - 1].t || 0;
    const endT = (item.burst && item.burst.traceDurationMs ? item.burst.traceDurationMs / 1000 : lastShotT + 0.5);
    if (t <= 0) return { x: 0, y: 0 };
    const atIdx = (idx) => {
      if (mean[idx]) return { x: mean[idx].yaw || 0, y: mean[idx].pitch || 0 };
      return { x: pts[idx].aimYaw || 0, y: pts[idx].aimPitch || 0 };
    };
    if (t >= lastShotT) {
      const end = atIdx(pts.length - 1);
      const tail = Math.max(0.15, endT - lastShotT);
      const fade = Math.max(0, 1 - (t - lastShotT) / tail);
      return { x: end.x * fade, y: end.y * fade };
    }
    let lo = 0, hi = pts.length - 1;
    while (hi - lo > 1) {
      const mid = (lo + hi) >> 1;
      if (pts[mid].t <= t) lo = mid; else hi = mid;
    }
    const a = pts[lo], b = pts[hi];
    const f = b.t === a.t ? 0 : (t - a.t) / (b.t - a.t);
    const ma = atIdx(lo), mb = atIdx(hi);
    return { x: ma.x + (mb.x - ma.x) * f, y: ma.y + (mb.y - ma.y) * f };
  }

  /**
   * Live first-person visual recoil & combined recoil simulator.
   *
   * Draws a range silhouette at exact angular scale, kicks and rolls the world
   * by view kick, and independently pitches/yaws the weapon sight (red dot or
   * parallax iron sights) by the engine's 5 ms gun-kick spring-damper.
   * When two or more weapons are active, splits into two synchronized panes so
   * an edited gun can be dialed in directly beside a stock reference gun.
   */
  class SightSimChart {
    constructor(canvas) {
      this.canvas = canvas;
      this.spec = null;
      this.cycle = 1.5;
      this._raf = null;
      this._lastNow = 0;
      this._clock = 0;
      this._scrub = false;
      this._wireScrub();
    }

    configure() { return this; }
    stopAnim() { this.stop(); return this; }

    _wireScrub() {
      if (this._wired) return;
      this._wired = true;
      const c = this.canvas;
      const onBar = (e) => {
        const r = c.getBoundingClientRect();
        const y = e.clientY - r.top;
        return y >= r.height - 28;
      };
      const seekEvent = (e) => {
        const r = c.getBoundingClientRect();
        const bx0 = 24, bx1 = Math.max(bx0 + 10, r.width - 24);
        const frac = Math.max(0, Math.min(1, (e.clientX - r.left - bx0) / (bx1 - bx0)));
        this.seek(frac * this.cycle);
      };
      c.addEventListener('pointerdown', (e) => {
        if (!this.spec || !onBar(e)) return;
        e.stopPropagation();
        this._scrub = true;
        c.setPointerCapture(e.pointerId);
        seekEvent(e);
      });
      c.addEventListener('pointermove', (e) => {
        if (!this._scrub) return;
        e.stopPropagation();
        seekEvent(e);
      });
      const done = (e) => {
        if (!this._scrub) return;
        this._scrub = false;
        e.stopPropagation();
      };
      c.addEventListener('pointerup', done);
      c.addEventListener('pointercancel', done);
      c.addEventListener('click', (e) => {
        if (onBar(e)) e.stopPropagation();
      });
    }

    draw(spec) {
      const keep = this.spec && spec.resume;
      this.spec = spec;
      const series = (spec.series || []).filter((x) => x.burst && x.burst.points && x.burst.points.length);
      const maxDur = Math.max(0.4, ...series.map((x) => {
        const b = x.burst;
        return (b.traceDurationMs || (b.durationMs + 550)) / 1000;
      }));
      this.cycle = maxDur + 0.45;
      if (!keep) this._clock = 0;
      this._clock = Math.min(this._clock, this.cycle);
      this._lastNow = now();
      this.stop();
      this._paint();
      if (spec.playing !== false && series.length) this._loop();
      return this;
    }

    stop() {
      this._gen = (this._gen || 0) + 1;
      if (this._raf !== null) global.cancelAnimationFrame(this._raf);
      this._raf = null;
      if (this._onFocus) {
        global.removeEventListener('focus', this._onFocus);
        document.removeEventListener('visibilitychange', this._onFocus);
        this._onFocus = null;
      }
    }

    get clock() { return this._clock; }
    get playing() { return this._raf !== null; }

    setPlaying(on) {
      if (!this.spec) return;
      this.spec.playing = on;
      if (on) { this._lastNow = now(); this._loop(); }
      else { this.stop(); this._paint(); }
    }

    showAll() {
      this.stop();
      // Park near peak activity (middle of burst) rather than at rest t=end
      if (this.spec && this.spec.series && this.spec.series.length) {
        const b = this.spec.series[0].burst;
        const fireS = b ? ((b.fireDurationMs || b.durationMs || 500) / 1000) : 0.5;
        this._clock = Math.min(this.cycle, Math.max(0.03, fireS * 0.45));
      }
      this._paint();
      return this;
    }

    seek(t) {
      this._clock = Math.max(0, Math.min(this.cycle, t));
      this._lastNow = now();
      this._paint();
    }

    _loop() {
      this.stop();
      const gen = ++this._gen;
      this._lastNow = now();
      const tick = () => {
        if (gen !== this._gen) return;
        if (!this.canvas.isConnected) { this.stop(); return; }
        if (document.hidden || !document.hasFocus()) {
          this._raf = null;
          if (!this._onFocus) {
            this._onFocus = () => {
              if (gen !== this._gen || !this.canvas.isConnected) return;
              if (document.hidden || !document.hasFocus()) return;
              this._lastNow = now();
              this._raf = global.requestAnimationFrame(tick);
            };
            global.addEventListener('focus', this._onFocus);
            document.addEventListener('visibilitychange', this._onFocus);
          }
          return;
        }
        const tNow = now();
        const dt = Math.min(0.06, Math.max(0, (tNow - this._lastNow) / 1000));
        this._lastNow = tNow;
        if (!this._scrub) {
          const speed = (this.spec && this.spec.speed) || 1;
          const prev = this._clock;
          this._clock = (this._clock + dt * speed) % this.cycle;
          const looped = this._clock < prev - this.cycle * 0.5;
          this._paint();
          this._raf = global.requestAnimationFrame(tick);
          if (looped && this.spec && this.spec.onLoop) this.spec.onLoop();
          return;
        }
        this._paint();
        this._raf = global.requestAnimationFrame(tick);
      };
      this._raf = global.requestAnimationFrame(tick);
    }

    _pickPanes(series) {
      if (series.length <= 1) return series;
      // Always keep the currently-edited gun in the left pane so adjustments
      // are immediately visible beside the comparison gun on the right.
      const primary = series.find((s) => s.editing) || series[0];
      const others = series.filter((s) => s !== primary);
      const hi = this.spec && this.spec.highlight;
      let second = others[0];
      if (hi && hi !== primary.label) {
        const found = others.find((s) => s.label === hi);
        if (found) second = found;
      }
      return second ? [primary, second] : [primary];
    }

    _paint() {
      const spec = this.spec;
      if (!spec) return;
      const s = surface(this.canvas, spec.height || 340);
      const { ctx, w, h } = s;
      const t = theme();
      const valid = (spec.series || []).filter((x) => x.burst && x.burst.points && x.burst.points.length);

      ctx.fillStyle = t.plot;
      ctx.fillRect(0, 0, w, h);

      if (!valid.length) {
        ctx.font = t.mono;
        ctx.fillStyle = t.faint;
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        ctx.fillText('No burst trace available', w / 2, h / 2);
        return;
      }

      const barH = 28;
      const vh = Math.max(120, h - barH);
      const panes = this._pickPanes(valid);
      const split = panes.length === 2 && w >= 420;
      const shown = split ? panes : [panes[0]];
      const pw = split ? w / 2 : w;

      for (let idx = 0; idx < shown.length; idx++) {
        this._paintPane(s, t, shown[idx], idx * pw, 0, pw, vh, idx);
      }

      if (split) {
        ctx.save();
        ctx.strokeStyle = t.line;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(Math.round(pw) + 0.5, 0);
        ctx.lineTo(Math.round(pw) + 0.5, vh);
        ctx.stroke();
        ctx.restore();
      }

      // Timeline scrubber bar (inset cleanly so CRT barrel warp never clips edges)
      const padX = t.inside ? 28 : 12;
      const bx0 = padX, bx1 = Math.max(bx0 + 20, w - padX), by = h - 10;
      ctx.save();
      ctx.strokeStyle = t.lineSoft;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(0, vh + 0.5); ctx.lineTo(w, vh + 0.5);
      ctx.stroke();

      ctx.lineCap = 'butt';
      ctx.lineWidth = 3;
      ctx.strokeStyle = t.line;
      ctx.beginPath(); ctx.moveTo(bx0, by); ctx.lineTo(bx1, by); ctx.stroke();

      // Shot tick marks along the timeline for the primary weapon
      const p0 = shown[0].burst.points || [];
      ctx.strokeStyle = t.faint;
      ctx.lineWidth = 1;
      for (const pt of p0) {
        const tx = bx0 + (bx1 - bx0) * Math.min(1, pt.t / this.cycle);
        ctx.beginPath(); ctx.moveTo(tx, by - 4); ctx.lineTo(tx, by + 4); ctx.stroke();
      }

      const cxPlay = bx0 + (bx1 - bx0) * Math.min(1, this._clock / this.cycle);
      ctx.strokeStyle = t.accent;
      ctx.lineWidth = 3;
      ctx.beginPath(); ctx.moveTo(bx0, by); ctx.lineTo(cxPlay, by); ctx.stroke();
      ctx.fillStyle = t.accent;
      ctx.beginPath(); ctx.arc(cxPlay, by, 4.2, 0, 7); ctx.fill();

      ctx.font = t.mono;
      ctx.fillStyle = t.faint;
      ctx.textBaseline = 'bottom';
      ctx.textAlign = 'left';
      const speedLabel = (spec.speed || 1) < 0.99 ? ` · ${spec.speed}×` : '';
      const chLabel = spec.channel === 'gun' ? 'visual (gun kick only)'
        : spec.channel === 'view' ? 'real (view kick only)'
        : 'combined · target=real · sight=visual';
      ctx.fillText(chLabel + (spec.holdOnTarget ? ' · hold aim' : '') + speedLabel, bx0, by - 6);

      ctx.textAlign = 'right';
      const fireEnd = (shown[0].burst.fireDurationMs || shown[0].burst.durationMs || 0) / 1000;
      const phase = this._clock <= fireEnd ? 'firing' : 'settling';
      ctx.fillText(`${this._clock.toFixed(2)}s · ${phase}`, bx1, by - 6);
      ctx.restore();
    }

    _paintPane(s, t, item, x0, y0, pw, ph, idx) {
      const { ctx } = s;
      const spec = this.spec;
      const burst = item.burst;
      const color = item.color || PALETTE[idx % PALETTE.length];
      const channel = spec.channel || 'combined';
      const sight = spec.sight || 'reddot';
      const ads = spec.ads !== false;
      const clock = this._clock;

      const sample = sampleTrace(burst.trace, clock);
      let vx = sample.vx, vy = sample.vy, vr = sample.vr;
      const gx = sample.gx, gy = sample.gy;
      if (spec.holdOnTarget) {
        const comp = sampleHoldComp(item, clock);
        vx -= comp.x;
        vy -= comp.y;
      }

      const camX = channel === 'gun' ? 0 : vx;
      const camY = channel === 'gun' ? 0 : vy;
      const camRoll = channel === 'gun' ? 0 : vr;
      const gunX = channel === 'view' ? 0 : gx;
      const gunY = channel === 'view' ? 0 : gy;

      // Focused angular scale: ~12 deg vertical span in ADS (~18 deg hipfire)
      // so both 0.25 deg rifle jitters and 5 deg heavy kicks read unmistakably.
      const spanDeg = ads ? 12.0 : 18.0;
      const ppd = ph / spanDeg;
      const cx = x0 + pw / 2;
      const cy = y0 + ph * 0.54;

      // Detect fresh shot flash (within 38 ms), kickback impulse, and exact age since last shot
      let flash = 0;
      let impulse = 0;
      let shotAge = 9;
      let shotsFired = 0;
      const pts = burst.points || [];
      for (const p of pts) {
        if (p.t <= clock) {
          shotsFired++;
          const age = clock - p.t;
          if (age < shotAge) shotAge = age;
          if (age < 0.038) flash = Math.max(flash, 1 - age / 0.038);
          if (age < 0.09) impulse = Math.max(impulse, Math.exp(-age / 0.022));
        }
      }

      ctx.save();
      ctx.beginPath();
      ctx.rect(x0, y0, pw, ph);
      ctx.clip();

      // ── 1. WORLD LAYER (moves & rolls opposite to camera view kick) ──
      ctx.save();
      ctx.translate(cx, cy);
      if (camRoll) ctx.rotate(-camRoll * Math.PI / 180);
      ctx.translate(-camX * ppd, camY * ppd);

      // Subtle 1-degree world grid
      ctx.strokeStyle = t.lineSoft;
      ctx.lineWidth = 1;
      const gSpan = Math.ceil(Math.max(pw, ph) / ppd) + 8;
      ctx.beginPath();
      for (let d = -gSpan; d <= gSpan; d++) {
        const p = d * ppd;
        ctx.moveTo(p, -gSpan * ppd); ctx.lineTo(p, gSpan * ppd);
        ctx.moveTo(-gSpan * ppd, p); ctx.lineTo(gSpan * ppd, p);
      }
      ctx.stroke();

      // Target range axes through bullseye
      ctx.strokeStyle = t.line;
      ctx.setLineDash([3, 4]);
      ctx.beginPath();
      ctx.moveTo(-gSpan * ppd, 0); ctx.lineTo(gSpan * ppd, 0);
      ctx.moveTo(0, -gSpan * ppd); ctx.lineTo(0, gSpan * ppd);
      ctx.stroke();
      ctx.setLineDash([]);

      // Human-scale soldier at `distance` metres (1.75 m tall).
      // Uses the real extracted game soldier figure (Field Unit phosphor wire
      // or Acid halftone) when available, with a crisp geometric silhouette fallback.
      const distM = spec.distance || 15;
      const degOf = (m) => 2 * Math.atan2(m / 2, distM) * 180 / Math.PI;
      const soldierH = degOf(1.75) * ppd;
      const fig = spec.figure ? spec.figure(soldierH, t) : null;
      if (fig && fig.canvas) {
        // Place upper chest / centre mass at (0, 0).
        ctx.drawImage(fig.canvas, -fig.w / 2, -soldierH * 0.34, fig.w, soldierH);
      } else {
        const bodyW = degOf(0.46) * ppd;
        const torsoH = degOf(0.72) * ppd;
        const headR = degOf(0.22) * ppd * 0.5;
        const neckY = -torsoH * 0.34;
        const headY = neckY - headR * 1.35;

        ctx.fillStyle = t.dim;
        ctx.strokeStyle = t.dim;
        ctx.globalAlpha = 0.11;
        ctx.beginPath();
        ctx.roundRect ? ctx.roundRect(-bodyW / 2, neckY, bodyW, torsoH * 1.45, Math.min(14, bodyW * 0.28))
          : ctx.rect(-bodyW / 2, neckY, bodyW, torsoH * 1.45);
        ctx.fill();
        ctx.beginPath();
        ctx.arc(0, headY, headR, 0, Math.PI * 2);
        ctx.fill();

        ctx.globalAlpha = 0.45;
        ctx.lineWidth = 1.2;
        ctx.beginPath();
        ctx.roundRect ? ctx.roundRect(-bodyW / 2, neckY, bodyW, torsoH * 1.45, Math.min(14, bodyW * 0.28))
          : ctx.rect(-bodyW / 2, neckY, bodyW, torsoH * 1.45);
        ctx.stroke();
        ctx.beginPath();
        ctx.arc(0, headY, headR, 0, Math.PI * 2);
        ctx.stroke();
      }

      // Chest aim rings (1° and 0.5° reference circles)
      ctx.strokeStyle = t.dim;
      ctx.lineWidth = 1;
      ctx.globalAlpha = 0.28;
      ctx.beginPath(); ctx.arc(0, 0, 0.5 * ppd, 0, Math.PI * 2); ctx.stroke();
      ctx.globalAlpha = 0.16;
      ctx.beginPath(); ctx.arc(0, 0, 1.0 * ppd, 0, Math.PI * 2); ctx.stroke();
      ctx.globalAlpha = 1;

      // Bullet impacts pinned in world space
      for (const p of pts) {
        if (p.t > clock) break;
        let hx, hy;
        if (channel === 'gun') {
          hx = p.gunPeakYaw !== undefined ? p.gunPeakYaw : (p.gunYaw || 0);
          hy = p.gunPeakPitch !== undefined ? p.gunPeakPitch : (p.gunPitch || 0);
        } else if (channel === 'combined') {
          hx = (p.combYaw !== undefined ? p.combYaw : p.aimYaw) + (p.spreadYaw || 0);
          hy = (p.combPitch !== undefined ? p.combPitch : p.aimPitch) + (p.spreadPitch || 0);
        } else {
          hx = (p.aimYaw || 0) + (p.spreadYaw || 0);
          hy = (p.aimPitch || 0) + (p.spreadPitch || 0);
        }
        if (spec.holdOnTarget && channel !== 'gun') {
          const c = sampleHoldComp(item, p.t);
          hx -= c.x;
          hy -= c.y;
        }
        const age = clock - p.t;
        const fresh = age < 0.08;
        ctx.fillStyle = color;
        ctx.globalAlpha = fresh ? 1 : 0.72;
        if (fresh) glow(s, t, color);
        ctx.beginPath();
        ctx.arc(hx * ppd, -hy * ppd, fresh ? 4.2 : 2.6, 0, Math.PI * 2);
        ctx.fill();
        if (fresh) glow(s, t, null);
      }
      ctx.globalAlpha = 1;
      ctx.restore(); // end world transform

      // ── 2. SCREEN-CENTER TRUE AIM MARK + VISUAL-RECOIL SEPARATION ──
      // True camera aim sits at (cx, cy); the kicked sight sits at (sx, sy).
      // Drawing both a crisp center cross and a tether + short trail makes the
      // visual (gun-kick) separation from real (view-kick) aim unmistakable.
      const sx = cx + gunX * ppd;
      const sy = cy - gunY * ppd;
      const rearX = cx + gunX * ppd * 0.42;
      const rearY = cy - gunY * ppd * 0.42;
      const sightTilt = gunX * 0.55 * Math.PI / 180;

      ctx.save();
      ctx.strokeStyle = t.dim;
      ctx.globalAlpha = 0.65;
      ctx.lineWidth = 1.1;
      ctx.beginPath();
      ctx.moveTo(cx - 11, cy); ctx.lineTo(cx - 4, cy);
      ctx.moveTo(cx + 4, cy); ctx.lineTo(cx + 11, cy);
      ctx.moveTo(cx, cy - 11); ctx.lineTo(cx, cy - 4);
      ctx.moveTo(cx, cy + 4); ctx.lineTo(cx, cy + 11);
      ctx.stroke();
      // Subtle gun-kick trail over the last 0.28s so fast mid-cycle bounces read clearly
      if (channel !== 'view' && burst.trace && burst.trace.length > 1) {
        const tStart = Math.max(0, clock - 0.28);
        ctx.beginPath();
        let started = false;
        for (const row of burst.trace) {
          if (row[0] < tStart) continue;
          if (row[0] > clock) break;
          const tx = cx + row[4] * ppd;
          const ty = cy - row[5] * ppd;
          if (!started) { ctx.moveTo(tx, ty); started = true; }
          else ctx.lineTo(tx, ty);
        }
        if (started) {
          ctx.lineTo(sx, sy);
          ctx.strokeStyle = color;
          ctx.globalAlpha = 0.32;
          ctx.lineWidth = 1.6;
          ctx.stroke();
        }
      }
      // Tether line showing exact instantaneous gap between real aim and visual sight
      if (channel !== 'view' && Math.hypot(sx - cx, sy - cy) > 2.5) {
        ctx.strokeStyle = color;
        ctx.globalAlpha = 0.72;
        ctx.lineWidth = 1.2;
        ctx.setLineDash([2, 2]);
        ctx.beginPath();
        ctx.moveTo(cx, cy); ctx.lineTo(sx, sy);
        ctx.stroke();
        ctx.setLineDash([]);
      }
      ctx.restore();

      // ── 3. WEAPON SIGHT LAYER (driven by gun kick) ──

      // Muzzle flash bloom around the barrel/sight when a round leaves
      if (flash > 0.01) {
        ctx.save();
        const rad = (18 + 26 * flash) * (ads ? 1 : 0.85);
        const grad = ctx.createRadialGradient(sx, sy, 1, sx, sy, rad);
        grad.addColorStop(0, color);
        grad.addColorStop(1, 'transparent');
        ctx.globalAlpha = flash * 0.28;
        ctx.fillStyle = grad;
        ctx.beginPath(); ctx.arc(sx, sy, rad, 0, Math.PI * 2); ctx.fill();
        ctx.restore();
      }

      const g3d = (item.model3d && item.model3d.mesh && global.GunSight3D)
        ? global.GunSight3D.shared() : null;

      if (g3d) {
        // Real 3D extracted weapon model looking down the sights (with attachments).
        const gs = spec.gameSettings || {};
        const scale = Number(gs.cg_fovScale) || 1.0;
        const baseHip = Number(gs.cg_fov) || 65;
        const hipFov43 = baseHip * scale;
        const adsFov43 = Math.min(baseHip, Number(item.adsZoomFov) || 50) * scale;
        // Approximate 0x439ea0 / 0x43a770 / 0x43a830 view-kick sway lag & off-center shift
        let swayX = 0, swayY = 0, swayOffX = 0, swayOffY = 0;
        if (channel !== 'gun' && burst && burst.trace && burst.trace.length > 2) {
          const prev = sampleTrace(burst.trace, Math.max(0, clock - 0.025));
          const dVx = (sample.vx - prev.vx) * (0.0167 / 0.025);
          const dVy = (sample.vy - prev.vy) * (0.0167 / 0.025);
          const clampS = (v) => Math.max(-1.25, Math.min(1.25, v));
          const cY = clampS(dVy), cX = clampS(dVx);
          swayY = -0.14 * cY;
          swayX = -0.14 * cX;
          swayOffY = -0.26 * cY;
          swayOffX = -0.16 * cX;
        }
        const fireAnim = ads
          ? (item.model3d.adsFireAnim || item.model3d.hipFireAnim || null)
          : (item.model3d.hipFireAnim || item.model3d.adsFireAnim || null);
        const barrelKickDeg = Math.max(1.4, Math.min(4.2, 1.5 + 1.8 * Math.min(1.5, Math.abs(sample.vy) * 0.45 + Math.abs(sample.gy) * 1.4)));
        const cv3d = g3d.render(item.model3d, {
          w: pw, h: ph, dpr: s.dpr, ads,
          hipFov43, adsFov43,
          gunUp: gunY, gunRight: gunX,
          swayX, swayY, swayOffX, swayOffY,
          fireAnim, shotAge,
          barrelKickDeg,
          impulse,
          color, bg: t.plot, hot: t.hot, centerFrac: 0.54,
        });
        if (cv3d) ctx.drawImage(cv3d, x0, y0, pw, ph);
        // If an optic is mounted (or in hipfire), overlay the glowing reticle dot / crosshair.
        if (!ads) {
          const curPt = pts[Math.max(0, shotsFired - 1)];
          const coneDeg = curPt ? (curPt.cone || 1.5) : 1.5;
          const gap = Math.max(8, coneDeg * ppd);
          const len = 14;
          ctx.save();
          ctx.strokeStyle = color;
          ctx.lineWidth = 1.8;
          glow(s, t, color);
          ctx.beginPath();
          ctx.moveTo(cx, cy - gap); ctx.lineTo(cx, cy - gap - len);
          ctx.moveTo(cx, cy + gap); ctx.lineTo(cx, cy + gap + len);
          ctx.moveTo(cx - gap, cy); ctx.lineTo(cx - gap - len, cy);
          ctx.moveTo(cx + gap, cy); ctx.lineTo(cx + gap + len, cy);
          ctx.stroke();
          glow(s, t, null);
          ctx.restore();
        } else if (item.model3d.hasOptic) {
          const ret = g3d.lastReticle;
          const kind = (ret && ret.kind) || item.model3d.opticKind || 'reddot';
          const rx = ret ? (x0 + ret.x) : sx;
          const ry = ret ? (y0 + ret.y) : sy;
          const lr = ret ? ret.lensR : 28;
          ctx.save();
          if (ret) {
            ctx.beginPath();
            ctx.arc(x0 + ret.lensX, y0 + ret.lensY, lr, 0, Math.PI * 2);
            ctx.clip();
          }
          if (kind === 'aperture') {
            ctx.strokeStyle = color;
            ctx.globalAlpha = 0.65;
            ctx.lineWidth = 1.1;
            const arm = Math.max(12, lr * 0.85);
            const gap = 3.5;
            ctx.beginPath();
            ctx.moveTo(rx - arm, ry); ctx.lineTo(rx - gap, ry);
            ctx.moveTo(rx + gap, ry); ctx.lineTo(rx + arm, ry);
            ctx.moveTo(rx, ry - arm); ctx.lineTo(rx, ry - gap);
            ctx.moveTo(rx, ry + gap); ctx.lineTo(rx, ry + arm);
            ctx.stroke();
            ctx.fillStyle = color;
            ctx.globalAlpha = 0.95;
            ctx.beginPath(); ctx.arc(rx, ry, 1.8, 0, Math.PI * 2); ctx.fill();
          } else if (kind === 'telescopic') {
            const arm = Math.max(16, lr * 1.1);
            const postGap = Math.max(6, lr * 0.26);
            ctx.strokeStyle = t.text;
            ctx.globalAlpha = 0.6;
            ctx.lineWidth = 1;
            ctx.beginPath();
            ctx.moveTo(rx - arm, ry); ctx.lineTo(rx + arm, ry);
            ctx.moveTo(rx, ry - arm); ctx.lineTo(rx, ry + arm);
            ctx.stroke();
            ctx.strokeStyle = color;
            ctx.globalAlpha = 0.9;
            ctx.lineWidth = 2.2;
            ctx.beginPath();
            ctx.moveTo(rx - arm, ry); ctx.lineTo(rx - postGap, ry);
            ctx.moveTo(rx + postGap, ry); ctx.lineTo(rx + arm, ry);
            ctx.moveTo(rx, ry + postGap); ctx.lineTo(rx, ry + arm);
            ctx.stroke();
          } else {
            ctx.fillStyle = color;
            glow(s, t, color);
            ctx.globalAlpha = 0.25;
            ctx.beginPath(); ctx.arc(rx, ry, 7, 0, Math.PI * 2); ctx.fill();
            ctx.globalAlpha = 1;
            ctx.beginPath(); ctx.arc(rx, ry, 2.6, 0, Math.PI * 2); ctx.fill();
            if (t.hot) {
              ctx.fillStyle = towardWhite(color, t.hot);
              ctx.beginPath(); ctx.arc(rx, ry, 1.3, 0, Math.PI * 2); ctx.fill();
            }
            glow(s, t, null);
          }
          ctx.restore();
        }
      } else if (!ads) {
        // Fallback hipfire crosshair when no 3D model is available
        const curPt = pts[Math.max(0, shotsFired - 1)];
        const coneDeg = curPt ? (curPt.cone || 1.5) : 1.5;
        const gap = Math.max(8, coneDeg * ppd);
        const len = 14;
        ctx.save();
        ctx.strokeStyle = color;
        ctx.lineWidth = 2;
        glow(s, t, color);
        ctx.beginPath();
        ctx.moveTo(sx, sy - gap); ctx.lineTo(sx, sy - gap - len);
        ctx.moveTo(sx, sy + gap); ctx.lineTo(sx, sy + gap + len);
        ctx.moveTo(sx - gap, sy); ctx.lineTo(sx - gap - len, sy);
        ctx.moveTo(sx + gap, sy); ctx.lineTo(sx + gap + len, sy);
        ctx.stroke();
        hotCore(s, t, color, 2);
        glow(s, t, null);
        ctx.restore();
      } else {
        // Minimal fallback sight dot while 3D model loads or on model-less weapons
        ctx.save();
        ctx.fillStyle = color;
        glow(s, t, color);
        ctx.globalAlpha = 0.22;
        ctx.beginPath(); ctx.arc(sx, sy, 8, 0, Math.PI * 2); ctx.fill();
        ctx.globalAlpha = 1;
        ctx.beginPath(); ctx.arc(sx, sy, 3.0, 0, Math.PI * 2); ctx.fill();
        glow(s, t, null);
        ctx.restore();
      }

      // ── 4. HUD OVERLAY: weapon label + live Real (view) vs Visual (gun) readout ──
      const fmtSigned = (v) => (v >= 0 ? '+' : '') + v.toFixed(2) + '°';
      const subText = `${shotsFired}/${pts.length} · ${fmtNum(burst.rpm, 0)} rpm · ${distM}m`;
      const realText = `real ${fmtSigned(vy)}↑ ${fmtSigned(vx)}→`;
      const visText = `vis  ${fmtSigned(gy)}↑ ${fmtSigned(gx)}→`;
      ctx.save();
      ctx.font = t.mono;
      const padX = t.inside ? 28 : 10;
      const padY = t.inside ? 12 : 8;
      // Measure both columns so left subline and right readout never overlap at any width.
      const leftW = Math.max(ctx.measureText(item.label).width, ctx.measureText(subText).width) + 16;
      const rightW = Math.max(ctx.measureText(realText).width, ctx.measureText(visText).width);
      const narrow = (padX * 2 + leftW + rightW + 14) > pw;
      const lx = x0 + (t.inside ? 28 : (narrow ? 8 : 10));
      ctx.textAlign = 'left';
      ctx.textBaseline = 'top';
      ctx.fillStyle = color;
      ctx.fillRect(lx, y0 + padY + 3, 8, 8);
      ctx.fillStyle = t.text;
      ctx.fillText(item.label + (narrow ? ` · ${shotsFired}/${pts.length}` : ''), lx + 13, y0 + padY);
      if (narrow) {
        ctx.fillStyle = channel === 'gun' ? t.faint : t.dim;
        ctx.fillText(`R ${fmtSigned(vy)}↑ ${fmtSigned(vx)}→`, lx, y0 + padY + 15);
        ctx.fillStyle = channel === 'view' ? t.faint : color;
        ctx.fillText(`V ${fmtSigned(gy)}↑ ${fmtSigned(gx)}→`, lx, y0 + padY + 28);
      } else {
        ctx.fillStyle = t.faint;
        ctx.fillText(subText, lx + 13, y0 + padY + 14);
        ctx.textAlign = 'right';
        ctx.fillStyle = channel === 'gun' ? t.faint : t.dim;
        ctx.fillText(realText, x0 + pw - padX, y0 + padY);
        ctx.fillStyle = channel === 'view' ? t.faint : color;
        ctx.fillText(visText, x0 + pw - padX, y0 + padY + 14);
      }
      ctx.restore();

      ctx.restore(); // end pane clip
    }
  }

  /* ── instances ───────────────────────────────────── */

  /** One chart object per canvas, reused across redraws.
   *
   * Every edit redraws every chart on the tab. Building a new chart each time
   * leaks a pair of mouse listeners per canvas per redraw, and the animated
   * bloom would leak an animation frame loop as well, so the instance is
   * cached against the canvas and simply reconfigured.
   */
  const _byCanvas = new WeakMap();

  //: Stands in for a chart whose canvas is not on this mount, so a caller can
  //: draw a subset -- two of a tab's three charts beside a stat drawer, say --
  //: without every draw site having to test for it.
  const ABSENT = {
    draw() { return this; }, configure() { return this; },
    stop() {}, setPlaying() {}, seek() {}, get clock() { return 0; },
    play() { return this; }, stopAnim() { return this; }, showAll() { return this; },
    get playing() { return false; },
  };

  function instance(Klass, canvas, opt) {
    if (!canvas) return ABSENT;
    let inst = _byCanvas.get(canvas);
    if (!(inst instanceof Klass)) {
      if (inst && inst.stop) inst.stop();
      inst = new Klass(canvas, opt);
      _byCanvas.set(canvas, inst);
    } else {
      if (inst.stopAnim) inst.stopAnim();
      inst.configure(opt);
    }
    return inst;
  }

  /** The instance already on a canvas, for pausing or stopping it, without
   *  the reconfigure that a draw call implies. */
  const at = (canvas) => (canvas && _byCanvas.get(canvas)) || ABSENT;

  const line = (canvas, opt) => instance(LineChart, canvas, opt);
  const scatter = (canvas, opt) => instance(ScatterChart, canvas, opt);
  const bloom = (canvas) => instance(BloomChart, canvas);
  const sight = (canvas) => instance(SightSimChart, canvas);

  global.Charts = {
    LineChart, ScatterChart, BloomChart, SightSimChart, drawCrosshair, legend,
    line, scatter, bloom, sight, at, PALETTE, fmtNum, ticks, reticleFit, sampleTrace,
  };
})(window);
