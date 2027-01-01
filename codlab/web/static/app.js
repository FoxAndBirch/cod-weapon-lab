/* CoD Weapon Lab — front end.
 *
 * One page, no framework. The organising idea in the editor is the attachment
 * bar: with nothing selected you are editing the bare weapon's real values;
 * select an attachment and every row shows the composed result while your edits
 * are recorded as that attachment's delta. Select two and they stack, which is
 * the whole point of the tool.
 */
(function () {
  'use strict';

  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));
  const el = (tag, cls, text) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined) n.textContent = text;
    return n;
  };

  /* ── state ──────────────────────────────────────────────────── */

  const S = {
    // Which scope the section 6.1 blocklist control is editing: null for
    // mod-wide, otherwise a weapon asset name.
    botExclScope: null,
    // What bot mod is installed on this machine (codlab/botmod.py). null until
    // the Bots view has asked once, and null again if an older server has no
    // such route -- in which case the tab behaves as it always did rather than
    // shutting itself on a failed lookup.
    botMod: null,
    games: [],
    config: null,
    game: null,
    schema: null,
    mods: [],
    session: null,
    weapons: [],
    weapon: null,        // full weapon object of the selected gun
    weaponPresets: [],   // validated whole-weapon actions supplied by the adapter
    selected: null,      // selected weapon name
    attachments: [],     // attachment tokens currently being edited
    profs: [],           // proficiency tokens layered on top
    editing: null,       // {kind:'attachment'|'proficiency', token} or null for the bare gun
    profSpecs: [],       // schema-supplied proficiency definitions
    profDeltas: {},      // token -> current delta, project-wide
    composed: null,      // composed variant for the current selection
    // label -> composed stats for each weapon in the comparison tray, so the
    // stat rows can show them beside the one being edited.
    compareStats: [],
    tab: 'stats',
    botMode: 'relative',   // what 1.0 means on the Bots tab
    // Which of the three views fills the window, and in Bots which page.
    view: 'weapons',
    botPage: 'calibration',
    // The calibration table's own filters. Client-side: they hide rows of a
    // table already fetched, because fetching it again takes seconds.
    botFilter: '',
    botTunedOnly: false,
    botShowStock: false,
    // The last bot profile, so a control that only reshapes what is on screen
    // (the blocklist scope) does not measure the whole roster again.
    botData: null,
    compare: [],         // [{weapon, attachments, label, color}]
    compareMode: false,
    // Series the legend has muted, keyed by label. One set for every chart in
    // the app: they draw the same weapons in the same colours, so a gun you
    // have taken out of the comparison should be out of all ten pictures and
    // the stat drawers' copies too. Hiding one must not recolour the others,
    // so colours are assigned from the target list rather than from whatever
    // happens to be drawn.
    hiddenSeries: new Set(),
    // The weapon whose legend entry the pointer is on. Charts draw it last and
    // mute the rest, which is the only way to read one crosshair out of five
    // drawn on top of one another.
    highlight: null,
    // Last analysis response per tab, so hovering the legend can redraw
    // without another round trip to the server.
    chartData: { recoil: null, spread: null, damage: null },
    // The stock game's value of the front panel's fields, per weapon: null for
    // a weapon the mod added. Stock does not move during a session, so one
    // fetch per weapon; cleared when another mod opens.
    stockVals: {},
    // Per gun class, how its stock weapons spread on every numeric field
    // ({field: {n, min, max}}), which sizes the sliders and knobs. Null when
    // the server could not say. See controlRange().
    bands: {},
    // The last thing the app said (a toast), which the Field Unit status bar keeps.
    lastNote: '',
    // Stands in for the weapon stats in a cache key: bumped whenever anything
    // in the session changes, so a cached analysis is never served for numbers
    // that have since moved.
    dataStamp: 0,
    search: '',
    fieldSearch: '',
    // Which stat drawers you have shut, by group name. Re-rendering the editor
    // must not fling them all back open -- an edit rebuilds these rows, and
    // losing your layout every time you change a number is maddening. Rarely
    // tuned groups start collapsed.
    shutGroups: new Set(['aim assist / lock-on', 'projectile/explosive', 'misc/flags',
                         'identity/display', 'turret/vehicle']),
    // Every stat row, or only the ones worth reading (isCommon). Starts from the
    // saved default; the switch beside the tabs changes it for this session.
    allFields: false,
    // What a standing hip spread edit does to crouch and prone: match it, or
    // scale with it (stanceWrites). Starts from the saved default, like allFields.
    matchStances: false,
    // Per category, the value most stock weapons like it hold on each field
    // ({field: {value, n, of}}). Null when the server could not say.
    habits: {},
    // Stock ADS/hip/idle fire animations across the open game's weapons, for
    // the adsFireAnim swapper & reinstate button.
    fireAnims: null,
    attachOnlyInVariants: false,
    showMirrors: false,
    // What the Changes tab measures against. 'session' is the edits made since
    // the open version -- exactly what Save version would write into the next
    // one -- and 'stock' is everything the mod has ever changed. Unsaved is the
    // default because it is the question you ask while working; the whole-mod
    // view is the one you ask before installing.
    diffScope: 'session',
    // Both counts, refreshed after every committed edit.
    changeCounts: { session: 0, stock: 0, baseVersion: null },
    installAcknowledged: false,
    installGameRunning: false,
    installIncludeBots: (() => { try { return localStorage.getItem('codlab.installBots') === '1'; } catch (_) { return false; } })(),
    gameSettings: null,
    // Set when the running server predates the two baselines: it would ignore
    // the scope on a discard, so the unsaved view is shut rather than trusted.
    noScopes: false,
    // Non-gun weapon groups start collapsed. A search opens every group regardless.
    collapsed: new Set(['equipment', 'killstreak', 'world', 'notmp', 'other']),
    charts: {},
    chartOpts: {
      // burstSeed is the client's, so a single burst only changes when you
      // ask it to -- otherwise every unrelated redraw would deal a new pattern.
      // lockBurst pins the pattern to one seed; off, every loop is a new
      // trigger pull, which is what firing the gun twice actually looks like.
      recoil: { shots: 30, useMagSize: true, mode: 'ads', channel: 'combined', samples: 300, animateBurst: true,
                lockBurst: false, burstSeed: Math.floor(Math.random() * 1e9) },
      // Client-only display options for the live first-person sight simulator
      // so toggling reticle/speed/hold-aim repaints instantly with no refetch.
      sight: { channel: 'combined', reticle: 'irons3d', hold: false, speed: 1, distance: 15 },
      spread: { stance: 'stand', moving: false, duration: 2.0, useMagSize: true, fov: 65, screenHeight: 1080,
                distance: 10, allStances: false, animate: true },
      damage: { maxRange: 60, units: 'm', health: 100, region: 'torso', allPellets: false },
      // Applies to every chart: how the weapon is being used, not what it is.
      shared: { dualWield: false, oneHandOnly: false },
    },
  };

  /* ── api ────────────────────────────────────────────────────── */

  async function api(path, opts) {
    const r = await fetch('/api' + path, Object.assign({
      headers: { 'Content-Type': 'application/json' },
    }, opts));
    let body;
    try { body = await r.json(); } catch (e) { body = { error: r.statusText }; }
    if (!r.ok || body.error) throw new Error(body.error || body.detail || ('HTTP ' + r.status));
    // What the app has to say about the request just made: an edit that
    // reached further than the gun it was made on (a setting an attachment
    // shares across every gun that takes it). Whole sentences, so they stay
    // up long enough to be read.
    if (Array.isArray(body.notices)) for (const n of body.notices) toast(n, '', 12000);
    return body;
  }
  const post = (p, b) => api(p, { method: 'POST', body: JSON.stringify(b || {}) });
  const del = (p) => api(p, { method: 'DELETE' });
  const patch = (p, b) => api(p, { method: 'PATCH', body: JSON.stringify(b || {}) });

  /** Open a folder in the system file manager.
   *
   * The server refuses anything outside the workspace and the configured game
   * folders, so this is a request rather than a command -- which is the whole
   * reason it goes through the server instead of being a link.
   */
  async function reveal(path) {
    if (!path) return;
    await post('/reveal', { path });
  }

  /** Put the page in a theme.
   *
   * A theme is one attribute on <html>: fieldunit.css and acid.css scope every
   * rule under it, laid over app.css. Without the attribute the page is app.css
   * alone, the dark look once offered as Classic. It is no longer a choice, but
   * it stays: both looks inherit the layout and every token they do not set
   * from it, and much of the code it calls classic is the path Acid takes too.
   * So the attribute is always set, and a saved 'classic' opens in Field Unit.
   * The choice is also kept in this browser's storage, which the inline script
   * in index.html reads before the first paint -- otherwise each load would
   * paint Field Unit and then snap to Acid once the server answered.
   *
   * Charts read their colours when they draw rather than from CSS, so they are
   * drawn again; everything else follows the attribute by itself.
   */
  const THEMES = window.OrdnanceFx ? ['fieldunit', 'acid', 'ordnance'] : ['fieldunit', 'acid'];
  function ordCtx() {
    const s = S.session || {};
    const n = S.changeCounts ? S.changeCounts.session : 0;
    return {
      weapon: S.weapon,
      composed: S.composed,
      attachments: S.attachments || [],
      dirty: !!(n || s.dirty),
      view: S.view,
      game: S.game,
    };
  }
  function syncOrdnance() {
    if (window.OrdnanceFx) window.OrdnanceFx.sync(ordCtx());
  }
  function applyTheme(name) {
    const t = THEMES.includes(name) ? name : 'fieldunit';
    hideHoverTip();
    document.documentElement.dataset.theme = t;
    syncWindowTransparency(t === 'acid');
    try { localStorage.setItem('codlab.theme', t); } catch (e) { /* storage blocked */ }
    try { repaintCharts(); } catch (e) { /* nothing drawn yet */ }
    // The Field Unit look has a front panel the classic one does not; the
    // theme is part of the stats key, so this rebuilds the pane with or
    // without it.
    try { if (S._stats) renderStats(); } catch (e) { /* nothing built yet */ }
    paintStatusBar();
    try { renderMode(); } catch (e) { /* not wired yet */ }
    try { if (S.weapon) renderHeader(); } catch (e) { /* nothing open */ }
    try { if (S.games) reportChecks(); } catch (e) { /* not loaded yet */ }
    try { paintBrandAtom(); } catch (e) { /* no brand yet */ }
    try { paintFrameTitle(); } catch (e) { /* not wired yet */ }
    acidFrame();
    acidMotions();
    try { paintAcidPicker(); } catch (e) { /* no bar yet */ }
    try { syncOrdnance(); } catch (e) { /* ordnance fx optional */ }
    try { scheduleStatsCharts(0); } catch (e) { /* nothing drawn yet */ }
    // The edited gun's colour is theme-dependent and part of each analysis's
    // cache key, so the Graphs tab asks again rather than repainting orange.
    if (S.tab === 'graphs') refreshCharts().catch(() => { /* next edit redraws */ });
    // Acid's Changes sleeve is built with the list, so the list is built again.
    if (S.view === 'changes') renderDiff({ quiet: true }).catch(() => { /* next visit redraws */ });
    if (S.view === 'bots') renderBots({ quiet: true }).catch(() => { /* next visit redraws */ });
  }

  /** The Field Unit look's CRT, in three positions: 'off'; 'scopes', the
   *  charts bent like a tube's face and nothing else; 'screen', that plus
   *  scanlines, a vignette and rounded glass over the whole window. One
   *  attribute on <html>, and fieldunit.css only honours it inside that look,
   *  so it is inert in classic even when left on. A boolean from before the
   *  setting had positions reads as the whole screen, as it meant then. */
  function applyCrt(mode) {
    const m = mode === true ? 'screen' : (mode === 'scopes' || mode === 'screen') ? mode : 'off';
    if (m === 'off') {
      delete document.documentElement.dataset.crt;
    } else {
      ensureBarrel();
      document.documentElement.dataset.crt = m;
    }
    try { localStorage.setItem('codlab.crt', m); } catch (e) { /* storage blocked */ }
  }

  /** The curved glass, as an SVG displacement filter the scope canvases use.
   *
   *  Built the first time CRT is switched on rather than shipped in the page,
   *  and left in place after (a 0x0 svg nothing references once the attribute
   *  is gone), so a session that never turns it on never carries it. The map says, per pixel, where to sample the flat picture:
   *  source = dest * (1 + k r^2) / (1 + k), the mockup's warp inverted -- the
   *  middle of each edge stays put, the centre swells slightly and the corners
   *  bend away. Stretched over each canvas (objectBoundingBox), so one filter
   *  fits every size; measured in Edge bending a straight line near the edge
   *  outward by about 3px on a 600px canvas, and not at all with the filter off.
   */
  function ensureBarrel() {
    if (document.getElementById('fuBarrel')) return;
    const K = 0.06, SC = 0.1, N = 256;
    const m = document.createElement('canvas');
    m.width = m.height = N;
    const cx = m.getContext('2d');
    const img = cx.createImageData(N, N);
    for (let j = 0; j < N; j++) {
      for (let i = 0; i < N; i++) {
        const u = (i + 0.5) / N * 2 - 1, v = (j + 0.5) / N * 2 - 1;
        const f = K * (u * u + v * v - 1) / (1 + K);
        const o = (j * N + i) * 4;
        // Offsets as fractions of the box (half of u's -1..1 span), then
        // centred on 0.5 in the channel the filter reads.
        img.data[o] = Math.round(255 * Math.min(1, Math.max(0, 0.5 + u * f / 2 / SC)));
        img.data[o + 1] = Math.round(255 * Math.min(1, Math.max(0, 0.5 + v * f / 2 / SC)));
        img.data[o + 2] = 128;
        img.data[o + 3] = 255;
      }
    }
    cx.putImageData(img, 0, 0);
    const svg = svgEl('svg', { id: 'fuBarrelDefs', width: 0, height: 0, 'aria-hidden': 'true' });
    svg.style.position = 'absolute';
    const filter = svgEl('filter', { id: 'fuBarrel', x: 0, y: 0, width: 1, height: 1,
      primitiveUnits: 'objectBoundingBox', 'color-interpolation-filters': 'sRGB' });
    filter.append(
      svgEl('feImage', { href: m.toDataURL(), x: 0, y: 0, width: 1, height: 1,
                         preserveAspectRatio: 'none', result: 'map' }),
      svgEl('feDisplacementMap', { in: 'SourceGraphic', in2: 'map', scale: SC,
                                   xChannelSelector: 'R', yChannelSelector: 'G' }));
    svg.append(filter);
    document.body.append(svg);
  }

  /* ── chrome ─────────────────────────────────────────────────── */

  function toast(text, kind, hold = 4000) {
    // One edit can be several writes (a standing spread value takes crouch
    // and prone with it), and each may come back with the same sentence.
    for (const t of $('#toasts').children) if (t.textContent === text) return;
    const n = el('div', 'toast' + (kind ? ' is-' + kind : ''), text);
    // The Field Unit status bar keeps the last one after the toast fades.
    S.lastNote = text;
    paintStatusBar();
    $('#toasts').append(n);
    setTimeout(() => { n.style.opacity = '0'; n.style.transition = 'opacity .3s'; }, hold - 400);
    setTimeout(() => n.remove(), hold);
  }

  function banner(text, isError) {
    const b = $('#banner');
    b.textContent = text || '';
    b.hidden = !text;
    b.classList.toggle('is-error', !!isError);
  }

  const guard = (fn) => async (...args) => {
    try { await fn(...args); } catch (e) { toast(e.message, 'bad'); console.error(e); }
  };

  /* ── boot ───────────────────────────────────────────────────── */

  async function boot() {
    wireChrome();
    const info = await api('/games');
    S.games = info.games;
    S.config = info.config;
    applyTheme(S.config.theme);
    applyCrt(S.config.crt);
    S.allFields = !!S.config.allFields;
    S.matchStances = !!S.config.matchStances;

    if (!S.games.length) {
      banner('No game adapters are registered. This build cannot read any game yet.', true);
      return;
    }
    const sel = $('#gameSelect');
    sel.innerHTML = '';
    for (const g of S.games) sel.append(new Option(g.display, g.id));
    S.game = S.games[0].id;
    sel.value = S.game;
    // A picker with one entry asks a question that has one answer. The server
    // decides how many games there are, so this un-hides itself the day a
    // second one is released, with no change here.
    renderGameField();

    reportChecks();
    await loadSchema();
    await refreshMods();
    await refreshSession();
    await offerRecovery();
    initUpdater();
  }

  /* ── auto-updater ───────────────────────────────────────────── */

  let updatePollTimer = null;

  function formatBytesMB(bytes) {
    const n = Number(bytes || 0);
    if (!Number.isFinite(n) || n <= 0) return '';
    if (n >= 1024 * 1024) return (n / (1024 * 1024)).toFixed(1) + ' MB';
    return Math.max(1, Math.round(n / 1024)) + ' KB';
  }

  function paintUpdatePill(u) {
    S.update = u || null;
    const pill = $('#updateFlag');
    if (!pill) return;
    if (u && u.available && u.latestVersion) {
      pill.textContent = 'Update v' + u.latestVersion + ' available';
      pill.title = 'Click to review CoD Weapon Lab v' + u.latestVersion + ' before downloading';
      pill.hidden = false;
    } else {
      pill.hidden = true;
    }
  }

  async function refreshUpdateStatus() {
    try {
      const u = await api('/update');
      paintUpdatePill(u);
      return u;
    } catch (e) {
      return null;
    }
  }

  function paintUpdateDialog(u) {
    if (!u) return;
    const ver = u.latestVersion || '';
    const sizeText = formatBytesMB(u.sizeBytes);
    const modeLabel = u.installMode === 'portable' ? 'download the portable ZIP for' : 'download and install';
    $('#updateTitle').textContent = ver ? ('Update v' + ver + ' available') : 'Update available';
    $('#updateLead').textContent =
      'Do you want to ' + modeLabel + ' CoD Weapon Lab v' + ver
      + (sizeText ? ' (' + sizeText + ')' : '') + ' from GitHub?';

    const link = $('#updateUrl');
    link.textContent = u.downloadUrl || u.releaseUrl || '';
    link.href = u.downloadUrl || u.releaseUrl || '#';

    const sum = $('#updateSummary');
    if (u.summary) {
      sum.textContent = u.summary;
      sum.hidden = false;
    } else {
      sum.hidden = true;
    }

    const dirty = Boolean(S.session && S.session.open && S.session.dirty);
    $('#updateDirtyWarn').hidden = !dirty;

    const loopWarn = $('#updateLoopWarn');
    if (u.loopWarning) {
      loopWarn.textContent = u.loopWarning;
      loopWarn.hidden = false;
    } else {
      loopWarn.hidden = true;
    }

    const runBox = $('#updateRun');
    const errBox = $('#updateRunError');
    const busy = Boolean(u.busy || u.state === 'downloading' || u.state === 'launching');
    $('#btnUpdateApply').disabled = busy || u.state === 'portable_ready';
    $('#btnUpdateSkip').disabled = busy;
    $('#btnUpdateDisable').disabled = busy;
    $('#btnUpdateNotNow').disabled = u.state === 'launching';

    if (u.state === 'downloading') {
      runBox.hidden = false;
      $('#updateRunMessage').textContent = 'Downloading ' + (u.filename || 'update') + '…';
      $('#updateRunPercent').textContent = String(u.percent || 0) + '%';
      $('#updateProgress').value = Number(u.percent || 0);
      errBox.hidden = true;
    } else if (u.state === 'launching') {
      runBox.hidden = false;
      $('#updateRunMessage').textContent = 'Verified. Launching installer and closing Weapon Lab…';
      $('#updateRunPercent').textContent = '100%';
      $('#updateProgress').value = 100;
      errBox.hidden = true;
    } else if (u.state === 'portable_ready') {
      runBox.hidden = false;
      $('#updateRunMessage').textContent = 'Verified ZIP saved to ' + (u.portablePath || 'Downloads') + ' (revealed in Explorer).';
      $('#updateRunPercent').textContent = '100%';
      $('#updateProgress').value = 100;
      errBox.hidden = true;
    } else if (u.error) {
      runBox.hidden = false;
      $('#updateRunMessage').textContent = 'Update did not complete';
      $('#updateRunPercent').textContent = '';
      $('#updateProgress').value = 0;
      errBox.textContent = u.error;
      errBox.hidden = false;
    } else {
      runBox.hidden = true;
      errBox.hidden = true;
    }
  }

  function openUpdateDialog(u) {
    const dlg = $('#dlgUpdate');
    if (!dlg) return;
    paintUpdateDialog(u || S.update);
    if (!dlg.open) dlg.showModal();
  }

  function stopUpdatePolling() {
    if (updatePollTimer !== null) {
      clearInterval(updatePollTimer);
      updatePollTimer = null;
    }
  }

  function initUpdater() {
    const pill = $('#updateFlag');
    const dlg = $('#dlgUpdate');
    if (pill) {
      pill.onclick = guard(async () => {
        const u = await refreshUpdateStatus();
        if (u && u.available) openUpdateDialog(u);
      });
    }
    if (dlg) {
      dlg.addEventListener('close', stopUpdatePolling);
      $('#btnUpdateNotNow').onclick = () => dlg.close();
      $('#btnUpdateSkip').onclick = guard(async () => {
        const ver = (S.update && S.update.latestVersion) || '';
        const u = await post('/update/settings', { skip_version: ver });
        paintUpdatePill(u);
        dlg.close();
        if (ver) toast('Skipped update v' + ver);
      });
      $('#btnUpdateDisable').onclick = guard(async () => {
        const u = await post('/update/settings', { auto_check: false });
        paintUpdatePill(u);
        dlg.close();
        toast('Automatic update checks turned off. You can re-enable them in Settings.');
      });
      $('#btnUpdateApply').onclick = guard(async () => {
        if (!S.update) return;
        paintUpdateDialog(Object.assign({}, S.update, {
          state: 'downloading', busy: true, percent: 0, error: '',
        }));
        stopUpdatePolling();
        updatePollTimer = setInterval(() => {
          api('/update').then((cur) => {
            paintUpdatePill(cur);
            if ($('#dlgUpdate').open) paintUpdateDialog(cur);
          }).catch(() => {});
        }, 250);
        try {
          const res = await post('/update/download-and-apply', {});
          stopUpdatePolling();
          const st = res && res.status ? res.status : await refreshUpdateStatus();
          if (st) {
            paintUpdatePill(st);
            paintUpdateDialog(st);
          }
          if (res && !res.ok && res.error) {
            toast(res.error, 'bad');
          } else if (res && res.portable) {
            toast('Verified portable ZIP saved to Downloads', 'good');
          }
        } catch (err) {
          stopUpdatePolling();
          const st = await refreshUpdateStatus();
          if (st) paintUpdateDialog(st);
          throw err;
        }
      });
    }
    refreshUpdateStatus();
    setTimeout(() => { refreshUpdateStatus(); }, 3200);
  }

  /* ── crash recovery ─────────────────────────────────────────── */

  /**
   * Every edit is journalled server-side, so a killed process leaves work
   * behind rather than losing it. Offer it back on the way in -- silently
   * sitting on someone's unsaved afternoon would be worse than losing it.
   */
  function recoveryMessage(r, fallbackCount, version) {
    const n = r.netChanges === undefined ? fallbackCount : r.netChanges;
    const replay = `Replayed ${r.replayed} of ${r.total} recorded operations. `;
    const changes = n === 0 ? `No unsaved changes remain; this session matches v${version}.`
      : n == null ? 'Review Changes to see what remains to save.'
      : `${n} unsaved change${n === 1 ? '' : 's'} remain. Save a version to keep them.`;
    const failed = r.failed && r.failed.length
      ? ` ${r.failed.length} could not be replayed; the original journal is retained.` : '';
    return replay + changes + failed;
  }

  async function offerRecovery() {
    const bar = $('#recoverBar');
    bar.innerHTML = '';
    let pending = [];
    try { pending = (await api('/recovery')).pending || []; } catch (e) { /* older server */ }
    if (!pending.length) { bar.hidden = true; return; }
    bar.hidden = false;

    const p = pending[0];
    bar.append(el('span', '', '⚠'));
    const text = el('span');
    text.append(document.createTextNode('Recorded edits to '));
    text.append(el('b', '', p.modName || p.modId));
    text.append(document.createTextNode(
      `: ${p.edits} edit target${p.edits === 1 ? '' : 's'} recorded after v${p.baseVersion}. `
      + 'Restore to check what still differs.'));
    bar.append(text);
    bar.append(el('span', 'recover-when', 'last edit ' + localTime(p.touched)));
    if (p.resumed) {
      // The log file went missing while the session was running, so what is
      // left starts part way through. Say so: a recovery that quietly drops
      // the first half of an afternoon is worse than one you can distrust.
      const w = el('span', 'recover-warn',
        'the log was interrupted, so earlier edits may be missing');
      w.title = 'The autosave file was deleted or replaced while the app was '
        + 'running. Everything after that point was recorded normally.';
      bar.append(w);
    }
    if (pending.length > 1) {
      bar.append(el('span', 'recover-when', `+${pending.length - 1} more mod`
        + (pending.length > 2 ? 's' : '')));
    }

    const actions = el('span', 'recover-actions');
    const restore = el('button', 'btn btn-primary btn-sm', 'Restore them');
    restore.onclick = guard(async () => {
      restore.disabled = true;
      restore.textContent = 'Restoring…';
      const r = await post('/recovery/restore', { modId: p.modId });
      await refreshMods();
      await refreshSession();
      await refreshChangeCount();
      toast(recoveryMessage(r, S.changeCounts.session, p.baseVersion),
        r.failed && r.failed.length ? 'bad' : 'good');
      if (r.failed && r.failed.length) console.warn('could not replay:', r.failed);
      await offerRecovery();
    });
    const drop = el('button', 'btn btn-sm', 'Discard');
    drop.onclick = guard(async () => {
      if (!confirm(`Throw away the ${p.edits} recorded edit target`
                   + `${p.edits === 1 ? '' : 's'} to ${p.modName || p.modId}? `
                   + 'This cannot be undone.')) return;
      await post('/recovery/discard', { modId: p.modId });
      await offerRecovery();
    });
    actions.append(restore, drop);
    bar.append(actions);
  }

  function localTime(iso) {
    if (!iso) return 'unknown';
    const d = new Date(iso);
    return isNaN(d) ? iso : d.toLocaleString();
  }

  /** Show the game picker only when there is a choice to make. */
  function renderGameField() {
    const field = $('#gameField');
    if (field) field.hidden = S.games.length < 2;
    paintFrameTitle();
  }

  /** How an install should be named wherever one is mentioned.
   *
   * The install record carries a *version* label ("ksg buff") and a mod id, so
   * anything built from it alone names the version and never the mod -- which
   * is how Settings came to offer "Uninstall ksg buff", naming something the
   * user had no way to place. The mod is the noun; the version is the detail.
   */
  function installedName(inst) {
    if (!inst) return '';
    const mod = inst.modName || inst.modId || 'a deleted mod';
    return `${mod} v${inst.version}${inst.label ? ` · ${inst.label}` : ''}`;
  }

  function reportChecks() {
    const g = S.games.find((x) => x.id === S.game);
    if (!g) return;
    const bad = g.checks.filter((c) => !c.ok);
    const src = g.stockSource;
    const parts = [];
    if (bad.length) {
      if (bad.length === 1 && bad[0].id === 'exe' && bad[0].detail) {
        parts.push(`${g.display}: ${bad[0].detail}`);
      } else {
        parts.push(`${g.display}: ${bad.map((c) => c.label).join('; ')}. Open Settings to fix the paths.`);
      }
    }
    if (src && src.externalWarning) {
      parts.push(src.externalWarning);
    }
    const isError = bad.length > 0 || !!(src && src.externalCorePatch);
    banner(parts.join(' — '), isError);
    const f = $('#installFlag');
    if (g.installed) {
      f.hidden = false;
      const full = 'installed: ' + installedName(g.installed);
      // Field Unit: the lamp already says "installed", so the readout is the
      // mod and version, uncapped, so the name reads whole; the version's
      // label rides in the tooltip. Classic keeps its capped sentence.
      f.textContent = isFieldUnit() || isAcid() || isOrdnance()
        ? `${g.installed.modName || g.installed.modId || 'a deleted mod'} v${g.installed.version}`
        : full;
      // Acid prints "Installed" and the route over the name (acid.css): a mod
      // folder and a core patch are different things to have in the game.
      f.dataset.route = { core_patch: 'core patch', mod_folder: 'mod folder' }[g.installed.method] || '';
      // The pill is capped in classic to leave room in the bar; this is the whole of it.
      f.title = full;
    } else f.hidden = true;
    paintStatusBar();
  }

  async function loadSchema() {
    S.schema = await api(`/games/${S.game}/schema`);
    S.profSpecs = S.schema.proficiencies || [];
    S.profs = [];
    S.editing = null;
  }

  async function refreshMods() {
    const r = await api('/mods?game=' + encodeURIComponent(S.game));
    S.mods = r.mods;
    const sel = $('#modSelect');
    sel.innerHTML = '';
    const open = S.session && S.session.open;
    if (!S.mods.length) {
      sel.append(new Option('No mods', ''));
      return;
    }
    // Without a placeholder the browser shows the first mod as if it were
    // loaded, and picking that same entry fires no change event -- so the
    // obvious action (choose the mod you can already see) does nothing at all.
    if (!open) sel.append(new Option('Choose a mod…', ''));
    for (const m of S.mods) sel.append(new Option(m.name, m.id));
    sel.value = open ? S.session.modId : '';
    paintAcidPicker();
    syncOrdnance();
  }

  /** Before another mod or version replaces the open session: if it holds
   *  edits no saved version has, ask. Replacing it drops them and starts the
   *  recovery log over, so nothing brings them back afterwards -- closing the
   *  window is safer than this, because the log survives that. `what` names
   *  what is being opened. True to go ahead. */
  async function okToLeaveUnsaved(what) {
    const s = S.session || {};
    if (!s.open) return true;
    await refreshChangeCount();
    // As the unsaved pill counts: the number where the server can give it
    // (edits made and undone again are nothing to lose), else the dirty flag.
    const counted = S.changeCounts.baseVersion !== null && S.changeCounts.baseVersion !== undefined;
    const n = counted ? S.changeCounts.session : s.dirty ? null : 0;
    if (!n && n !== null) return true;
    const one = n === 1;
    const edits = n === null ? 'Unsaved edits' : one ? '1 unsaved change' : `${n} unsaved changes`;
    const them = one ? 'it' : 'them';
    return confirmDanger({
      title: `Throw away ${n === null ? 'unsaved edits' : edits}?`,
      body: `${edits} to ${s.modName || s.modId} since v${s.baseVersion} ${one ? 'is' : 'are'} `
        + `in no saved version. Opening ${what} drops ${them}, and ${one ? 'it' : 'they'} cannot `
        + `be brought back. To keep ${them}, cancel and use Save version first.`,
      action: `Open ${what} anyway`,
    });
  }

  /** Open a mod in place of the session. False when the person chose to keep
   *  unsaved edits instead; `confirmed` when the caller has already asked. */
  async function openMod(modId, { confirmed = false } = {}) {
    if (!modId) return false;
    if (!confirmed) {
      const m = (S.mods || []).find((x) => x.id === modId);
      if (!(await okToLeaveUnsaved(m ? m.name : modId))) return false;
    }
    // The counts belong to the mod that is closing; carrying them across would
    // badge the new one with the old one's numbers until the fetch lands.
    S.changeCounts = { session: 0, stock: 0, baseVersion: null };
    S.stockVals = {};
    S.bands = {};
    S.habits = {};
    S.fireAnims = null;
    await post('/session/open', { modId });
    S.selected = null;
    S.attachments = [];
    S.profs = [];
    S.editing = null;
    await refreshSession();          // which counts the changes for us
    await refreshMods();
    return true;
  }

  async function refreshSession() {
    S.session = await api('/session');
    renderSessionChrome();
    // Every path that reloads the session -- opening a mod, rolling back to a
    // version, saving one -- changes both counts, so they are refreshed here
    // rather than at each call site, where one was always going to be missed.
    await refreshChangeCount();
    if (S.session.open) {
      await loadWeapons();
    } else {
      S.weapons = [];
      renderTree();
      renderEmpty();
    }
    // Opening, reverting and saving change what the other two views describe
    // as much as the editor, so whichever is on screen is redrawn. Otherwise
    // the bot table's stamp is checked in the background for the switch.
    if (S.view === 'changes') await renderDiff({ quiet: true });
    else if (S.view === 'bots') await renderBots({ quiet: true });
    else refreshBotState();
  }

  /**
   * Both change counts, so they are visible without opening the tab.
   *
   * The tab badge counts the whole mod, which is what the tab has always meant;
   * the unsaved count goes on the pill beside Save version, where it answers
   * the question that pill was already raising -- unsaved *what*, and how much.
   * One round trip for the pair, because this runs after every committed edit.
   */
  async function refreshChangeCount() {
    const badge = $('#changeCount');
    if (!S.session || !S.session.open) {
      badge.hidden = true;
      S.changeCounts = { session: 0, stock: 0, baseVersion: null };
      renderDiffScope();
      return;
    }
    try {
      S.changeCounts = await api('/session/diff/counts');
      S.noScopes = false;
      badge.hidden = !S.changeCounts.stock;
      badge.textContent = String(S.changeCounts.stock);
    } catch (e) {
      // A server started before this existed still answers everything else,
      // and would quietly ignore the scope on a discard -- so an undo offered
      // beside an unsaved edit would take the field back to the stock game
      // instead of to the saved value. Shut the unsaved view rather than let
      // it lie. (See "a running app serves new JS over old Python", NOTES §4.)
      S.noScopes = true;
      S.diffScope = 'stock';
      badge.hidden = true;
    }
    renderDirtyPill();
    renderDiffScope();
  }

  /** The unsaved pill: a count, and a way into the list it is counting. */
  function renderDirtyPill() {
    const s = S.session || {};
    const n = S.changeCounts.session;
    const pill = $('#dirtyFlag');
    // The session flag only records that something was *done*; undoing it all
    // again leaves the flag set with nothing to show, so where the count is
    // known it decides. The flag stands in when it is not.
    const counted = s.open && S.changeCounts.baseVersion !== null
      && S.changeCounts.baseVersion !== undefined;
    pill.hidden = counted ? !n : !s.dirty;
    pill.textContent = n ? `${n} unsaved` : 'unsaved';
    pill.title = n
      ? `${n} change${n === 1 ? '' : 's'} since v${S.changeCounts.baseVersion}`
        + '. Click to see them, or Save version to keep them.'
      : 'This session has edits that are not in a saved version yet.';
    paintStatusBar();
    paintLedger();
    if (mv.kind === 'hero') paintHeroText();
    syncOrdnance();
  }

  function renderSessionChrome() {
    const s = S.session || {};
    S.profDeltas = s.proficiencies || {};
    if (s.open) {
      if (s.botMode) {
        S.botMode = s.botMode;
        $$('#botMode .seg').forEach((x) => {
          const on = x.dataset.mode === S.botMode;
          x.classList.toggle('is-on', on);
          x.setAttribute('aria-pressed', on ? 'true' : 'false');
        });
      }
      if (s.botConvergence && $('#botSimConvergence')) {
        $('#botSimConvergence').value = s.botConvergence;
        if ($('#botSimFlat')) $('#botSimFlat').hidden = botLean() !== 'flat';
      }
    }
    renderDirtyPill();
    paintSpineStamp();
    $('#btnSave').disabled = !s.open;
    $('#btnInstall').disabled = !s.open;
    // Launching and the local server do not strictly need an open mod,
    // but everything else in that panel is about the mod you are working
    // on, so it follows Install rather than offering half a dialog.
    $('#btnGame').disabled = !s.open;
    // Disabled rather than hidden, so the switch keeps its shape when the
    // game changes.
    const bots = $('#viewSwitch [data-view="bots"]');
    bots.disabled = !botsAvailable();
    bots.title = bots.disabled
      ? 'Bot calibration is available for MW3 and World at War.' : '';
    if (bots.disabled && S.view === 'bots') selectView('weapons');
    const vs = $('#versionSelect');
    vs.innerHTML = '';
    if (s.open && s.versions) {
      for (const v of s.versions.slice().reverse()) {
        vs.append(new Option(`v${v.number} · ${v.label}`, String(v.number)));
      }
      vs.value = String(s.baseVersion);
      $('#modSelect').value = s.modId;
    } else {
      vs.append(new Option('-', ''));
    }
    paintAcidPicker();
    syncOrdnance();
  }

  async function loadWeapons() {
    touchData();
    const r = await api('/session/weapons');
    S.weapons = r.weapons;
    $('#weaponCount').textContent = `${S.weapons.length} weapons`;
    renderTree();
    if (S.weapons.length) {
      await selectWeapon(S.selected && S.weapons.some((w) => w.name === S.selected)
        ? S.selected : S.weapons[0].name);
    }
  }

  /** Edit or Compare: what a click in the weapon list does. */
  const setMode = guard(async (comparing) => {
    S.compareMode = !!comparing;
    renderTree();
    // The mode no longer decides what is charted -- the edited gun rides along
    // in both -- but the tree's markers, the mode hint and the stats rows all
    // read it, so they still follow the switch.
    renderMode();
    if (S.tab === 'stats') { renderStats(); scheduleStatsCharts(0); }
    else if (S.tab !== 'variants' && S.tab !== 'changes') await refreshCharts();
  });

  function renderMode() {
    const on = S.compareMode;
    const edit = $('#btnModeEdit'), cmp = $('#btnModeCompare');
    edit.classList.toggle('is-on', !on);
    cmp.classList.toggle('is-on', on);
    edit.setAttribute('aria-pressed', String(!on));
    cmp.setAttribute('aria-pressed', String(on));
    $('#sidebar').classList.toggle('is-comparing', on);
    $('#btnClearCompare').hidden = !S.compare.length;
    $('#modeHint').textContent = on
      ? (S.compare.length
          ? `click to add or remove · ${S.compare.length} pinned`
          : 'click weapons to add them to the comparison')
      : (S.compare.length
          ? `click a weapon to edit it · charted against ${S.compare.length} pinned`
          : 'click a weapon to edit its stats');
    paintModeBat();
  }

  /* ── weapon tree ────────────────────────────────────────────── */

  function renderTree() {
    paintStatusBar();                // its weapon count follows the list
    paintSpineStamp();
    const root = $('#weaponTree');
    root.innerHTML = '';
    const q = S.search.toLowerCase();
    const groups = new Map();
    const mirrored = new Set(S.weapons.filter((x) => x.mirrorOf).map((x) => x.mirrorOf));
    for (const w of S.weapons) {
      // A linked left hand is not a separate gun to tune; it follows its pair.
      if (w.mirrorOf && !S.showMirrors) continue;
      if (q && !w.name.toLowerCase().includes(q) && !(w.display || '').toLowerCase().includes(q)) continue;
      const key = w.category || 'other';
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(w);
    }
    if (!groups.size) {
      root.append(el('p', 'muted', S.weapons.length ? 'Nothing matches.' : 'Open a mod to see weapons.'));
      root.firstChild.style.padding = '10px';
      return;
    }
    const labels = (S.schema && S.schema.categories) || {};
    const order = Object.keys(labels);
    const keys = Array.from(groups.keys()).sort((a, b) => {
      const ia = order.indexOf(a), ib = order.indexOf(b);
      return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib) || a.localeCompare(b);
    });

    for (const key of keys) {
      // Shut groups open while searching: a match hidden in a closed group
      // reads as no match at all.
      const g = el('div', 'tree-group' + (S.collapsed.has(key) && !q ? ' is-collapsed' : ''));
      const head = el('div', 'tree-group-head');
      head.append(el('span', 'caret', '▾'), el('span', '', labels[key] || key),
        el('span', 'tree-group-count', String(groups.get(key).length)));
      head.onclick = () => {
        S.collapsed.has(key) ? S.collapsed.delete(key) : S.collapsed.add(key);
        renderTree();
      };
      const items = el('div', 'tree-items');
      for (const w of groups.get(key)) {
        const item = el('div', 'tree-item');
        if (w.name === S.selected) item.classList.add('is-active');
        // In the gun's own series colour, so the list, the legends and every
        // chart agree about which gun is which. A gun pinned more than once
        // (bare and with an attachment, say) shows the entry being edited if
        // there is one, since that is the one drawn orange, else its first.
        const pins = S.compare.filter((c) => c.weapon === w.name);
        if (pins.length) {
          item.classList.add('is-compared');
          const pin = pins.find((c) => c.key === selfKey()) || pins[0];
          item.style.setProperty('--compare-color', colorOf(pin));
        }
        if (w.deltaCount || w.overrideCount) item.classList.add('is-edited');
        const nm = el('span', 'tree-item-name', w.display || w.name);
        // The sidebar clips to one line, and a long display name then has no
        // way back -- KILLSTREAK REMOTE TURRET REMOTE is cut with no tooltip
        // and no wider view. A title on a *name* is not the same debt as a
        // title carrying an explanation: it recovers text that is on screen
        // but clipped, rather than hiding text that is nowhere else.
        nm.title = w.display && w.display !== w.name
          ? w.display + '  (' + w.name + ')' : w.name;
        item.append(nm);
        if (mirrored.has(w.name)) {
          const b = el('span', 'tree-item-badge', 'x2');
          b.title = 'Akimbo: the left-hand weapon is linked and follows this one.';
          item.append(b);
        }
        if (w.attachments.length) item.append(el('span', 'tree-item-badge', String(w.attachments.length)));
        item.onclick = guard(async () => {
          if (!S.compareMode) { await selectWeapon(w.name); return; }
          // A marked gun comes out, every pin of it with it -- a variant
          // pinned from a legend included, which nothing else here removes
          // one at a time. An unmarked gun goes in bare.
          if (S.compare.some((c) => c.weapon === w.name)) S.compare = S.compare.filter((c) => c.weapon !== w.name);
          else toggleCompare(w.name, []);
          await afterCompareChange();
        });
        items.append(item);
      }
      g.append(head, items);
      root.append(g);
    }
    if (window.OrdnanceFx) window.OrdnanceFx.positionClip();
  }

  /** Acid's spine prints the tracklist's size in its head and a catalogue
   *  line in its foot. Attributes the stylesheet reads, so the other looks,
   *  which never read them, carry them for nothing. */
  function paintSpineStamp() {
    const s = S.session || {};
    const edited = S.weapons.filter((w) => w.deltaCount || w.overrideCount).length;
    $('.sidebar-head').dataset.count = String(S.weapons.length);
    $('.sidebar-foot').dataset.stamp = s.open
      ? `${edited} edited · ${s.modId} · v${s.baseVersion}` : '';
  }

  /* ── weapon selection ───────────────────────────────────────── */

  let selectSeq = 0;

  async function selectWeapon(name) {
    const seq = ++selectSeq;
    S.selected = name;
    // Acid's drawing switches from the click, not from when the new gun's
    // numbers are in (a quarter second on a test mod): it knows the name.
    const next = S.weapons.find((x) => x.name === name);
    if (mv.hero && S.weapon && next && name !== S.weapon.name) heroSwitchBegin(next);
    let r;
    try {
      r = await api('/session/weapon/' + encodeURIComponent(name));
    } catch (e) {
      if (seq === selectSeq) heroSwitchBack();
      throw e;
    }
    if (seq !== selectSeq) return;
    S.weapon = r.weapon;
    S.weaponPresets = r.presets || [];
    S.attachments = S.attachments.filter((a) => S.weapon.attachments.includes(a));
    await Promise.all([ensureBands(S.weapon.category), ensureHabits(S.weapon.category),
                       ensureStock(S.weapon.name), ensureFireAnims()]);
    if (seq !== selectSeq) return;
    await refreshComposed();
  }

  async function refreshComposed() {
    if (!S.weapon) return;
    const vname = variantName(S.weapon, S.attachments);
    const q = S.profs.length ? '?prof=' + encodeURIComponent(S.profs.join(',')) : '';
    S.composed = await api('/session/variant/' + encodeURIComponent(vname) + q);
    syncAkimboControl();
    renderHeader();
    renderAttachbar();
    renderProfbar();
    renderMode();
    // An attachment toggle changes which pinned entry is the edited one, and
    // with it which colour the list should show.
    renderTree();
    await loadCompareStats();
    await renderPane();
  }

  // Only the newest load is allowed to publish its result. Each weapon is a
  // round trip, so holding an arrow key down starts a second pass before the
  // first has finished -- and pushing straight into S.compareStats meant both
  // passes appended to the same array, stacking the whole comparison up again
  // for every extra keypress. Compose into a local list, then swap it in.
  let compareSeq = 0;

  /** Composed stats for every weapon in the comparison tray. */
  async function loadCompareStats() {
    const seq = ++compareSeq;
    if (!S.compare.length) { S.compareStats = []; return; }
    const q = S.profs.length ? '?prof=' + encodeURIComponent(S.profs.join(',')) : '';
    const settled = await Promise.all(S.compare.map(async (c) => {
      const w = S.weapons.find((x) => x.name === c.weapon);
      if (!w) return null;
      const vname = variantName({ name: c.weapon, attachments: w.attachments },
                                c.attachments || []);
      try {
        const v = await api('/session/variant/' + encodeURIComponent(vname) + q);
        return { label: c.label, color: colorOf(c), stats: v.stats, self: c.key === selfKey() };
      } catch (e) { return null; }
    }));
    if (seq !== compareSeq) return;
    S.compareStats = settled.filter(Boolean);
  }

  /**
   * The stats tab's legend — the same one the Graphs tab has.
   *
   * It used to be a caption: colour keys and names, telling you which chip on a
   * row belonged to which gun. But the drawers hold the same charts as the
   * Graphs tab, drawn from the same responses in the same colours, so the two
   * gestures that legend has are worth exactly as much here. Hovering lifts one
   * weapon out of five overlaid crosshairs; clicking takes it out of the
   * comparison for a moment — off the charts *and* out of the row chips, since
   * a row is part of the comparison too.
   *
   * Built from `chartTargets()` rather than from `compareStats`, so it lists
   * precisely what the charts draw, including the gun in the editor.
   */
  function renderCompareBar() {
    const bar = $('#statsCompareBar');
    bar.innerHTML = '';
    bar.hidden = !S.compare.length;
    if (bar.hidden) return;
    const targets = chartTargets();
    const colors = targetColors(targets);
    // A muted weapon must not stay highlighted, or every chart dims at once.
    if (S.highlight && S.hiddenSeries.has(S.highlight)) S.highlight = null;
    bar.append(el('span', 'legend-title', 'Comparing'));
    for (const t of targets) {
      // Pinned or not, the gun in the editor is the one whose values the rows
      // are showing, and saying so is the whole reason this bar was a caption.
      const self = isEditorTarget(t);
      bar.append(legendEntry(t, colors.get(t.label) || colorFor(0),
                             self ? 'editing' : ''));
      if (self && editingTarget()) bar.append(legendPin());
    }
    bar.append(el('span', 'legend-hint',
      'hover to bring to front · click to leave one out'));
  }

  function variantName(w, atts) {
    const parts = w.name.split('_');
    const suffix = parts.length > 1 ? parts.pop() : '';
    const stem = parts.join('_');
    const chosen = w.attachments.filter((a) => atts.includes(a));
    return [stem, ...chosen].join('_') + (suffix ? '_' + suffix : '');
  }

  function renderHeader() {
    const w = S.weapon;
    $('#weaponTitle').textContent = w.display || w.name;
    const bits = [w.name];
    if (S.attachments.length) bits.push(S.attachments.map(attLabel).join(' + '));
    const n = Object.values(w.deltas || {}).reduce((a, d) => a + Object.keys(d.changes).length, 0);
    bits.push(`${w.attachments.length} attachments · ${n} delta values`);
    $('#weaponSubtitle').textContent = bits.join('  ·  ');
    const cn = $('#composedName');
    if (isFieldUnit() && S.composed) {
      // The concept's LCD strip: which layer an edit lands in, then the
      // variant it shows, dimmer. Classic keeps the bare variant name.
      const t = currentTarget();
      const layer = !t ? 'Bare weapon'
        : t.kind === 'proficiency' ? ((profSpec(t.token) || {}).label || t.token) : attLabel(t.token);
      cn.textContent = '';
      cn.append(el('span', 'lcd-dim', 'Editing'), el('span', 'lcd-layer', layer),
                el('span', 'lcd-dim lcd-name', S.composed.name));
    } else {
      cn.textContent = S.composed ? S.composed.name : '';
    }
    paintModelView();
    paintRail();
    syncOrdnance();
  }

  /* ── the model view: Field Unit's scope, Acid's drawing ──────────
     The open weapon drawn live from the game's own model by modelscope.js,
     with the chosen attachments mounted on its tags. Field Unit traces it on
     an oscilloscope in the front panel, beside the knobs, with the layer an
     edit lands in traced bright; Acid prints it as a halftone
     technical drawing, with callouts pinned to the model's own tags that
     follow it as it sways, a dimension line and a title block. The models
     come out of the user's install the first time any view asks
     (codlab/games/iw5/weaponart.py), in the background, so until then the view
     says so and polls. Built only in those two looks and removed when they
     are left, as the front panel is. */

  const mv = { kind: '', root: null, gl: null, plan: null, planFor: '', seq: 0, timer: 0, meshes: new Map(), hero: null };

  function modelMesh(model) {
    if (!mv.meshes.has(model)) {
      const p = api('/weaponart/' + S.game + '/model/' + encodeURIComponent(model));
      p.catch(() => mv.meshes.delete(model));
      mv.meshes.set(model, p);
    }
    return mv.meshes.get(model);
  }

  function modelSay(main, sub) {
    if (!mv.root) return;
    const box = mv.root.querySelector('.model-msg');
    box.hidden = !main;
    box.firstChild.textContent = main || '';
    box.lastChild.textContent = sub || '';
  }

  function modelMessage() {
    const msg = el('div', 'model-msg');
    msg.append(el('span', 'model-msg-main'), el('span', 'model-msg-sub'));
    return msg;
  }

  function buildScope() {
    const fig = el('figure', 'chart-card fu-modelscope');
    fig.id = 'fuModelScope';
    const cap = el('figcaption', null, 'Model');
    cap.append(el('span', 'cap-note fu-modelscope-note'), el('span', 'fu-modelscope-hint', 'drag to turn'));
    const canvas = el('canvas');
    canvas.setAttribute('role', 'img');
    fig.append(cap, canvas, modelMessage());
    // Its place is the front panel's knob row, and frontPanel moves it into
    // every panel it builds. Built before there is one (a gun opened on
    // another tab), it waits unattached for the first.
    const row = document.querySelector('.front-row');
    if (row) row.append(fig);
    // Sixty frames a second on the page's clock (pace), matching Acid's drawing:
    // uncapped, its glow passes held the browser's GPU process near 80 fps and
    // a full CPU core. Its trails fade by elapsed time, so capping fps keeps them identical.
    return { root: fig, canvas, opts: { mode: 'scope', maxFps: 60, pace } };
  }

  // Acid's callouts. Each hangs on the first of its tags the model has, and
  // each is also the picker for what mounts there: an attachment belongs to
  // the slot its model mounts on, else the one its name says, else Mods.
  // `want` is where a box goes when its tag gives it no place of its own, as a
  // share of the drawing's width, the muzzle to the left (the guns are drawn
  // from their left side, weaponart.py); `row` is above the gun or below it.
  const HERO_SLOTS = [
    { key: 'other', part: 'Mods', row: 'top', want: 0.08, tags: [] },
    { key: 'sights', part: 'Sights', row: 'top', want: 0.55,
      tags: ['tag_red_dot', 'tag_eotech', 'tag_acog_2', 'tag_thermal_scope', 'tag_hamr_hybrid'],
      names: /^(acog|eotech|reflex|thermal|hamrhybrid|hybrid|vzscope|zoomscope)/ },
    { key: 'port', part: 'Ejection', row: 'top', want: 0.38, tags: ['tag_brass'], info: true },
    { key: 'mag', part: 'Magazine', row: 'bottom', want: 0.65, tags: ['tag_clip'], names: /^xmags/ },
    { key: 'under', part: 'Underbarrel', row: 'bottom', want: 0.45,
      tags: ['tag_shotgun', 'tag_gp25', 'tag_m320', 'tag_grip'], names: /^(gl|gp25|m320|shotgun|grip)$/ },
    { key: 'muzzle', part: 'Muzzle', row: 'bottom', want: 0.12, tags: ['tag_flash', 'tag_silencer'], names: /^silencer/ },
  ];
  /* From this width the drawing is wide enough to put the tiles either side
     of the gun instead of over and under it, and the gun gets the height
     they took (.ac-hero.is-side). A rifle comes out bigger from about 1310,
     a pistol from about 1080; a sniper rifle, long enough to be held by the
     width, is the same size either way at about 1620. */
  const HERO_SIDE_MIN = 1320;

  const ease3 = (u) => { u = Math.max(0, Math.min(1, u)); return u < 0.5 ? 4 * u * u * u : 1 - Math.pow(-2 * u + 2, 3) / 2; };
  const easeOut3 = (u) => { u = Math.max(0, Math.min(1, u)); return 1 - Math.pow(1 - u, 3); };

  /** `text` with its first share `u` in place and the rest in stand-in
   *  characters that change with `seed`, as a readout that is still
   *  settling (the switch board's scramble). */
  function scramble(text, u, seed) {
    if (u >= 1) return text;
    const chars = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789/·._-';
    const n = Math.floor(text.length * Math.max(0, u));
    let out = text.slice(0, n);
    for (let i = n; i < text.length; i++) {
      out += text[i] === ' ' ? ' ' : chars[Math.floor(Math.abs(Math.sin((i + 1) * 12.9898 + seed * 78.233) * 43758.5453) % chars.length)];
    }
    return out;
  }

  /** Path data for the first share `k` of a polyline's length. */
  function polyD(pts, k) {
    if (!(k > 0.001) || pts.length < 2) return '';
    const f = (v) => v.toFixed(1);
    let len = 0;
    for (let i = 1; i < pts.length; i++) len += Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]);
    let left = len * Math.min(1, k), d = `M${f(pts[0][0])} ${f(pts[0][1])}`;
    for (let i = 1; i < pts.length && left > 0.01; i++) {
      const a = pts[i - 1], b = pts[i], l = Math.hypot(b[0] - a[0], b[1] - a[1]), t = Math.min(1, left / Math.max(0.001, l));
      d += `L${f(a[0] + (b[0] - a[0]) * t)} ${f(a[1] + (b[1] - a[1]) * t)}`;
      left -= l;
    }
    return d;
  }

  /* The red block's print (design canvas, "Weapons hero, dressed"). Static:
     drawn once, so its filters cost nothing per frame. */
  const RED_BLOCK = '<div class="ac-red-shadow"><div></div></div><svg width="106" height="78" viewBox="-1 -1 106 78"><defs><clipPath id="acRedClip"><path d="M0 0H90L104 14V30A8 8 0 0 0 104 46V76H0Z"/></clipPath><pattern id="acRedRidge" x="0" y="0" width="12" height="80" patternUnits="userSpaceOnUse"><rect x="0" y="0" width="3.4" height="80" fill="#951A0E"/><rect x="3.4" y="0" width="7.6" height="80" fill="#E1321E"/><rect x="11" y="0" width="1" height="80" fill="#A81D0D"/></pattern><pattern id="acRedCrest" x="0" y="0" width="12" height="80" patternUnits="userSpaceOnUse"><rect x="4" y="0" width="5" height="80" fill="#FFFFFF"/><rect x="2.4" y="0" width="1.6" height="80" fill="#FFFFFF" opacity="0.3"/><rect x="9" y="0" width="1.6" height="80" fill="#FFFFFF" opacity="0.3"/></pattern><radialGradient id="acRedBolt" cx="0.38" cy="0.38" r="0.72"><stop offset="0" stop-color="#DAD8D0"/><stop offset="0.6" stop-color="#A6A49C"/><stop offset="1" stop-color="#55524C"/></radialGradient><filter id="acRedSpeck" x="0" y="0" width="100%" height="100%"><feTurbulence type="fractalNoise" baseFrequency="1.2 0.5" numOctaves="2" seed="17"/><feColorMatrix type="matrix" values="0 0 0 0 0.16  0 0 0 0 0.03  0 0 0 0 0.02  0 0 0 12 -6.3"/></filter><filter id="acRedWearAmt" x="0" y="0" width="100%" height="100%"><feTurbulence type="fractalNoise" baseFrequency="0.035 0.06" numOctaves="2" seed="4"/><feColorMatrix type="matrix" values="0 0 0 0 1  0 0 0 0 1  0 0 0 0 1  0 0 0 5 -2.2"/></filter><mask id="acRedCrestMask" maskUnits="userSpaceOnUse" x="-2" y="-2" width="108" height="80"><rect x="-2" y="-2" width="108" height="80" fill="url(#acRedCrest)"/></mask><mask id="acRedWearMask" maskUnits="userSpaceOnUse" x="-2" y="-2" width="108" height="80"><rect x="-2" y="-2" width="108" height="80" fill="#FFFFFF" filter="url(#acRedWearAmt)"/></mask><linearGradient id="acRedWearSide" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#FFFFFF" stop-opacity="0.12"/><stop offset="0.45" stop-color="#FFFFFF" stop-opacity="0.45"/><stop offset="1" stop-color="#FFFFFF" stop-opacity="1"/></linearGradient><mask id="acRedWearSideMask" maskUnits="userSpaceOnUse" x="-2" y="-2" width="108" height="80"><rect x="-2" y="-2" width="108" height="80" fill="url(#acRedWearSide)"/></mask></defs><g clip-path="url(#acRedClip)"><rect x="0" y="0" width="104" height="76" fill="url(#acRedRidge)"/><g mask="url(#acRedCrestMask)"><g mask="url(#acRedWearSideMask)"><g mask="url(#acRedWearMask)"><rect x="0" y="0" width="104" height="76" filter="url(#acRedSpeck)"/></g></g></g><path d="M1 75V1H89.5" fill="none" stroke="rgba(255,140,120,0.35)" stroke-width="1.2"/><path d="M90 0.5L103.5 14V30M103.5 46V75.5H1" fill="none" stroke="rgba(70,6,0,0.65)" stroke-width="1.4"/></g><path d="M0 0H90L104 14V30A8 8 0 0 0 104 46V76H0Z" fill="none" stroke="#5A0F06" stroke-width="1"/><g fill="rgba(40,4,0,0.35)"><circle cx="8.6" cy="13" r="4.6"/><circle cx="8.6" cy="65" r="4.6"/><circle cx="27.6" cy="33" r="4.6"/></g><g fill="url(#acRedBolt)" stroke="#1A1917" stroke-width="0.8"><circle cx="8" cy="12" r="4.4"/><circle cx="8" cy="64" r="4.4"/><circle cx="27" cy="32" r="4.4"/></g><path d="M5.4 13.6L10.6 10.4M5.6 62.2L10.4 65.8M24.4 33.4L29.6 30.6" stroke="#2B2825" stroke-width="1.2"/></svg>';

  function buildHero() {
    const root = el('section', 'ac-hero');
    root.id = 'acHero';
    const name = el('div', 'ac-hero-name');
    name.setAttribute('aria-hidden', 'true');
    const stage = el('div', 'ac-hero-stage');
    const canvas = el('canvas', 'ac-hero-art');
    canvas.setAttribute('role', 'img');
    stage.append(canvas);
    const NS = 'http://www.w3.org/2000/svg';
    const svg = document.createElementNS(NS, 'svg');
    svg.setAttribute('class', 'ac-hero-lines');
    svg.setAttribute('aria-hidden', 'true');
    const path = (cls, host) => { const p = document.createElementNS(NS, 'path'); p.setAttribute('class', cls); (host || svg).append(p); return p; };
    // The dimension line lies under the gun, so leaders cross over it rather
    // than through its words.
    const under = document.createElementNS(NS, 'svg');
    under.setAttribute('class', 'ac-hero-under');
    under.setAttribute('aria-hidden', 'true');
    const lines = { dim: path('ac-dim', under), arrows: path('ac-dim-arrows', under), leaders: path('ac-leaders'),
                    target: path('ac-leaders is-target'), off: path('ac-ring'), on: path('ac-ring is-on') };
    const dimText = el('div', 'ac-dim-text');
    // The gun's name again, bottom right, in the one corner the wide layout
    // leaves free (design canvas, "Switching weapons"): its class and number
    // in the list, and its file name, beside it.
    const plate = el('div', 'ac-plate');
    plate.setAttribute('aria-hidden', 'true');
    const plateCap = el('div', 'ac-plate-cap');
    const plateCls = el('span', 'ac-plate-cls'), plateDwg = el('span', 'ac-plate-dwg');
    plateCap.append(plateCls, plateDwg);
    const plateName = el('div', 'ac-plate-name');
    plate.append(plateCap, plateName);
    // The dressing (design canvas, "Weapons hero, dressed"): the weapon's own
    // file scrolling behind it, a skeleton it is clamped into, a ring of its
    // numbers turning round it (far half under the gun, near half over it), a
    // lime bracket holding the title block and a red tag.
    const file = el('div', 'ac-file');
    file.setAttribute('aria-hidden', 'true');
    const skel = document.createElementNS(NS, 'svg');
    skel.setAttribute('class', 'ac-skel');
    skel.setAttribute('aria-hidden', 'true');
    const defs = document.createElementNS(NS, 'defs');
    defs.innerHTML = '<linearGradient id="acSkelBone" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#FAF9F4"/>'
      + '<stop offset="0.45" stop-color="#E6E4DC"/><stop offset="1" stop-color="#BEBBB1"/></linearGradient>'
      // x and y too: in user space they default to -10%, and the mask then
      // cut off the frame's bottom bar and its corner piece.
      + '<mask id="acSkelCut" maskUnits="userSpaceOnUse" x="0" y="0"><rect fill="#FFFFFF"/><path fill="#000000"/></mask>';
    skel.append(defs);
    const skelBody = path('ac-skel-body', skel), skelEdge = path('ac-skel-edge', skel), skelBolts = path('ac-skel-bolts', skel);
    skelBody.setAttribute('mask', 'url(#acSkelCut)');
    const back = el('canvas', 'ac-ring-back'), front = el('canvas', 'ac-ring-front');
    back.setAttribute('aria-hidden', 'true');
    front.setAttribute('aria-hidden', 'true');
    const bracket = el('div', 'ac-bracket');
    bracket.setAttribute('aria-hidden', 'true');
    bracket.append(el('span', 'ac-bracket-dwg', 'DWG // 037'));
    // The red block: matte, ridged, screwed to the frame's left bar and through
    // its ear, over the butt of the stock. heroSkeleton sets its height on the frame.
    const red = el('div', 'ac-red');
    red.setAttribute('aria-hidden', 'true');
    red.innerHTML = RED_BLOCK;
    const callouts = new Map();
    const callout = (key, part, pick, row) => {
      const box = el(pick ? 'button' : 'div', 'ac-callout' + (pick ? ' is-pick' : ''));
      box.dataset.slot = key;
      if (row) box.dataset.row = row;
      if (pick) {
        box.type = 'button';
        box.setAttribute('aria-haspopup', 'menu');
        box.setAttribute('aria-expanded', 'false');
        box.onclick = () => openHeroPick(key, box);
      }
      const head = el('span', 'ac-callout-part');
      head.append(document.createTextNode(part), el('span', 'ac-callout-tag'));
      // Milky acrylic, screwed on at its corners, a sheen passing over it.
      const sheen = el('span', 'ac-sheen');
      sheen.setAttribute('aria-hidden', 'true');
      sheen.dataset.lag = ((key.length * 1.7) % 7).toFixed(1);
      box.append(sheen);
      for (const c of ['tl', 'tr', 'bl', 'br']) { const sc = el('span', 'ac-screw is-' + c); sc.setAttribute('aria-hidden', 'true'); box.append(sc); }
      box.append(head, el('span', 'ac-callout-value'), el('span', 'ac-callout-fit'));
      // What the crosshair is sent to (heroFocus): the tile under the pointer
      // or the one with the keyboard's focus.
      const set = (k, v) => () => { if (mv.hero && (v || mv.hero[k] === key)) mv.hero[k] = v ? key : ''; };
      box.addEventListener('pointerenter', set('hover', true));
      box.addEventListener('pointerleave', set('hover', false));
      box.addEventListener('focusin', set('focused', true));
      box.addEventListener('focusout', set('focused', false));
      return box;
    };
    for (const s of HERO_SLOTS) callouts.set(s.key, callout(s.key, s.part, !s.info, s.row));
    // The proficiency is a slot too, of the weapon rather than of the model:
    // it sits under the title block, off the drawing.
    const prof = callout('prof', 'Proficiency', true, '');
    const block = el('dl', 'ac-titleblock');
    const cells = {};
    for (const k of ['Dwg', 'Rev', 'Fit', 'State']) {
      const dd = el('dd');
      block.append(el('dt', null, k), dd);
      cells[k] = dd;
    }
    root.append(file, name, skel, under, back, stage, front, svg, dimText, red, bracket, plate,
                ...callouts.values(), block, prof, modelMessage());
    $('#attachbar').before(root);
    root.classList.toggle('is-side', root.clientWidth >= HERO_SIDE_MIN);
    markContent();
    // A sheen crosses each tile in the last 30% of every eight seconds.
    const sheens = Array.from(root.querySelectorAll('.ac-sheen'));
    moving(root, 60, (n, t) => {
      for (const s of sheens) {
        const u = Math.max(0, (((t + Number(s.dataset.lag)) % 8) / 8 - 0.7) / 0.3);
        const x = (-120 + 380 * u * u * (3 - 2 * u)).toFixed(1);
        if (s.acX !== x) { s.acX = x; s.style.transform = `translateX(${x}%) skewX(-18deg)`; }
      }
    }, heroDressShown);
    const dress = window.AcidFx ? new window.AcidFx.HeroDress(back, front) : null;
    mv.hero = { name, stage, svg, under, lines, dimText, callouts, prof, block, cells, anchor: {}, mounted: new Set(),
                rects: null, placed: false, file, fileFor: null,
                skel: { body: skelBody, edge: skelEdge, bolts: skelBolts, cut: defs.querySelector('mask'), size: '' },
                red, dress, target: '', hover: '', focused: '', ringFor: '', ringW: 0,
                plate: { root: plate, name: plateName, cls: plateCls, dwg: plateDwg },
                // What the words should now say (paintHeroText), which a
                // weapon switch brings in on its own schedule (heroApply).
                tileNext: {}, cellNext: null, nameNext: '', plateNext: null, dimNow: '', sw: null };
    const heroRo = new ResizeObserver(() => {
      if (!mv.hero) return;
      root.classList.toggle('is-side', root.clientWidth >= HERO_SIDE_MIN);
      mv.hero.rects = null;
      mv.hero.placed = false;
      // The gun is framed to a new size, so the ring is measured again.
      mv.hero.ringW = 0;
      mv.hero.ringHold = 0;
      heroSkeleton();
      if (mv.hero.fileChars && heroFileChars() !== mv.hero.fileChars) heroFile();
    });
    heroRo.observe(root);
    mv.hero.ro = heroRo;
    // Sixty pictures a second: the ring, the leaders and the crosshair are
    // drawn with each one, and a 240 Hz screen asked for four times that.
    return { root, canvas, opts: { mode: 'halftone', pitch: 3.4, onFrame: heroFrame, maxFps: 60, pace } };
  }

  /** The weapon's own file behind the drawing: every field it has, in five
   *  columns that scroll, the ones this mod moves off stock lit, as a
   *  tracklist is. Built again when the composed stats change, and when the
   *  columns come to fit a different number of characters.
   *
   *  A column is one block of preformatted text, each line padded to the
   *  column's width, and only the lit lines are elements of their own. It was
   *  an element per line, each clipping its name for an ellipsis: 4,600
   *  elements and 2,300 clips, and sorting the page into layers cost ~3.9 ms
   *  on every frame because of them. */
  function heroFile() {
    const h = mv.hero;
    if (!h || !S.composed) return;
    const st = S.composed.stats, stock = S.stockVals[S.weapon.name] || null;
    const order = (S.schema.fields || []).map((f) => f.name).filter((k) => k in st);
    for (const k of Object.keys(st)) if (!order.includes(k)) order.push(k);
    const chars = h.fileChars = heroFileChars();
    const short = (v) => { const s = fmt(v); return s.length > 14 ? s.slice(0, 13) + '…' : s; };
    const line = (k, v) => {
      const room = chars - v.length - 1;
      return (k.length > room ? k.slice(0, Math.max(1, room - 1)) + '…' : k).padEnd(chars - v.length) + v;
    };
    const per = Math.ceil(order.length / 5), cols = [];
    // Each column goes through once in 85 to 130 seconds, out of step.
    const laps = [95, 120, 85, 130, 105], now = performance.now() / 1000;
    // A new gun during a switch: each column runs the old file up and out
    // and the new one in behind it, 42 px on, and settles (the board: 1.1 s,
    // 0.12 s longer each column along).
    const roll = !!(h.sw && h.fileCols && h.fileWeapon && h.fileWeapon !== S.weapon.name);
    const cur = [];
    for (let c = 0; c < 5; c++) {
      const col = el('div', 'ac-file-col');
      const run = el('div', 'ac-file-run');
      const parts = [];
      let plain = [];
      const flush = () => { if (plain.length) parts.push(el('div', null, plain.join('\n'))); plain = []; };
      for (const k of order.slice(c * per, (c + 1) * per)) {
        const was = stock && k in stock ? stock[k] : undefined;
        const moved = was !== undefined && !near(was, st[k]) && typeof st[k] !== 'object';
        const text = line(k, moved ? short(was) + ' → ' + short(st[k]) : short(st[k]));
        if (moved) { flush(); parts.push(el('div', 'ac-file-lit', text)); } else plain.push(text);
      }
      flush();
      const was = h.fileCols ? h.fileCols[c] : null;
      const s = { run, parts, lap: laps[c], base: was ? (was.roll ? was.roll.t0 + was.roll.dur : was.base) : -17 * c, roll: null };
      if (roll && !was.roll) {
        // Where the old column stood, in pixels: its run is the file twice over.
        const H = was.run.offsetHeight / 2, lap = was.lap;
        const o0 = H * ((((now - was.base) % lap) + lap) % lap) / lap;
        const gap = el('div', 'ac-file-gap');
        run.append(...was.parts.map((n) => n.cloneNode(true)), gap, ...parts, ...parts.map((n) => n.cloneNode(true)));
        s.roll = { t0: now, o0, gap, dur: 1.1 + 0.12 * c, top: 0 };
      } else {
        // Twice over, so the scroll loops.
        run.append(...parts, ...parts.map((n) => n.cloneNode(true)));
      }
      col.append(run);
      cols.push(col);
      cur.push(s);
    }
    h.file.replaceChildren(...cols);
    for (const s of cur) if (s.roll) s.roll.top = s.roll.gap.offsetTop + s.roll.gap.offsetHeight;
    h.fileCols = cur;
    h.fileWeapon = S.weapon.name;
    moving(h.file, 60, (n, t) => {
      for (const s of cur) {
        if (s.roll) {
          const r = s.roll, u = t - r.t0 >= r.dur ? 1 : ease3((t - r.t0) / r.dur);
          if (u < 1) { s.run.style.transform = `translateY(${(-(r.o0 + (r.top - r.o0) * u)).toFixed(1)}px)`; continue; }
          // In: the old file leaves the column, and the new scrolls on from its top.
          s.run.replaceChildren(...s.parts, ...s.parts.map((p) => p.cloneNode(true)));
          s.base = r.t0 + r.dur;
          s.roll = null;
        }
        s.run.style.transform = `translateY(${(-50 * ((((t - s.base) % s.lap) + s.lap) % s.lap) / s.lap).toFixed(3)}%)`;
      }
    }, heroDressShown);
  }

  /** Whether the drawing's dressing is on screen: the Weapons view, and not
   *  sunk behind the Graphs (which hides the file and the tiles). */
  function heroDressShown() {
    const c = $('.content');
    return document.documentElement.dataset.view === 'weapons' && !(c && c.dataset.pane === 'graphs');
  }

  /** How many characters a file column holds: Space Mono advances 0.612 em,
   *  the lines are 8px, and a column keeps 6px clear at each side. */
  function heroFileChars() {
    const w = mv.hero ? mv.hero.file.clientWidth : 0;
    return Math.max(24, Math.floor((w / 5 - 12) / (8 * 0.612)));
  }

  /** The skeleton, drawn to the drawing's size (AcidFx.skeleton). */
  function heroSkeleton() {
    const h = mv.hero;
    if (!h || !window.AcidFx) return;
    const W = Math.round(mv.root.clientWidth), H = Math.round(mv.root.clientHeight);
    const size = W + 'x' + H;
    if (!W || !H || h.skel.size === size) return;
    h.skel.size = size;
    const k = window.AcidFx.skeleton(W, H, h.block.offsetWidth || 200);
    h.svg.parentNode.querySelector('.ac-skel').setAttribute('viewBox', `0 0 ${W} ${H}`);
    h.under.setAttribute('viewBox', `0 0 ${W} ${H}`);
    h.skel.body.setAttribute('d', k.solid);
    const [all, holes] = h.skel.cut.children;
    all.setAttribute('width', W);
    all.setAttribute('height', H);
    h.skel.cut.setAttribute('width', W);
    h.skel.cut.setAttribute('height', H);
    holes.setAttribute('d', k.holes);
    // The red block's screws land on the left bar and through the ear's hole.
    h.red.style.top = (k.ear - 15) + 'px';
    h.skel.edge.setAttribute('d', k.edge);
    h.skel.bolts.setAttribute('d', k.bolts.map((b) => `M${b[0] - 3.6} ${b[1]}a3.6 3.6 0 1 0 7.2 0a3.6 3.6 0 1 0 -7.2 0M${b[0] - 2.2} ${b[1] + 1.2}L${b[0] + 2.2} ${b[1] - 1.2}`).join(''));
  }

  /** Which callout an attachment belongs to (HERO_SLOTS). */
  function heroSlotOf(tok) {
    const plan = mv.plan && mv.plan.state === 'ready' ? mv.plan : null;
    const m = plan && plan.attachments[tok];
    if (m) for (const s of HERO_SLOTS) if (s.tags.includes(m.tag)) return s.key;
    for (const s of HERO_SLOTS) if (s.names && s.names.test(tok)) return s.key;
    return 'other';
  }

  /** Space the callouts out along their rows. Each wants to sit over (or
   *  under) its own tag, in the order the tags run along the gun, so no two
   *  leaders cross; where two would touch they are pushed apart, and a row
   *  that is full shares its width out evenly. Done once per layout, from the
   *  frame the model was then at, so the boxes hold still while it sways. */
  function heroPlace(info) {
    const h = mv.hero;
    const base = mv.root.getBoundingClientRect();
    const st = h.stage.getBoundingClientRect();
    const W = base.width, ox = st.left - base.left;
    // (Measured with the name it now carries: at a switch's T3 the new one.)
    h.plate.root.classList.remove('is-off');
    h.dimRoom = 0;
    if (mv.root.classList.contains('is-side')) { heroPlaceSides(info, base, st); return; }
    const rows = { top: [], bottom: [] };
    for (const s of HERO_SLOTS) {
      const box = h.callouts.get(s.key);
      if (box.hidden || box.classList.contains('is-leaving')) continue;
      box.style.top = box.style.bottom = '';
      const tag = h.anchor[s.key];
      const p = tag && info && info.tags[tag];
      rows[s.row].push({ box, want: p ? ox + p[0] : s.want * W });
    }
    const lay = (items, L, R) => {
      const gap = 12, n = items.length;
      if (!n) return;
      const w = Math.max(128, Math.min(200, (R - L - gap * (n - 1)) / n));
      items.sort((a, b) => a.want - b.want);
      let x = L;
      for (const it of items) { it.left = Math.max(x, it.want - w / 2); x = it.left + w + gap; }
      x = R;
      for (let i = n - 1; i >= 0; i--) { items[i].left = Math.min(items[i].left, x - w); x = items[i].left - gap; }
      for (const it of items) {
        it.box.style.left = Math.max(L, it.left).toFixed(0) + 'px';
        it.box.style.width = w.toFixed(0) + 'px';
      }
    };
    lay(rows.top, 0, W - h.block.offsetWidth - 16);
    // The name plate takes the bottom right corner as the wide layout has
    // it, where the bottom row can end short of it and keep its tiles at
    // their own 186 px (what "Mag 30 · reload 2.50 s" needs), and the
    // dimension's words fit to its left, where heroFrame slides them along
    // their line to clear it; else it stays off, since a tile's words matter
    // more than the name over again.
    const plate = h.plate.root, n = rows.bottom.length, end = plate.offsetLeft - 16;
    const fits = end >= n * 186 + Math.max(0, n - 1) * 12
      && dimWidth(h.dimNow || h.dimText.textContent) + 8 <= plate.offsetLeft - 14;
    plate.classList.toggle('is-off', !fits);
    h.dimRoom = fits ? plate.offsetLeft - 14 : 0;
    lay(rows.bottom, 0, fits ? end : W);
    h.rects = null;
    h.placed = true;
  }

  /** The wide drawing's layout: the tiles in two columns either side of the
   *  gun, split in the order their tags run along it (the first half to the
   *  muzzle's side), each tile level with its own tag where there is room so
   *  its leader runs straight across, pushed apart where two would touch.
   *  The columns stand 20 px off the stage, which CSS sizes for them. */
  function heroPlaceSides(info, base, st) {
    const h = mv.hero;
    const W = st.width, ox = st.left - base.left, oy = st.top - base.top;
    const items = [];
    for (const s of HERO_SLOTS) {
      const box = h.callouts.get(s.key);
      if (box.hidden || box.classList.contains('is-leaving')) continue;
      const tag = h.anchor[s.key];
      const p = tag && info && info.tags[tag];
      // A tile with no tag (the mods) heads its column.
      items.push({ box, x: p ? ox + p[0] : ox + s.want * W, y: p ? oy + p[1] : -Infinity });
    }
    items.sort((a, b) => a.x - b.x);
    const w = 200, gap = 20, T = 24, B = base.height - 26;
    const half = Math.ceil(items.length / 2);
    // The right column stops short of the name plate in the corner below it.
    const plate = h.plate.root, below = plate.offsetParent ? Math.min(B, plate.offsetTop - 10) : B;
    const cols = [[items.slice(0, half), ox - gap - w, B], [items.slice(half), st.right - base.left + gap, below]];
    for (const [list, left, B] of cols) {
      const n = list.length;
      if (!n) continue;
      const tall = list[0].box.offsetHeight || 48;
      const space = Math.max(8, Math.min(12, (B - T - tall * n) / Math.max(1, n - 1)));
      list.sort((a, b) => a.y - b.y);
      let y = T;
      for (const it of list) { it.top = Math.max(y, it.y - tall / 2); y = it.top + tall + space; }
      y = B;
      for (let i = n - 1; i >= 0; i--) { list[i].top = Math.min(list[i].top, y - tall); y = list[i].top - space; }
      for (const it of list) {
        it.box.style.left = Math.max(0, left).toFixed(0) + 'px';
        it.box.style.width = w + 'px';
        it.box.style.top = Math.max(T, it.top).toFixed(0) + 'px';
        it.box.style.bottom = 'auto';
      }
    }
    h.routes = null;
    h.rects = null;
    h.placed = true;
  }

  /** Where the callout boxes and the drawing sit in the hero, measured once
   *  per layout rather than every frame. */
  function heroRects() {
    const h = mv.hero;
    if (h.rects) return h.rects;
    const base = mv.root.getBoundingClientRect();
    const rel = (r) => ({ l: r.left - base.left, t: r.top - base.top, r: r.right - base.left, b: r.bottom - base.top });
    const out = { stage: rel(h.stage.getBoundingClientRect()), boxes: {}, H: base.height };
    // (A tile fading off a switch has no leader.)
    for (const [k, box] of h.callouts) if (!box.hidden && !box.classList.contains('is-leaving')) out.boxes[k] = rel(box.getBoundingClientRect());
    h.svg.setAttribute('viewBox', `0 0 ${Math.round(base.width)} ${Math.round(base.height)}`);
    h.rects = out;
    return out;
  }

  /** Each frame of the drawing: leaders from the tags to their callouts, the
   *  mount rings, and a dimension line under whatever the gun spans now.
   *  A leader runs straight up or down from its tag; one whose box sits to
   *  the side steps across on a rail of its own, the one with furthest to go
   *  nearest the boxes, so the steps nest instead of crossing. */
  function heroFrame(info) {
    const h = mv.hero;
    if (!h) return;
    if (!info) {
      // No gun to draw: a switch under way ends where it was going.
      if (h.sw) heroSwitchEnd(true);
      for (const p of Object.values(h.lines)) p.setAttribute('d', '');
      h.dimText.hidden = true;
      return;
    }
    if (h.sw) heroSwitchTick(info);
    const sw = h.sw, st = sw ? heroSwitchAt() : 0, T3 = sw && sw.T ? sw.T.T3 : Infinity;
    // Mid-switch, until the new gun's mounts are laid out, the old tiles
    // stand where they were.
    const early = !!sw && st < T3;
    // Placed on the first frame, and once more when the model has eased into
    // its framing: the first frames are still moving it into place.
    if (!early) {
      if (!h.placed) { heroPlace(info); h.settle = 45; }
      else if (h.settle > 0 && --h.settle === 0) heroPlace(info);
    }
    // Tiles on the move (heroSwitchLay): where they are now, every frame.
    if (mv.root.classList.contains('is-moving')) h.rects = null;
    const R = heroRects();
    const ox = R.stage.l, oy = R.stage.t;
    let on = '', off = '';
    const f = (v) => v.toFixed(1);
    const ring = (x, y) => `M${f(x - 4)} ${f(y)}a4 4 0 1 0 8 0a4 4 0 1 0 -8 0`;
    const rows = { top: [], bottom: [] }, anchors = [];
    for (const s of HERO_SLOTS) {
      const tag = h.anchor[s.key];
      const b = R.boxes[s.key];
      const p = tag && info.tags[tag];
      if (!p || !b) continue;
      const x = ox + p[0], y = oy + p[1];
      rows[s.row].push({ key: s.key, x, y, b, tx: Math.min(Math.max(x, b.l + 14), b.r - 14) });
      anchors.push({ key: s.key, tag, x, y, want: s.want });
      if (h.mounted.has(s.key) || s.key === h.target) on += ring(x, y); else off += ring(x, y);
    }
    // The leaders, as polylines from each tag to its tile.
    const polys = [];
    if (!early && mv.root.classList.contains('is-side')) {
      const all = rows.top.concat(rows.bottom).map((L) => {
        const left = (L.b.l + L.b.r) / 2 < L.x;
        return Object.assign(L, { left, edge: left ? L.b.r : L.b.l });
      });
      // (Not behind the Graphs, where the tiles are hidden and have no size.)
      for (const left of [true, false]) {
        const list = heroDressShown() ? all.filter((L) => L.left === left) : [];
        heroColumnLeaders(list, left).forEach((pts, i) => polys.push({ key: list[i].key, pts }));
      }
    }
    if (!early && !mv.root.classList.contains('is-side')) {
      for (const [row, list] of Object.entries(rows)) {
        const top = row === 'top';
        list.sort((a, b) => Math.abs(b.tx - b.x) - Math.abs(a.tx - a.x));
        list.forEach((L, i) => {
          const edge = top ? L.b.b : L.b.t;
          if (Math.abs(L.tx - L.x) < 1) { polys.push({ key: L.key, pts: [[L.x, L.y], [L.x, edge]] }); return; }
          let rail = top ? edge + 10 + i * 7 : edge - 10 - i * 7;
          rail = top ? Math.min(rail, L.y - 4) : Math.max(rail, L.y + 4);
          polys.push({ key: L.key, pts: [[L.x, L.y], [L.x, rail], [L.tx, rail], [L.tx, edge]] });
        });
      }
    }
    let lead = '', leadT = '';
    if (early) {
      // The old gun's leaders draw back into their tags, its rings fade.
      const k = 1 - easeOut3(st / 0.35);
      for (const P of sw.leaders) lead += polyD(P.pts, k);
      on = sw.rings.on;
      off = sw.rings.off;
      h.lines.on.style.opacity = h.lines.off.style.opacity = k.toFixed(3);
    } else {
      // Mid-switch they draw out from their tags to the new tiles, one after
      // another along the slots, over 0.6 s each, and the rings come up.
      const order = HERO_SLOTS.map((s) => s.key);
      for (const P of polys) {
        const d = polyD(P.pts, sw ? ease3((st - T3 - 0.08 * order.indexOf(P.key)) / 0.6) : 1);
        if (P.key === h.target) leadT += d; else lead += d;
      }
      h.lines.on.style.opacity = h.lines.off.style.opacity = sw ? Math.min(1, (st - T3) / 0.2).toFixed(3) : '';
      if (!sw) { h.lastLeaders = polys; h.lastRings = { on, off }; }
    }
    h.lines.leaders.setAttribute('d', lead);
    h.lines.target.setAttribute('d', leadT);
    h.lines.on.setAttribute('d', on);
    h.lines.off.setAttribute('d', off);
    // The dressing, and which callout the crosshair holds.
    if (h.dress) {
      // Along the gun, as the slots are laid out: an order that does not
      // change when the gun is turned.
      anchors.sort((a, b) => a.want - b.want);
      // The ring does not move with the gun. It is sized to the gun seen
      // from the side, taken while it rests in its framing and kept for that
      // gun; turned before it has rested once, the first size holds until it
      // does. It is centred on the drawing area, where the gun is framed:
      // within ~8 px of the resting gun's centre (vs ~80 px swing from raw
      // outline rotation and ~16 px from idle sway).
      const w = info.box[2] - info.box[0], g = mv.gl;
      if (h.ringFor !== mv.planFor) { h.ringFor = mv.planFor; h.ringW = 0; h.ringHold = 0; }
      const resting = g && !g.drag && g.off && Math.abs(g.off.yaw) + Math.abs(g.off.pitch) < 1
        && g.view && g.target && Math.abs(g.view.size[0] - g.target.size[0]) <= 0.01;
      if (resting) h.ringW = Math.max(h.ringW, w);
      else if (!h.ringW && !h.ringHold) h.ringHold = w;
      // It grows with the gun, letters and all, however big the window frames
      // it; where the drawing's height is too short for its tilt, it tilts
      // less (HeroDress) rather than shrinking inside the gun. `room` is
      // how far up and down it may reach.
      const cx = ox + info.width / 2, cy = oy + info.height / 2;
      const stage = { cx, cy, R: Math.max(90, (h.ringW || h.ringHold || w) * 0.5), room: Math.min(cy, R.H - cy) };
      // Mid-switch: the ring rubbed out, empty, then typed; the crosshair
      // fading off the old gun, gone, then sweeping the new one's mounts.
      let mode = null;
      if (sw) {
        const T2 = sw.T ? sw.T.T2 : Infinity, sweep = T3 + 0.7;
        mode = {
          ring: st < 0.35 ? { erase: 1 - ease3(st / 0.35) } : st < T2 ? {} : st < T2 + 0.9 ? { typed: (st - T2) / 0.9 } : null,
          aim: st < 0.22 ? { alpha: 1 - st / 0.22 } : st < sweep ? { hide: true } : { sweep: st - sweep, alpha: (st - sweep) / 0.12 },
        };
        if (st >= sweep + anchors.length * 0.36 + 0.35) { heroSwitchEnd(false); mode = null; }
      }
      // The squeegee, wherever the print has it.
      const pb = info.print && info.print.blade;
      if (pb) (mode || (mode = {})).blade = { x: ox + pb.x, dir: pb.dir, ink: pb.ink, tremble: pb.tremble, alpha: pb.alpha };
      const hit = h.dress.frame(stage, anchors, performance.now(), h.sw ? '' : heroFocus(), mode);
      const lit = !h.sw || (mode && mode.aim && mode.aim.sweep !== undefined) ? hit : '';
      if (lit !== h.target) {
        h.target = lit;
        for (const [k, b] of h.callouts) b.classList.toggle('is-target', k === lit);
      }
    }
    // Under the gun's lower edge, behind it. Mid-switch it stays under the
    // old gun until the new one's mounts are laid out, then slides over.
    // Its words stay clear of the frame's bottom bar (18 px): a gun framed
    // tall, a P90 with the tiles to the sides, put them on it.
    let x0 = ox + info.box[0], x1 = ox + info.box[2], y = Math.round(Math.min(oy + info.box[3] - 12, R.H - 42));
    const was = sw && sw.dim;
    if (!sw) h.lastDim = { x0, x1, y };
    else if (was) {
      const u = early ? 0 : ease3((st - T3) / 0.75), L = (a, b) => a + (b - a) * u;
      x0 = L(was.x0, x0); x1 = L(was.x1, x1); y = Math.round(L(was.y, y));
      const text = u >= 1 || !sw.dimText || !h.dimNow ? h.dimNow || sw.dimText : early ? sw.dimText : heroDimRoll(sw.dimText, h.dimNow, u, Math.floor(st * 30));
      if (h.dimText.textContent !== text) h.dimText.textContent = text;
    }
    h.lines.dim.setAttribute('d', `M${f(x0)} ${y}H${f(x1)}M${f(x0)} ${y - 7}v14M${f(x1)} ${y - 7}v14`);
    h.lines.arrows.setAttribute('d', `M${f(x0)} ${y}l8 -3.5v7ZM${f(x1)} ${y}l-8 -3.5v7Z`);
    h.dimText.hidden = false;
    // Narrow, beside the name plate (heroPlace), the words slide left along
    // their line rather than run into it.
    const tx = Math.min((x0 + x1) / 2, h.dimRoom ? h.dimRoom - dimWidth(h.dimText.textContent) / 2 : Infinity);
    h.dimText.style.left = f(tx) + 'px';
    h.dimText.style.top = (y + 9) + 'px';
  }

  /** The dimension's words' width in px, from their length alone, so a
   *  frame reads no layout: the mono face's 0.612 em advance at 9.5 px, its
   *  0.06 em tracking, 6 px padding a side (.ac-dim-text; within a pixel of
   *  the drawn width on three guns). */
  const dimWidth = (t) => t.length * 9.5 * 0.672 + 12;

  /** One column's leaders in the wide layout, as polylines: each runs
   *  across from its tag, steps up or down on a rail, and on into its
   *  tile's near side. By default the rails stand by the column, and of the
   *  leaders stepping down the highest tag's goes nearest the tiles, of
   *  those stepping up the lowest's; with the tiles in their tags' order
   *  that crosses nothing. But the tiles hold still and the gun sways, and
   *  two tags nearly level trade places (the Pecheneg's ejection and muzzle,
   *  6 px apart): the far one's leader then runs straight through the near
   *  one's step, and no rail by the column avoids it. So a column whose
   *  leaders cross looks for a way that does not -- stepping before the
   *  nearer tag, or meeting the tile higher or lower -- and keeps what it
   *  found for as long as that still crosses nothing, so a leader does not
   *  change shape with every sway. */
  function heroColumnLeaders(list, left) {
    const h = mv.hero, n = list.length, dir = left ? -1 : 1;
    if (!n) return [];
    const memo = h.routes || (h.routes = {});
    const tyOf = (L, t) => {
      const lo = L.b.t + 12, hi = L.b.b - 12;
      return t === 'top' ? lo : t === 'bot' ? hi : Math.min(Math.max(L.y, lo), hi);
    };
    const railOf = (L, r) => {
      const N = r.k === 'before' && list.find((o) => o.key === r.of);
      const x = r.k === 'col' ? L.edge - dir * (10 + 7 * r.i) : r.k === 'own' ? L.x + dir * 10 : (N ? N.x : L.edge) - dir * 10;
      return dir > 0 ? Math.min(Math.max(x, L.x + 4), L.edge - 4) : Math.max(Math.min(x, L.x - 4), L.edge + 4);
    };
    const segs = (L, c) => {
      const ty = tyOf(L, c.ty);
      if (Math.abs(ty - L.y) < 1) return [[L.x, L.y, L.edge, L.y]];
      const r = railOf(L, c.rail);
      return [[L.x, L.y, r, L.y], [r, L.y, r, ty], [r, ty, L.edge, ty]];
    };
    // A run across and a run up or down cross when each passes inside the
    // other; runs touching at an end, or lying along each other, do not.
    const hits = (p, q) => {
      const ph = p[1] === p[3];
      if (ph === (q[1] === q[3])) return false;
      const a = ph ? p : q, v = ph ? q : p;
      return v[0] > Math.min(a[0], a[2]) + 0.5 && v[0] < Math.max(a[0], a[2]) - 0.5
          && a[1] > Math.min(v[1], v[3]) + 0.5 && a[1] < Math.max(v[1], v[3]) - 0.5;
    };
    const crossings = (ch) => {
      const S = list.map((L, i) => segs(L, ch[i]));
      let c = 0;
      for (let i = 0; i < n; i++) for (let j = i + 1; j < n; j++) for (const p of S[i]) for (const q of S[j]) if (hits(p, q)) c++;
      return c;
    };
    const idx = list.map((L, i) => i);
    const plain = new Array(n);
    idx.filter((i) => tyOf(list[i], 'mid') > list[i].y).sort((a, b) => list[a].y - list[b].y)
      .forEach((i, k) => { plain[i] = { rail: { k: 'col', i: k }, ty: 'mid' }; });
    idx.filter((i) => !plain[i]).sort((a, b) => list[b].y - list[a].y)
      .forEach((i, k) => { plain[i] = { rail: { k: 'col', i: k }, ty: 'mid' }; });
    const kept = list.map((L) => memo[L.key]);
    let pick = kept.every(Boolean) && !crossings(kept) ? kept : null;
    if (!pick && !crossings(plain)) pick = plain;
    const side = left ? '<' : '>', now = performance.now();
    if (!pick && !(memo[side] > now)) {
      // Every rail and meeting point for each, tried together: 18 ways for
      // each of three leaders is under six thousand, and it only runs when
      // what it has crosses, at most four times a second.
      memo[side] = now + 250;
      const ways = list.map((L) => {
        const rails = idx.map((i) => ({ k: 'col', i })).concat([{ k: 'own' }],
          list.filter((o) => o !== L && dir * (o.x - L.x) > 20).map((o) => ({ k: 'before', of: o.key })));
        const out = [];
        for (const ty of ['mid', 'top', 'bot']) for (const rail of rails) out.push({ rail, ty });
        return out;
      });
      const odo = new Array(n).fill(0);
      let best = null, bestC = Infinity, bestOff = Infinity;
      for (;;) {
        const ch = odo.map((k, i) => ways[i][k]);
        const c = crossings(ch);
        const off = ch.reduce((a, w, i) => a + (w.ty !== 'mid') + (w.rail.k !== 'col'), 0);
        if (c < bestC || (c === bestC && off < bestOff)) { best = ch; bestC = c; bestOff = off; }
        if (!c && !off) break;
        let i = 0;
        while (i < n && ++odo[i] === ways[i].length) odo[i++] = 0;
        if (i === n) break;
      }
      pick = best;
    }
    if (!pick) pick = kept.every(Boolean) && crossings(kept) <= crossings(plain) ? kept : plain;
    list.forEach((L, i) => { memo[L.key] = pick[i]; });
    return list.map((L, i) => {
      const s = segs(L, pick[i]);
      return s.length === 1 ? [[L.x, L.y], [L.edge, L.y]] : [[L.x, L.y], [s[1][0], L.y], [s[1][0], s[1][3]], [L.edge, s[1][3]]];
    });
  }

  /** The slot the crosshair is sent to, if any: the one being picked for,
   *  else the tile under the pointer, else the one with the keyboard's
   *  focus. None, and it walks the tags on its own. */
  function heroFocus() {
    const h = mv.hero;
    return (heroPick && heroPick.slot) || (h && (h.hover || h.focused)) || '';
  }

  /** The hero's words: callout values from the composed stats, what each
   *  mount carries, and the title block. Cheap; runs with every header paint. */
  function paintHeroText() {
    const h = mv.hero;
    if (!h || !S.weapon) return;
    // A gun clicked and still loading is already on its way in (selectWeapon
    // began its switch): the old one, still S.weapon, is not repainted, nor
    // taken for a switch back.
    if (S.selected && S.selected !== S.weapon.name && h.shownFor === S.selected) return;
    // Another gun than the one on show: it comes in as the board has it
    // (heroSwitchBegin), and what follows only says what the words become.
    if (h.shownFor && h.shownFor !== S.weapon.name) heroSwitchBegin(S.weapon);
    h.shownFor = S.weapon.name;
    // The faders, the lamps and the moved marks here all measure from stock,
    // which only the Field Unit front panel asked for until now.
    ensureStock(S.weapon.name);
    const st = (S.composed && S.composed.stats) || {};
    const num = (v, dp) => (v === undefined || v === null || !isFinite(Number(v)) ? '-' : Number(v).toFixed(dp));
    const display = S.weapon.display || S.weapon.name;
    h.nameNext = display;
    h.plateNext = { name: display, cls: weaponClassLine(S.weapon), dwg: S.weapon.name.toUpperCase() };
    const plan = mv.plan && mv.plan.state === 'ready' ? mv.plan : null;
    const tags = plan ? plan.mesh.tags || {} : {};
    const on = new Set(S.attachments);
    const target = currentTarget();
    const moved = (...names) => names.some((n) => {
      const r = knobRef(n);
      return r.value !== null && r.value !== undefined && st[n] !== undefined && !near(Number(st[n]), Number(r.value));
    });
    const value = {
      sights: ['ADS ' + num(st.adsTransInTime, 2) + ' s · fov ' + num(st.adsZoomFov, 0), moved('adsTransInTime', 'adsZoomFov')],
      port: [num(st.fireTime, 3) + ' s · ' + rpmOf(st) + ' rpm', moved('fireTime')],
      mag: ['Mag ' + num(st.clipSize, 0) + ' · reload ' + num(st.reloadTime, 2) + ' s', moved('clipSize', 'reloadTime')],
      under: [null, false],
      other: [null, false],
      muzzle: ['Dmg ' + num(st.damage, 0) + ' → ' + num(st.minDamage, 0) + ' · '
               + metres(st.maxDamageRange || 0) + '–' + metres(st.minDamageRange || 0), moved('damage', 'minDamage', 'maxDamageRange', 'minDamageRange')],
    };
    h.mounted = new Set();
    const next = {};
    for (const s of HERO_SLOTS) {
      const tag = s.tags.find((t) => tags[t]) || null;
      h.anchor[s.key] = tag;
      const fits = S.weapon.attachments.filter((t) => heroSlotOf(t) === s.key);
      const mounted = fits.filter((t) => on.has(t));
      const t = next[s.key] = { hidden: s.info ? !tag : !fits.length };
      if (t.hidden) continue;
      if (mounted.length) h.mounted.add(s.key);
      const [text, isMoved] = value[s.key];
      Object.assign(t, {
        tag: tag ? ' [' + tag + ']' : '',
        value: text === null ? (mounted.length ? mounted.map(attLabel).join(' + ') : 'empty') : text,
        moved: !!isMoved,
        fit: s.info ? '' : mounted.length && text !== null ? '+ ' + mounted.map(attLabel).join(' + ')
          : `${fits.length} fit${fits.length === 1 ? 's' : ''} · pick`,
        mounted: mounted.length > 0,
        editing: !!(target && target.kind === 'attachment' && mounted.includes(target.token)),
        label: s.info ? '' : `${s.part}: ${mounted.length ? mounted.map(attLabel).join(' and ') : 'nothing mounted'}. Pick what mounts here.`,
      });
    }
    h.tileNext = next;
    const pSpec = S.profs.length ? profSpec(S.profs[0]) : null;
    h.prof.hidden = !S.profSpecs.length;
    h.prof.querySelector('.ac-callout-value').textContent = pSpec ? pSpec.label : 'none';
    h.prof.querySelector('.ac-callout-fit').textContent = pSpec
      ? (pSpec.exportable ? 'perk · every gun' : 'chart only') : `${S.profSpecs.length} perks · pick`;
    h.prof.classList.toggle('is-mounted', !!pSpec);
    h.prof.classList.toggle('is-editing', !!(target && target.kind === 'proficiency'));
    h.prof.setAttribute('aria-label', `Proficiency: ${pSpec ? pSpec.label : 'none'}. Pick one.`);
    const n = (S.changeCounts && S.changeCounts.session) || 0;
    const vs = $('#versionSelect');
    const verText = vs && vs.selectedOptions[0] ? vs.selectedOptions[0].textContent : 'v' + ((S.session && S.session.baseVersion) || '-');
    h.cellNext = {
      Dwg: S.weapon.name,
      Rev: verText + ' · ' + Object.values(S.weapon.deltas || {}).reduce((a, d) => a + Object.keys(d.changes).length, 0) + ' deltas',
      Fit: S.attachments.length ? S.attachments.map(attLabel).join(' + ') : 'Bare weapon',
      State: n ? n + ' unsaved' : 'Saved',
    };
    h.cells.State.classList.toggle('is-unsaved', n > 0);
    heroApply();
    if (h.dress) {
      const dmg = num(st.damage, 0), min = num(st.minDamage, 0);
      h.dress.setText([S.weapon.display || S.weapon.name, S.weapon.name, rpmOf(st) + ' rpm', num(st.clipSize, 0) + ' rnd',
        'dmg ' + dmg + ' / ' + min, metres(st.maxDamageRange || 0) + ' to ' + metres(st.minDamageRange || 0), ''].join(' · ').toUpperCase());
    }
    if (h.fileFor !== S.composed) { h.fileFor = S.composed; heroFile(); }
    heroSkeleton();
    h.rects = null;
    // Laid out again only when the boxes it has to place change; through a
    // switch, when the new gun's mounts are known (heroSwitchLay).
    if (!h.sw && heroTileSig() !== h.placedFor) { h.placedFor = heroTileSig(); h.placed = false; }
  }

  /** Which tiles the words ask for, and for which gun. */
  function heroTileSig() {
    const h = mv.hero;
    return S.weapon.name + '|' + HERO_SLOTS.filter((s) => h.tileNext[s.key] && !h.tileNext[s.key].hidden).map((s) => s.key).join(',');
  }

  /** "ASSAULT RIFLE · 02": the gun's class, and its place in the list. */
  function weaponClassLine(w) {
    const labels = (S.schema && S.schema.categories) || {}, order = Object.keys(labels);
    const cat = (c) => { const i = order.indexOf(c || 'other'); return i < 0 ? 99 : i; };
    const list = S.weapons.filter((x) => !x.mirrorOf || S.showMirrors)
      .map((x, i) => [x, i]).sort((a, b) => cat(a[0].category) - cat(b[0].category) || a[1] - b[1]).map((p) => p[0]);
    const at = list.findIndex((x) => x.name === w.name);
    // The list's heading is the plural ("Assault Rifles"); one gun is one of them.
    const label = (labels[w.category] || w.category || 'weapon').replace(/([^s])s$/, '$1');
    return (label + (at < 0 ? '' : ' · ' + String(at + 1).padStart(2, '0'))).toUpperCase();
  }

  /** The words the drawing shows, written as far as a weapon switch has got:
   *  none of it waits without one. The title block is the new gun's at the
   *  click, scrambled in over 0.35 s; the tiles keep the old gun's words
   *  until its red is printed (T2), then scramble in theirs; which tiles
   *  there are changes when the new mounts are laid out (heroSwitchLay). */
  function heroApply() {
    const h = mv.hero;
    if (!h || !h.cellNext) return;
    const sw = h.sw, st = sw ? heroSwitchAt() : Infinity, seed = sw ? Math.floor(st * 30) : 0;
    const T2 = sw && sw.T ? sw.T.T2 : Infinity;
    const put = (node, text) => { if (node.textContent !== text) node.textContent = text; };
    const uc = sw ? Math.min(1, st / 0.35) : 1;
    ['Dwg', 'Rev', 'Fit', 'State'].forEach((k, i) => put(h.cells[k], scramble(h.cellNext[k], uc, seed + i * 11)));
    if (!sw || st >= T2) {
      const u = sw ? Math.min(1, (st - T2) / 0.35) : 1;
      for (const s of HERO_SLOTS) {
        const box = h.callouts.get(s.key), t = h.tileNext[s.key];
        if (!t) continue;
        if (!sw) box.hidden = t.hidden;
        if (t.hidden) continue;
        put(box.querySelector('.ac-callout-tag'), t.tag ? scramble(t.tag, u, seed + 3) : '');
        const v = box.querySelector('.ac-callout-value');
        put(v, scramble(t.value, u, seed + 5));
        v.classList.toggle('is-moved', t.moved);
        put(box.querySelector('.ac-callout-fit'), scramble(t.fit, u, seed + 9));
        box.classList.toggle('is-mounted', t.mounted);
        box.classList.toggle('is-editing', t.editing);
        if (t.label) box.setAttribute('aria-label', t.label);
      }
    }
    if (!sw) {
      put(h.name, h.nameNext);
      const p = h.plate, n = h.plateNext;
      put(p.name, n.name); put(p.cls, n.cls); put(p.dwg, n.dwg);
    }
  }

  /* ── Acid: switching weapons ─────────────────────────────────────
     As the design canvas's "Switching weapons" board has it, in seconds from
     the click. The print is the model view's (modelscope.js, _printSwitch):
     the old gun's screen opens up coarse and breathes while the next loads,
     then a squeegee lays the new gun's red going right (from T1), its lime
     coming back (T2), off register, and the lime jolts into place (T3). The
     rest keys off the same clock:
       at the click  the title block scrambles to the new gun (0.35 s); both
                     names flip over letter by letter; the ring's words are
                     rubbed out from the end (0.35 s); the leaders draw back
                     into their tags; the crosshair fades (0.22 s)
       new stats     the file behind rolls the old gun's out and the new in
       T2            the tiles scramble to the new words; the ring is typed
                     again behind a lime caret (0.9 s)
       T3            the tiles move to the new mounts (heroSwitchLay), the
                     leaders draw out to them one after another, and the
                     dimension line slides to the new gun, its numbers rolling
       T3 + 0.7      the crosshair sweeps every new mount, 0.36 s each, and
                     then walks them as ever
     Nothing of it without motion wanted, or behind the Graphs. */

  function heroSwitchAt() {
    return (performance.now() - mv.hero.sw.t0) / 1000;
  }

  /** The drawing starts switching to weapon `w` ({name, display, category}). */
  function heroSwitchBegin(w) {
    const h = mv.hero;
    h.shownFor = w.name;
    if (h.sw) heroSwitchEnd(true);
    if (calmMotion() || !heroDressShown() || !mv.gl || !mv.gl.beginSwitch || !mv.gl.beginSwitch()) return;
    // What the click already tells: the rest follows with the gun's numbers.
    const to = w.display || w.name;
    h.nameNext = to;
    h.plateNext = { name: to, cls: weaponClassLine(w), dwg: w.name.toUpperCase() };
    if (h.cellNext) h.cellNext = Object.assign({}, h.cellNext, { Dwg: w.name });
    h.sw = {
      t0: performance.now(), T: null, laid: 0, arrive: false, left: false,
      leaders: h.lastLeaders || [], rings: h.lastRings || { on: '', off: '' },
      dim: h.lastDim || null, dimText: h.dimText.textContent,
      name: heroFlipBuild(h.name, h.name.textContent, to),
      plate: heroFlipBuild(h.plate.name, h.plate.name.textContent, to),
    };
    if (h.dress) h.dress.beginSwitch();
  }

  /** A switch begun for a gun that never came (its request failed): the
   *  drawing goes back to the one it had, printed in again. */
  function heroSwitchBack() {
    const h = mv.hero;
    if (!h || !S.weapon || h.shownFor === S.weapon.name) return;
    h.shownFor = S.weapon.name;
    heroSwitchEnd(true);
    if (mv.gl && mv.plan && mv.plan.state === 'ready') mv.gl.setModel(mv.plan);
    paintHeroText();
    paintModelView();
  }

  /** A name set out as letters twice over, the old and the new, each letter
   *  flipped on its own (heroFlipSet); a hidden copy keeps the name's box. */
  function heroFlipBuild(node, from, to) {
    const layer = (text) => {
      const s = el('span', 'ac-flip'), ch = Array.from(text).map((c) => el('span', 'ac-flip-ch', c));
      s.append(...ch);
      return [s, ch];
    };
    const size = el('span', 'ac-flip-size', from);
    const [a, old] = layer(from), [b, neu] = layer(to);
    for (const c of neu) c.style.transform = 'scaleY(0)';
    node.replaceChildren(size, a, b);
    return { size, old, neu, to };
  }

  /** Letter i of the old name folds shut from `start` + i * `stagger` over
   *  `dur`; letter i of the new one opens `grow` later. */
  function heroFlipSet(f, st, start, stagger, dur, grow) {
    const k = (i, off) => Math.max(0, Math.min(1, (st - start - off - stagger * i) / dur));
    const set = (c, sc) => {
      const v = sc <= 0.01 ? 'scaleY(0)' : sc >= 0.999 ? '' : `scaleY(${sc.toFixed(3)})`;
      if (c.acT !== v) { c.acT = v; c.style.transform = v; }
    };
    f.old.forEach((c, i) => set(c, Math.cos(Math.PI / 2 * k(i, 0))));
    f.neu.forEach((c, i) => set(c, Math.sin(Math.PI / 2 * k(i, grow))));
    if (st >= start + grow && f.size.textContent !== f.to) f.size.textContent = f.to;
  }

  /** A frame of the switch, before the drawing's own: the print's passes
   *  taken onto this clock once the model view knows them, the names, the
   *  caption, the words, and the tiles' moves. */
  function heroSwitchTick(info) {
    const h = mv.hero, sw = h.sw, st = heroSwitchAt(), pr = info.print;
    if (!sw.T) {
      if (pr && pr.T1 !== null) sw.T = { T1: st - (pr.e - pr.T1), T2: st - (pr.e - pr.T2), T3: st - (pr.e - pr.T3) };
      // No print under way (the view was resized, say): straight on.
      else if (!pr) sw.T = { T1: st, T2: st, T3: st };
    }
    heroFlipSet(sw.name, st, 0, 0.07, 0.16, 0.16);
    heroFlipSet(sw.plate, st, 0.1, 0.06, 0.14, 0.14);
    const cu = Math.max(0, Math.min(1, (st - 0.1) / 0.45)), seed = Math.floor(st * 30);
    const put = (node, text) => { if (node.textContent !== text) node.textContent = text; };
    if (h.plateNext) { put(h.plate.cls, scramble(h.plateNext.cls, cu, seed)); put(h.plate.dwg, scramble(h.plateNext.dwg, cu, seed + 7)); }
    heroApply();
    if (sw.T && st >= sw.T.T3 && !sw.laid) heroSwitchLay(info, st);
    if (sw.laid) {
      // Arrivals come up once they stand in their places; a tile the new gun
      // has no mount for fades where it stood, then goes.
      if (sw.arrive && st >= sw.laid + 0.03) { sw.arrive = false; for (const b of h.callouts.values()) b.classList.remove('is-arriving'); }
      if (!sw.left && st >= sw.laid + 0.32) {
        sw.left = true;
        for (const b of h.callouts.values()) if (b.classList.contains('is-leaving')) { b.classList.remove('is-leaving'); b.hidden = true; }
        h.rects = null;
      }
      if (st >= sw.laid + 0.5) mv.root.classList.remove('is-moving');
    }
  }

  /** T3: the new gun's tiles, where its mounts are. */
  function heroSwitchLay(info, st) {
    const h = mv.hero, sw = h.sw;
    sw.laid = st;
    mv.root.classList.add('is-moving');
    for (const s of HERO_SLOTS) {
      const box = h.callouts.get(s.key), t = h.tileNext[s.key];
      if (!t) continue;
      if (t.hidden && !box.hidden) box.classList.add('is-leaving');
      else if (!t.hidden && box.hidden) { box.classList.add('is-arriving'); box.hidden = false; sw.arrive = true; }
    }
    h.placedFor = heroTileSig();
    heroPlace(info);
    h.settle = 45;
  }

  /** The switch over: every word as it now is. `cut` when it ends early (a
   *  gun with no model, another switch), which lays the tiles out afresh. */
  function heroSwitchEnd(cut) {
    const h = mv.hero, sw = h && h.sw;
    if (!sw) return;
    h.sw = null;
    mv.root.classList.remove('is-moving');
    for (const b of h.callouts.values()) {
      if (b.classList.contains('is-leaving')) b.hidden = true;
      b.classList.remove('is-leaving', 'is-arriving');
    }
    h.lines.on.style.opacity = '';
    h.lines.off.style.opacity = '';
    if (h.dress) h.dress.endSwitch();
    if (h.dimNow) h.dimText.textContent = h.dimNow;
    heroApply();
    if (cut || heroTileSig() !== h.placedFor) { h.placedFor = heroTileSig(); h.placed = false; }
    h.rects = null;
  }

  /** The dimension's words part way from one gun's to the next: the numbers
   *  roll, the model's name scrambles in past halfway. */
  function heroDimRoll(a, b, u, seed) {
    const pa = a.split(' · '), pb = b.split(' · ');
    const num = (t) => parseFloat(t) || 0, cm = (t) => num((t.split('≈')[1]) || '');
    const L = (x, y) => x + (y - x) * u;
    const tail = u < 0.5 ? pa.slice(1).join(' · ') : scramble(pb.slice(1).join(' · '), (u - 0.5) * 3, seed);
    return L(num(pa[0]), num(pb[0])).toFixed(1) + ' u ≈ ' + Math.round(L(cm(pa[0]), cm(pb[0]))) + ' cm · ' + tail;
  }

  /* The pickers. A callout opens a short menu of what fits it: an attachment
     slot mounts one at a time (picking another swaps it, and the oldest other
     attachment makes room when the weapon would carry too many), Mods toggles
     each, the proficiency is one of its perks or none. Choosing is exactly
     what an attachment chip or a proficiency chip did, and the picked layer
     becomes the one the rows write to. */
  let heroPick = null;

  function closeHeroPick(refocus) {
    if (!heroPick) return;
    const p = heroPick;
    heroPick = null;
    p.node.remove();
    p.box.setAttribute('aria-expanded', 'false');
    document.removeEventListener('pointerdown', p.away, true);
    document.removeEventListener('keydown', p.keys, true);
    if (refocus && p.box.isConnected) p.box.focus();
  }

  /** The attachments after picking `tok` in `slot` (null: empty it), or null
   *  when the weapon cannot carry that combination. */
  function slotCombo(slot, tok) {
    const rules = (S.session && S.session.rules) || {};
    let next;
    if (slot === 'other') {
      next = !tok ? S.attachments.filter((a) => heroSlotOf(a) !== 'other')
        : S.attachments.includes(tok) ? S.attachments.filter((a) => a !== tok) : S.attachments.concat([tok]);
    } else {
      next = S.attachments.filter((a) => heroSlotOf(a) !== slot);
      if (tok && !S.attachments.includes(tok)) next.push(tok);
    }
    while (rules.maxCount && next.length > rules.maxCount) next.splice(next.findIndex((a) => a !== tok), 1);
    return legalWith(rules, S.weapon, next) ? next : null;
  }

  function openHeroPick(slot, box) {
    if (heroPick && heroPick.slot === slot) { closeHeroPick(true); return; }
    closeHeroPick(false);
    const menu = el('div', 'ac-pick');
    menu.setAttribute('role', 'menu');
    const items = [];
    const item = (label, opts) => {
      const b = el('button', 'ac-pick-item' + (opts.on ? ' is-on' : ''));
      b.type = 'button';
      b.setAttribute('role', opts.radio ? 'menuitemradio' : 'menuitemcheckbox');
      b.setAttribute('aria-checked', String(!!opts.on));
      b.append(el('span', 'ac-pick-box'), el('span', 'ac-pick-label', label));
      if (opts.count) b.append(el('span', 'ac-pick-count', String(opts.count)));
      if (opts.flag) b.append(el('span', 'ac-pick-flag', opts.flag));
      if (opts.why) b.title = opts.why;
      b.disabled = !!opts.disabled;
      b.onclick = guard(async () => { closeHeroPick(true); await opts.act(); });
      items.push(b);
      return b;
    };
    if (slot === 'prof') {
      menu.append(el('div', 'ac-pick-head', 'Proficiency · one per weapon'));
      const set = (tok) => async () => {
        S.profs = tok ? [tok] : [];
        S.editing = tok ? { kind: 'proficiency', token: tok } : null;
        await refreshComposed();
      };
      menu.append(item('None', { radio: true, on: !S.profs.length, act: set(null) }));
      for (const spec of S.profSpecs) {
        const d = S.profDeltas[spec.token];
        menu.append(item(spec.label, { radio: true, on: S.profs.includes(spec.token),
          count: d ? Object.keys(d.changes).length : 0, flag: spec.exportable ? '' : 'chart only',
          why: spec.help, act: set(S.profs.includes(spec.token) ? null : spec.token) }));
      }
    } else {
      const part = (HERO_SLOTS.find((s) => s.key === slot) || {}).part || slot;
      const fits = S.weapon.attachments.filter((t) => heroSlotOf(t) === slot);
      const mount = (tok) => async () => {
        const next = slotCombo(slot, tok);
        if (!next) return;
        S.attachments = next;
        S.editing = tok && next.includes(tok) ? { kind: 'attachment', token: tok } : null;
        await refreshComposed();
        if (S.tab === 'variants' && S.attachOnlyInVariants) paintVariants();
      };
      menu.append(el('div', 'ac-pick-head', slot === 'other' ? part + ' · any that fit' : part + ' · one at a time'));
      menu.append(item(slot === 'other' ? 'None of these' : 'Empty', { on: !fits.some((t) => S.attachments.includes(t)), act: mount(null) }));
      for (const tok of fits) {
        const on = S.attachments.includes(tok);
        const nd = Object.keys((S.weapon.deltas[tok] || { changes: {} }).changes).length;
        const spec = attSpec(tok);
        const ok = on || slotCombo(slot, tok);
        menu.append(item(attLabel(tok), { on, count: nd, disabled: !ok,
          why: ok ? (spec && spec.help) || '' : 'This weapon cannot carry it with what is mounted now.',
          act: mount(on ? (slot === 'other' ? tok : null) : tok) }));
      }
    }
    document.body.append(menu);
    const r = box.getBoundingClientRect();
    // Under the tile, or over it for the bottom row: a tile to the side
    // opens downward, into the sheet.
    const up = box.dataset.row === 'bottom' && !box.closest('.is-side');
    const top = up ? r.top - 6 - menu.offsetHeight : r.bottom + 6;
    menu.style.left = Math.max(8, Math.min(r.left, innerWidth - menu.offsetWidth - 8)).toFixed(0) + 'px';
    menu.style.top = Math.max(8, Math.min(top, innerHeight - menu.offsetHeight - 8)).toFixed(0) + 'px';
    box.setAttribute('aria-expanded', 'true');
    const live = () => items.filter((b) => !b.disabled);
    heroPick = {
      slot, box, node: menu,
      away: (e) => { if (!menu.contains(e.target) && !box.contains(e.target)) closeHeroPick(false); },
      keys: (e) => {
        if (e.key === 'Escape') { e.preventDefault(); closeHeroPick(true); return; }
        if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
        e.preventDefault();
        const list = live();
        const i = list.indexOf(document.activeElement);
        const next = list[(i + (e.key === 'ArrowDown' ? 1 : list.length - 1)) % list.length];
        if (next) next.focus();
      },
    };
    document.addEventListener('pointerdown', heroPick.away, true);
    document.addEventListener('keydown', heroPick.keys, true);
    (items.find((b) => b.classList.contains('is-on') && !b.disabled) || live()[0] || box).focus();
  }

  function dropModelView() {
    clearTimeout(mv.timer);
    if (mv.hero && mv.hero.ro) mv.hero.ro.disconnect();
    if (mv.gl) mv.gl.destroy();
    if (mv.root) mv.root.remove();
    Object.assign(mv, { kind: '', root: null, gl: null, plan: null, planFor: '', hero: null });
    markContent();
  }

  /* What acid.css reads off the weapon column -- which tab is open, whether
     the drawing and the rail are in it -- stated here rather than asked with
     :has(). Asked, it was asked again after every text change anywhere under
     the column, and every asking restyled the whole column: 13,328 elements,
     up to 55 ms, 34 times a second while the hipfire readout ran, which held
     the page to 29 frames a second. */
  function markContent() {
    const c = $('.content');
    if (!c) return;
    const on = $('.pane.is-active');
    c.dataset.pane = on ? on.dataset.pane : '';
    c.classList.toggle('has-ac-hero', !!document.getElementById('acHero'));
    c.classList.toggle('has-ac-rail', !!document.getElementById('acRail'));
  }

  /** Called from renderHeader: on a new weapon, new attachments, a theme change. */
  async function paintModelView() {
    const kind = !S.weapon || (S.game !== 'iw5' && S.game !== 't4') ? '' : isFieldUnit() ? 'scope' : isAcid() ? 'hero' : '';
    if (kind !== mv.kind) {
      dropModelView();
      if (!kind) return;
      const built = kind === 'scope' ? buildScope() : buildHero();
      Object.assign(mv, { kind, root: built.root });
      try {
        mv.gl = window.ModelScope ? new window.ModelScope(built.canvas, built.opts) : null;
      } catch (e) {
        mv.gl = null;
      }
      if (!mv.gl || !mv.gl.ok) {
        mv.gl = null;
        modelSay('No WebGL', 'This browser cannot draw the model.');
      }
    }
    if (!kind) return;
    if (kind === 'hero') paintHeroText();
    if (!mv.gl) return;
    const seq = ++mv.seq;
    const name = S.weapon.name;
    const vname = S.game === 't4' && S.composed && S.composed.name && S.composed.name !== name ? S.composed.name : '';
    const planKey = `${S.game}:${name}:${vname}`;
    if (mv.planFor !== planKey) {
      clearTimeout(mv.timer);
      // A gun already on the scope goes out through the waves now, and they
      // carry its sparks while the next one loads (modelscope.js, beginSwitch).
      if (mv.planFor && mv.gl.beginSwitch) mv.gl.beginSwitch();
      let plan;
      try {
        const vq = vname ? '?variant=' + encodeURIComponent(vname) : '';
        plan = await api('/weaponart/' + S.game + '/weapon/' + encodeURIComponent(name) + vq);
      } catch (e) {
        if (seq === mv.seq) { mv.gl.setModel(null); modelSay('No signal', e.message); }
        return;
      }
      if (seq !== mv.seq) return;
      if (plan.state === 'extracting') {
        mv.gl.setModel(null);
        const n = plan.total ? ` ${plan.done} / ${plan.total}` : '';
        modelSay('Reading the game’s models' + n, 'Once per machine, from your own install.');
        mv.timer = setTimeout(() => { if (seq === mv.seq) paintModelView(); }, 900);
        return;
      }
      mv.plan = plan;
      mv.planFor = planKey;
      // Before the model, so a gun opened with akimbo on arrives as a pair.
      mv.gl.setTwin(S.attachments.includes('akimbo'));
      mv.gl.setModel(plan.state === 'ready' ? plan : null);
      const canvas = mv.root.querySelector('canvas');
      if (plan.state === 'ready') {
        const m = plan.mesh;
        // Its longest side, in game units: a gun's length, a shield's height.
        const size = Math.max(m.bounds[3] - m.bounds[0], m.bounds[4] - m.bounds[1], m.bounds[5] - m.bounds[2]);
        const note = mv.root.querySelector('.fu-modelscope-note');
        if (note) note.textContent = `${plan.model} · ${m.tris.toLocaleString()} tris · ${size.toFixed(1)} u`;
        // (Mid-switch the words roll over to these when the new gun is laid out.)
        if (mv.hero) {
          mv.hero.dimNow = `${size.toFixed(1)} u ≈ ${Math.round(size * 2.54)} cm · ${plan.model} · lod0`;
          if (!mv.hero.sw) mv.hero.dimText.textContent = mv.hero.dimNow;
        }
        canvas.setAttribute('aria-label', `${plan.display || name}, drawn from ${plan.model}`);
        modelSay('', '');
      } else {
        const note = mv.root.querySelector('.fu-modelscope-note');
        if (note) note.textContent = '';
        modelSay(plan.state === 'none' ? 'No model' : 'No signal', plan.reason || plan.message || '');
      }
      if (kind === 'hero') paintHeroText();
    }
    // The chosen attachments, mounted on the gun's own tags.
    const plan = mv.plan;
    if (!plan || plan.state !== 'ready') return;
    // Akimbo has no model of its own to mount: it is the gun, twice.
    mv.gl.setTwin(S.attachments.includes('akimbo'));
    const mounts = S.attachments.filter((t) => plan.attachments[t]);
    let list;
    try {
      list = await Promise.all(mounts.map(async (t) => ({
        token: t, tag: plan.attachments[t].tag, mesh: await modelMesh(plan.attachments[t].model),
      })));
    } catch (e) {
      list = [];
    }
    if (seq !== mv.seq || !mv.gl) return;
    mv.gl.setMounts(list);
    // The scope lights the layer an edit lands in; the rest is ghost trace.
    const t = kind === 'scope' ? currentTarget() : null;
    mv.gl.setFocus(t && t.kind === 'attachment' ? t.token : null);
  }

  /* ── Acid: the instrument rail ─────────────────────────────────
     The Weapons sleeve's right-hand column, as the concept has it: the bot
     table's state as a hazard sticker, time to kill and damage against range,
     and the hipfire bloom as a target printed on a lime label -- then the
     rest of the readouts under them, the rail scrolling on its own, beside
     the sheet rather than inside it. The charts are the stats tab's own
     analyses painted onto canvases of their own (prefix 'acr',
     drawStatsCharts); the bloom is drawn here from the spread analysis's
     cone over time; the sticker is the table state the Bots switch's dot is
     painted from. Built in this look only, while a weapon is open; shown on
     the Stats tab. */
  const RAIL_MOUNTS = {
    damage: { prefix: 'acr', heights: { tall: 104, short: 118 } },
    recoil: { prefix: 'acr', heights: { tall: 230, short: 130 } },
    spread: { prefix: 'acr', heights: { tall: 220, short: 130 } },
  };
  const RAIL_KINDS = ['damage', 'spread', 'recoil'];
  const RAIL_WORD = { ok: 'OK', stale: 'Stale', foreign: 'Wrong mod', unsaved: 'Unsaved',
                      missing: 'None', unstamped: 'Unstamped', unknown: 'Unknown' };
  // The readouts under the concept's four, in the order they are reached for.
  const RAIL_MORE = [
    ['Stk', 'Shots to kill', 'per range'], ['RecoilSight', 'Sight preview', 'live'],
    ['RecoilCone', 'Shot pattern', 'aimed'],
    ['RecoilBurst', 'One burst', 'live'], ['RecoilClimb', 'Vertical climb', 'per shot'],
    ['RecoilDrift', 'Horizontal drift', 'envelope'], ['Crosshair', 'Hipfire crosshair', 'rest · cap'],
    ['SpreadTime', 'Spread while firing', 'degrees'],
  ];
  let rail = null;

  function buildRail() {
    const root = el('aside', 'ac-rail');
    root.id = 'acRail';
    root.setAttribute('aria-label', 'Readouts');
    const bot = el('section', 'ac-bot');
    bot.setAttribute('aria-label', 'Bot calibration');
    const top = el('div', 'ac-bot-top');
    const mark = el('span', 'ac-bot-mark');
    mark.setAttribute('aria-hidden', 'true');
    const words = el('div', 'ac-bot-words');
    const word = el('strong', 'ac-bot-word');
    words.append(el('span', 'ac-bot-kicker', 'Bot table //'), word);
    const act = el('button', 'ac-bot-act');
    act.type = 'button';
    top.append(mark, words, act);
    const line = el('p', 'ac-bot-line');
    const stripes = el('span', 'ac-bot-stripes');
    stripes.setAttribute('aria-hidden', 'true');
    bot.append(top, line, stripes);
    moving(stripes, 30, (n, t) => { n.style.setProperty('--ac-slide', ((t % 1.2) / 1.2 * 28 - 28).toFixed(2) + 'px'); },
      () => !bot.classList.contains('is-ok') && document.documentElement.dataset.view === 'weapons'
        && $('.content').dataset.pane === 'stats');
    const card = (cls, title, id, note) => {
      const f = el('figure', 'chart-card ac-card ' + cls);
      const cap = el('figcaption');
      cap.append(el('span', 'ac-card-title', title), el('span', 'ac-card-note', note || ''));
      const cv = el('canvas');
      cv.id = id;
      f.append(cap, cv);
      return f;
    };
    const ttk = card('ac-ttk', 'TTK / range', 'acrTtk');
    const reads = el('div', 'ac-reads');
    ttk.append(reads);
    const dmg = card('ac-dmg', 'Damage / range', 'acrDamage');
    const dline = el('p', 'ac-dmg-line');
    dmg.append(dline);
    const bloom = buildRailBloom();
    const more = el('div', 'ac-rail-more');
    more.append(el('span', 'ac-rail-more-head', 'More readouts //'));
    for (const [name, title, note] of RAIL_MORE) {
      const c = card('ac-more', title, 'acr' + name, note);
      if (name === 'RecoilSight') c.querySelector('figcaption').append(sightActions());
      else if (name === 'RecoilBurst') c.querySelector('figcaption').append(animActions('burst'));
      more.append(c);
    }
    root.append(bot, ttk, dmg, bloom.root, more);
    $('.content').append(root);
    markContent();
    rail = { root, bot, word, act, line, reads, dline, bloom,
             ttkNote: ttk.querySelector('.ac-card-note'), dmgNote: dmg.querySelector('.ac-card-note') };
  }

  function dropRail() {
    if (rail) { pace.drop(rail.bloom.tick); rail.root.remove(); }
    rail = null;
    markContent();
  }

  /** The rail's words, from the composed stats and the last table state.
   *  Its charts are drawn with the stats tab's (drawStatsCharts). */
  function paintRail() {
    paintGraphsToggle();
    if (!isAcid() || !S.weapon || !S.composed) { dropRail(); return; }
    if (!rail || !rail.root.isConnected) buildRail();
    const st = S.composed.stats || {};
    const num = (v, dp) => (v === undefined || v === null || !isFinite(Number(v)) ? '-' : Number(v).toFixed(dp));
    const o = S.chartOpts.damage;
    rail.ttkNote.textContent = `${o.region} · ${o.health} hp`;
    rail.dmgNote.textContent = 'per bullet';
    rail.dline.textContent = `${num(st.damage, 0)} → ${num(st.minDamage, 0)}, falling off `
      + `${metres(st.maxDamageRange || 0)} to ${metres(st.minDamageRange || 0)}. Dashed: stock.`;
    const b = rail.bloom;
    b.facts.replaceChildren();
    for (const [k, v] of [['Rest', num(st.hipSpreadStandMin, 1) + '°'], ['Cap', num(st.hipSpreadMax, 1) + '°'],
                          ['Per shot', '+' + num(st.hipSpreadFireAdd, 2)], ['Recovery', num(st.hipSpreadDecayRate, 1) + '/s']]) {
      b.facts.append(el('dt', null, k), el('dd', null, v));
    }
    // Where the soldier behind the rings stands: the Graphs' target distance.
    b.target = el('dd', null, '');
    b.targetRow = [el('dt', null, 'Soldier at'), b.target];
    b.facts.append(...b.targetRow);
    paintRailTarget(b);
    paintRailBot();
  }

  function paintRailBot() {
    if (!rail) return;
    const t = S.botTable;
    rail.bot.hidden = !t;
    if (!t) return;
    rail.bot.className = 'ac-bot is-' + t.state;
    rail.word.textContent = RAIL_WORD[t.state] || t.state;
    rail.line.textContent = t.message || '';
    // Unsaved is fixed where saving happens in this look: the Changes sleeve.
    const act = t.state === 'unsaved' ? ['Save first', () => { S.diffScope = 'session'; selectView('changes'); }]
      : t.state === 'ok' || t.state === 'unknown' ? null
      : ['Calibrate', () => selectView('bots')];
    rail.act.hidden = !act;
    if (act) { rail.act.textContent = act[0]; rail.act.onclick = act[1]; }
  }

  /** Time to kill at two ranges under the chart, this gun against stock. */
  function paintRailReads(d) {
    if (!rail) return;
    const series = d.r.series || [];
    const mine = series.find((s) => d.colors.get(s.label) === editColor() && !(d.ghosts && d.ghosts.has(s.label)));
    const ghost = mine && series.find((s) => d.ghosts && d.ghosts.get(s.label) === mine.label);
    const at = (s, x) => {
      let y = null;
      for (const p of (s && s.ttk) || []) { if (p.x <= x + 1e-9) y = p.y; else break; }
      return y === null ? '-' : Math.round(y) + '';
    };
    rail.reads.replaceChildren();
    for (const x of [10, 40]) {
      const r = el('span', 'ac-read');
      r.append(el('span', 'ac-read-at', x + (S.chartOpts.damage.units === 'm' ? 'm' : 'in')),
               el('b', null, at(mine, x) + 'ms'));
      if (ghost) r.append(el('span', 'ac-read-was', '/ ' + at(ghost, x)));
      rail.reads.append(r);
    }
  }

  /* The bloom, as the concept prints it: black ink on the lime label. A
     scale of rings, the cone at rest dashed black and its cap dashed red, the
     live cone thick with a crosshair on it, and a ring thrown out by every
     round. Played from the spread analysis's cone over time (the same one
     the Graphs tab's bloom draws), on the same play and pause as every other
     bloom in the app. */
  function buildRailBloom() {
    const root = el('section', 'ac-bloom');
    root.setAttribute('aria-label', 'Hipfire bloom');
    const svg = svgEl('svg', { class: 'ac-bloom-art', viewBox: '-100 -100 200 200', role: 'img' });
    const g = {
      rings: svgEl('path', { class: 'ac-bl-rings' }),
      rest: svgEl('circle', { class: 'ac-bl-rest', r: 0 }),
      cap: svgEl('circle', { class: 'ac-bl-cap', r: 0 }),
      waves: [0, 1, 2].map(() => svgEl('circle', { class: 'ac-bl-wave', r: 0 })),
      cone: svgEl('circle', { class: 'ac-bl-cone', r: 0 }),
      cross: svgEl('path', { class: 'ac-bl-cross' }),
    };
    svg.append(g.rings, g.rest, g.cap, ...g.waves, g.cone, g.cross, svgEl('circle', { class: 'ac-bl-dot', r: 2.5 }));
    const side = el('div', 'ac-bloom-side');
    const state = el('span', 'ac-bloom-state', 'Hip spread');
    const deg = el('strong', 'ac-bloom-deg', '-');
    const facts = el('dl', 'ac-bloom-facts');
    const acts = el('span', 'cap-actions');
    const play = el('button', 'btn btn-ghost btn-sm');
    play.dataset.anim = 'bloom';
    play.onclick = () => setAnimPlaying('bloom', !animWanted('bloom'));
    const again = el('button', 'btn btn-ghost btn-sm', 'Fire again');
    const b = { root, svg, g, state, deg, facts, series: null, raf: 0, t0: 0, clock: 0, playing: false };
    again.onclick = () => { b.t0 = performance.now(); b.clock = 0; drawRailBloom(b); restartBloom(); };
    acts.append(play, again);
    side.append(state, deg, facts, acts);
    root.append(svg, side);
    const on = animWanted('bloom');
    play.textContent = on ? 'Pause' : 'Play';
    play.setAttribute('aria-pressed', String(on));
    return b;
  }

  /** Where the cone is at `t`, from the analysis's samples. */
  function bloomAt(points, t) {
    if (!points.length) return { deg: 0 };
    if (t <= points[0].t) return points[0];
    for (let i = 1; i < points.length; i++) {
      const a = points[i - 1], c = points[i];
      if (t <= c.t) { const f = c.t === a.t ? 0 : (t - a.t) / (c.t - a.t); return { deg: a.deg + (c.deg - a.deg) * f }; }
    }
    return points[points.length - 1];
  }

  /** New data for the rail's bloom: this gun's series from the spread analysis. */
  function railBloomData(d) {
    if (!rail) return;
    const b = rail.bloom;
    const s = (d.r.series || []).find((x) => d.colors.get(x.label) === editColor() && x.bloom) || null;
    b.series = s && s.bloom && s.bloom.points && s.bloom.points.length ? s.bloom : null;
    const st = (S.composed && S.composed.stats) || {};
    const degs = b.series ? b.series.points.map((p) => p.deg) : [0];
    b.rest = Number(st.hipSpreadStandMin);
    if (!isFinite(b.rest)) b.rest = Math.min(...degs);
    b.cap = Number(st.hipSpreadMax);
    if (!isFinite(b.cap)) b.cap = Math.max(...degs);
    // The soldier at the Graphs' target distance, as degrees from the aim
    // (the analysis's reference), when the look has him.
    const ref = d.r.reference;
    b.man = ref && isFinite(ref.halfHeightDeg) && ensureFigure() ? ref : null;
    // Degrees to the label's units: the widest of cap, peak and the soldier
    // just inside the rim, so whichever is bigger sets the scale.
    b.k = 84 / Math.max(1, b.cap, ...degs, b.man ? b.man.halfHeightDeg : 0);
    const step = b.cap > 10 ? 2 : 1;
    let rings = '';
    for (let dg = step; dg * b.k <= 92; dg += step) {
      const r = 6 + dg * b.k;
      rings += `M${-r} 0a${r} ${r} 0 1 0 ${2 * r} 0a${r} ${r} 0 1 0 ${-2 * r} 0`;
    }
    b.g.rings.setAttribute('d', rings);
    b.g.rest.setAttribute('r', (6 + b.rest * b.k).toFixed(1));
    b.g.cap.setAttribute('r', (6 + b.cap * b.k).toFixed(1));
    paintRailMan(b);
    if (calmMotion() && b.series) b.clock = (b.series.firing || 0) * 0.8;
    b.svg.setAttribute('aria-label', b.series
      ? `Hipfire spread over one trigger pull, from ${b.rest}° at rest toward ${b.cap}° at the cap`
      : 'No bloom for this weapon');
    animate(b.svg, 'bloom', {
      play: () => { if (!b.playing) { b.playing = true; b.t0 = performance.now() - b.clock * 1000; loopRailBloom(b); } },
      park: () => { b.playing = false; pace.drop(b.tick); drawRailBloom(b); },
      pause: () => { b.playing = false; pace.drop(b.tick); drawRailBloom(b); },
    }, animWanted('bloom') && !calmMotion());
    drawRailBloom(b);
  }

  /** The soldier behind the rail's rings: as tall as a ring of his own
   *  half-angle is wide, so the ring that reaches his head is the cone that
   *  covers him. Printed in ink on the lime; redrawn when the gun, its scale
   *  or the distance changes, never per frame. */
  function paintRailMan(b) {
    if (!b.g.man) {
      b.g.man = svgEl('image', { class: 'ac-bl-man' });
      b.svg.prepend(b.g.man);
    }
    const man = b.g.man;
    if (!b.man || !S.figure) { man.removeAttribute('href'); man.setAttribute('width', 0); paintRailTarget(b); return; }
    const half = 6 + b.man.halfHeightDeg * b.k;
    const unit = (b.svg.clientWidth || 200) / 200;
    const img = S.figure.image(2 * half * unit, '#0B0B0C', false);
    const w = 2 * half * S.figure.aspect;
    man.setAttribute('href', img.url());
    man.setAttribute('x', (-w / 2).toFixed(1));
    man.setAttribute('y', (-half).toFixed(1));
    man.setAttribute('width', w.toFixed(1));
    man.setAttribute('height', (2 * half).toFixed(1));
    paintRailTarget(b);
  }

  function paintRailTarget(b) {
    if (!b.target) return;
    const on = !!(b.man && S.figure);
    for (const n of b.targetRow) n.hidden = !on;
    if (on) b.target.textContent = Charts.fmtNum(b.man.distance) + ' m';
  }

  /* The soldier the hipfire charts measure against (Acid and Field Unit,
     Modern Warfare 3):
     asked for once, and read out of a map's zone by the server the first
     time on a machine (weaponart.FigureLibrary). Until he is here -- or
     where there is none -- the charts keep the player box. */
  let figureAsk = null;
  function ensureFigure() {
    if (!(isAcid() || isFieldUnit()) || S.game !== 'iw5' || !window.AcidFx) return false;
    if (S.figure) return true;
    if (figureAsk) return false;
    figureAsk = (async () => {
      for (let tries = 0; tries < 80; tries++) {
        let r;
        try { r = await api('/weaponart/iw5/figure'); } catch (e) { break; }
        if (r.state === 'ready') {
          S.figure = new window.AcidFx.Figure(r.figure);
          scheduleStatsCharts(0);
          if (S.tab === 'graphs') refreshCharts().catch(() => { /* next edit redraws */ });
          else if (S.tab === 'range' && S.range) S.range.setModel(undefined, sightFigure());
          return;
        }
        if (r.state !== 'extracting') return;
        await new Promise((res) => setTimeout(res, 1500));
      }
      figureAsk = null;
    })();
    return false;
  }

  /** The reference with the soldier to print in place of the box: Acid's
   *  halftone, or Field Unit's faint wireframe in the scope's own phosphor
   *  and glow. The reference as it came in any other look. */
  function withFigure(ref) {
    if (!ref || !ensureFigure()) return ref;
    const print = isFieldUnit()
      ? (h, t) => S.figure.wire(h, t.accent, t.glow, 0.3)
      : (h, t) => S.figure.image(h, t.dim, true);
    return Object.assign({}, ref, { figure: print });
  }

  /** How far the reference reaches from the aim, in the chart's pixels. */
  function refReach(ref) {
    if (!ref) return 0;
    const w = ref.figure && S.figure ? ref.height * S.figure.aspect : ref.width;
    return Math.max(ref.height, w) / 2;
  }

  function loopRailBloom(b) {
    if (b.tick) pace.drop(b.tick);
    b.tick = (now) => {
      if (!b.playing || !b.svg.isConnected) { pace.drop(b.tick); return; }
      const cycle = (b.series && b.series.cycle) || 1.6;
      b.clock = ((now - b.t0) / 1000) % cycle;
      drawRailBloom(b);
    };
    pace.add(b.tick, 60);
  }

  function drawRailBloom(b) {
    const s = b.series;
    if (!s) {
      b.deg.textContent = '-';
      b.g.cone.setAttribute('r', 0);
      b.g.cross.setAttribute('d', '');
      for (const w of b.g.waves) w.setAttribute('r', 0);
      return;
    }
    const t = b.clock;
    const cur = bloomAt(s.points, t).deg;
    const R = (dg) => 6 + Math.max(0, dg) * b.k;
    const a = R(cur), c = a + 12;
    b.g.cone.setAttribute('r', a.toFixed(1));
    b.g.cross.setAttribute('d', `M0 ${-a}V${-c}M0 ${a}V${c}M${-a} 0H${-c}M${a} 0H${c}`);
    const shots = (s.shots || []).filter((x) => x <= t && t - x < 0.3).slice(-3);
    b.g.waves.forEach((w, i) => {
      const x = shots[shots.length - 1 - i];
      if (x === undefined) { w.setAttribute('r', 0); return; }
      const age = t - x;
      // Thrown out to the rim at most: the target never grows past its label.
      w.setAttribute('r', Math.min(96, a + age * 140).toFixed(1));
      w.style.opacity = ((1 - age / 0.3) * 0.7).toFixed(2);
    });
    b.deg.textContent = cur.toFixed(1) + '°';
    b.state.textContent = 'Hip spread // ' + (t < (s.firing || 0) ? 'trigger held' : 'released');
  }

  /** Graphs, in this look, is a button that turns the sheet into a room
   *  full of charts (the tab strip keeps Stats and Variants). */
  let graphsToggleWired = false;
  function paintGraphsToggle() {
    let b = document.getElementById('acGraphs');
    if (!isAcid()) { if (b) b.remove(); return; }
    if (!b) {
      b = el('button', 'ac-graphs');
      b.id = 'acGraphs';
      b.type = 'button';
      b.append(el('span', 'ac-graphs-go', 'Graphs'), el('span', 'ac-graphs-back', 'Back to the sheet'));
      b.onclick = () => {
        if (S.tab === 'graphs') { selectTab(S.acBackTab || 'stats'); return; }
        S.acBackTab = S.tab === 'variants' ? 'variants' : 'stats';
        selectTab('graphs');
      };
      $('#tabs').before(b);
      if (!graphsToggleWired) {
        graphsToggleWired = true;
        document.addEventListener('click', () => setTimeout(() => {
          const g = document.getElementById('acGraphs');
          if (g) g.setAttribute('aria-pressed', String(S.tab === 'graphs'));
        }));
      }
    }
    b.setAttribute('aria-pressed', String(S.tab === 'graphs'));
  }

  /** Acid's sheet opens with the numbers people reach for first, as the
   *  concept has it: Field Unit's twelve knobs in its four groups, in
   *  sections of their own at the top. Copies, not the drawers' rows moved up:
   *  a field stays in the drawer it belongs to as well,
   *  so tuning spread does not mean scrolling to the top and back. A copy is
   *  a whole row of its own (statRow's `quick`), repainted with the drawer's
   *  through rowRefs, and every edit on either goes through commit(). */
  function arrangeSheet(host) {
    if (!isAcid() || !S._stats) return;
    const first = host.querySelector(':scope > .stat-group');
    const editing = currentTarget();
    const bySpec = new Map(S.schema.fields.map((f) => [f.name, f]));
    const made = [];
    for (const g of PANEL_GROUPS) {
      const rows = g.knobs.filter((k) => bySpec.has(k.field) && k.field in S.composed.stats)
        .map((k) => statRow(bySpec.get(k.field), editing, { quick: true }));
      if (!rows.length) continue;
      const sec = el('section', 'stat-group ac-key');
      const head = el('div', 'ac-key-head');
      head.append(el('span', null, g.title), el('span', 'stat-group-count', 'first'));
      const grid = el('div', 'stat-rows');
      if (g.knobs.some((k) => STANCE_LEADS[k.field])) grid.append(stanceSwitch());
      grid.append(...rows);
      sec.append(head, grid);
      made.push(sec);
    }
    for (const sec of made) host.insertBefore(sec, first);
    for (const grid of host.querySelectorAll('.stat-rows')) packRows(grid);
  }

  /** Deal one block's rows onto the sheet's four columns.
   *  A row with a meter or a word takes two columns; a bare number or a
   *  yes/no takes one. The short rows make whole lines of four; what is left
   *  of them shares a line with a wide row -- one short row takes two
   *  columns, two take one each -- and three make a line of their own, the
   *  last taking two. Wide rows go in pairs, a lone one across the line.
   *  Order within each kind is kept; the spans are the stylesheet's. */
  function packRows(grid) {
    const rows = Array.from(grid.children).filter((n) => n.classList.contains('stat-row'));
    if (!rows.length) return;
    const fullRows = rows.filter((r) => r.classList.contains('is-fire-anim'));
    const rest = rows.filter((r) => !r.classList.contains('is-fire-anim'));
    const isWide = (r) => r.classList.contains('has-compare') || !!r.querySelector('.fader')
      || !!r.querySelector(':scope > input.stat-input[type=text]');
    const wide = rest.filter(isWide), small = rest.filter((r) => !isWide(r));
    const rem = small.length % 4, full = small.length - rem;
    let mixed = [];
    if (rem === 1) mixed = wide.length ? [[small[full], 2], [wide.pop(), 2]] : [[small[full], 4]];
    else if (rem === 2) mixed = wide.length ? [[small[full], 1], [small[full + 1], 1], [wide.pop(), 2]]
      : [[small[full], 2], [small[full + 1], 2]];
    else if (rem === 3) mixed = [[small[full], 1], [small[full + 1], 1], [small[full + 2], 2]];
    const out = [];
    for (let i = 0; i < wide.length; i += 2) {
      if (i + 1 < wide.length) out.push([wide[i], 2], [wide[i + 1], 2]);
      else out.push([wide[i], 4]);
    }
    out.push(...mixed);
    for (let i = 0; i < full; i++) out.push([small[i], 1]);
    for (const r of fullRows) out.push([r, 4]);
    for (const [r, span] of out) { r.dataset.span = String(span); grid.append(r); }
  }

  const attSpec = (tok) => (S.schema.attachments || []).find((a) => a.token === tok);
  const attLabel = (tok) => (attSpec(tok) || {}).label || tok;
  /** Name of whichever layer a provenance entry came from. */
  const layerLabel = (tok) => {
    const p = (S.profSpecs || []).find((x) => x.token === tok);
    return p ? p.label : attLabel(tok);
  };

  function renderAttachbar() {
    const bar = $('#attachbar');
    const w = S.weapon;
    const presets = S.weaponPresets || [];
    if (!w || (!w.attachments.length && !presets.length)) {
      bar.hidden = true;
      return;
    }
    bar.hidden = false;
    const chips = $('#attachChips');
    chips.innerHTML = '';

    const rules = (S.session && S.session.rules) || {};
    for (const tok of w.attachments) {
      const on = S.attachments.includes(tok);
      const chip = el('span', 'chip' + (on ? ' is-on' : ''));
      chip.append(document.createTextNode(attLabel(tok)));
      const nd = Object.keys((w.deltas[tok] || { changes: {} }).changes).length;
      if (nd) chip.append(el('span', 'chip-count', String(nd)));
      const spec = attSpec(tok);
      if (spec && spec.help) chip.title = spec.help;

      if (!on && !legalWith(rules, w, S.attachments.concat([tok]))) chip.classList.add('is-disabled');
      chip.onclick = guard(async () => {
        S.attachments = on ? S.attachments.filter((a) => a !== tok) : S.attachments.concat([tok]);
        S.editing = on ? null : { kind: 'attachment', token: tok };
        await refreshComposed();
        if (S.tab === 'variants' && S.attachOnlyInVariants) paintVariants();
      });
      chips.append(chip);
    }

    const actions = $('#weaponPresets');
    actions.innerHTML = '';
    for (const preset of presets) {
      const button = el('button', 'btn btn-ghost btn-sm', preset.enabled
        ? preset.disableLabel : preset.enableLabel);
      button.title = preset.help || preset.label;
      button.onclick = guard(async () => {
        await post('/session/weapon/preset', {
          weapon: w.name,
          preset: preset.id,
          enabled: !preset.enabled,
        });
        await loadWeapons();
        await refreshChangeCount();
      });
      actions.append(button);
    }
    $('#btnClearAtt').hidden = !w.attachments.length;
  }

  const profSpec = (tok) => S.profSpecs.find((p) => p.token === tok);

  function renderProfbar() {
    const bar = $('#profbar');
    if (!S.profSpecs.length) { bar.hidden = true; return; }
    bar.hidden = false;
    const chips = $('#profChips');
    chips.innerHTML = '';
    for (const spec of S.profSpecs) {
      const on = S.profs.includes(spec.token);
      const chip = el('span', 'chip is-prof' + (on ? ' is-on' : ''));
      // A radio, not a checkbox -- a weapon has exactly one proficiency slot.
      // Spelled out for the accessibility tree as well as the eye, because
      // these chips are visually identical to the attachment chips above
      // them and those really are multi-select.
      chip.setAttribute('role', 'radio');
      chip.setAttribute('aria-checked', on ? 'true' : 'false');
      chip.tabIndex = 0;
      chip.append(document.createTextNode(spec.label));
      const d = S.profDeltas[spec.token];
      const n = d ? Object.keys(d.changes).length : 0;
      if (n) chip.append(el('span', 'chip-count', String(n)));
      if (!spec.exportable) chip.append(el('span', 'chip-flag', 'chart only'));
      // A script-backed one has no dvar: this used to end "the dvar ." for it.
      chip.title = spec.help + (!spec.exportable
        ? '\n\nThis only affects the charts; Weapon Lab cannot export it to the game.'
        : spec.dvar ? '\n\nExported as the dvar ' + spec.dvar + '.'
        : '\n\nExported as a script the game loads.');
      // One slot, so selecting another *replaces* this one rather than
      // stacking. It used to concat, with no limit and nothing disabled, so
      // four could be on at once -- and they composed for real: adding Focus
      // on top of Impact and Marksman moved adsViewKickPitchMin. That is a
      // weapon the game cannot build, shown as though it could.
      //
      // Replace rather than refuse. An illegal *attachment* is disabled
      // because a weapon holds two and you must free a slot; there is only
      // ever one proficiency slot, and comparing proficiencies is the whole
      // activity here, so making it a two-click deselect-then-select would
      // tax the common case to describe a rule the radio behaviour already
      // teaches on the first click.
      const pick = guard(async () => {
        S.profs = on ? [] : [spec.token];
        S.editing = on ? null : { kind: 'proficiency', token: spec.token };
        await refreshComposed();
      });
      chip.onclick = pick;
      // Reachable without a mouse, now that it is a focusable radio.
      chip.onkeydown = (e) => {
        if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); pick(); }
      };
      chips.append(chip);
    }
    const chartOnly = S.profSpecs.filter((p) => !p.exportable).length;
    $('#profNote').textContent = chartOnly
      ? `${chartOnly} of ${S.profSpecs.length} are chart-only`
      : '';
  }

  function legalWith(rules, w, combo) {
    if (rules.maxCount && combo.length > rules.maxCount) return false;
    for (const grp of (rules.exclusiveGroups || [])) {
      if (combo.filter((c) => grp.includes(c)).length > 1) return false;
    }
    for (const [a, b] of (rules.incompatible || [])) {
      if (combo.includes(a) && combo.includes(b)) return false;
    }
    return true;
  }

  /* ── stat editor ────────────────────────────────────────────── */

  /** What the built rows depend on. Anything outside this can be refreshed
   *  without touching the DOM; anything in it needs the list rebuilt. */
  function statsKey() {
    const t = currentTarget();
    return [
      S.weapon && S.weapon.name,
      t ? t.kind + ':' + t.token : '-',
      S.composed ? Object.keys(S.composed.stats).length : 0,
      S.compareStats.map((c) => c.label + '|' + c.color).join(','),
      // The Field Unit look adds the front panel, so a theme switch rebuilds.
      document.documentElement.dataset.theme || 'classic',
      S.allFields ? 'all' : 'worth-reading',
      // What isCommon() reads, so rows built before either landed -- a gun
      // switched past quickly -- are built again once they have.
      S.weapon && S.stockVals[S.weapon.name] !== undefined ? 'stock' : 'no-stock',
      S.weapon && S.habits[S.weapon.category] !== undefined ? 'habits' : 'no-habits',
      // Flipping it shows or hides the akimbo rows (isIdleAkimbo).
      S.composed ? 'dual:' + S.composed.stats.noDualWield : '',
      'q:' + (S.fieldSearch || '').trim().toLowerCase(),
    ].join('#');
  }

  function renderStats() {
    const host = $('#statGroups');
    if (!S.weapon || !S.composed) {
      host.innerHTML = '';
      S._stats = null;
      paintFieldsToggle();
      return;
    }
    // Committing a value used to rebuild every row, which meant the caret --
    // and worse, a selection you had just dragged over the *next* box -- was
    // destroyed a fraction of a second after you made it, so the digits you
    // typed landed beside the old number instead of replacing it. Nothing
    // structural changes when a value changes, so patch the rows instead.
    if (S._stats && S._stats.key === statsKey() && host.firstChild) {
      updateStatRows();
      return;
    }
    buildStats(host);
  }

  function buildStats(host) {
    // A rebuild is for switching gun or editing layer, so hold on to where you
    // were: the scroll position, and which input had the caret.
    const pane = host.closest('.pane');
    // Hold the scroll position through everything -- re-rendering after an edit
    // and switching to another gun alike. The field you were looking at is
    // almost always the field you want to look at on the next weapon too.
    const sameWeapon = S._statsWeapon === (S.weapon && S.weapon.name);
    S._statsWeapon = S.weapon && S.weapon.name;
    const scroll = pane ? pane.scrollTop : 0;
    const anchors = pane ? statsAnchors(pane, host) : [];
    const active = document.activeElement;
    const focused = sameWeapon && active && active.dataset ? active.dataset.field : null;
    const selStart = focused && active.selectionStart;
    const selEnd = focused && active.selectionEnd;

    // These canvases are about to be discarded; park anything animating on
    // them before they are unreachable.
    if (S._stats) stopStatsAnimation();
    if (statsFit) statsFit.disconnect();
    host.innerHTML = '';
    // `groups` is for the drawers themselves (their charts, their <details>);
    // `counts` is every "n of m changed" badge, drawers and blocks alike;
    // `common` how many rows isCommon() and isIdleAkimbo() left out, for the
    // All fields switch.
    S._stats = { key: statsKey(), rows: new Map(), quick: [], groups: [], counts: [], knobs: [],
                 note: null, common: 0, stanceSwitches: [] };
    const restore = () => {
      if (pane) { pane.scrollTop = scroll; reanchorStats(pane, host, anchors); }
      if (!focused) return;
      const next = host.querySelector(`[data-field="${CSS.escape(focused)}"]`);
      if (!next) return;
      next.focus();
      if (selStart !== null && selStart !== undefined && next.setSelectionRange) {
        // Restore the whole selection, not just its start: half of restoring a
        // caret is remembering that it might have been a range.
        try { next.setSelectionRange(selStart, selEnd === undefined ? selStart : selEnd); }
        catch (e) { /* not a text input */ }
      }
    };

    renderCompareBar();
    updateConflictBox();
    renderDataGap();

    const target = currentTarget();
    if (target) {
      const note = el('div', 'notice notice-info');
      if (target.kind === 'proficiency') {
        const spec = profSpec(target.token) || {};
        note.append(
          document.createTextNode('Editing the '),
          el('b', '', spec.label || target.token),
          document.createTextNode(' proficiency. It is shared by every weapon, so changes apply game-wide. The numbers below show its effect on '),
          el('b', '', S.composed.name),
          document.createTextNode('.' + (spec.exportable ? '' : ' It is applied by compiled game script, so changes show in the charts but cannot be written into the game.')),
        );
      } else {
        note.append(
          document.createTextNode('Showing '),
          el('b', '', S.composed.name),
          document.createTextNode('. Edits are stored as the '),
          el('b', '', attLabel(target.token)),
          document.createTextNode(' delta'
            + (S.attachments.length > 1 ? ' (the other selected attachments are applied on top).' : '.')
            + ' Clear it to edit the bare weapon.'),
        );
      }
      host.append(note);
      const shared = target.kind === 'attachment' && S.composed.shared
        && S.composed.shared[target.token];
      if (shared) host.append(sharedPanel(shared));
    }

    const q = (S.fieldSearch || '').trim().toLowerCase();
    const qTokens = q ? q.split(/\s+/).filter(Boolean) : null;
    const matchesField = (f, groupKey) => {
      if (!qTokens) return true;
      const hay = `${f.name} ${f.label || ''} ${f.help || ''} ${groupKey} ${prettyGroup(groupKey)}`.toLowerCase();
      return qTokens.every((tk) => hay.includes(tk));
    };

    if (isFieldUnit() && !qTokens) host.append(frontPanel(target));

    const byGroup = new Map();
    const show = qTokens
      ? S.schema.fields
      : S.schema.fields.filter((f) => f.gameplay || isChanged(f.name));
    for (const f of show) {
      if (!(f.name in S.composed.stats)) continue;
      if (!byGroup.has(f.group)) byGroup.set(f.group, []);
      byGroup.get(f.group).push(f);
    }
    const order = S.schema.groupOrder && S.schema.groupOrder.length
      ? S.schema.groupOrder : Array.from(byGroup.keys());
    const keys = Array.from(byGroup.keys()).sort((a, b) => {
      const ia = order.indexOf(a), ib = order.indexOf(b);
      return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib) || a.localeCompare(b);
    });

    const editing = target;
    let totalMatches = 0;
    for (const key of keys) {
      const all = orderFields(byGroup.get(key));
      const fields = qTokens ? all.filter((f) => matchesField(f, key)) : visibleFields(all);
      const hidden = qTokens ? 0 : (all.length - fields.length);
      S._stats.common += hidden;
      const charts = GROUP_CHARTS[key];
      if (qTokens) {
        if (!fields.length) continue;
        totalMatches += fields.length;
      } else {
        // A drawer with nothing left to show goes too, unless it carries charts:
        // those still say something about the gun when every row is its class's.
        if (!fields.length && !charts) continue;
      }
      const d = el('details', 'stat-group');
      d.dataset.drawer = key;
      d.open = qTokens ? true : !S.shutGroups.has(key);
      d.addEventListener('toggle', () => {
        if (!qTokens) d.open ? S.shutGroups.delete(key) : S.shutGroups.add(key);
        // Drawn on open, because a canvas with no width cannot be sized;
        // and stopped on close, or a hidden canvas keeps burning frames.
        if (d.open) scheduleStatsCharts(0);
        else stopStatsAnimation(charts);
      });
      const sum = el('summary');
      sum.append(el('span', '', prettyGroup(key)));
      const countEl = el('span', 'stat-group-count', groupCount(fields, hidden));
      sum.append(countEl);
      const rows = el('div', 'stat-rows');
      const subs = splitSubgroups(key, fields);
      if (subs) for (const sub of subs) rows.append(subDrawer(key, sub, editing, !!qTokens));
      else for (const f of fields) rows.append(statRow(f, editing));
      if (!qTokens && fields.some((f) => STANCE_LEADS[f.name])) rows.prepend(stanceSwitch());
      if (!fields.length) {
        rows.append(...statHints([`Every field here is one this weapon shares with nearly `
          + `every stock weapon like it, or an akimbo field on a gun that cannot be `
          + `dual-wielded. All fields, beside the tabs, shows them.`]));
      }

      // The charts for this group sit inside the same <details>, so collapsing
      // the drawer takes them with it and the layout stays honest.
      const body = el('div', 'stat-body' + (charts ? ' has-charts' : ''));
      if (!qTokens && GROUP_HELP[key]) rows.prepend(...statHints(GROUP_HELP[key]));
      body.append(rows);
      if (charts) body.append(statChartColumn(charts, key));
      d.append(sum, body);
      host.append(d);
      S._stats.groups.push({ countEl, fields, details: d, charts });
      S._stats.counts.push({ countEl, fields, hidden });
    }
    S._stats.matches = totalMatches;
    if (qTokens && totalMatches === 0) {
      const empty = el('div', 'notice notice-info field-search-empty');
      empty.append(document.createTextNode(`No fields match “${S.fieldSearch.trim()}”. `));
      const clr = el('button', 'btn btn-ghost btn-sm', 'Clear search');
      clr.type = 'button';
      clr.onclick = () => {
        S.fieldSearch = '';
        const inp = $('#fieldSearch');
        if (inp) { inp.value = ''; inp.focus(); }
        renderStats();
      };
      empty.append(clr);
      host.append(empty);
    }
    paintFieldsToggle();
    arrangeSheet(host);
    restore();
    scheduleStatsCharts(0);
  }

  /* What a rebuild puts back in place: the rows on screen, not the scroll
     offset. Holding scrollTop alone let the page jump under you whenever a
     gun joined or left the comparison: the legend bar
     comes in above everything, rows that only differ against the new gun
     appear, and every drawer's legend grows a line, so at the same offset
     the row you were reading had moved down by 15 to 55 pixels a gun. */

  const ANCHOR_SEL = '.stat-row, details[data-drawer] > summary';

  /** A key that finds this row or drawer head again in the rebuilt pane.
   *  Acid's quick-access copy of a row is a different place from the row. */
  function anchorKey(n) {
    if (n.tagName === 'SUMMARY') return 'drawer:' + n.parentElement.dataset.drawer;
    const f = n.querySelector('[data-field]');
    return f ? (n.closest('.ac-key') ? 'quick:' : 'row:') + f.dataset.field : null;
  }

  /** Every row and drawer head on screen, top first, with where it sits. At
   *  the very top there is nothing to hold: the top is what you are reading. */
  function statsAnchors(pane, host) {
    if (!pane.scrollTop) return [];
    const box = pane.getBoundingClientRect();
    const bar = $('#statsCompareBar');
    const top = bar.hidden ? box.top : Math.max(box.top, bar.getBoundingClientRect().bottom);
    const out = [];
    for (const n of host.querySelectorAll(ANCHOR_SEL)) {
      const r = n.getBoundingClientRect();
      if (!r.height || r.bottom <= top) continue;
      if (r.top >= box.bottom) break;
      const key = anchorKey(n);
      if (key) out.push({ key, at: r.top });
    }
    return out;
  }

  /** Scroll so the first of `anchors` still in the pane is back where it was.
   *  A row the rebuild dropped -- one that only differed against the gun
   *  that left -- hands over to the next one down. */
  function reanchorStats(pane, host, anchors) {
    if (!anchors.length) return;
    const now = new Map();
    for (const n of host.querySelectorAll(ANCHOR_SEL)) {
      const key = anchorKey(n);
      if (key && !now.has(key)) now.set(key, n);
    }
    for (const a of anchors) {
      const n = now.get(a.key);
      if (!n || !n.getBoundingClientRect().height) continue;
      pane.scrollTop += n.getBoundingClientRect().top - a.at;
      return;
    }
  }

  /** Whether a row is one this weapon shares with nearly every stock weapon
   *  like it -- the rows All fields brings back.
   *
   *  "Like it" is every stock gun for a gun, else its own category (the pool
   *  is the server's: App.field_habits). The share is of the stock weapons
   *  that have the field at all, and the pool needs a few of those, or two
   *  riot shields agreeing would hide every row they have.
   *
   *  Never a row that says something about this gun: the value it shows is
   *  the common one, its own stock value was too (so an edit that set it to
   *  the common value still shows), no attachment, proficiency or pin moved
   *  it, and every weapon in the comparison agrees. A weapon the mod added
   *  has no stock self, and is judged on the value alone. */
  const COMMON_SHARE = 0.85, COMMON_POOL = 5;
  function isCommon(spec) {
    if (spec.name === 'adsFireAnim') return false;
    const habits = S.habits[S.weapon.category];
    const h = habits && habits[spec.name];
    if (!h || h.of < COMMON_POOL || h.n < COMMON_SHARE * h.of) return false;
    if (isChanged(spec.name) || !sameValue(S.composed.stats[spec.name], h.value)) return false;
    const stock = S.stockVals[S.weapon.name];
    if (stock && spec.name in stock && !sameValue(stock[spec.name], h.value)) return false;
    return S.compareStats.every((c) => c.self || c.stats[spec.name] === undefined
      || sameValue(c.stats[spec.name], h.value));
  }

  /** An akimbo row on a gun that cannot be dual-wielded (its noDualWield is
   *  on) -- which All fields brings back too.
   *
   *  MW3's fields for a gun held two at a time are its *Akimbo family and the
   *  second view model's offset. Stock agrees with the flag on all but one
   *  gun: noDualWield is off on exactly the ten that ship an akimbo
   *  attachment, bar the USP .45 Juggernaut, which lists one with the flag on.
   *  No attachment in stock moves it. Black Ops has no such flag (its own is
   *  dualWield, the other way round) and no Akimbo fields, so nothing hides
   *  there. A row edited away from this gun's stock value still shows. */
  function isIdleAkimbo(spec) {
    if (!/akimbo/i.test(spec.name) && spec.name !== 'dualWieldViewModelOffset') return false;
    const v = S.composed.stats.noDualWield;
    if (v !== true && v !== 1) return false;
    if (isChanged(spec.name)) return false;
    const stock = S.stockVals[S.weapon.name];
    return !(stock && spec.name in stock && !sameValue(stock[spec.name], S.composed.stats[spec.name]));
  }

  /** near(), and for a list or a table the same contents. */
  function sameValue(a, b) {
    if (near(a, b)) return true;
    return a !== null && b !== null && typeof a === 'object' && typeof b === 'object'
      && JSON.stringify(a) === JSON.stringify(b);
  }

  /** The All fields switch and field search box beside the tabs: shown on the
   *  Stats tab while a weapon is open. */
  function paintFieldsToggle() {
    const show = S.tab === 'stats' && !!S.weapon && !!S.composed;
    const box = $('#allFieldsToggle');
    box.hidden = !show;
    $('#allFields').checked = S.allFields;
    const n = S._stats ? S._stats.common : 0;
    $('#allFieldsNote').textContent = S.allFields || !n ? '' : `${n} hidden`;
    const sw = $('#fieldSearchWrap');
    if (sw) {
      sw.hidden = !show;
      const q = (S.fieldSearch || '').trim();
      const note = $('#fieldSearchNote');
      if (note) {
        const m = S._stats ? (S._stats.matches || 0) : 0;
        note.textContent = q ? `${m} match${m === 1 ? '' : 'es'}` : '';
      }
    }
  }

  /** Show every row or only the ones worth reading, and say so everywhere. */
  function setAllFields(on) {
    S.allFields = !!on;
    if (S.weapon && S.composed) renderStats();
    paintFieldsToggle();
  }

  /** One block of rows inside a drawer, collapsible on its own.
   *
   * Shut state goes in the same set as the drawers' under a compound key, so a
   * block you closed stays closed through the rebuild that committing a value
   * causes -- the same reason `shutGroups` exists at all.
   */
  function subDrawer(groupKey, sub, editing, forceOpen) {
    const id = groupKey + '/' + sub.key;
    const d = el('details', 'stat-sub');
    d.dataset.drawer = id;
    d.open = forceOpen ? true : !S.shutGroups.has(id);
    d.addEventListener('toggle', () => {
      if (!forceOpen) d.open ? S.shutGroups.delete(id) : S.shutGroups.add(id);
    });
    const sum = el('summary');
    sum.append(el('span', 'stat-sub-name', sub.label));
    if (sub.note) sum.append(el('span', 'stat-sub-note', sub.note));
    const countEl = el('span', 'stat-group-count', groupCount(sub.fields));
    sum.append(countEl);
    const rows = el('div', 'stat-rows');
    if (sub.hints) rows.append(...statHints(sub.hints));
    for (const f of sub.fields) rows.append(statRow(f, editing));
    d.append(sum, rows);
    S._stats.counts.push({ countEl, fields: sub.fields });
    return d;
  }

  const isChanged = (name) => !!S.composed.provenance[name]
    || (S.composed.overridden || []).includes(name);

  /** A slider bound, short enough to sit at the end of a 272px track.
   *
   *  Exact, never rounded: this is a bound the control actually enforces, and
   *  a label that said "6000" for a max of 6144 would be a statement about the
   *  weapon that is not true. Long values are shortened by dropping trailing
   *  zeros only -- 0.500000 becomes 0.5, 6000 stays 6000.
   */
  function bound(v) {
    const n = Number(v);
    if (!isFinite(n)) return String(v);
    // Number's own toString already drops trailing zeros and picks the shorter
    // of fixed and exponential, which is exactly the rule wanted here.
    return String(n);
  }

  function groupCount(fields, hidden) {
    const n = fields.filter((f) => isChanged(f.name)).length;
    // "36 fields", not "36". A bare number next to a heading full of numbers
    // reads as one of them -- a value this group holds rather than a count of
    // how many it holds. The changed form already says what it counts.
    const shown = n ? `${n} of ${fields.length} changed` : `${fields.length} fields`;
    return hidden ? `${shown} · ${hidden} hidden` : shown;
  }

  /**
   * Fields a weapon simply does not have, and what that costs.
   *
   * The two weapons Plutonium adds are read out of its own fastfile rather
   * than dumped, and half of a weapon -- `WeaponCompleteDef` -- is not in that
   * zone in a layout anything can read. The missing fields are *absent* rather
   * than defaulted, so no stat row invents a number; but a chart cannot draw
   * nothing, and its fallback fire rate would quietly be somebody's answer.
   * So say it, in both places a number gets read.
   */
  const CHART_CRITICAL = {
    fireTime: 'fire rate, and every time-to-kill and recoil-over-time figure',
    adsViewKickCenterSpeed: 'how fast the view recentres while aiming',
    hipViewKickCenterSpeed: 'how fast the view recentres from the hip',
  };

  function dataGaps() {
    if (!S.composed || !S.composed.stats) return [];
    const stats = S.composed.stats;
    return Object.keys(CHART_CRITICAL).filter((k) => !(k in stats));
  }

  function renderDataGap() {
    const missing = dataGaps();
    const box = $('#dataGapBox');
    box.hidden = !missing.length;
    if (missing.length) {
      box.innerHTML = '';
      box.append(el('strong', '', 'This weapon definition is incomplete. '));
      box.append(document.createTextNode(
        'The Plutonium fastfile does not include '
        + missing.map((k) => CHART_CRITICAL[k]).join(', ')
        + '. Weapon Lab hides those fields instead of guessing. Charts use default '
        + 'values, so their timing results may be inaccurate.'));
    }
    const tag = $('#graphGap');
    tag.hidden = !missing.length;
    if (missing.length) {
      tag.textContent = missing.length + ' field'
        + (missing.length === 1 ? '' : 's') + ' unknown (timings use defaults)';
      tag.title = 'Missing from this weapon: ' + missing.join(', ');
    }
  }

  function updateConflictBox() {
    const conflicts = (S.composed && S.composed.conflicts) || [];
    const cbox = $('#conflictBox');
    if (!conflicts.length) { cbox.hidden = true; return; }
    cbox.hidden = false;
    cbox.innerHTML = '';
    cbox.append(el('strong', '', 'Attachment values conflict. '));
    cbox.append(document.createTextNode(
      conflicts.map((c) => `${c.attachments.join(' and ')} both set ${c.field}; using ${fmt(c.chosen)}`).join('; ')
      + '. Use ADD or MUL to combine them, or set the final value on this variant.'));
  }

  /** Repaint the values on rows that are already on screen.
   *
   * Deliberately leaves the focused control alone: whatever the user is part
   * way through typing is more current than anything the server just told us.
   */
  function updateStatRows() {
    const editing = currentTarget();
    const active = document.activeElement;
    for (const [name, ref] of rowRefs()) {
      const spec = ref.spec;
      const value = S.composed.stats[name];
      const prov = S.composed.provenance[name] || [];
      const over = (S.composed.overridden || []).includes(name);
      ref.row.classList.toggle('is-changed', !!(prov.length || over));
      if (ref.input !== active) {
        if (spec.type === 'bool') ref.input.checked = !!value;
        else ref.input.value = rowText(spec, value);
      }
      if (ref.help && (viewOf(spec) || ref.stance || ref.fireAnim)) {
        ref.help.textContent = rowSub(spec, value, ref.stance);
      }
      if (ref.fireAnim) syncFireAnimControl(ref.fireAnim, value);
      if (ref.slider && ref.slider !== active) {
        // A value committed outside the class range widens it, and one brought
        // back inside lets it close again. Never mid-drag: that is `active`.
        sizeSlider(spec, ref.slider, ref.loB, ref.hiB, value);
        ref.slider.value = Number(toCtl(spec, value)) || 0;
        if (ref.fader) paintFader(spec, ref.slider, ref.fader, toCtl(spec, value));
      }
      fillOrigin(ref.origin, spec, value, prov, over);
      if (ref.cmp) fillCompare(ref.cmp, spec, value);
      ref.reset.hidden = !resettable(spec, editing, prov);
    }
    for (const c of S._stats.counts) c.countEl.textContent = groupCount(c.fields, c.hidden);
    paintRowLamps();
    paintKnobs();
    renderCompareBar();
    updateConflictBox();
    renderDataGap();
    scheduleStatsCharts();
    syncOrdnance();
  }

  /** The part of an attachment that no one gun owns, said out loud and
   *  switched in one place.
   *
   *  An MW3 attachment is a single asset. Akimbo's hip spread and its fire-time
   *  multiplier are therefore one setting for every akimbo gun, however many
   *  guns the editor shows them on (separate per-gun cones would all ship as
   *  the first gun's). So the panel says how many guns a
   *  change here reaches, before the change rather than after it, and holds the
   *  two controls that are about all of them: how the cone is decided, and the
   *  multiplier on the fire time. */
  function sharedPanel(info) {
    const box = el('div', 'notice notice-info shared-panel');
    const name = info.label, n = info.guns, guns = name.toLowerCase() + ' guns';
    const head = el('div');
    head.append(
      el('b', '', `Shared by all ${n} ${guns}.`),
      document.createTextNode(` ${name}'s hip spread and fire-time multiplier are one setting in the game, not one per gun: a change made here changes every one of the ${n}, and the Lab says so each time.`),
    );
    box.append(head);

    const send = guard(async (path, body) => {
      await post(path, body);
      // The mode decides what the panel and the spread rows are, so build them
      // again rather than patch the values in place.
      if (S._stats) S._stats.key = null;
      await afterEdit();
    });
    const line = () => { const d = el('div'); d.style.cssText = 'display:flex;flex-wrap:wrap;gap:6px 14px;align-items:center;margin-top:8px'; return d; };
    const number = (value, lo, hi, step, title) => {
      const i = el('input', 'stat-input');
      i.type = 'number'; i.min = lo; i.max = hi; i.step = step; i.value = fmt(value);
      i.style.width = '5.5em'; i.title = title;
      return i;
    };
    const radio = (mode, text) => {
      const lab = el('label', 'check');
      const r = el('input'); r.type = 'radio'; r.name = 'sharedSpread-' + info.token;
      r.checked = info.mode === mode; r.dataset.mode = mode;
      lab.append(r, document.createTextNode(' ' + text));
      return [lab, r];
    };

    // -- how the cone is decided
    const cone = line();
    cone.append(el('b', '', 'Hip spread:'));
    const [fixedLab, fixed] = radio('fixed', `one fixed cone for every ${name.toLowerCase()} gun`);
    const [ownLab, own] = radio('scaled', "each gun keeps its own cone, times");
    const pen = number(info.penalty || 1.25, 0.05, 10, 0.05,
      `1 is no penalty. The game multiplies all of a gun's hip spread values by this, `
      + `so it widens the cone and also scales the bloom per shot and the recovery.`);
    pen.dataset.shared = 'penalty';
    pen.disabled = info.mode !== 'scaled';
    fixedLab.title = `The game's own way: ${name} carries its own hip spread and every `
      + `${name.toLowerCase()} gun fires into it, whatever the gun's own spread is. The rows `
      + `below edit that one cone.`;
    ownLab.title = `${name} carries no cone of its own; each gun fires into its own hip spread `
      + `times the penalty. The rows below then follow the bare gun and cannot be edited here.`;
    fixed.onchange = () => { if (fixed.checked) send('/session/shared/spread', { attachment: info.token, mode: 'fixed' }); };
    own.onchange = () => {
      if (own.checked) send('/session/shared/spread', { attachment: info.token, mode: 'scaled', scale: parseFloat(pen.value) || 1 });
    };
    pen.onchange = () => send('/session/shared/spread', { attachment: info.token, mode: 'scaled', scale: parseFloat(pen.value) });
    cone.append(fixedLab, ownLab, pen);
    box.append(cone);

    // -- the fire-time multiplier
    const rate = line();
    rate.append(el('b', '', 'Fire time:'));
    const mul = number(info.timerScale, 0.1, 10, 0.05,
      `Each hand fires every fireTimeAkimbo x this, cut to a whole millisecond. `
      + `The game applies it to the fire time only.`);
    mul.dataset.shared = 'timer';
    mul.onchange = () => send('/session/delta', { weapon: S.weapon.name, attachment: info.token,
      field: 'fireTime', op: 'mul', value: parseFloat(mul.value) });
    rate.append(document.createTextNode('x'), mul,
      el('span', 'stat-help', `on every ${name.toLowerCase()} gun's own ${name} fire time (the Fire rate row is this gun's).`));
    box.append(rate);
    return box;
  }

  /** Whether a row's reset has something of the edited layer's to take back.
   *  Not the timers a dual-wielded gun shows: those come from the gun's own
   *  *Akimbo fields (S.composed.dual), and the layer holds nothing for them
   *  but the scale every akimbo gun shares. */
  function resettable(spec, editing, prov) {
    if (!editing || !prov.some((p) => p.attachment === editing.token)) return false;
    const dual = S.composed.dual;
    return !(dual && dual.token === editing.token && dual.fields.includes(spec.name));
  }

  /** Which layer the stat rows write to: bare weapon, attachment or proficiency. */
  function currentTarget() {
    const e = S.editing;
    if (!e) return null;
    if (e.kind === 'attachment' && S.attachments.includes(e.token)) return e;
    if (e.kind === 'proficiency' && S.profs.includes(e.token)) return e;
    // Selection changed underneath us: fall back to the last attachment.
    if (S.attachments.length) {
      return { kind: 'attachment', token: S.attachments[S.attachments.length - 1] };
    }
    return null;
  }

  function prettyGroup(k) {
    return k.replace(/[-_]/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());
  }

  /** Loose equality that does not call 0.30000000000000004 a difference. */
  function near(a, b) {
    if (typeof a === 'number' && typeof b === 'number') return Math.abs(a - b) < 1e-9;
    return a === b;
  }

  function fmt(v) {
    if (typeof v === 'number') return Number.isInteger(v) ? String(v) : String(Math.round(v * 10000) / 10000);
    if (typeof v === 'boolean') return v ? 'yes' : 'no';
    return v === null || v === undefined ? '-' : String(v);
  }

  /** The line under a row's name: the raw field name where the label differs,
   *  and the help. With a view, the field's own value in its own units too. */
  function rowSub(spec, value, stance = false) {
    const view = viewOf(spec);
    // Dual-wielded, the Fire rate row is one hand's real rate, and the field
    // behind it is not fireTime: say which, the scale, and the pair's total.
    const dual = spec.name === 'fireTime' && S.composed.dual;
    const name = dual ? dualSub(S.composed.stats, dual)
      : view ? `${spec.name} ${fmt(value)} ${spec.units}`.trim()
      : spec.name !== (spec.label || spec.name) ? spec.name : '';
    // A quick-access standing spread row drives every stance (stanceWrites),
    // so it says where the other two are first, before the line clips.
    const where = stance ? stanceNow(spec.name, value)
      : spec.name === 'adsFireAnim' ? fireAnimStatus(value) : '';
    return [where, name, spec.help].filter(Boolean).join(' · ');
  }

  const FIRE_ANIM_CAT_LABELS = {
    assault: 'Assault Rifles', smg: 'SMGs', lmg: 'LMGs', sniper: 'Sniper Rifles',
    shotgun: 'Shotguns', pistol: 'Pistols', rifle: 'Rifles', mg: 'Machine Guns',
    spread: 'Shotguns', launcher: 'Launchers', projectile: 'Launchers',
  };

  function fireAnimContext() {
    const catalog = S.fireAnims || [];
    const wname = S.weapon ? S.weapon.name : '';
    const stock = (wname && S.stockVals[wname]) || null;
    const entry = catalog.find((x) => x.name === wname) || null;
    const stockAds = String((stock && stock.adsFireAnim) || (entry && entry.adsFireAnim) || '').trim();
    const stockHip = String((stock && stock.fireAnim) || (entry && entry.fireAnim) || '').trim();
    const stockIdle = String((stock && stock.idleAnim) || (entry && entry.idleAnim) || '').trim();
    return { catalog, wname, stockAds, stockHip, stockIdle };
  }

  function fireAnimStatus(value) {
    const val = String(value || '').trim();
    const { catalog, stockAds, stockHip, stockIdle } = fireAnimContext();
    const gameId = (S.session && S.session.game) || S.game || '';
    const t4Note = gameId && gameId !== 'iw5' ? ' · exports to game (3D anim preview is MW3-only)' : '';
    if (!val) return 'Empty (no ADS fire animation)' + t4Note;
    const low = val.toLowerCase();
    if (stockAds && val === stockAds) {
      return (low.includes('idle') ? 'Stock ADS anim (idle · flat)' : 'Stock ADS fire anim') + t4Note;
    }
    if ((stockIdle && val === stockIdle) || low.includes('idle')) {
      return 'Flattened (idle anim · no visual fire kick)' + t4Note;
    }
    if (stockHip && val === stockHip) return 'Using this gun’s hip fire anim' + t4Note;
    const curCat = (S.weapon && S.weapon.category) || '';
    const adsMatches = catalog.filter((x) => x.adsFireAnim === val);
    if (adsMatches.length) {
      const names = adsMatches.filter((x) => !/jugg/i.test(x.name));
      const pick = (names.length ? names : adsMatches);
      const list = pick.slice(0, 2).map((x) => x.display);
      const cross = curCat && pick.every((x) => x.category && x.category !== curCat)
        ? ' · cross-class (check grip in-game)' : '';
      return `Swapped from ${list.join(' / ')}${cross}${t4Note}`;
    }
    const hipMatches = catalog.filter((x) => x.fireAnim === val);
    if (hipMatches.length) {
      const names = hipMatches.filter((x) => !/jugg/i.test(x.name));
      const pick = (names.length ? names : hipMatches);
      const list = pick.slice(0, 2).map((x) => x.display);
      const cross = curCat && pick.every((x) => x.category && x.category !== curCat)
        ? ' · cross-class (check grip in-game)' : '';
      return `Swapped from ${list.join(' / ')} (hip fire)${cross}${t4Note}`;
    }
    return 'Custom animation' + t4Note;
  }

  function syncFireAnimControl(ctrl, value) {
    const val = String(value || '').trim();
    const { catalog, wname, stockAds, stockHip, stockIdle } = fireAnimContext();
    const { select, reinstate } = ctrl;
    select.innerHTML = '';

    const own = el('optgroup');
    own.label = 'This gun';
    const ownSeen = new Set();
    const addOpt = (parent, v, text) => {
      const opt = el('option', '', text);
      opt.value = v;
      parent.append(opt);
    };
    if (stockAds) {
      addOpt(own, stockAds, `Stock ADS fire — ${stockAds}`);
      ownSeen.add(stockAds);
    }
    if (stockHip && !ownSeen.has(stockHip)) {
      addOpt(own, stockHip, `This gun’s hip fire — ${stockHip}`);
      ownSeen.add(stockHip);
    }
    if (stockIdle && !ownSeen.has(stockIdle)) {
      addOpt(own, stockIdle, `No kick (this gun’s idle) — ${stockIdle}`);
      ownSeen.add(stockIdle);
    }
    addOpt(own, '', 'Empty (no ADS fire anim)');
    ownSeen.add('');
    select.append(own);

    const byCat = new Map();
    for (const item of catalog) {
      const cat = item.category || 'other';
      const ads = item.adsFireAnim || '';
      const hip = item.fireAnim || '';
      const adsIsIdle = !ads || ads.toLowerCase().includes('idle');
      const pick = !adsIsIdle ? ads : (hip && !hip.toLowerCase().includes('idle') ? hip : '');
      if (!pick) continue;
      if (item.name === wname || ownSeen.has(pick)) continue;
      if (!byCat.has(cat)) byCat.set(cat, { seen: new Set(), opts: [] });
      const bucket = byCat.get(cat);
      if (bucket.seen.has(pick)) continue;
      bucket.seen.add(pick);
      const tag = adsIsIdle ? ' (hip fire)' : '';
      bucket.opts.push({ value: pick, label: `${item.display}${tag} — ${pick}` });
    }
    for (const [cat, bucket] of byCat.entries()) {
      if (!bucket.opts.length) continue;
      const grp = el('optgroup');
      grp.label = 'Swap from ' + (FIRE_ANIM_CAT_LABELS[cat] || prettyGroup(cat));
      for (const o of bucket.opts) addOpt(grp, o.value, o.label);
      select.append(grp);
    }

    const allValues = new Set(Array.from(select.options).map((o) => o.value));
    if (!allValues.has(val)) {
      const custom = el('option', '', `Custom — ${val}`);
      custom.value = val;
      select.insertBefore(custom, select.firstChild);
    }
    select.value = val;
    const gameId = (S.session && S.session.game) || S.game || '';
    select.title = gameId && gameId !== 'iw5'
      ? 'Swap ADS fire animation with another gun, flatten to idle, or reinstate stock. Exports into the game; live 3D fire-animation preview is MW3-only.'
      : 'Swap ADS fire animation with another gun, flatten to idle, or reinstate stock. Cross-class swaps can shift hand/grip alignment in-game if the two guns differ.';

    if (!stockAds) {
      reinstate.hidden = true;
    } else {
      reinstate.hidden = false;
      const isStock = val === stockAds;
      reinstate.disabled = isStock;
      reinstate.textContent = isStock ? 'Stock ✓' : '↺ Reinstate';
      reinstate.title = isStock
        ? `Already using this gun’s stock ADS fire animation (${stockAds})`
        : `Reinstate this gun’s stock ADS fire animation (${stockAds})`;
      ctrl.stockAds = stockAds;
    }
  }

  /** Where crouch and prone stand beside a standing spread value: "all
   *  stances", or each on its own. One line, for a row's sub-line. */
  function stanceNow(field, value) {
    const [c, p] = STANCE_LEADS[field] || [];
    const st = S.composed.stats;
    if (!c || !(c in st) || !(p in st)) return '';
    return near(Number(value), Number(st[c])) && near(Number(value), Number(st[p])) ? 'all stances'
      : `crouch ${fmt(st[c])} · prone ${fmt(st[p])}`;
  }

  /** A row's box text: the value as it is, or its view's rounding. */
  function rowText(spec, value) {
    if (value === null || value === undefined) return '';
    return viewOf(spec) ? viewOf(spec).text(toCtl(spec, value)) : value;
  }

  /** One editable row. `quick`: a second row for a field that already has
   *  one in its drawer -- Acid's quick-access copy -- kept in its own list so
   *  the drawer's stays the one S._stats.rows names. */
  function statRow(spec, editing, { quick = false } = {}) {
    const row = el('div', 'stat-row');
    const value = S.composed.stats[spec.name];
    const prov = S.composed.provenance[spec.name] || [];
    const isOverridden = (S.composed.overridden || []).includes(spec.name);
    if (prov.length || isOverridden) row.classList.add('is-changed');

    const view = viewOf(spec);
    // Acid's quick-access copy of a standing spread row moves every stance,
    // so it drops "standing" from its name and says where the others are.
    // The drawer's own row keeps it: its crouch and prone rows are right beside it.
    const stance = quick && !!STANCE_LEADS[spec.name];
    const label = el('div', 'stat-label');
    const nameEl = el('span', 'stat-name', view ? view.label
      : stance ? (spec.label || spec.name).replace(/ standing/i, '') : spec.label || spec.name);
    // Field Unit: a lamp says whether this value has moved, and whether that
    // is saved yet (paintRowLamp). Beside the name, not inside it: the name
    // clips what overflows it (for its ellipsis), and that cut the lamp's
    // ring and glow in half.
    const lamp = hasInstruments() ? el('span', 'row-lamp') : null;
    if (lamp) label.append(lamp);
    label.append(nameEl);
    // Acid: how far the value sits from stock, as a label on the row's corner.
    const delta = isAcid() ? el('span', 'row-delta') : null;
    if (delta) label.append(delta);
    // A row with a view keeps the field's own value in sight under its name:
    // "fireTime 0.086 s", kept current by updateStatRows.
    const sub = rowSub(spec, value, stance);
    let help = null;
    if (sub) { help = el('span', 'stat-help', sub); help.title = spec.help || sub; label.append(help); }
    row.append(label);

    // value input
    const editToken = editing ? editing.token : null;
    const input = el('input', 'stat-input');
    input.dataset.field = spec.name;
    // The row's own text is the name, but it is a sibling <div> rather than a
    // <label for>, so nothing connects the two. Both halves, because the
    // friendly label alone ("Damage") is ambiguous across groups and the raw
    // field alone is what the label exists to translate.
    input.setAttribute('aria-label', view ? `${view.label} in ${view.units} (${spec.name})`
      : spec.label && spec.label !== spec.name ? spec.label + ' (' + spec.name + ')'
      : spec.name);
    input.type = spec.type === 'bool' ? 'checkbox' : (spec.type === 'string' || spec.enum.length ? 'text' : 'number');
    if (spec.type === 'bool') { input.checked = !!value; input.className = ''; }
    else input.value = rowText(spec, value);
    // A view takes its own step and no min/max: the schema's bounds are in the
    // field's units, and commitCtl says when they stop a rate short.
    if (view) input.step = view.step;
    else {
      if (spec.step) input.step = spec.step;
      if (spec.min !== null && spec.min !== undefined) input.min = spec.min;
      if (spec.max !== null && spec.max !== undefined) input.max = spec.max;
    }
    if (editing) input.classList.add('is-delta');
    input.onchange = guard(() => commitCtl(spec, editing,
      spec.type === 'bool' ? input.checked : input.value));
    row.append(input);

    // slider, where a sane range is known
    const slot = el('div');
    let sl = null, loB = null, hiB = null, fader = null, fireAnim = null;
    if (spec.name === 'adsFireAnim') {
      row.classList.add('is-fire-anim');
      const tools = el('div', 'fire-anim-tools');
      const select = el('select', 'fire-anim-select');
      select.setAttribute('aria-label', 'Swap ADS fire animation');
      select.onchange = guard(() => commitCtl(spec, editing, select.value));
      const reinstate = el('button', 'btn btn-sm fire-anim-reinstate', '↺ Reinstate');
      reinstate.type = 'button';
      fireAnim = { tools, select, reinstate, stockAds: '' };
      reinstate.onclick = guard(() => {
        if (fireAnim.stockAds) return commitCtl(spec, editing, fireAnim.stockAds);
      });
      syncFireAnimControl(fireAnim, value);
      tools.append(select, reinstate);
      slot.append(tools);
    } else if (spec.type !== 'bool' && spec.type !== 'string' && !spec.enum.length
        && spec.min !== null && spec.min !== undefined && spec.max !== null && spec.max !== undefined) {
      sl = el('input', 'stat-slider');
      sl.type = 'range';
      sl.dataset.field = spec.name;
      // The slider runs in the control's units (a rate for fireTime, so right
      // is faster), and so does the fader drawn over it.
      sl.oninput = () => {
        input.value = view ? view.text(sl.value) : sl.value;
        if (fader) paintFader(spec, sl, fader, sl.value);
      };
      sl.onchange = guard(() => commitCtl(spec, editing, sl.value));
      // The bounds, on screen, at the ends of the track they describe.
      //
      // They were in the `aria-label` above and nowhere else, which put a
      // screen reader ahead of a sighted user on the app's most-used control:
      // `damage` runs 0-200 and `maxDamageRange` runs 0-6000, and the only
      // visible difference between the two sliders was where the thumb sat.
      //
      // Beside the track rather than under it. Under it would be one more line
      // on every slider row in a 429-row editor; beside it costs about 40px of
      // a 272px track, which the thumb does not need.
      //
      // Numbers only, no unit: `fillOrigin` already puts one in the provenance
      // column for exactly the rows that have a slider (`host.dataset.slider`),
      // so a unit here renders "6000 units ... units" across the row. Caught in
      // a screenshot -- both halves are correct code and neither knows about
      // the other.
      //
      // The track is the gun class's range (controlRange), not the schema's,
      // so these labels change with the class; they are still exactly the
      // bounds this slider enforces.
      const wrap = el('div', 'stat-slider-wrap');
      loB = el('span', 'stat-bound');
      hiB = el('span', 'stat-bound');
      // In the Field Unit look the slider becomes a fader: a groove of its own
      // with the stretch from the reference (stock, or the bare gun once layers
      // are on) to the value lit green, and a tick at the reference -- a knob's
      // arc and mark, on every row. Classic keeps the plain input.
      if (hasInstruments()) {
        fader = { root: el('div', 'fader'), lit: el('span', 'fader-lit'), tick: el('span', 'fader-ref') };
        fader.root.append(el('span', 'fader-groove'), fader.lit, fader.tick, sl);
        wrap.append(loB, fader.root, hiB);
      } else {
        wrap.append(loB, sl, hiB);
      }
      sizeSlider(spec, sl, loB, hiB, value);
      sl.value = Number(toCtl(spec, value)) || 0;
      if (fader) paintFader(spec, sl, fader, toCtl(spec, value));
      slot.append(wrap);
    } else if (spec.units) {
      slot.append(el('span', 'stat-units', spec.units));
    }
    row.append(slot);

    const origin = el('div', 'stat-origin');
    origin.dataset.slider = sl ? '1' : '';
    fillOrigin(origin, spec, value, prov, isOverridden);
    row.append(origin);

    // Other weapons' values for this same field, in their legend colour, so a
    // comparison does not mean flipping back and forth between two guns.
    let cmp = null;
    if (S.compareStats.some((c) => !c.self)) {
      cmp = el('div', 'stat-compare');
      fillCompare(cmp, spec, value);
      row.append(cmp);
      row.classList.add('has-compare');
    }

    // reset — only meaningful while editing an attachment that touches this field
    const reset = el('button', 'stat-reset', '↺');
    reset.hidden = !resettable(spec, editing, prov);
    if (editToken) {
      // A value the attachment sets outright (Akimbo's hip spread) cannot be
      // taken out of it: the game's asset holds all of them or none. Its reset
      // goes back to the attachment's stock value instead.
      const sets = layerSets(editing.kind === 'proficiency', editToken, spec.name);
      reset.title = sets
        ? `Put the ${layerLabel(editToken)} value of ${spec.name} back to stock`
        : `Remove the ${layerLabel(editToken)} change to ${spec.name}`;
      reset.onclick = guard(async () => {
        if (editing.kind === 'proficiency') {
          await post('/session/proficiency/clear', { token: editToken, field: spec.name });
        } else if (sets) {
          await post('/session/discard', { scope: 'stock', targets: [{
            kind: 'delta', weapon: S.weapon.name, attachment: editToken, field: spec.name }] });
        } else {
          await post('/session/delta/clear',
            { weapon: S.weapon.name, attachment: editToken, field: spec.name });
        }
        await afterEdit();
      });
    }
    row.append(reset);

    const ref = { spec, row, input, slider: sl, loB, hiB, fader, fireAnim, lamp, delta, help, origin, cmp, reset, stance };
    if (S._stats) {
      if (quick) S._stats.quick.push(ref);
      else S._stats.rows.set(spec.name, ref);
    }
    if (lamp && S._stats) paintRowLamp(ref);
    return row;
  }

  /** Every live row as [field, ref]: the drawers' one per field, then the
   *  quick-access copies Acid's sheet opens with (arrangeSheet), which show
   *  and edit the same fields and are repainted with them. */
  function rowRefs() {
    if (!S._stats) return [];
    return [...S._stats.rows.entries(), ...S._stats.quick.map((r) => [r.spec.name, r])];
  }

  /** Pick a slider step that feels smooth on a narrowed class range and never
   *  snaps a stock/current float value off its own reference mark (e.g. a
   *  schema step of 25 on a 100..400 band snapping stock 260 down to 250). */
  function sliderStep(spec, rg, value) {
    if (viewOf(spec)) return viewOf(spec).step;
    const span = rg.hi - rg.lo;
    if (!(span > 0)) return Number(spec.step) || 1;
    const raw = Number(spec.step) || 0;
    let st = raw || (spec.type === 'int' ? 1 : niceUnit(span / 200));
    if (span / st < 40) {
      const finer = niceUnit(span / 100);
      if (finer < st) st = spec.type === 'int' ? Math.max(1, Math.round(finer)) : finer;
    }
    if (spec.type !== 'int') {
      const ref = ctlRef(spec);
      const checks = [Number(toCtl(spec, value))];
      if (ref && ref.value !== null && ref.value !== undefined) checks.push(Number(ref.value));
      const offGrid = (s) => checks.some((x) => {
        if (!isFinite(x)) return false;
        const q = (x - rg.lo) / s;
        return Math.abs(q - Math.round(q)) > 1e-4;
      });
      while (offGrid(st) && st > span / 2000 && st > 1e-4) {
        const m = Math.pow(10, Math.floor(Math.log10(st)));
        const n = Math.round(st / m);
        st = Number((n >= 5 ? 2 * m : n >= 2 ? 1 * m : 0.5 * m).toPrecision(6));
      }
    } else {
      st = Math.max(1, Math.round(st));
    }
    return st;
  }

  /** Put a row's slider on its range (controlRange, in the control's units:
   *  ctlRange) and label both ends. `value` is in the field's. */
  function sizeSlider(spec, sl, loB, hiB, value) {
    const rg = ctlRange(spec, value);
    const st = sliderStep(spec, rg, value);
    if (sl.min !== '' && Number(sl.min) === rg.lo && Number(sl.max) === rg.hi && Number(sl.step) === st) return;
    sl.min = rg.lo;
    sl.max = rg.hi;
    sl.step = st;
    // A range input announces only a number without this.
    sl.setAttribute('aria-label',
      (spec.label || spec.name) + ' slider, ' + rg.lo + ' to ' + rg.hi);
    loB.textContent = bound(rg.lo);
    hiB.textContent = bound(rg.hi);
  }

  /** Light a fader from its reference to `v`, on the slider's own range.
   *
   *  Positions are fractions handed to CSS, which puts them where the thumb's
   *  centre goes: half a thumb in from either end (fieldunit.css). */
  function paintFader(spec, sl, f, v) {
    // `v` in the slider's units, the reference turned into them too (ctlRef).
    const lo = Number(sl.min), hi = Number(sl.max), span = hi - lo;
    const at = (x) => (span > 0 ? Math.min(1, Math.max(0, (Number(x) - lo) / span)) : 0);
    const ref = ctlRef(spec);
    const has = ref.value !== null && ref.value !== undefined && isFinite(Number(ref.value));
    const a = has ? at(ref.value) : 0, c = at(v);
    f.root.style.setProperty('--fa', Math.min(a, c).toFixed(4));
    f.root.style.setProperty('--fb', Math.max(a, c).toFixed(4));
    f.root.style.setProperty('--fr', a.toFixed(4));
    f.root.style.setProperty('--fv', c.toFixed(4));
    f.lit.hidden = !has || near(Number(v), Number(ref.value));
    f.tick.hidden = !has;
    f.tick.title = has ? ref.label + ' ' + ctlText(spec, ref.value) : '';
  }

  /** The fields with an unsaved change that reaches what is on screen: the
   *  bare weapon's own values, a selected attachment's, or a pinned variant.
   *  From the ledger's session diff, so it costs no request of its own. */
  function unsavedShown() {
    const out = new Set();
    const shown = new Set(S.attachments);
    for (const c of (S._stats && S._stats.unsaved) || []) {
      if (c.kind === 'master' || c.kind === 'override'
          || (c.kind === 'delta' && shown.has(c.attachment))) out.add(c.field);
    }
    return out;
  }

  /** A row's lamp, the concept's rule for lamps: amber when the value has an
   *  unsaved change, green when it is off its reference (stock, or the bare
   *  gun once layers are on -- the knobs' reference), out otherwise. */
  function paintRowLamp(ref, unsaved) {
    if (!ref || !ref.lamp || !S.composed) return;
    const name = ref.spec.name;
    const u = (unsaved || unsavedShown()).has(name);
    // Moved or not is asked in the field's units; the words and the percentage
    // are in the row's (a rate for fireTime, so faster reads as up).
    const raw = knobRef(name);
    const moved = raw.value !== null && raw.value !== undefined && !near(S.composed.stats[name], raw.value);
    const r = ctlRef(ref.spec);
    ref.lamp.className = 'row-lamp' + (u ? ' is-unsaved' : moved ? ' is-moved' : '');
    ref.lamp.title = u ? 'Unsaved change'
      : moved ? `Off ${r.label.toLowerCase()} (${ctlText(ref.spec, r.value)})` : '';
    if (ref.delta) {
      const has = r.value !== null && r.value !== undefined;
      const v = Number(toCtl(ref.spec, S.composed.stats[name])), ref0 = Number(r.value);
      let text = has ? r.label : '';
      if (moved) {
        text = isFinite(v) && isFinite(ref0) && typeof S.composed.stats[name] === 'number'
          ? (ref0 ? (v > ref0 ? '▲ +' : '▼ ') + Math.round((v - ref0) / Math.abs(ref0) * 100) + '%'
                  : (v > ref0 ? '▲ new' : '▼ new'))
          : 'changed';
      }
      ref.delta.textContent = text;
      ref.delta.className = 'row-delta' + (moved ? ' is-moved' : '');
      ref.delta.title = moved ? `${r.label} ${ctlText(ref.spec, r.value)}` : '';
    }
  }

  function paintRowLamps() {
    if (!S._stats || !S.composed) return;
    const unsaved = unsavedShown();
    for (const [, ref] of rowRefs()) if (ref.lamp) paintRowLamp(ref, unsaved);
  }

  /** Every fader again: once the stock values land, or the layers change. */
  function paintFaders() {
    paintRowLamps();
    if (!S._stats || !S.composed) return;
    for (const [name, ref] of rowRefs()) {
      if (ref.fader && ref.slider !== document.activeElement) {
        const val = S.composed.stats[name];
        sizeSlider(ref.spec, ref.slider, ref.loB, ref.hiB, val);
        ref.slider.value = Number(toCtl(ref.spec, val)) || 0;
        paintFader(ref.spec, ref.slider, ref.fader, toCtl(ref.spec, val));
      }
    }
  }

  /** Provenance chips: the bare value, then what each layer did to it. They
   *  are about the stored field, so a row with a view keeps them in the
   *  field's units and says so on the bare chip ("0.086 s"); the unit at the
   *  end is the slider's. */
  function fillOrigin(host, spec, value, prov, isOverridden) {
    host.innerHTML = '';
    const view = viewOf(spec);
    if (prov.length || isOverridden) {
      const b = el('span', 'origin-chip origin-base',
        fmt(S.weapon.master[spec.name]) + (view && spec.units ? ' ' + spec.units : ''));
      b.title = 'bare weapon value';
      host.append(b);
    }
    for (const p of prov) {
      const c = el('span', 'origin-chip origin-' + p.op,
        (p.op === 'add' ? (p.value >= 0 ? '+' : '') + fmt(p.value)
          : p.op === 'mul' ? '×' + fmt(p.value) : '=' + fmt(p.value)));
      c.title = `${layerLabel(p.attachment)} ${p.op} ${p.value}`;
      host.append(c);
    }
    if (isOverridden) {
      const c = el('span', 'origin-chip origin-over', 'pinned');
      c.title = 'This exact variant has a pinned value that ignores composition.';
      host.append(c);
    }
    const units = view ? view.units : spec.units;
    if (units && host.dataset.slider) {
      host.append(el('span', 'stat-units', units));
    }
  }

  function fillCompare(host, spec, value) {
    host.innerHTML = '';
    for (const c of S.compareStats) {
      if (c.self) continue;
      // Muted in the legend means out of the comparison, and a row is part of
      // the comparison: leaving the chip behind would keep answering for a gun
      // you have just taken out of every chart on the tab.
      if (S.hiddenSeries.has(c.label)) continue;
      const v = c.stats[spec.name];
      // In the row's units: another gun's rate from its own stats, since a
      // bolt action's counts its own rechamber.
      const say = (x, st) => ctlText(spec, toCtl(spec, x, st));
      const chip = el('span', 'cmp-chip', v === undefined ? '-' : say(v, c.stats));
      chip.style.color = c.color;
      chip.style.borderColor = c.color;
      const differs = v !== undefined && !near(v, value);
      chip.classList.toggle('is-same', !differs);
      chip.title = differs
        ? `${c.label}: ${say(v, c.stats)}  (this weapon: ${say(value)})`
        : `${c.label}: same as this weapon`;
      host.append(chip);
    }
  }

  /* ── control ranges sized to the weapon's class ──────────────────
     A slider or knob spanning the schema's whole range puts every real gun in
     its first few percent: fireTime runs 0.02 to 1.5, and stock assault rifles
     ship between 0.059 and 0.109. For the six gun classes the control spans
     that class's stock band with headroom instead. Everything else --
     launchers, riot shields, equipment, killstreaks, world weapons -- keeps
     the schema range: their stock values include sentinels like 999999, and
     a band sized to those would mislead more than it helps. Typing is never
     limited by this; the box still takes anything the schema allows. */

  const BANDED_CLASSES = new Set(['assault', 'smg', 'lmg', 'sniper', 'shotgun', 'pistol']);

  async function ensureBands(category) {
    if (!BANDED_CLASSES.has(category) || S.bands[category] !== undefined) return;
    try {
      S.bands[category] = (await api('/session/field-ranges/' + encodeURIComponent(category))).fields;
    } catch (e) {
      S.bands[category] = null;      // a server from before the endpoint: schema ranges
    }
  }

  async function ensureHabits(category) {
    if (S.habits[category] !== undefined) return;
    try {
      S.habits[category] = (await api('/session/field-habits/' + encodeURIComponent(category))).fields;
    } catch (e) {
      S.habits[category] = null;     // a server from before the endpoint: every row shows
    }
  }

  async function ensureFireAnims() {
    if (S.fireAnims !== null) return;
    try {
      S.fireAnims = (await api('/session/fire-anims')).weapons || [];
    } catch (e) {
      S.fireAnims = [];
    }
  }

  //: A class band worth sizing to: three stock guns at least, or it is anecdote.
  function bandFor(category, field) {
    if (!BANDED_CLASSES.has(category)) return null;
    const b = S.bands[category] && S.bands[category][field];
    return b && b.n >= 3 ? b : null;
  }

  //: 1, 2 or 5 times a power of ten, at least x.
  const niceUnit = (x) => {
    const m = Math.pow(10, Math.floor(Math.log10(x)));
    const n = x / m;
    return (n > 5 ? 10 : n > 2 ? 5 : n > 1 ? 2 : 1) * m;
  };

  /** The range a slider or knob spans for one field of the open weapon.
   *
   *  The class band padded by half its width or half its largest magnitude,
   *  whichever is more, kept on its own side of zero, rounded out to a round
   *  number that is also a whole number of steps, and never past the schema's
   *  limits. Then widened, if need be and within those limits, to show every
   *  value in `also` -- the current value and a knob's mark -- so a gun tuned
   *  outside its class's habits is not pinned to the end of its own slider.
   *
   *  Without a band the answer is the schema range, exactly as before: no
   *  widening either, or a launcher's 999999 sentinel stretches its range
   *  slider to a million. */
  function controlRange(spec, ...also) {
    return rangeAround(Number(spec.min), Number(spec.max), Number(spec.step) || 0,
                       bandFor(S.weapon && S.weapon.category, spec.name), also);
  }

  /** controlRange's arithmetic on bare numbers, so a field shown in a unit of
   *  its own (ctlRange) can size its control from the band in that unit: a
   *  rate is 60 over a time, and a range padded in seconds then turned into
   *  rpm put every stock rifle in the slider's first quarter. */
  function rangeAround(smin, smax, step, band, also) {
    const pad = band ? Math.max(0.5 * (band.max - band.min),
                                0.5 * Math.max(Math.abs(band.min), Math.abs(band.max))) : 0;
    if (!band || pad <= 0 || band.min < smin || band.max > smax) return { lo: smin, hi: smax };
    let a = band.min - pad, b = band.max + pad;
    if (band.min >= 0) a = Math.max(0, a);
    if (band.max <= 0) b = Math.min(0, b);
    const u = Math.max(niceUnit((b - a) / 10), step);
    let lo = Math.max(smin, Math.floor(a / u + 1e-9) * u);
    let hi = Math.min(smax, Math.ceil(b / u - 1e-9) * u);
    for (const v of also) {
      const n = Number(v);
      if (v === null || v === undefined || v === '' || !isFinite(n)) continue;
      if (n < lo) lo = Math.max(smin, step ? Math.floor(n / step + 1e-9) * step : n);
      if (n > hi) hi = Math.min(smax, step ? Math.ceil(n / step - 1e-9) * step : n);
    }
    // Unit arithmetic leaves 0.18000000000000002 behind; bounds are labels too.
    const tidy = (x) => Number(x.toPrecision(12));
    return { lo: tidy(lo), hi: tidy(hi) };
  }

  /* ── front panel (Field Unit only) ─────────────────────────────
     The six numbers people reach for first, as knobs above the drawers. They
     are a second way into the same fields, not a copy of them: a turn commits
     through commit() exactly as the row's box does, and updateStatRows()
     repaints both from S.composed, so the two cannot disagree. Built only in
     the Field Unit look; the classic pane is exactly what it was. */

  const isFieldUnit = () => document.documentElement.dataset.theme === 'fieldunit';
  const isAcid = () => document.documentElement.dataset.theme === 'acid';
  const isOrdnance = () => document.documentElement.dataset.theme === 'ordnance';
  /** The looks that put an instrument on every row: a lamp and a fader. */
  const hasInstruments = () => isFieldUnit() || isAcid() || isOrdnance();

  //: One game unit is one inch (codlab/ballistics/units.py).
  const metres = (u) => (Number(u) / 39.3700787).toFixed(1) + ' m';

  /** Seconds from one round to the next, as damage.py's cycle_time has it:
   *  the rechamber is only charged on a bolt action (NOTES section 2). */
  function cycleTime(st) {
    const ft = Number(st.fireTime) || 0;
    return st.boltAction ? ft + (Number(st.rechamberTime) || 0) : ft;
  }
  const rpmOf = (st) => { const c = cycleTime(st); return c > 0 ? Math.round(60 / c) : 0; };

  /* ── fields shown in a unit of their own ───────────────────────
     fireTime is seconds per shot and people think in rounds a minute, so its
     row and knob show and take RPM. Only those two
     controls see the view: commit() is handed seconds, and the charts, the
     provenance chips, the Changes list and the export never know. */

  /** Rounds a minute for a fireTime, over the whole cycle (cycleTime: a bolt
   *  action's rechamber counts, NOTES section 2). */
  const rateOf = (secs, st) => {
    const c = cycleTime(Object.assign({}, st, { fireTime: secs }));
    return c > 0 ? 60 / c : 0;
  };

  /* Held two at a time, MW3 does not read fireTime at all. Each hand cycles
     on fireTimeAkimbo times the attachments' fire-timer scale, cut down to a
     whole millisecond, and a bolt action then waits its one-handed rechamber
     (NOTES, "Akimbo cadence"). The server restates a dual-wielded variant's
     fireTime that way (S.composed.dual), so the Fire rate row is already one
     hand's real rate; these put the same rule on the fireTimeAkimbo row and
     turn a rate asked for back into the field the game reads. */
  const DUAL_TOKEN = 'akimbo';

  /** The fire-timer scale the open gun's Akimbo carries, as the game holds
   *  it (a 32-bit float); 1 when it has none. */
  function dualScale() {
    const d = S.weapon && S.weapon.deltas[DUAL_TOKEN];
    const c = d && d.changes.fireTime;
    return c && c.op === 'mul' && typeof c.value === 'number' ? Math.fround(c.value) : 1;
  }

  /** One hand's fire time in ms for a fireTimeAkimbo of `ms`. */
  const handMs = (ms, k) => Math.trunc(ms * k);

  /** The fireTimeAkimbo, in whole ms, whose one-hand fire time lands nearest
   *  `want` ms. Not every time can be reached: at x1.25, 74 ms falls between
   *  59 ms (73) and 60 ms (75). */
  function akimboMsFor(want, k) {
    let best = Math.max(1, Math.ceil(want / k));
    for (const m of [best - 1, best + 1]) {
      if (m > 0 && Math.abs(handMs(m, k) - want) < Math.abs(handMs(best, k) - want)) best = m;
    }
    return best;
  }

  /** What a dual-wielded gun's Fire rate row is made of, in one line. */
  function dualSub(st, dual) {
    const bolt = st.boltAction ? ` + ${fmt(st.rechamberTime)} s bolt` : '';
    return `one hand: ${dual.fireTimeField} ${dual.baseMs} ms x ${fmt(dual.scale)} = `
      + `${dual.perHandMs} ms${bolt} · both hands ${2 * rpmOf(st)} rpm`;
  }

  /** One hand's whole cycle, in seconds, for a fireTimeAkimbo of `secs`. */
  function handCycle(secs, st) {
    const bolt = st.boltAction ? Number(st.rechamberTimeOneHandedAkimbo) || 0 : 0;
    return handMs(Math.round(secs * 1000), dualScale()) / 1000 + bolt;
  }

  const VIEWS = {
    fireTimeAkimbo: {
      label: 'Akimbo fire rate', units: 'rpm per hand', step: 1,
      show: (secs, st) => { const c = handCycle(secs, st); return c > 0 ? 60 / c : 0; },
      text: (x) => String(Math.round(Number(x))),
      // As fireTime below, through the akimbo rule: the nearest whole
      // millisecond of fireTimeAkimbo, and one more toward the rate asked for
      // when that is where the gun already is.
      parse: (rpm, st, spec) => {
        const k = dualScale();
        const bolt = st.boltAction ? Number(st.rechamberTimeOneHandedAkimbo) || 0 : 0;
        const cur = Math.round((Number(st.fireTimeAkimbo) || 0) * 1000);
        let ms = akimboMsFor(Math.round((60 / rpm - bolt) * 1000), k);
        const now = 60 / (handMs(cur, k) / 1000 + bolt);
        if (ms === cur && Math.abs(rpm - now) >= 0.5) ms += rpm > now ? -1 : 1;
        // The schema gives this field no bounds; a millisecond is the floor.
        const kept = Math.max(1, ms);
        return { value: kept / 1000, clamped: kept !== ms };
      },
    },
    fireTime: {
      label: 'Fire rate', units: 'rpm', step: 1,
      show: rateOf,
      text: (x) => String(Math.round(Number(x))),
      // A rate back to seconds, in whole milliseconds: the game holds no finer,
      // and the linker truncates what it is given (OAT ConvertMilliseconds,
      // unsigned(strtof(text) * 1000.0f)), so 700 rpm written raw would ship
      // as 85 ms, 706 rpm. The nearest millisecond; and when that is where the
      // gun already is, one millisecond toward the rate asked for, or an arrow
      // key's single rpm would snap straight back every time. `clamped` says
      // the schema's bounds stopped it short.
      parse: (rpm, st, spec) => {
        const bolt = st.boltAction ? Number(st.rechamberTime) || 0 : 0;
        const cur = Math.round((Number(st.fireTime) || 0) * 1000);
        let ms = Math.round((60 / rpm - bolt) * 1000);
        const now = rateOf(cur / 1000, st);
        if (ms === cur && Math.abs(rpm - now) >= 0.5) ms += rpm > now ? -1 : 1;
        const lo = Math.round(Number(spec.min) * 1000), hi = Math.round(Number(spec.max) * 1000);
        const kept = Math.min(hi, Math.max(lo, ms));
        return { value: kept / 1000, clamped: kept !== ms };
      },
    },
  };
  const viewOf = (spec) => VIEWS[spec.name] || null;

  /** A field's value as its row and knob show it; `st` is whose it is. */
  function toCtl(spec, v, st) {
    const w = viewOf(spec);
    if (!w || v === null || v === undefined || v === '' || !isFinite(Number(v))) return v;
    return w.show(Number(v), st || S.composed.stats);
  }

  /** What a control says, back in the field's own units. */
  function fromCtl(spec, x) {
    const w = viewOf(spec);
    return w ? w.parse(Number(x), S.composed.stats, spec).value : x;
  }

  /** A control value as text: the view's rounding, else fmt. */
  const ctlText = (spec, x) => (viewOf(spec) ? viewOf(spec).text(x) : fmt(x));

  /** controlRange in the control's units, `also` in the field's. For a view,
   *  the class band, the schema's bounds and `also` are turned into its units
   *  first and the range is padded there, so the stock band sits in the middle
   *  of the track rather than squeezed against one end. */
  function ctlRange(spec, ...also) {
    const w = viewOf(spec);
    if (!w) return controlRange(spec, ...also);
    const st = S.composed.stats;
    const pair = (x, y) => { const a = w.show(x, st), b = w.show(y, st); return [Math.min(a, b), Math.max(a, b)]; };
    const [smin, smax] = pair(Number(spec.max), Number(spec.min));
    const raw = bandFor(S.weapon && S.weapon.category, spec.name);
    let band = null;
    if (raw) { const [a, b] = pair(raw.min, raw.max); band = { n: raw.n, min: a, max: b }; }
    const rg = rangeAround(smin, smax, w.step, band, also.map((x) => toCtl(spec, x)));
    return { lo: Math.floor(rg.lo), hi: Math.ceil(rg.hi) };
  }

  /** knobRef in the control's units, worked out with the stats the reference
   *  belongs to: a bolt action's stock rate counts its stock rechamber. */
  function ctlRef(spec) {
    const r = knobRef(spec.name);
    const w = viewOf(spec);
    if (!w || r.value === null || r.value === undefined) return r;
    const st = r.label === 'Bare' ? S.weapon.master : (S.stockVals[S.weapon.name] || S.composed.stats);
    return { value: w.show(Number(r.value), st), label: r.label };
  }

  /** commit() from a control: through the view when the field has one, with a
   *  word when the bounds stopped the rate short of what was asked. */
  async function commitCtl(spec, editing, x) {
    if (STANCE_LEADS[spec.name]) return commitStances(spec, editing, x);
    const w = viewOf(spec);
    if (!w) return commit(spec, editing, x);
    const n = Number(x);
    if (!(n > 0)) { toast(`${w.label}: ${x} is not a rate`, 'bad'); return; }
    const p = w.parse(n, S.composed.stats, spec);
    if (p.clamped) {
      toast(`${w.label}: ${w.text(n)} ${w.units} is out of reach here; ${spec.name} stops at `
        + `${fmt(p.value)} ${spec.units}, ${w.text(w.show(p.value, S.composed.stats))} ${w.units}`);
    }
    return commit(spec, editing, p.value);
  }

  // Twelve knobs in four groups. moveSpeedScale is not one of them: every
  // stock weapon ships it at 1.0, so a knob for it would only ever sit at 1.
  const PANEL_GROUPS = [
    { title: 'Damage', knobs: [
      { field: 'damage', short: 'Damage', sub: () => 'per bullet' },
      { field: 'minDamage', short: 'Min damage', sub: () => 'at long range' },
      { field: 'maxDamageRange', short: 'Max range', sub: (st) => metres(st.maxDamageRange) },
      { field: 'minDamageRange', short: 'Min range', sub: (st) => metres(st.minDamageRange) }] },
    { title: 'Rate & ammo', knobs: [
      { field: 'fireTime', short: 'Fire rate',
        sub: (st) => (S.composed.dual && st === S.composed.stats ? 'per hand, ' : '')
          + fmt(st.fireTime) + ' s' + (st.boltAction ? ' + bolt' : '') },
      { field: 'clipSize', short: 'Mag size', sub: () => 'rounds' },
      { field: 'reloadTime', short: 'Reload', sub: (st) => 'empty ' + fmt(st.reloadEmptyTime) + ' s' }] },
    { title: 'Handling', knobs: [
      { field: 'adsTransInTime', short: 'ADS in', sub: (st) => 'out ' + fmt(st.adsTransOutTime) + ' s' },
      { field: 'sprintOutTime', short: 'Sprint out', sub: () => 'seconds' }] },
    { title: 'Accuracy', knobs: [
      // Under a standing knob, the two stances it moves (showKnob previews
      // them through stanceWrites while the knob turns): a line each, or one
      // word when all three already agree.
      { field: 'hipSpreadStandMin', short: 'Hip rest',
        sub: (st) => stanceSub(st, 'hipSpreadStandMin', 'hipSpreadDuckedMin', 'hipSpreadProneMin') },
      { field: 'hipSpreadMax', short: 'Hip cap',
        sub: (st) => stanceSub(st, 'hipSpreadMax', 'hipSpreadDuckedMax', 'hipSpreadProneMax') },
      { field: 'adsViewKickPitchMax', short: 'ADS kick', sub: (st) => 'min ' + fmt(st.adsViewKickPitchMin) }] },
  ];
  const PANEL_KNOBS = PANEL_GROUPS.flatMap((g) => g.knobs);
  /** The quick-access fields. They are always in their drawer as well, All
   *  fields or not, so tuning spread does not mean
   *  scrolling between the top of the sheet and the Spread drawer. */
  const PANEL_FIELDS = new Set(PANEL_KNOBS.map((k) => k.field));

  /** Hip spread stance by stance, rest then cap. They open their drawer as
   *  these pairs and are shown or left out a pair at a time,
   *  so Acid's two-a-line sheet puts every rest on the left and
   *  every cap on the right of the same line. The standing cap is hipSpreadMax
   *  in both games' schemas. */
  const STANCE_PAIRS = [
    ['hipSpreadStandMin', 'hipSpreadMax'],
    ['hipSpreadDuckedMin', 'hipSpreadDuckedMax'],
    ['hipSpreadProneMin', 'hipSpreadProneMax'],
  ];

  /** What else a standing hip spread edit moves, from the
   *  knob, the drawer's row or Acid's copy of it alike. Scale: crouch and
   *  prone by the same factor, so a gun keeps its own stance steps. Match:
   *  both set to it, and the crouch and prone recovery multipliers to 1, so
   *  the stances are the same in everything the Lab models (spread.py reads
   *  those two as how much faster the cone recovers crouched and prone; that
   *  reading has not been checked in the binary). A crouch or prone row still
   *  edits itself alone. */
  const STANCE_LEADS = {
    hipSpreadStandMin: ['hipSpreadDuckedMin', 'hipSpreadProneMin'],
    hipSpreadMax: ['hipSpreadDuckedMax', 'hipSpreadProneMax'],
  };
  const STANCE_DECAY = ['hipSpreadDuckedDecay', 'hipSpreadProneDecay'];

  /** Every field a standing edit to `value` writes, as {field: value}, the
   *  edit itself included; `st` is the stats it starts from. */
  function stanceWrites(field, value, st) {
    const out = { [field]: value };
    const follow = STANCE_LEADS[field];
    if (!follow) return out;
    const v = Number(value), s0 = Number(st[field]);
    const tidy = (x) => Number(Math.max(0, x).toFixed(4));
    for (const f of follow) {
      if (!(f in st)) continue;
      const cur = Number(st[f]);
      // Scaling from a standing 0 has no factor; the step moves instead.
      out[f] = S.matchStances ? v : tidy(s0 > 0 ? cur * v / s0 : cur + v - s0);
    }
    if (S.matchStances) for (const f of STANCE_DECAY) if (f in st) out[f] = 1;
    return out;
  }

  /** A standing edit and whatever follows it, written together and redrawn
   *  once. A field already at its new value is not written, so Match on a
   *  gun that already matches writes the one field. */
  async function commitStances(spec, editing, raw) {
    const v = parseFloat(raw);
    if (!isFinite(v)) { toast(`${spec.name}: ${raw} is not a number`, 'bad'); return; }
    if (refusesShared(spec, editing)) return;
    const bySpec = new Map(S.schema.fields.map((f) => [f.name, f]));
    let wrote = false;
    for (const [f, x] of Object.entries(stanceWrites(spec.name, v, S.composed.stats))) {
      if (f !== spec.name && near(Number(x), Number(S.composed.stats[f]))) continue;
      if (bySpec.has(f) && await writeField(bySpec.get(f), editing, x)) wrote = true;
    }
    if (wrote) await afterEdit();
  }

  const stanceWord = () => (S.matchStances ? 'crouch and prone match standing'
    : 'crouch and prone scale with standing');

  /** A standing knob's sub-line: crouch and prone on a line each, or "all
   *  stances" when the three agree. Two lines on purpose, with the group's
   *  sub-lines held to that height in fieldunit.css, so the knobs' stock
   *  marks stay level instead of one wrapping lower than its neighbours. */
  function stanceSub(st, stand, crouch, prone) {
    const [s, c, p] = [st[stand], st[crouch], st[prone]].map(Number);
    return near(s, c) && near(s, p) ? 'all stances' : `crouch ${fmt(c)}\nprone ${fmt(p)}`;
  }

  /** The switch between the two, wherever the standing values are edited:
   *  the Spread drawer, Field Unit's Accuracy knobs, Acid's Accuracy block.
   *  Every copy shows the one setting; S.matchStances starts from the
   *  Settings default and a flip here lasts the session. */
  function stanceSwitch() {
    const lab = el('label', 'check stance-switch');
    const box = el('input');
    box.type = 'checkbox';
    box.checked = S.matchStances;
    box.onchange = () => setMatchStances(box.checked);
    const note = el('span', 'stance-switch-note', stanceWord());
    lab.append(box, document.createTextNode('Match stances'), note);
    lab.title = 'On: standing, crouched and prone hip spread stay equal. '
      + 'Off: each stance keeps its own scaling. Change the default in Settings.';
    if (S._stats) S._stats.stanceSwitches.push({ box, note });
    return lab;
  }

  function setMatchStances(on) {
    S.matchStances = !!on;
    for (const s of (S._stats && S._stats.stanceSwitches) || []) {
      s.box.checked = S.matchStances;
      s.note.textContent = stanceWord();
    }
    paintKnobs();
  }

  /** A drawer's fields in the order they are shown, with its pairs first. */
  function orderFields(fields) {
    const byName = new Map(fields.map((f) => [f.name, f]));
    const first = STANCE_PAIRS.flat().filter((n) => byName.has(n)).map((n) => byName.get(n));
    if (!first.length) return fields;
    const taken = new Set(first);
    return first.concat(fields.filter((f) => !taken.has(f)));
  }

  /** Which of a drawer's fields are shown: all of them with All fields on;
   *  else not the ones isCommon or isIdleAkimbo leave out, but always the
   *  quick-access ones, and a stance pair whole if either half is shown. */
  function visibleFields(all) {
    if (S.allFields) return all;
    const keep = new Set(all.filter((f) => PANEL_FIELDS.has(f.name)
      || (!isCommon(f) && !isIdleAkimbo(f))).map((f) => f.name));
    for (const pair of STANCE_PAIRS) {
      if (pair.some((n) => keep.has(n))) pair.forEach((n) => keep.add(n));
    }
    return all.filter((f) => keep.has(f.name));
  }

  /** What the knob in hand does, as someone would write it on tape stuck to
   *  the panel. Arithmetic on the live numbers only: nothing here claims more
   *  about the game than the charts below it do. */
  const KNOB_NOTES = {
    damage: (st) => `Damage = what one bullet does out to ${fmt(st.maxDamageRange)} u `
      + `(${metres(st.maxDamageRange)}). That is ${Math.ceil(100 / Math.max(1, st.damage))} `
      + 'hits on 100 HP, before hit-location multipliers.',
    minDamage: (st) => `Min damage = what a bullet does past ${fmt(st.minDamageRange)} u `
      + `(${metres(st.minDamageRange)}). Between the two ranges it falls from `
      + `${fmt(st.damage)} to this.`,
    maxDamageRange: (st) => 'Max dmg range = full damage out to here, then it falls off to '
      + `${fmt(st.minDamage)} by ${fmt(st.minDamageRange)} u (${metres(st.minDamageRange)}).`,
    minDamageRange: (st) => 'Min dmg range = where the falloff ends. Past '
      + `${fmt(st.minDamageRange)} u (${metres(st.minDamageRange)}) every bullet does `
      + `${fmt(st.minDamage)}.`,
    fireTime: (st) => `Fire rate = rounds a minute: ${rpmOf(st)} rpm is ${fmt(st.fireTime)} s `
      + 'between shots' + (st.boltAction ? `, plus ${fmt(st.rechamberTime)} s to work the bolt.` : '.')
      + ' The game keeps fire time in whole milliseconds, so the rate moves in steps.',
    clipSize: (st) => `Mag size = rounds before a reload. ${fmt(st.clipSize)} rounds at `
      + `${rpmOf(st)} rpm empty in ${(Math.max(0, st.clipSize - 1) * cycleTime(st)).toFixed(1)} s `
      + 'at the quickest.',
    reloadTime: (st) => `Reload = ${fmt(st.reloadTime)} s with rounds still in the mag; `
      + `from empty it is ${fmt(st.reloadEmptyTime)} s.`,
    adsTransInTime: (st) => `ADS in = ${fmt(st.adsTransInTime)} s to get the sights up; `
      + `coming back out takes ${fmt(st.adsTransOutTime)} s.`,
    sprintOutTime: (st) => `Sprint out = ${fmt(st.sprintOutTime)} s to come out of a sprint.`,
    // spread.py: the cone is min + (max - min) * scale, and firing raises the scale.
    hipSpreadStandMin: (st) => `Hip rest = the standing hipfire cone before a shot, `
      + `${fmt(st.hipSpreadStandMin)}°. Firing grows it toward the cap, ${fmt(st.hipSpreadMax)}°. `
      + `Turning it, ${stanceWord()}.`,
    hipSpreadMax: (st) => `Hip cap = the widest the standing hipfire cone gets, `
      + `${fmt(st.hipSpreadMax)}°, from ${fmt(st.hipSpreadStandMin)}° at rest. `
      + `Turning it, ${stanceWord()}.`,
    // recoil.py: each shot's kick is a random point between min and max.
    adsViewKickPitchMax: (st) => 'ADS kick = each aimed shot kicks the view up by a random amount '
      + `between ${fmt(st.adsViewKickPitchMin)} and ${fmt(st.adsViewKickPitchMax)}.`,
  };

  const SVGNS = 'http://www.w3.org/2000/svg';
  const svgEl = (tag, attrs) => {
    const n = document.createElementNS(SVGNS, tag);
    for (const k in attrs) n.setAttribute(k, attrs[k]);
    return n;
  };

  // A 96px dial: the value sweeps 270 degrees, 0 at twelve o'clock.
  const KNOB = { c: 48, sweep: 135, track: 39 };
  const knobPt = (a, r) => {
    const t = a * Math.PI / 180;
    return [(KNOB.c + r * Math.sin(t)).toFixed(2), (KNOB.c - r * Math.cos(t)).toFixed(2)];
  };
  const knobLine = (a, r0, r1) => {
    const [x0, y0] = knobPt(a, r0), [x1, y1] = knobPt(a, r1);
    return `M${x0} ${y0}L${x1} ${y1}`;
  };
  const knobArc = (a0, a1, r) => {
    if (Math.abs(a1 - a0) < 0.05) return '';
    const [x0, y0] = knobPt(a0, r), [x1, y1] = knobPt(a1, r);
    return `M${x0} ${y0}A${r} ${r} 0 ${Math.abs(a1 - a0) > 180 ? 1 : 0} ${a1 > a0 ? 1 : 0} ${x1} ${y1}`;
  };
  // `rg` is controlRange()'s answer: the knob sweeps that, not the schema range.
  const knobAngle = (rg, v) => {
    const span = rg.hi - rg.lo;
    const f = span > 0 ? Math.min(1, Math.max(0, (Number(v) - rg.lo) / span)) : 0;
    return -KNOB.sweep + 2 * KNOB.sweep * f;
  };
  const knobStep = (spec, rg) => (viewOf(spec) ? viewOf(spec).step
    : spec.step || (spec.type === 'int' ? 1 : (rg.hi - rg.lo) / 200));

  /** The parts of a dial that never move, drawn once. */
  function knobFace(svg) {
    let ticks = '';
    for (let i = 0; i <= 20; i++) {
      const a = -KNOB.sweep + 2 * KNOB.sweep * i / 20;
      ticks += knobLine(a, i % 5 ? 44 : 42.5, 47);
    }
    svg.append(
      svgEl('path', { class: 'knob-ticks', d: ticks }),
      svgEl('path', { class: 'knob-track', d: knobArc(-KNOB.sweep, KNOB.sweep, KNOB.track) }));
  }
  function knobBody(svg) {
    let knurl = '';
    for (let i = 0; i < 36; i++) knurl += knobLine(i * 10, 27, 31);
    svg.append(
      svgEl('circle', { class: 'knob-body', cx: 48, cy: 48, r: 31 }),
      svgEl('path', { class: 'knob-knurl', d: knurl }),
      svgEl('circle', { class: 'knob-cap', cx: 48, cy: 48, r: 22 }),
      svgEl('path', { class: 'knob-gloss', d: 'M34.5 40 A15 15 0 0 1 55.5 33.5' }));
  }

  /** What a knob's arc is measured from. With nothing layered on, the stock
   *  game's own value. With attachments or a proficiency on, the bare weapon
   *  in this mod -- the base the rows' origin chips start from -- so the arc
   *  shows what the layers do instead of blending them into the mod's own
   *  change. */
  function knobRef(field) {
    if (S.attachments.length || S.profs.length) {
      const v = S.weapon.master[field];
      return { value: v === undefined ? null : v, label: 'Bare' };
    }
    const stock = S.stockVals[S.weapon.name];
    if (stock === undefined) return { value: null, label: 'Stock ...' };
    if (stock === false) return { value: null, label: 'Stock unknown' };
    if (stock === null) return { value: null, label: 'New in this mod' };
    const v = stock[field];
    return v === undefined || v === null ? { value: null, label: 'Not in stock' }
                                         : { value: v, label: 'Stock' };
  }

  // The fetch in flight per weapon, so a caller that needs the values before
  // it builds (selectWeapon, for isCommon) can wait on one already started.
  const stockPending = new Map();
  function ensureStock(name) {
    if (S.stockVals[name] !== undefined) return Promise.resolve();
    if (stockPending.has(name)) return stockPending.get(name);
    // Every field, not just the knobs': each fader carries a stock tick too.
    const pending = api('/session/stock/' + encodeURIComponent(name))
      .then((r) => { S.stockVals[name] = r.stock; })
      // A server from before the endpoint: no stock mark, the knobs still turn.
      .catch(() => { S.stockVals[name] = false; })
      .finally(() => {
        stockPending.delete(name);
        if (S.weapon && S.weapon.name === name) {
          paintKnobs();
          paintFaders();
          if (mv.kind === 'hero') paintHeroText();
        }
      });
    stockPending.set(name, pending);
    return pending;
  }

  // The front panel's shut state lives in the same set as the drawers', under
  // a key no schema group can have.
  const FRONT_KEY = '@front-panel';

  function frontPanel(editing) {
    // A drawer like the stat groups, so its 300px can be put away and stays
    // put away through every rebuild an edit causes. Shut, its heading still
    // says how many of the headline stats have moved.
    const wrap = el('details', 'front-panel');
    wrap.open = !S.shutGroups.has(FRONT_KEY);
    wrap.addEventListener('toggle', () => {
      wrap.open ? S.shutGroups.delete(FRONT_KEY) : S.shutGroups.add(FRONT_KEY);
    });
    const sum = el('summary');
    const moved = el('span', 'front-panel-count');
    sum.append(el('span', '', 'Front panel'), moved);
    S._stats.frontCount = moved;
    const body = el('div', 'front-body');
    const bank = el('div', 'knob-bank');
    const bySpec = new Map(S.schema.fields.map((f) => [f.name, f]));
    for (const g of PANEL_GROUPS) {
      const box = el('fieldset', 'knob-group');
      box.append(el('legend', '', g.title));
      for (const k of g.knobs) {
        const spec = bySpec.get(k.field);
        if (!spec || !(k.field in S.composed.stats)) continue;
        if (spec.min === null || spec.min === undefined || spec.max === null || spec.max === undefined) continue;
        box.append(knob(k, spec, editing));
      }
      // The stance switch under the knobs that drive it, on a line of its own.
      if (box.children.length > 1 && g.knobs.some((k) => STANCE_LEADS[k.field])) {
        box.classList.add('has-switch');
        box.append(stanceSwitch());
      }
      if (box.children.length > 1) bank.append(box);
    }
    // What a knob does is its hover help now (showKnob), and the changes
    // receipt is folded beside the gun's name: the row they filled under the
    // knobs is gone.
    S._stats.ledger = headerReceipt();
    // The model scope shares the knobs' row. This panel is rebuilt by every
    // edit and the scope is not: it is moved in, so an edit neither restarts
    // the drawing nor clears its glow.
    const row = el('div', 'front-row');
    row.append(bank);
    if (mv.kind === 'scope' && mv.root) row.append(mv.root);
    body.append(row);
    wrap.append(sum, body);
    ensureStock(S.weapon.name);
    paintKnobs();
    paintLedger();
    return wrap;
  }

  /* The changes receipt, folded into a stub beside the gun's name. Under the
     knobs it took a whole row of the panel; here it is one line until it is
     clicked, and unfolds as the same printout. Built once and kept: the stats
     pane is rebuilt on every edit, the header is not. */
  let receipt = null;
  function headerReceipt() {
    if (receipt && receipt.root.isConnected) {
      receipt.root.hidden = false;
      return receipt;
    }
    const root = el('div', 'fu-receipt');
    const stub = el('button', 'fu-receipt-stub');
    stub.type = 'button';
    stub.setAttribute('aria-expanded', 'false');
    const lamp = el('span', 'fu-lamp');
    const count = el('span', 'fu-receipt-count');
    stub.append(lamp, count, el('span', 'fu-receipt-caret', '▾'));
    const paper = el('div', 'fu-ledger fu-receipt-paper');
    paper.hidden = true;
    const head = el('div', 'fu-ledger-head');
    const list = el('div', 'fu-ledger-list');
    paper.append(head, list);
    root.append(stub, paper);
    const fold = (open) => {
      paper.hidden = !open;
      stub.setAttribute('aria-expanded', String(open));
      root.classList.toggle('is-open', open);
    };
    stub.onclick = () => fold(paper.hidden);
    document.addEventListener('mousedown', (e) => {
      if (!paper.hidden && !root.contains(e.target)) fold(false);
    });
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && !paper.hidden) fold(false);
    });
    $('#weaponTitle').after(root);
    receipt = { root, head, list, count, lamp };
    return receipt;
  }

  /* The receipt's contents: this gun's edits since the saved version the
     session started from, as the Changes view counts them (scope "session"),
     newest state of each field. Refreshed with the unsaved count, which every
     committed edit refreshes. */
  let ledgerSeq = 0;
  async function paintLedger() {
    const L = S._stats && S._stats.ledger;
    if (!L || !S.weapon) return;
    const seq = ++ledgerSeq;
    const base = S.changeCounts.baseVersion;
    const say = (head, rows, n) => {
      L.head.textContent = '';
      L.head.append(el('span', '', head[0]), el('span', '', head[1] || ''));
      L.list.textContent = '';
      for (const r of rows) L.list.append(r);
      L.count.textContent = n === null ? 'unsaved' : n ? `${n} unsaved` : 'no unsaved changes';
      L.lamp.className = 'fu-lamp' + (n ? ' is-warn' : '');
    };
    if (S.noScopes || base === null || base === undefined) {
      say(['UNSAVED'], [el('div', 'fu-ledger-empty',
        'Nothing to count from: this mod has no saved version yet.')], null);
      return;
    }
    let r;
    try {
      r = await api('/session/diff?scope=session&weapon=' + encodeURIComponent(S.weapon.name));
    } catch (e) {
      return;       // the unsaved pill still carries the count
    }
    if (seq !== ledgerSeq || !S._stats || S._stats.ledger !== L) return;
    const w = r.weapons && r.weapons[S.weapon.name];
    const changes = w ? w.changes : [];
    S._stats.unsaved = changes;
    paintRowLamps();
    paintKnobs();
    const others = Math.max(0, (S.changeCounts.session || 0) - changes.length);
    const rows = changes.slice(0, 8).map((c) => {
      const where = c.kind === 'delta' ? ' · ' + attLabel(c.attachment)
        : c.kind === 'override' ? ' · pinned' : c.kind === 'bot' ? ' · bots' : '';
      const row = el('div', 'fu-ledger-row');
      const name = el('span', '', c.field + where);
      name.title = c.field + where;
      row.append(name, el('span', '', showValue(c, c.from) + ' → ' + showValue(c, c.to)));
      return row;
    });
    if (changes.length > 8) rows.push(el('div', 'fu-ledger-more', `+ ${changes.length - 8} more in Changes`));
    if (!changes.length) {
      rows.push(el('div', 'fu-ledger-empty', 'Nothing on this gun since the last save. Turn a knob and it prints here.'));
    }
    say([`UNSAVED SINCE v${base}`, changes.length + (others ? ` · ${others} elsewhere` : '')], rows,
      changes.length);
  }

  /* ── status bar (Field Unit only) ──────────────────────────────
     A 98 window's bottom strip: which mod and version is open, how far it is
     from stock and from its last save, where "stock" is being read from, what
     is installed, and the last thing the app said. Built from state the page
     already holds, so it costs no request of its own. */
  /* ── switches (Field Unit only) ───────────────────────────────── */

  /** A bat toggle as the concept draws it -- a plate, a collar and a lever,
   *  up or down -- in the concept's own 44x64 box, scaled to w x h. */
  function batSvg(up, w, h) {
    const svg = svgEl('svg', { width: w, height: h, viewBox: '0 0 44 64', 'aria-hidden': 'true', class: 'bat-svg' });
    svg.append(svgEl('circle', { cx: 22, cy: 32, r: 13, class: 'bat-plate' }),
               svgEl('circle', { cx: 22, cy: 32, r: 7, class: 'bat-collar' }));
    const lever = svgEl('g', { transform: `rotate(${up ? -14 : 194} 22 32)` });
    lever.append(svgEl('path', { d: 'M19.5 32 L20.6 10 L23.4 10 L24.5 32 Z', class: 'bat-lever' }),
                 svgEl('circle', { cx: 22, cy: 9, r: 5, class: 'bat-tip' }));
    svg.append(lever);
    return svg;
  }

  /** Edit or compare -- the two normal states of a click on the weapon list,
   *  which is what the concept gives a bat toggle for: up edits, down
   *  compares. It presses the real mode buttons, whose handlers do the work,
   *  and those buttons stay in the page for classic. */
  function paintModeBat() {
    let bat = document.getElementById('fuModeBat');
    if (!isFieldUnit()) {
      if (bat) bat.remove();
      return;
    }
    const on = S.compareMode;
    if (!bat) {
      bat = el('button', 'fu-bat');
      bat.id = 'fuModeBat';
      bat.type = 'button';
      bat.setAttribute('role', 'switch');
      bat.setAttribute('aria-label', 'Compare mode');
      bat.onclick = () => (S.compareMode ? $('#btnModeEdit') : $('#btnModeCompare')).click();
      $('#sidebar .mode-row').prepend(bat);
    }
    bat.textContent = '';
    const legend = el('span', 'fu-bat-legend');
    legend.append(el('span', on ? '' : 'is-on', 'Edit'), el('span', on ? 'is-on' : '', 'Compare'));
    bat.append(batSvg(!on, 22, 32), legend);
    bat.setAttribute('aria-checked', String(on));
  }

  /** The concept's guarded switch, for what cannot be undone quietly.
   *
   *  It drives a real checkbox the caller already wired: lifting the cover
   *  does nothing yet, flipping the switch under it arms (checks the box and
   *  fires its change), and closing the cover throws it back to safe (unchecks
   *  it). Every gate that listened to the checkbox keeps working unchanged.
   *  The checkbox is not moved or hidden here; the caller decides, because a
   *  static dialog's checkbox has to still be there for classic. */
  function guardSwitch(checkbox, sentence, legend) {
    const root = el('fieldset', 'fu-guard');
    root.append(el('legend', '', legend));
    const btn = el('button', 'fu-guard-switch');
    btn.type = 'button';
    const svg = svgEl('svg', { width: 96, height: 80, viewBox: '0 0 120 100', 'aria-hidden': 'true' });
    svg.append(svgEl('rect', { x: 6, y: 14, width: 108, height: 82, class: 'fu-guard-plate' }));
    for (const [cx, cy] of [[14, 22], [106, 22], [14, 88], [106, 88]]) {
      svg.append(svgEl('circle', { cx, cy, r: 3, class: 'fu-guard-rivet' }));
    }
    const arm = svgEl('text', { x: 34, y: 40, class: 'fu-guard-word' });
    arm.textContent = 'ARM';
    const safe = svgEl('text', { x: 34, y: 90, class: 'fu-guard-word' });
    safe.textContent = 'SAFE';
    svg.append(arm, safe,
      svgEl('circle', { cx: 60, cy: 62, r: 11, class: 'fu-guard-collar' }),
      svgEl('circle', { cx: 60, cy: 62, r: 5, class: 'fu-guard-hub' }));
    const lever = svgEl('g', {});
    lever.append(svgEl('path', { d: 'M57.5 62 L58.5 40 L61.5 40 L62.5 62 Z', class: 'bat-lever' }),
                 svgEl('circle', { cx: 60, cy: 39, r: 5.5, class: 'bat-tip' }));
    const cover = svgEl('g', {});
    cover.append(svgEl('rect', { x: 26, y: 25, width: 68, height: 66, class: 'fu-guard-cover' }),
                 svgEl('line', { x1: 30, y1: 29, x2: 90, y2: 29, class: 'fu-guard-shine' }));
    svg.append(lever, svgEl('rect', { x: 24, y: 18, width: 72, height: 7, class: 'fu-guard-hinge' }), cover);
    btn.append(svg);

    const text = el('div', 'fu-guard-text');
    const step = el('span', 'fu-guard-step');
    text.append(el('p', 'fu-guard-sentence', sentence), step);
    const state = el('div', 'fu-guard-state');
    const word = el('span', 'fu-guard-stateword');
    state.append(el('span', 'fu-guard-lamp'), word);
    root.append(btn, text, state);

    let open = false;
    const set = (v) => {
      if (checkbox.checked === v) return;
      checkbox.checked = v;
      checkbox.dispatchEvent(new Event('change', { bubbles: true }));
    };
    // As CSS transforms rather than attributes, so they can move (fieldunit.css).
    lever.classList.add('fu-guard-lever');
    cover.classList.add('fu-guard-lid');
    const paint = () => {
      const armed = checkbox.checked;
      cover.style.transform = open ? 'translate(0px, 32.5px) scale(1, -0.3)' : 'translate(0px, 0px) scale(1, 1)';
      lever.style.transform = `rotate(${armed ? -20 : 160}deg)`;
      root.classList.toggle('is-armed', armed);
      root.classList.toggle('is-open', open);
      step.textContent = !open ? '1 · Lift the cover' : !armed ? '2 · Flip the switch to arm'
        : 'Armed. Closing the cover throws it back to safe.';
      word.textContent = armed ? 'Armed' : 'Safe';
      btn.setAttribute('aria-label', !open ? 'Guard cover closed. Press to lift it.'
        : !armed ? 'Cover lifted. Press to arm.' : 'Armed. Press to close the cover, which disarms it.');
    };
    btn.onclick = () => {
      if (!open) open = true;
      else if (!checkbox.checked) set(true);
      else { open = false; set(false); }
      paint();
    };
    // Thrown back from outside once the job it armed is done (disarmInstall):
    // the lever to safe, then the cover down over it.
    root._safe = () => {
      if (!open && !checkbox.checked) return;
      open = false;
      set(false);
      root.classList.add('is-thrown');
      paint();
      setTimeout(() => root.classList.remove('is-thrown'), 500);
    };
    paint();
    return root;
  }

  /* ── drop-down lists where the browser will not let a page style them ──
     Edge draws Field Unit's list itself (appearance: base-select, in
     fieldunit.css). Firefox cannot, so there the app opens a list of its
     own, drawn the same, over the real <select> -- which stays the source of
     truth: a pick sets its value and fires its input and change events, so
     every handler already listening to it works unchanged. Only in Field Unit
     and only where the native one cannot be styled; everywhere else the
     browser's list opens as it always did. */
  const PICKER_NATIVE = (() => {
    try { return CSS.supports('appearance', 'base-select'); } catch (e) { return false; }
  })();
  let fuPop = null;          // { list, select, hot }

  function closeFuPop(refocus) {
    if (!fuPop) return;
    const { list, select } = fuPop;
    fuPop = null;
    list.remove();
    select.setAttribute('aria-expanded', 'false');
    if (refocus) select.focus();
  }

  function hotFuPop(i) {
    if (!fuPop) return;
    const rows = fuPop.list.children;
    if (!rows.length) return;
    const n = Math.max(0, Math.min(rows.length - 1, i));
    if (rows[fuPop.hot]) rows[fuPop.hot].classList.remove('is-hot');
    fuPop.hot = n;
    rows[n].classList.add('is-hot');
    rows[n].scrollIntoView({ block: 'nearest' });
  }

  function chooseFuPop(i) {
    if (!fuPop) return;
    const sel = fuPop.select;
    const opt = sel.options[i];
    if (opt && !opt.disabled && sel.selectedIndex !== i) {
      sel.selectedIndex = i;
      sel.dispatchEvent(new Event('input', { bubbles: true }));
      sel.dispatchEvent(new Event('change', { bubbles: true }));
    }
    closeFuPop(true);
  }

  function openFuPop(sel) {
    closeFuPop();
    const list = el('div', 'fu-picker' + (sel.closest('.topbar, .local-play-pane') ? ' is-led' : ''));
    list.setAttribute('role', 'listbox');
    Array.from(sel.options).forEach((o, i) => {
      const row = el('div', 'fu-picker-row' + (o.selected ? ' is-checked' : '')
        + (o.disabled ? ' is-disabled' : ''), o.textContent);
      row.setAttribute('role', 'option');
      row.setAttribute('aria-selected', String(o.selected));
      row.addEventListener('mousedown', (e) => e.preventDefault());
      row.addEventListener('mousemove', () => { if (fuPop && fuPop.hot !== i) hotFuPop(i); });
      row.addEventListener('click', () => chooseFuPop(i));
      list.append(row);
    });
    // Inside an open modal dialog, or it would sit under the dialog's layer.
    (sel.closest('dialog[open]') || document.body).append(list);
    // As wide as its longest row and as tall as the window lets it be, like
    // the list Edge draws: a fixed 320px cap made a long version history
    // scroll both ways. It opens downward unless there is more room above.
    const r = sel.getBoundingClientRect();
    list.style.minWidth = Math.round(r.width) + 'px';
    const h = list.offsetHeight;
    const below = innerHeight - r.bottom - 10, above = r.top - 10;
    const down = h <= below || below >= above;
    const room = Math.max(80, down ? below : above);
    list.style.maxHeight = room + 'px';
    list.style.left = Math.round(Math.max(8, Math.min(r.left, innerWidth - list.offsetWidth - 8))) + 'px';
    list.style.top = Math.round(down ? r.bottom + 2 : r.top - 2 - Math.min(h, room)) + 'px';
    fuPop = { list, select: sel, hot: -1 };
    sel.setAttribute('aria-expanded', 'true');
    hotFuPop(Math.max(0, sel.selectedIndex));
  }

  function wireFuPicker() {
    if (PICKER_NATIVE) return;
    const ours = (t) => isFieldUnit() && t instanceof HTMLSelectElement && !t.disabled && !t.multiple;
    document.addEventListener('mousedown', (e) => {
      if (fuPop && !fuPop.list.contains(e.target) && e.target !== fuPop.select) closeFuPop();
      if (!ours(e.target) || e.button !== 0) return;
      e.preventDefault();                       // keeps the native list shut
      const sel = e.target;
      if (fuPop && fuPop.select === sel) { closeFuPop(true); return; }
      sel.focus();
      openFuPop(sel);
    }, true);
    document.addEventListener('keydown', (e) => {
      if (fuPop) {
        const k = e.key;
        if (k === 'ArrowDown' || k === 'ArrowUp') hotFuPop(fuPop.hot + (k === 'ArrowDown' ? 1 : -1));
        else if (k === 'Home' || k === 'End') hotFuPop(k === 'Home' ? 0 : fuPop.list.children.length - 1);
        else if (k === 'Enter' || k === ' ') chooseFuPop(fuPop.hot);
        else if (k === 'Escape') closeFuPop(true);
        else if (k === 'Tab') { closeFuPop(); return; }
        else return;
        e.preventDefault();
        e.stopPropagation();
        return;
      }
      // The keys that open a closed list: Space, Enter, F4, Alt+Down.
      if (!ours(e.target)) return;
      if (e.key === ' ' || e.key === 'Enter' || e.key === 'F4' || (e.altKey && e.key === 'ArrowDown')) {
        e.preventDefault();
        openFuPop(e.target);
      }
    }, true);
    // A list left floating while the page scrolls or resizes would point at
    // nothing; close it (its own scrolling excepted).
    window.addEventListener('resize', () => closeFuPop());
    document.addEventListener('scroll', (e) => {
      if (fuPop && !fuPop.list.contains(e.target)) closeFuPop();
    }, true);
  }

  /* ── Weapon Lab's own window ──────────────────────────────────
     In the frameless window (codlab/desktop.py) the page draws the title bar
     and does what the missing frame did: minimise, maximise, close, drag
     (pywebview's drag region, the bar itself) and resize from the edges.
     In a browser none of this exists: the API never arrives. */
  const GRIPS = ['n', 's', 'e', 'w', 'ne', 'nw', 'se', 'sw'];
  const MIN_WINDOW = [1000, 640];      // desktop.py's min_size
  const frameApi = () => {
    const a = window.pywebview && window.pywebview.api;
    return a && a.toggle_maximize ? a : null;
  };

  function syncWindowTransparency(transparent) {
    const api = frameApi();
    if (!api || !api.set_transparent) return;
    try {
      const p = api.set_transparent(!!transparent);
      if (p && typeof p.catch === 'function') p.catch(() => {});
    } catch (e) { /* browser or older host */ }
  }

  function wireAppFrame() {
    const bar = $('#appFrame');
    let wired = false;
    const on = () => {
      const api = frameApi();
      if (!api || wired) return;
      wired = true;
      document.documentElement.dataset.host = 'window';
      syncWindowTransparency(isAcid());
      bar.hidden = false;
      paintFrameTitle();
      // From the document, not the bar: Acid may have moved them (acidFrame).
      $('.app-frame-btn[data-act="minimize"]').onclick = () => api.minimize();
      $('.app-frame-btn[data-act="maximize"]').onclick = () => api.toggle_maximize();
      $('.app-frame-btn[data-act="close"]').onclick = () => api.close();
      bar.addEventListener('dblclick', (e) => {
        if (!e.target.closest('button')) api.toggle_maximize();
      });
      // Acid's window bar is its sticker bar (acidFrame).
      $('.topbar').addEventListener('dblclick', (e) => {
        if (isAcid() && e.target.classList.contains('pywebview-drag-region')) api.toggle_maximize();
      });
      for (const edge of GRIPS) document.body.append(frameGrip(api, edge));
    };
    window.addEventListener('pywebviewready', on);
    on();
  }

  /** Acid folds the window's own title bar into its sticker bar, so the
   *  window is one printed surface rather than a strip over a page: the
   *  sticker's bare paper drags the window (desktop.py drags only from a
   *  .pywebview-drag-region that is itself the target, so the buttons on it
   *  still click), and the three window buttons sit at its end. Put back on
   *  the way out of the look. Harmless in a browser, where acid.css keeps the
   *  moved buttons hidden, as #appFrame is. */
  function acidFrame() {
    const acid = isAcid();
    const bar = $('.topbar');
    for (const n of [bar, $('.topbar-spacer'), $('.brand')]) n.classList.toggle('pywebview-drag-region', acid);
    const btns = $('.app-frame-buttons');
    if (!btns) return;
    if (acid && btns.parentElement !== bar) bar.append(btns);
    if (!acid && btns.parentElement === bar) $('#appFrame').append(btns);
  }

  /* ── Acid: the mod and version catalogue ───────────────────────
     (design canvas, "Mod and version catalogue".) The top bar holds one
     trigger for both, the open mod over its version, and it opens a sleeve:
     the mod large, with its other mods, a new one, import and manage; a find
     box; the versions as a tracklist, newest first, by day, each with its
     note and its tags (open, in the game, stock); and a key to open the one
     picked. The two selects stay, hidden, as what it sets: their handlers
     open a mod or a version as they always did. */
  let acidCat = null;              // { node, pick, rows, away, keys }

  function paintAcidPicker() {
    let b = document.getElementById('acVersions');
    if (!isAcid()) { if (b) b.remove(); closeAcidCat(); return; }
    const ms = $('#modSelect');
    if (!b) {
      b = el('button', 'ac-vtrig');
      b.id = 'acVersions';
      b.type = 'button';
      b.setAttribute('aria-haspopup', 'dialog');
      b.onclick = () => (acidCat ? closeAcidCat() : openAcidCat());
      ms.closest('.topbar-group').append(b);
    }
    const s = S.session || {};
    const v = s.open ? (s.versions || []).find((x) => x.number === s.baseVersion) : null;
    const text = el('span', 'ac-vtrig-text');
    const mod = el('span', 'ac-vtrig-mod', s.open ? s.modName || s.modId : 'Choose a mod');
    const ver = el('span', 'ac-vtrig-ver');
    if (v) ver.append(el('b', null, 'v' + v.number), document.createTextNode(' · ' + v.label));
    else ver.textContent = S.mods && S.mods.length ? S.mods.length + ' mods' : 'no mods';
    text.append(mod, ver);
    b.replaceChildren(text, el('span', 'ac-vtrig-chip', '▾'));
    b.setAttribute('aria-expanded', String(!!acidCat));
    b.setAttribute('aria-label', s.open ? `${s.modName || s.modId}, version ${s.baseVersion}. Choose a mod or version.` : 'Choose a mod');
  }

  function closeAcidCat() {
    if (!acidCat) return;
    document.removeEventListener('pointerdown', acidCat.away, true);
    document.removeEventListener('keydown', acidCat.keys, true);
    acidCat.node.remove();
    acidCat = null;
    const b = document.getElementById('acVersions');
    if (b) b.setAttribute('aria-expanded', 'false');
  }

  function openAcidCat() {
    closeAcidCat();
    const trig = document.getElementById('acVersions');
    if (!trig) return;
    const s = S.session || {};
    const g = (S.games || []).find((x) => x.id === S.game);
    const inst = g && g.installed && g.installed.modId === s.modId ? g.installed : null;
    // Two boxes: the outer casts the lime block (a drop shadow, which the
    // inner's cut corner would otherwise clip away), the inner is the sleeve.
    const node = el('section', 'ac-cat');
    node.setAttribute('role', 'dialog');
    node.setAttribute('aria-label', 'Mod and version');
    const inner = el('div', 'ac-cat-in');
    node.append(inner, el('span', 'ac-cat-nib'));
    // The mod, as its sleeve.
    const sleeve = el('div', 'ac-cat-sleeve');
    const head = el('div', 'ac-cat-head');
    const who = el('div', 'ac-cat-who');
    const vs = s.versions || [];
    const first = vs.length ? new Date(vs[0].created) : null;
    const since = first && !isNaN(first) ? first.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' }) : '';
    const line = el('span', 'ac-cat-line', `${vs.length} version${vs.length === 1 ? '' : 's'}${since ? ' since ' + since : ''}`);
    if (inst) line.append(document.createTextNode(' · '), el('b', null, 'v' + inst.version), document.createTextNode(' in the game'));
    who.append(el('span', 'ac-cat-kick', 'Mod // ' + (g ? g.display : S.game)), el('span', 'ac-cat-name', s.open ? s.modName || s.modId : 'No mod open'), line);
    head.append(who, el('span', 'ac-cat-code'));
    const acts = el('div', 'ac-cat-acts');
    const act = (label, fn) => { const b = el('button', 'ac-cat-act', label); b.type = 'button'; b.onclick = fn; acts.append(b); return b; };
    const others = el('div', 'ac-cat-mods');
    others.hidden = true;
    for (const m of S.mods || []) {
      if (m.id === s.modId) continue;
      const b = el('button', 'ac-cat-mod', m.name);
      b.type = 'button';
      b.onclick = () => { closeAcidCat(); const ms = $('#modSelect'); ms.value = m.id; ms.dispatchEvent(new Event('change', { bubbles: true })); };
      others.append(b);
    }
    const other = act('Other mod ▾', () => { others.hidden = !others.hidden; other.setAttribute('aria-expanded', String(!others.hidden)); });
    other.setAttribute('aria-expanded', 'false');
    other.disabled = !others.children.length;
    act('+ New mod', () => { closeAcidCat(); $('#btnNewMod').click(); });
    act('Import', () => { closeAcidCat(); $('#btnModsImport').click(); });
    act('Manage', () => { closeAcidCat(); $('#btnManageMods').click(); });
    sleeve.append(head, acts, others);
    // Find.
    const find = el('div', 'ac-cat-find');
    const fl = el('label', null, 'Find');
    const fi = el('input');
    fi.type = 'text';
    fi.id = 'acCatFind';
    fl.htmlFor = fi.id;
    fi.placeholder = 'a number, a label, a note';
    const count = el('span', 'ac-cat-count');
    find.append(fl, fi, count);
    // The tracklist, and what happens next.
    const list = el('div', 'ac-cat-list');
    list.setAttribute('role', 'listbox');
    list.setAttribute('aria-label', 'Versions');
    const foot = el('footer', 'ac-cat-foot');
    const go = el('button', 'ac-cat-go');
    go.type = 'button';
    foot.append(el('span', 'ac-cat-keys', '↑ ↓ move · Enter opens · Esc closes'), go);
    inner.append(sleeve, find, list, foot);
    document.body.append(node);
    const cat = acidCat = { node, pick: s.baseVersion, rows: [] };
    const WD = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
    const MO = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
    const paintGo = () => {
      const pv = vs.find((x) => x.number === cat.pick);
      const can = s.open && pv && cat.pick !== s.baseVersion;
      go.disabled = !can;
      go.textContent = can ? `Open v${pv.number} · ${pv.label}` : s.open ? `v${s.baseVersion} is open` : 'Pick a version';
      for (const r of cat.rows) r.setAttribute('aria-selected', String(Number(r.dataset.n) === cat.pick));
    };
    const openPick = () => {
      if (go.disabled) return;
      const n = cat.pick;
      closeAcidCat();
      const sel = $('#versionSelect');
      sel.value = String(n);
      sel.dispatchEvent(new Event('change', { bubbles: true }));
    };
    go.onclick = openPick;
    const paintList = () => {
      const q = fi.value.trim().toLowerCase();
      list.replaceChildren();
      cat.rows = [];
      let day = null, dayCount = null, dayN = 0, shown = 0;
      for (const v of vs.slice().reverse()) {
        if (q && !(String(v.number) === q.replace(/^v/, '') || v.label.toLowerCase().includes(q) || (v.note || '').toLowerCase().includes(q))) continue;
        shown++;
        const d = new Date(v.created);
        const key = isNaN(d) ? '' : d.toDateString();
        if (key !== day) {
          day = key;
          const h = el('div', 'ac-cat-day');
          h.append(el('span', 'ac-cat-day-name', isNaN(d) ? 'Undated'
            : `${WD[d.getDay()]} ${String(d.getDate()).padStart(2, '0')} ${MO[d.getMonth()]}`),
            el('span', 'ac-cat-day-rule'), dayCount = el('span', 'ac-cat-day-n'));
          list.append(h);
          dayN = 0;
        }
        dayCount.textContent = `${++dayN} save${dayN === 1 ? '' : 's'}`;
        const row = el('button', 'ac-cat-row' + (v.number === s.baseVersion ? ' is-open' : ''));
        row.type = 'button';
        row.setAttribute('role', 'option');
        row.dataset.n = String(v.number);
        const words = el('span', 'ac-cat-words');
        words.append(el('span', 'ac-cat-label', v.label));
        if (v.note) words.append(el('span', 'ac-cat-note', v.note));
        const tags = el('span', 'ac-cat-tags');
        if (v.number === s.baseVersion) tags.append(el('span', 'ac-cat-tag is-open', 'Open'));
        if (inst && v.number === inst.version) tags.append(el('span', 'ac-cat-tag is-game', 'In game'));
        if (v.number === 1) tags.append(el('span', 'ac-cat-tag is-stock', 'Stock'));
        tags.append(el('span', 'ac-cat-time', isNaN(d) ? '' : `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`));
        row.append(el('span', 'ac-cat-num', String(v.number).padStart(2, '0')), words, tags);
        row.onclick = () => { cat.pick = v.number; paintGo(); };
        row.ondblclick = openPick;
        list.append(row);
        cat.rows.push(row);
      }
      if (!shown) list.append(el('p', 'ac-cat-none', `No version matches “${fi.value.trim()}”.`));
      count.textContent = q ? `${shown} of ${vs.length}` : `${vs.length} saved`;
      paintGo();
    };
    fi.oninput = paintList;
    paintList();
    // Under the trigger, its nib pointing up at it.
    const r = trig.getBoundingClientRect();
    const left = Math.round(Math.max(8, Math.min(r.left - 12, innerWidth - node.offsetWidth - 8)));
    node.style.left = left + 'px';
    // Held inside the window, the sleeve can start left of the trigger (on
    // the Changes paper it sits at the bar's end): the nib still points at it.
    node.querySelector('.ac-cat-nib').style.left = Math.round(Math.max(16, Math.min(node.offsetWidth - 40, r.left + 16 - left))) + 'px';
    node.style.top = Math.round(r.bottom + 10) + 'px';
    node.style.setProperty('--ac-cat-room', Math.max(200, innerHeight - r.bottom - 330) + 'px');
    const open = cat.rows.find((x) => Number(x.dataset.n) === s.baseVersion);
    if (open) open.scrollIntoView({ block: 'nearest' });
    cat.away = (e) => { if (!node.contains(e.target) && !trig.contains(e.target)) closeAcidCat(); };
    cat.keys = (e) => {
      if (e.key === 'Escape') { e.preventDefault(); closeAcidCat(); trig.focus(); return; }
      if (e.key === 'Enter' && document.activeElement !== go && !(document.activeElement && document.activeElement.classList.contains('ac-cat-act'))) { e.preventDefault(); openPick(); return; }
      if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
      e.preventDefault();
      const i = cat.rows.findIndex((x) => Number(x.dataset.n) === cat.pick);
      const next = cat.rows[Math.max(0, Math.min(cat.rows.length - 1, (i < 0 ? 0 : i) + (e.key === 'ArrowDown' ? 1 : -1)))];
      if (next) { cat.pick = Number(next.dataset.n); paintGo(); next.scrollIntoView({ block: 'nearest' }); }
    };
    document.addEventListener('pointerdown', cat.away, true);
    document.addEventListener('keydown', cat.keys, true);
    trig.setAttribute('aria-expanded', 'true');
    fi.focus();
  }

  /** One resize edge or corner. The window is resized from Python in logical
   *  pixels, which are CSS pixels at 100% zoom; the opposite side stays put.
   *  One request in flight at a time, always the latest size. */
  function frameGrip(api, edge) {
    const g = el('div', 'app-grip app-grip-' + edge);
    g.addEventListener('pointerdown', async (e) => {
      if (e.button !== 0 || document.documentElement.dataset.maximized) return;
      e.preventDefault();
      g.setPointerCapture(e.pointerId);
      const [w0, h0] = await api.size();
      const x0 = e.screenX, y0 = e.screenY;
      let want = null, busy = false;
      const push = async () => {
        if (busy || !want) return;
        busy = true;
        const [w, h] = want;
        want = null;
        try { await api.resize(w, h, edge); } finally { busy = false; }
        push();
      };
      const move = (ev) => {
        const dx = ev.screenX - x0, dy = ev.screenY - y0;
        want = [Math.max(MIN_WINDOW[0], w0 + (edge.includes('e') ? dx : edge.includes('w') ? -dx : 0)),
                Math.max(MIN_WINDOW[1], h0 + (edge.includes('s') ? dy : edge.includes('n') ? -dy : 0))];
        push();
      };
      const up = () => {
        g.removeEventListener('pointermove', move);
        g.removeEventListener('pointerup', up);
        g.removeEventListener('pointercancel', up);
      };
      g.addEventListener('pointermove', move);
      g.addEventListener('pointerup', up);
      g.addEventListener('pointercancel', up);
    });
    return g;
  }

  /** "Field Unit · Modern Warfare 3": the look, then the game. */
  function paintFrameTitle() {
    const sub = $('#appFrameSub');
    if (!sub) return;
    const game = (S.games || []).find((g) => g.id === S.game);
    const look = isFieldUnit() ? 'Field Unit' : isOrdnance() ? 'Ordnance Desk' : '';
    sub.textContent = [look, game ? game.display : '']
      .filter(Boolean).join(' · ');
  }

  /* ── Field Unit: dialogs as 98 windows ────────────────────────
     Each dialog's heading is its title bar; this adds the small icon on the
     left, a subtitle where one says something (the mod and version an
     install writes), and a close box on the right. The close box raises the
     same cancel event Escape does, so a dialog that refuses Escape while it
     works -- an install, a save while its paper feeds -- refuses this too.
     Classic hides all three. */
  const DLG_ICON = {
    dlgSave: ['M2 2h8l2 2v8H2z', 'M4.5 2v3h5V2', 'M4.5 12V8.5h5V12'],
    dlgInstall: ['M7 1.5v7', 'M4 5.8l3 3 3-3', 'M2 9.5v3h10v-3'],
    dlgSettings: ['M7 4.6a2.4 2.4 0 1 0 0 4.8a2.4 2.4 0 1 0 0-4.8z',
      'M7 1v2M7 11v2M1 7h2M11 7h2M2.8 2.8l1.4 1.4M9.8 9.8l1.4 1.4M2.8 11.2l1.4-1.4M9.8 4.2l1.4-1.4'],
    dlgUpdate: ['M7 1.5v7', 'M4 5.8l3 3 3-3', 'M2 11h10'],
    dlgGame: ['M1.5 2.5h11v7h-11z', 'M4.5 12.5h5', 'M7 9.5v3'],
    dlgMods: ['M1.5 3.5h4l1.5 1.5h5.5v6.5h-11z'],
    dlgNewMod: ['M3 1.5h5l3 3v8H3z', 'M8 1.5v3h3', 'M5.5 9h3', 'M7 7.5v3'],
    dlgImportMod: ['M1.5 3.5h4l1.5 1.5h5.5v6.5h-11z', 'M7 6.2v3.6', 'M5.5 8.4L7 9.9l1.5-1.5'],
    dlgDeleteMod: ['M7 1.8L12.8 12H1.2z', 'M7 5.5v3', 'M7 10.2v.2'],
    dlgConfirm: ['M7 1.8L12.8 12H1.2z', 'M7 5.5v3', 'M7 10.2v.2'],
    other: ['M1.5 2h11v10h-11z', 'M1.5 4.5h11'],
  };

  function dressDialogs() {
    for (const dlg of $$('dialog.dlg')) {
      const h = dlg.querySelector('h2');
      if (!h || h.querySelector('.fu-dlg-x')) continue;
      const icon = svgEl('svg', { class: 'fu-dlg-icon', width: 14, height: 14, viewBox: '0 0 14 14', 'aria-hidden': 'true' });
      for (const d of DLG_ICON[dlg.id] || DLG_ICON.other) icon.append(svgEl('path', { d }));
      const x = el('button', 'fu-dlg-x');
      x.type = 'button';
      x.title = 'Close';
      x.setAttribute('aria-label', 'Close');
      x.onclick = () => {
        if (dlg.dispatchEvent(new Event('cancel', { cancelable: true }))) dlg.close('cancel');
      };
      h.prepend(icon);
      h.append(el('span', 'fu-dlg-sub'), x);
    }
  }

  /** A dialog's title-bar subtitle, or none. */
  function dialogSub(id, text) {
    const s = document.querySelector('#' + id + ' .fu-dlg-sub');
    if (s) s.textContent = text || '';
  }

  /* ── Theme help tips ─────────────────────────────────────────
     Lend a control's title to the current theme's tip while it is hovered
     or keyboard-focused, then return it when the tip closes. The popover
     keeps the tip above modal dialogs and suppresses the native tooltip. */
  const TIP_DELAY_MS = 350;
  let hoverTip = null;             // { owner, timer, node }

  function hideHoverTip() {
    if (!hoverTip) return;
    clearTimeout(hoverTip.timer);
    const { owner, node } = hoverTip;
    // Hand the title back, unless something set a new one meanwhile (a
    // Pause button that became Play): that one is current, keep it.
    if (owner.dataset.helpTitle !== undefined) {
      if (!owner.hasAttribute('title')) owner.setAttribute('title', owner.dataset.helpTitle);
      delete owner.dataset.helpTitle;
    }
    if (node) {
      if (node.hidePopover && node.matches(':popover-open')) node.hidePopover();
      node.remove();
    }
    hoverTip = null;
  }

  function showHoverTip(owner) {
    const text = owner.getAttribute('title');
    if (!text || !text.trim()) return;
    hideHoverTip();
    owner.dataset.helpTitle = text;
    owner.removeAttribute('title');
    hoverTip = { owner, node: null, timer: 0 };
    hoverTip.timer = setTimeout(() => {
      if (!hoverTip || hoverTip.owner !== owner || !owner.isConnected) return;
      const node = el('div', isFieldUnit() ? 'tape-note fu-tip' : isOrdnance() ? 'ord-tip' : 'ac-tip');
      node.setAttribute('role', 'tooltip');
      node.append(el('p', '', text));
      if ('popover' in node) node.popover = 'manual';
      (owner.closest('dialog[open]') && !('popover' in node) ? owner.closest('dialog[open]') : document.body).append(node);
      if (node.showPopover) node.showPopover();
      // Under the control, or over it when the window runs out below.
      const r = owner.getBoundingClientRect();
      const w = node.offsetWidth, h = node.offsetHeight;
      const below = r.bottom + 8 + h <= innerHeight - 8;
      node.style.left = Math.round(Math.max(8, Math.min(r.left + 4, innerWidth - w - 8))) + 'px';
      node.style.top = Math.round(below ? r.bottom + 8 : Math.max(8, r.top - h - 8)) + 'px';
      hoverTip.node = node;
    }, TIP_DELAY_MS);
  }

  function wireHoverTips() {
    const ownerOf = (t) => (t instanceof Element ? t.closest('[title], [data-help-title]') : null);
    document.addEventListener('mouseover', (e) => {
      if (!isFieldUnit() && !isAcid() && !isOrdnance()) return;
      const owner = ownerOf(e.target);
      if (hoverTip && owner === hoverTip.owner) return;
      if (!owner || !owner.hasAttribute('title')) { hideHoverTip(); return; }
      showHoverTip(owner);
    });
    document.addEventListener('mouseout', (e) => {
      if (hoverTip && !(e.relatedTarget instanceof Node && hoverTip.owner.contains(e.relatedTarget))) hideHoverTip();
    });
    document.addEventListener('focusin', (e) => {
      if ((!isFieldUnit() && !isAcid() && !isOrdnance()) || !(e.target instanceof Element) || !e.target.matches(':focus-visible')) return;
      if (e.target.hasAttribute('title')) showHoverTip(e.target);
    });
    document.addEventListener('focusout', () => hideHoverTip());
    // Anything that acts, or moves the page, takes the tip down.
    for (const type of ['mousedown', 'keydown', 'wheel']) {
      document.addEventListener(type, () => hideHoverTip(), true);
    }
    document.addEventListener('scroll', () => hideHoverTip(), true);
    window.addEventListener('blur', () => hideHoverTip());
  }

  /* ── Field Unit: the save dialog's printout ─────────────────────
     What goes into the version is printed on the Changes view's paper and
     hangs out of a slot on the dialog's top edge. Save feeds it back in, and
     it comes out inside the dialog as the filed slip. Classic keeps the plain
     dialog: none of this is built unless the look is on. */
  const FEED_IN_MS = 1600;      // the feed's steps(16) in fieldunit.css
  let feedTicket = 0;           // a print or a save that outlives its opening lands nowhere
  const calmMotion = () => matchMedia('(prefers-reduced-motion: reduce)').matches;

  const pace = (() => {
    const subs = new Map();
    let timer = 0, raf = 0, armedFor = Infinity, running = false;
    const awake = () => !document.hidden && document.hasFocus();
    const run = (now) => {
      raf = 0;
      armedFor = Infinity;
      if (!awake()) return;
      if (isAcid() && document.querySelector('#dlgInstall[open]')) {
        armedFor = 0;
        timer = setTimeout(() => { timer = 0; armedFor = Infinity; arm(); }, 250);
        return;
      }
      running = true;
      const at = Math.max(now, performance.now()) + 4.5;
      for (const [fn, s] of Array.from(subs)) {
        if (at < s.due) continue;
        s.due = (Math.floor(at / s.gap) + 1) * s.gap;
        fn(now);
      }
      running = false;
      arm();
    };
    const arm = () => {
      if (running || raf || !subs.size || !awake()) return;
      let due = Infinity;
      for (const s of subs.values()) due = Math.min(due, s.due);
      if (timer && due >= armedFor) return;
      clearTimeout(timer);
      armedFor = due;
      const wait = due - performance.now() - 4;
      if (wait <= 0) { timer = 0; raf = requestAnimationFrame(run); } else {
        timer = setTimeout(() => { timer = 0; armedFor = Infinity; raf = requestAnimationFrame(run); }, wait);
      }
    };
    const resume = () => { if (awake()) arm(); };
    window.addEventListener('focus', resume);
    document.addEventListener('visibilitychange', resume);
    return {
      /** fn(now) about `hz` times a second, sixty at most, until dropped. */
      add(fn, hz) {
        if (!subs.has(fn)) subs.set(fn, { gap: 1000 / Math.min(60, hz || 60), due: 0 });
        arm();
      },
      drop(fn) { subs.delete(fn); },
    };
  })();

  /** A motion of one element that never ends, on pace: fn(node, seconds)
   *  sets its transform, or a custom property its pseudo-element reads.
   *  `shown()` says whether there is anything to see; while it says no the
   *  motion leaves the clock and looks again four times a second, so a view
   *  nobody has open costs no frames. One motion per node: moving it again
   *  replaces fn.
   *  Ends when the node leaves the page or the look changes, and never
   *  starts under reduced motion. */
  const motions = new Map();
  function moving(node, hz, fn, shown) {
    if (!node || calmMotion()) return;
    const had = motions.get(node);
    if (had) { had.fn = fn; had.shown = shown; return; }
    const m = { fn, shown };
    const tick = (now) => {
      if (!node.isConnected || !isAcid()) {
        pace.drop(tick);
        motions.delete(node);
        node.style.transform = '';
        node.style.removeProperty('--ac-slide');
        return;
      }
      if (m.shown && !m.shown()) {
        pace.drop(tick);
        clearTimeout(m.nap);
        m.nap = setTimeout(() => pace.add(tick, hz), 250);
        return;
      }
      m.fn(node, now / 1000);
    };
    motions.set(node, m);
    pace.add(tick, hz);
  }

  /** What moves in Acid whatever view is open: the atom in the top bar,
   *  a turn in sixteen seconds (the Weapons view hides it; the spine has
   *  its own). */
  function acidMotions() {
    if (!isAcid()) return;
    moving($('.brand-mark'), 30, (n, t) => { n.style.transform = `rotate(${((t / 16) % 1 * 360).toFixed(2)}deg)`; },
      () => document.documentElement.dataset.view !== 'weapons');
  }

  /** The number the next save gets: one past the newest version, which is
   *  not the open one plus one when an older version is open (measured: v1
   *  open, v3 newest, the dialog promised v2 and the save became v4). */
  function nextVersion() {
    const s = S.session || {};
    return Math.max(s.baseVersion || 0, ...(s.versions || []).map((v) => v.number)) + 1;
  }

  function clearSaveFeed(dlg) {
    feedTicket++;
    dlg.querySelectorAll('.fu-feed, .fu-slip, .fu-save-state, .fu-save-close').forEach((n) => n.remove());
    delete dlg.dataset.feed;
    delete dlg.dataset.feedCount;
    dlg.style.transform = '';
    dlg.querySelectorAll('menu button').forEach((b) => { b.disabled = false; });
  }

  function saveFeedState(dlg, state) {
    dlg.dataset.feed = state;
    let box = dlg.querySelector('.fu-save-state');
    if (!box) {
      box = el('span', 'fu-save-state');
      box.append(el('span', 'fu-lamp'), el('span', 'fu-save-state-text'));
      dlg.querySelector('menu').prepend(box);
    }
    box.firstChild.className = 'fu-lamp' + (state === 'feeding' ? ' is-warn' : state === 'saved' ? ' is-ok' : '');
    box.lastChild.textContent = state === 'feeding' ? 'Feeding' : state === 'saved' ? 'Saved' : 'Ready';
    for (const b of dlg.querySelectorAll('menu button:not(.fu-save-close)')) b.disabled = state === 'feeding';
  }

  async function printSaveFeed(dlg) {
    const ticket = ++feedTicket;
    const diff = await api('/session/diff?scope=session');
    if (ticket !== feedTicket || !dlg.open || !isFieldUnit()) return;
    // The Changes view's blocks, in its order, the name printed once a block.
    const blocks = Object.entries(diff.weapons).map(([name, info]) => [info.display || name, info.changes, true])
      .concat(Object.entries(diff.proficiencies).map(([token, info]) => [layerLabel(token), info.changes, false]));
    if (diff.bot && diff.bot.changes && diff.bot.changes.length) blocks.push(['Bots', diff.bot.changes, false]);
    const lines = blocks.flatMap(([title, changes]) => changes.map((c, i) => [i ? '' : title, c]));
    const n = lines.length;
    const guns = blocks.filter((b) => b[2]).length;
    const onGuns = guns === blocks.length ? ` on ${guns} gun${guns === 1 ? '' : 's'}` : '';
    dlg.dataset.feedCount = `${n} change${n === 1 ? '' : 's'}${onGuns}`;

    const row = ([gun, c]) => {
      const r = el('div', 'fu-feed-row');
      const where = c.kind === 'delta' ? layerLabel(c.attachment) : (c.cls || '');
      r.append(el('span', '', gun), el('span', '', c.field + (where ? ' · ' + where : '')),
        el('span', '', showValue(c, c.from) + ' → ' + showValue(c, c.to)));
      return r;
    };
    const feed = el('div', 'fu-feed');
    const clip = el('div', 'fu-feed-clip');
    const paper = el('div', 'fu-feed-paper');
    const head = el('div', 'fu-feed-head');
    head.append(el('span', '', 'Unsaved since v' + S.changeCounts.baseVersion), el('span', '', S.session.modName || ''));
    const rows = el('div', 'fu-feed-rows');
    rows.append(...lines.map(row));
    paper.append(head, rows, el('div', 'fu-feed-foot', n ? `-- ${dlg.dataset.feedCount} --` : '-- no changes --'));
    clip.append(paper);
    const slot = el('div', 'fu-slot');
    slot.append(el('span', 'fu-slot-mouth'));
    feed.append(clip, slot);
    dlg.prepend(feed);

    // Paper and dialog share the window. A list too long for it prints its
    // head and says how much it left out rather than running off the top.
    const room = innerHeight - dlg.offsetHeight - 32;
    if (n && feed.offsetHeight > room) {
      const keep = Math.max(1, n - Math.ceil((feed.offsetHeight - room) / rows.firstChild.offsetHeight) - 1);
      rows.replaceChildren(...lines.slice(0, keep).map(row), el('div', 'fu-feed-more', `+ ${n - keep} more in Changes`));
    }
    // The two are centred as one: the dialog steps down by half the paper.
    dlg.style.transform = `translateY(${Math.round(feed.offsetHeight / 2)}px)`;
    feed.classList.add('is-out');
  }

  async function feedSave(dlg) {
    const ticket = ++feedTicket;
    const f = new FormData(dlg.querySelector('form'));
    const feed = dlg.querySelector('.fu-feed');
    saveFeedState(dlg, 'feeding');
    if (feed) feed.classList.remove('is-out');
    const fed = new Promise((r) => setTimeout(r, feed && !calmMotion() ? FEED_IN_MS + 150 : 0));
    let saved;
    try {
      [saved] = await Promise.all([post('/session/save', { label: f.get('label'), note: f.get('note') || '' }), fed]);
    } catch (e) {
      // Nothing was filed: the paper prints back out and the form is as it was.
      await fed;
      if (ticket === feedTicket) {
        if (feed) feed.classList.add('is-out');
        saveFeedState(dlg, 'ready');
      }
      throw e;
    }
    if (ticket === feedTicket && dlg.open) {
      const v = saved.version;
      const slip = el('div', 'fu-slip');
      const paper = el('div', 'fu-slip-paper');
      const head = el('div', 'fu-feed-head');
      head.append(el('span', '', 'Filed as v' + v.number),
        el('span', '', dlg.dataset.feedCount || `${S.changeCounts.session} changes`));
      paper.append(head, el('div', 'fu-slip-label', v.label));
      if (v.note) paper.append(el('div', 'fu-slip-note', v.note));
      paper.append(el('span', 'fu-slip-stamp', 'Filed'));
      slip.append(paper);
      $('#saveSummary').after(slip);
      saveFeedState(dlg, 'saved');
      const close = el('button', 'btn btn-primary fu-save-close', 'Close');
      close.value = 'close';
      close.formNoValidate = true;
      dlg.querySelector('menu').append(close);
      close.focus();
    } else {
      toast('Saved', 'good');
    }
    // The page behind catches up while the slip is read.
    await refreshSession();
    await refreshChangeCount();
    if (S.view === 'changes') await renderDiff({ quiet: true });
  }

  /* ── Field Unit: the install's atom ─────────────────────────────
     While an install runs, a phosphor scope takes the plan's place in the
     Install dialog. The atom builds with the progress the server reports:
     orbits, speed, trails and glow start small and calm and reach the full,
     saturated atom at the last stage. Success collapses it into the nucleus
     with a flash, and the weapon switch's waves break out of it; a failure
     blows it apart and leaves a dim red remnant above the error. With no run
     on screen it idles dim, warmer armed, and whole and steady when the plan
     in view is what the game holds. Designed on the concept canvas (the
     Install animation board), over the weapon scope's graticule. */
  const ATOM_OK = { core: '#F4FFD6', tint: 'rgba(159,226,46,0.9)', flare: '159,226,46' };
  const ATOM_BAD = { core: '#FFE2DC', tint: 'rgba(229,55,43,0.9)', flare: '229,55,43' };
  // Success: a beat for the last ring to close, the collapse, the flash, the
  // rings coming back, and a moment to see them before the dialog goes.
  const ATOM_WAIT = 450, ATOM_COLLAPSE = 0.9, ATOM_FLASH = 0.6, ATOM_RETURN = 0.9, ATOM_HOLD = 250;
  // The waves, in seconds of the same ending: they come up over IN from IN0,
  // as the rings close, so the flash finds them up; the flash throws a peak
  // of PEAK through the middle; from OUT0 they go down over OUT, the carrier
  // pulled back into the nucleus, while the rings come back through them.
  // GAIN scales the board's brightness to this canvas's phosphor, and NET the
  // net's under the waves.
  const ATOM_WAVES = { IN0: ATOM_COLLAPSE - 0.35, IN: 0.35, PEAK: 2.2, OUT0: ATOM_COLLAPSE + ATOM_FLASH + 0.6,
                       OUT: 0.6, GAIN: 0.9, NET: 0.55 };
  // Its bloom: [blur in CSS px, strength] per layer, a tight glow and a wide haze.
  const ATOM_BLOOM = [[3, 0.55], [12, 0.45]];
  const atom = { cv: null, raf: 0, last: 0, target: 0, shown: 0, phase: 'idle', tEnd: 0,
                 theta: [0, 2.1, 4.2], sprites: new Map() };

  const atomHash = (n) => { const x = Math.sin(n * 12.9898 + 78.233) * 43758.5453; return x - Math.floor(x); };

  function atomSprite(col) {
    let c = atom.sprites.get(col);
    if (!c) {
      c = document.createElement('canvas');
      c.width = c.height = 32;
      const g = c.getContext('2d');
      const gr = g.createRadialGradient(16, 16, 0, 16, 16, 16);
      gr.addColorStop(0, col.core);
      gr.addColorStop(0.22, col.tint);
      gr.addColorStop(1, 'rgba(0,0,0,0)');
      g.fillStyle = gr;
      g.fillRect(0, 0, 32, 32);
      atom.sprites.set(col, c);
    }
    return c;
  }

  /** A horizontal streak: an ellipse rx wide and ry tall, fading out. */
  function atomFlare(ctx, x, y, rgb, a, rx, ry) {
    ctx.save();
    ctx.translate(x, y);
    ctx.scale(rx / ry, 1);
    const g = ctx.createRadialGradient(0, 0, 0, 0, 0, ry);
    g.addColorStop(0, `rgba(${rgb},${a})`);
    g.addColorStop(1, `rgba(${rgb},0)`);
    ctx.globalAlpha = 1;
    ctx.fillStyle = g;
    ctx.beginPath();
    ctx.arc(0, 0, ry, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
  }

  function drawAtom(ctx, W, H, now, dt) {
    const still = atom.still;
    let e = atom.phase === 'done' || atom.phase === 'failed' ? (now - atom.tEnd) / 1000 : -1;
    // Held still (reduced motion), an ending is drawn as it ends.
    if (still && e > -1) e = 9;
    const done = atom.phase === 'done' && e >= 0, failing = atom.phase === 'failed' && e >= 0;
    // A fault flickers between the two colours before it settles on red.
    const col = failing && !(e < 0.5 && Math.floor(e * 18) % 2 === 0) ? ATOM_BAD : ATOM_OK;
    const spr = atomSprite(col);
    // Phosphor persistence: the last frame dims rather than vanishing.
    ctx.globalCompositeOperation = 'source-over';
    ctx.globalAlpha = 1;
    ctx.fillStyle = still ? '#050704' : 'rgba(5,7,4,0.45)';
    ctx.fillRect(0, 0, W, H);
    ctx.globalCompositeOperation = 'lighter';
    const t = still ? 0 : now / 1000, cx = W / 2, cy = H / 2, R = Math.min(W, H) * 0.39;
    const easeBack = (q) => 1 + 2.70158 * Math.pow(q - 1, 3) + 1.70158 * Math.pow(q - 1, 2);
    // Installed as the plan in view says: the finished atom, as a success
    // leaves it, a shade calmer.
    const here = atom.phase === 'here';
    const g = done || here ? 1 : atom.shown;
    // Before a run the scope idles: the run's first frame, dimmer and slower at
    // standby, warmer once the switch is armed.
    const power = atom.phase === 'standby' ? 0.42 : atom.phase === 'ready' ? 0.72 : here ? 0.85 : 1;
    let ring = 0.6 + 0.4 * g, out = 1, fade = power, flash = 0, lit = here ? 1 : atom.shown;
    let speed = here ? 1.1 : (0.55 + 3.15 * g) * (atom.phase === 'standby' ? 0.6 : 1);
    if (here) ring = 1;
    const hot = 0.3 + 0.5 * g, bead = 0.6 + 0.4 * g;
    if (done) {
      lit = 1;
      if (e < ATOM_COLLAPSE) { const q = e / ATOM_COLLAPSE; ring = 1 - q * q * q; speed *= 1 + 5 * q; }
      else if (e < ATOM_COLLAPSE + ATOM_FLASH) { ring = 0; flash = 1 - (e - ATOM_COLLAPSE) / ATOM_FLASH; }
      else { ring = easeBack(Math.min(1, (e - ATOM_COLLAPSE - ATOM_FLASH) / ATOM_RETURN)); speed = 1.1; }
    }
    if (failing) {
      out = 1 + e * e * 0.8;
      fade = Math.max(0.28, 1 - e / 2.2);
      lit = atom.shown * Math.max(0, 1 - e / 1.1);
    }
    // Three circles tilted into ellipses 60 degrees apart, the whole atom
    // swaying slowly in depth; the far side of each orbit is smaller and dimmer.
    const yaw = 0.5 * Math.sin(t * 0.21), pitch = 0.2 * Math.sin(t * 0.13 + 1), tilt = 1.18;
    const cyw = Math.cos(yaw), syw = Math.sin(yaw), cp = Math.cos(pitch), sp = Math.sin(pitch);
    const proj = (k, th, rad) => {
      const phi = k * Math.PI / 3 + 0.3;
      const x = Math.cos(th) * rad, y0 = Math.sin(th) * rad;
      const y = y0 * Math.cos(tilt), z = y0 * Math.sin(tilt);
      const x1 = x * Math.cos(phi) - y * Math.sin(phi), y1 = x * Math.sin(phi) + y * Math.cos(phi);
      const x2 = x1 * cyw + z * syw, z2 = -x1 * syw + z * cyw;
      const y3 = y1 * cp - z2 * sp, z3 = y1 * sp + z2 * cp;
      const sc = 1000 / (1000 + z3);
      return [cx + x2 * sc, cy + y3 * sc, rad ? z3 / rad : 0, sc];
    };
    const TAU = Math.PI * 2, N = 150, G = 240;
    for (let k = 0; k < 3; k++) {
      atom.theta[k] += speed * [1, 1.08, 0.93][k] * dt;
      const rad = R * ring;
      if (rad < 1.5) continue;
      // The orbit's faint path, always there. A dead scope keeps it as a dim
      // red remnant rather than going black.
      for (let i = 0; i < N; i++) {
        const [x, y, z, sc] = proj(k, i / N * TAU, rad);
        const j = atomHash(k * 977 + i), front = (1 - z) / 2;
        const drop = failing && atomHash(i * 3 + k + Math.floor(t * 24)) < 0.25 ? 0.15 : 1;
        ctx.globalAlpha = (failing ? 0.2 + 0.16 * front : (0.1 + 0.12 * front) * fade) * drop;
        const r = (2.2 + 1.3 * j) * sc * bead;
        ctx.drawImage(spr, x + (j - 0.5) * 2.4 - r, y + (atomHash(k * 31 + i * 7) - 0.5) * 2.4 - r, r * 2, r * 2);
      }
      // The lit trail: beads fixed in place along the orbit, lit as the
      // electron passes, so the texture holds still while the head moves.
      const te = atom.theta[k], erad = rad * out;
      const litLen = lit * TAU, span = Math.max(litLen, hot);
      const i0 = Math.ceil((te - span) / TAU * G), i1 = Math.floor(te / TAU * G);
      for (let i = i0; i <= i1; i++) {
        const th = i / G * TAU, back = te - th;
        let a = back < litLen ? 0.38 : 0;
        if (back < hot) a = Math.max(a, 0.38 + 0.62 * Math.pow(1 - back / hot, 1.6));
        if (!a) continue;
        const idx = ((i % G) + G) % G;
        for (let b = 0; b < 2; b++) {
          const h1 = atomHash(k * 7919 + idx * 2 + b), h2 = atomHash(k * 104729 + idx * 3 + b);
          const [x, y, z, sc] = proj(k, th + b * TAU / G / 2, erad);
          const front = (1 - z) / 2;
          ctx.globalAlpha = a * (0.45 + 0.55 * front) * fade;
          const r = (3 + 2.6 * h1) * sc * (0.8 + 0.4 * front) * bead;
          ctx.drawImage(spr, x + (h1 - 0.5) * 5 * bead - r, y + (h2 - 0.5) * 5 * bead - r, r * 2, r * 2);
        }
      }
      // The electron and its streak.
      const [hx, hy, , hs] = proj(k, te, erad);
      if (hx > -60 && hx < W + 60 && hy > -60 && hy < H + 60) {
        ctx.globalAlpha = fade;
        let r = (5.5 + 5.5 * g) * hs;
        ctx.drawImage(spr, hx - r, hy - r, r * 2, r * 2);
        r = (3 + 3 * g) * hs;
        ctx.drawImage(spr, hx - r, hy - r, r * 2, r * 2);
        atomFlare(ctx, hx, hy, col.flare, (0.3 + 0.25 * g) * fade, (55 + 95 * g) * hs, 1.4 + 0.8 * g);
        atomFlare(ctx, hx, hy, col.flare, (0.08 + 0.08 * g) * fade, (35 + 60 * g) * hs, 4 + 6 * g);
      }
    }
    // The nucleus: brighter as the install goes on; red and blinking on a fault.
    ctx.globalAlpha = (0.5 + 0.5 * g) * (failing && Math.floor(t * 2.5) % 2 ? 0.25 : 1) * power;
    const nr = 8 + 6 * g + 1.5 * Math.sin(t * 3);
    ctx.drawImage(spr, cx - nr, cy - nr, nr * 2, nr * 2);
    if (flash > 0) {
      const fr = 30 + (1 - flash) * R * 1.8;
      const gr = ctx.createRadialGradient(cx, cy, 0, cx, cy, fr);
      gr.addColorStop(0, `rgba(255,255,255,${flash})`);
      gr.addColorStop(0.3, `rgba(${col.flare},${0.6 * flash})`);
      gr.addColorStop(1, `rgba(${col.flare},0)`);
      ctx.globalAlpha = 1;
      ctx.fillStyle = gr;
      ctx.fillRect(0, 0, W, H);
      atomFlare(ctx, cx, cy, col.flare, 0.9 * flash, W * 0.6, 3);
    }
    if (done && !still) drawAtomWaves(ctx, W, H, e, dt, col);
    ctx.globalAlpha = 1;
  }

  /* The weapon switch's waves (ModelScope.waves, modelscope.js) at the
     success flash: the carrier line draws out of the collapsing atom, the
     flash throws a peak through the waves and the net under them, and they go
     down as the rings come back. Drawn into the phosphor with the atom, so
     they persist and bloom as it does. `e` is seconds into the ending. */
  function drawAtomWaves(ctx, W, H, e, dt, col) {
    const WV = window.ModelScope && window.ModelScope.waves;
    const T = ATOM_WAVES;
    if (!WV || e < T.IN0 || e > T.OUT0 + T.OUT) return;
    const ease = (q) => { q = Math.max(0, Math.min(1, q)); return q * q * (3 - 2 * q); };
    const aw = atom.waves || (atom.waves = { wt: 0, bursts: [], peaked: false });
    aw.wt += dt;
    const env = e < T.IN0 + T.IN ? ease((e - T.IN0) / T.IN) : e < T.OUT0 ? 1 : 1 - ease((e - T.OUT0) / T.OUT);
    if (!aw.peaked && e >= ATOM_COLLAPSE) {
      aw.peaked = true;
      aw.bursts.push({ x: 0.5, t0: aw.wt, a: T.PEAK, w: 0.07 });
    }
    // Now and then a peak rolls through, as in the switch.
    if (env > 0.05 && Math.random() < dt * 0.9) {
      aw.bursts.push({ x: 0.18 + 0.64 * Math.random(), t0: aw.wt, a: 0.8 + 1.6 * Math.random(), w: 0.035 + 0.08 * Math.random() });
    }
    aw.bursts = aw.bursts.filter((b) => aw.wt - b.t0 < 3.5);
    const surge = 1 + 0.6 * Math.exp(-Math.pow((e - ATOM_COLLAPSE - 0.15) / 0.32, 2));
    const y0 = H / 2, amp = env * surge, A = Math.min(W, H) * 0.3 * WV.WAVES.calm * amp;
    const I = WV.WAVES.inten * env * T.GAIN;
    const rgb = col.flare;
    const trace = (wv, height, withEnv, step, t) => {
      ctx.beginPath();
      for (let x = 0; x <= W + step; x += step) {
        const xx = Math.min(x, W), y = y0 + WV.waveY(wv, xx / W, t, height, withEnv, aw.bursts);
        if (x) ctx.lineTo(xx, y); else ctx.moveTo(xx, y);
      }
      ctx.stroke();
    };
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
    ctx.globalAlpha = 1;
    // the haze, wide and dim; the waves, thin
    for (const hz of WV.HAZE_SET) {
      ctx.strokeStyle = `rgba(${rgb},${hz.alpha * I * 0.6})`;
      ctx.lineWidth = hz.lw * (0.3 + 0.7 * amp);
      trace(hz, A * 0.8, false, 8, aw.wt * 0.5);
    }
    for (const wv of WV.WAVE_SET) {
      ctx.strokeStyle = `rgba(${rgb},${wv.alpha * I * (wv.bright ? 1 : 0.6)})`;
      ctx.lineWidth = wv.lw * 1.2;
      trace(wv, A, true, 4, aw.wt);
    }
    // the net: dots in perspective under the line, rippling with the waves
    const NX = 64, NZ = 12, grid = [];
    for (let j = 0; j < NZ; j++) {
      const d = j / (NZ - 1), row = [];
      for (let i = 0; i < NX; i++) {
        const u = i / (NX - 1);
        const s = Math.sin(u * 9 + d * 5 - aw.wt * 1.1) * 0.6 + Math.sin(u * 17 - d * 3 + aw.wt * 1.7) * 0.3
          + Math.sin(u * 4 + aw.wt * 0.6) * 0.4;
        row.push(W / 2 + (u - 0.5) * W * (0.95 + 0.55 * d),
                 y0 + 6 + H * 0.3 * Math.pow(d, 1.4) * (0.4 + 0.6 * amp)
                   + A * 0.55 * WV.taper(u) * WV.burstAt(aw.bursts, u, aw.wt) * s / 1.3 * (0.35 + 0.65 * d));
      }
      grid.push(row);
    }
    ctx.lineWidth = 1;
    const net = I * T.NET;
    for (let j = 0; j < NZ; j++) {
      ctx.strokeStyle = `rgba(${rgb},${net * (0.03 + 0.08 * j / (NZ - 1)) * 1.6})`;
      ctx.beginPath();
      grid[j].forEach((v, i) => { if (i % 2 === 0) (i ? ctx.lineTo : ctx.moveTo).call(ctx, v, grid[j][i + 1]); });
      ctx.stroke();
    }
    for (let i = 0; i < NX; i += 2) {
      ctx.strokeStyle = `rgba(${rgb},${net * 0.05 * WV.taper(i / (NX - 1)) * 1.6})`;
      ctx.beginPath();
      for (let j = 0; j < NZ; j++) (j ? ctx.lineTo : ctx.moveTo).call(ctx, grid[j][i * 2], grid[j][i * 2 + 1]);
      ctx.stroke();
    }
    ctx.fillStyle = `rgb(${rgb})`;
    for (let j = 0; j < NZ; j++) {
      const d = j / (NZ - 1), r = 0.6 + 1.2 * d;
      for (let i = 0; i < NX; i++) {
        const a = net * (0.08 + 0.4 * d) * WV.taper(i / (NX - 1)) * 1.4;
        if (a < 0.004) continue;
        ctx.globalAlpha = Math.min(1, a);
        ctx.fillRect(grid[j][i * 2] - r, grid[j][i * 2 + 1] - r, r * 2, r * 2);
      }
    }
    ctx.globalAlpha = 1;
    // the carrier: out from the middle as they come up, back into the nucleus
    // as they go, a green glow round a white-hot core
    const half = W / 2 * (e < T.IN0 + 0.3 ? ease((e - T.IN0) / 0.3) : e < T.OUT0 + 0.05 ? 1 : 1 - ease((e - T.OUT0 - 0.05) / 0.4));
    if (half > 1) {
      const lift = env * (0.5 + WV.WAVES.inten);
      ctx.beginPath();
      ctx.moveTo(W / 2 - half, y0);
      ctx.lineTo(W / 2 + half, y0);
      ctx.strokeStyle = `rgba(${rgb},${0.16 * lift})`;
      ctx.lineWidth = 8;
      ctx.stroke();
      ctx.strokeStyle = `rgba(244,255,214,${0.55 * lift})`;
      ctx.lineWidth = 2.4;
      ctx.stroke();
    }
  }

  /* The finished atom, at rest and in miniature, as the brand's emblem where
     its lamp was (Field Unit only). At this size the install atom's beads
     would blur into a smudge, so it is drawn thin: rings as glowing
     hairlines, electrons as sparks with a short trail and a streak. Same
     orbits, same sway, the settled speed. */
  const badge = { cv: null, raf: 0, last: 0, theta: [0, 2.1, 4.2] };

  function paintBrandAtom() {
    const brand = document.querySelector('.brand');
    if (!brand) return;
    if (!isFieldUnit()) {
      cancelAnimationFrame(badge.raf);
      pace.drop(badge.tick);
      if (badge.cv) badge.cv.remove();
      badge.cv = null;
      return;
    }
    if (badge.cv && badge.cv.isConnected) return;
    const cv = el('canvas', 'brand-atom');
    cv.setAttribute('aria-hidden', 'true');
    brand.prepend(cv);
    badge.cv = cv;
    badge.last = performance.now();
    if (calmMotion()) { requestAnimationFrame((now) => drawBadge(cv, now, 0)); return; }
    // On the page's clock: the frames the scope draws on, not every refresh.
    pace.drop(badge.tick);
    badge.tick = (now) => {
      if (!cv.isConnected) { pace.drop(badge.tick); return; }
      const dt = Math.min(0.05, Math.max(0, (now - badge.last) / 1000));
      badge.last = now;
      drawBadge(cv, now, dt);
    };
    pace.add(badge.tick, 60);
  }

  function drawBadge(cv, now, dt) {
    const W = cv.clientWidth, H = cv.clientHeight;
    if (!W || !H) return;
    const dpr = Math.min(3, devicePixelRatio || 1);
    if (cv.width !== Math.round(W * dpr) || cv.height !== Math.round(H * dpr)) {
      cv.width = Math.round(W * dpr);
      cv.height = Math.round(H * dpr);
    }
    const ctx = cv.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.globalCompositeOperation = 'source-over';
    ctx.globalAlpha = 1;
    ctx.fillStyle = 'rgba(5,7,4,0.5)';
    ctx.fillRect(0, 0, W, H);
    ctx.globalCompositeOperation = 'lighter';
    const t = now / 1000, cx = W / 2, cy = H / 2, R = Math.min(W, H) * 0.44;
    const yaw = 0.5 * Math.sin(t * 0.21), pitch = 0.2 * Math.sin(t * 0.13 + 1), tilt = 1.18;
    const cyw = Math.cos(yaw), syw = Math.sin(yaw), cp = Math.cos(pitch), sp = Math.sin(pitch);
    const proj = (k, th) => {
      const phi = k * Math.PI / 3 + 0.3;
      const x = Math.cos(th) * R, y0 = Math.sin(th) * R;
      const y = y0 * Math.cos(tilt), z = y0 * Math.sin(tilt);
      const x1 = x * Math.cos(phi) - y * Math.sin(phi), y1 = x * Math.sin(phi) + y * Math.cos(phi);
      const x2 = x1 * cyw + z * syw, z2 = -x1 * syw + z * cyw;
      const y3 = y1 * cp - z2 * sp;
      return [cx + x2, cy + y3];
    };
    const TAU = Math.PI * 2;
    ctx.lineCap = 'round';
    for (let k = 0; k < 3; k++) {
      badge.theta[k] += 1.1 * [1, 1.08, 0.93][k] * dt;
      // the ring, a hairline
      ctx.globalAlpha = 0.32;
      ctx.strokeStyle = '#9FE22E';
      ctx.lineWidth = 0.7;
      ctx.beginPath();
      for (let i = 0; i <= 48; i++) {
        const [x, y] = proj(k, i / 48 * TAU);
        if (i) ctx.lineTo(x, y); else ctx.moveTo(x, y);
      }
      ctx.stroke();
      // the trail behind the electron, fading
      const te = badge.theta[k];
      ctx.lineWidth = 1.1;
      for (let i = 0; i < 12; i++) {
        const [x0, y0] = proj(k, te - (i + 1) * 0.1), [x1, y1] = proj(k, te - i * 0.1);
        ctx.globalAlpha = 0.75 * (1 - i / 12);
        ctx.beginPath(); ctx.moveTo(x0, y0); ctx.lineTo(x1, y1); ctx.stroke();
      }
      // the electron and its streak
      const [hx, hy] = proj(k, te);
      ctx.globalAlpha = 1;
      const g = ctx.createRadialGradient(hx, hy, 0, hx, hy, 2.4);
      g.addColorStop(0, '#F4FFD6'); g.addColorStop(0.4, 'rgba(159,226,46,0.9)'); g.addColorStop(1, 'rgba(159,226,46,0)');
      ctx.fillStyle = g;
      ctx.fillRect(hx - 2.4, hy - 2.4, 4.8, 4.8);
      const s = ctx.createLinearGradient(hx - 8, 0, hx + 8, 0);
      s.addColorStop(0, 'rgba(159,226,46,0)'); s.addColorStop(0.5, 'rgba(159,226,46,0.55)'); s.addColorStop(1, 'rgba(159,226,46,0)');
      ctx.fillStyle = s;
      ctx.fillRect(hx - 8, hy - 0.4, 16, 0.8);
    }
    const n = ctx.createRadialGradient(cx, cy, 0, cx, cy, 2.6 + 0.4 * Math.sin(t * 3));
    n.addColorStop(0, '#F4FFD6'); n.addColorStop(0.5, 'rgba(159,226,46,0.8)'); n.addColorStop(1, 'rgba(159,226,46,0)');
    ctx.globalAlpha = 1;
    ctx.fillStyle = n;
    ctx.fillRect(cx - 3, cy - 3, 6, 6);
    // scanlines, on the glass rather than in the phosphor
    ctx.globalCompositeOperation = 'source-over';
    ctx.fillStyle = 'rgba(0,0,0,0.22)';
    for (let y = 1; y < H; y += 2) ctx.fillRect(0, y, W, 0.5);
  }

  /** Put the install's scope into `host` and start drawing it, at a phase:
   *  'standby' or 'ready' while the dialog waits, 'running' while it writes.
   *  Under reduced motion it is drawn once per change rather than animated. */
  function atomStart(host, phase) {
    atomStop();
    const box = el('div', 'fu-atom');
    const screen = el('div', 'fu-atom-screen');
    const cv = el('canvas');
    cv.setAttribute('aria-hidden', 'true');
    screen.append(cv, el('div', 'fu-atom-glass'));
    box.append(screen);
    host.append(box);
    Object.assign(atom, { cv, target: 0, shown: 0, phase: phase || 'running', tEnd: 0,
                          last: performance.now(), still: calmMotion() });
    if (atom.still) {
      // Nothing moves, so nothing redraws on its own: a resize (the dialog
      // opening, the window changing) asks for the one frame again.
      atom.ro = new ResizeObserver(() => atomRedraw());
      atom.ro.observe(cv);
      return;
    }
    // On the page's clock, with the scope beside it in the dialog.
    atom.tick = (now) => {
      const dt = Math.min(0.05, Math.max(0, (now - atom.last) / 1000));
      atom.last = now;
      atom.shown += (atom.target - atom.shown) * Math.min(1, dt * 6);
      atomFrame(now, dt);
    };
    pace.add(atom.tick, 60);
  }

  function atomFrame(now, dt) {
    const cv = atom.cv;
    if (!cv) return;
    const W = cv.clientWidth, H = cv.clientHeight;
    if (!W || !H) return;
    const dpr = Math.min(2, devicePixelRatio || 1);
    if (cv.width !== Math.round(W * dpr) || cv.height !== Math.round(H * dpr)) {
      cv.width = Math.round(W * dpr);
      cv.height = Math.round(H * dpr);
    }
    // The picture is drawn, and persists, on a canvas of its own; the screen
    // shows it with its bloom, the same frame blurred and added over it. Blurred
    // in place, each frame's bloom would persist into the next and compound.
    const scene = atom.scene || (atom.scene = document.createElement('canvas'));
    if (scene.width !== cv.width || scene.height !== cv.height) {
      scene.width = cv.width;
      scene.height = cv.height;
    }
    const sx = scene.getContext('2d');
    sx.setTransform(dpr, 0, 0, dpr, 0, 0);
    drawAtom(sx, W, H, now, dt);
    const ctx = cv.getContext('2d');
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.globalCompositeOperation = 'source-over';
    ctx.globalAlpha = 1;
    ctx.drawImage(scene, 0, 0);
    ctx.globalCompositeOperation = 'lighter';
    for (const [px, a] of ATOM_BLOOM) {
      ctx.filter = `blur(${px * dpr}px)`;
      ctx.globalAlpha = a;
      ctx.drawImage(scene, 0, 0);
    }
    ctx.filter = 'none';
    ctx.globalAlpha = 1;
    // The weapon scope's graticule, added over the phosphor as that one's is.
    ctx.drawImage(atomGraticule(cv), 0, 0);
    ctx.globalCompositeOperation = 'source-over';
  }

  /** The weapon scope's graticule (modelscope.js SHOW_FS) at this screen's
   *  size, on black, to be added over the picture: square cells about the
   *  middle, the centre lines and their ticks, in --chart-line at the
   *  shader's strengths and in device pixels, as it draws them. Its cells are
   *  a fifth of the short side, where the weapon's are a quarter of its
   *  height: the same size on screen. Drawn once per size. */
  function atomGraticule(cv) {
    const w = cv.width, h = cv.height;
    if (atom.grat && atom.grat.width === w && atom.grat.height === h) return atom.grat;
    const g = atom.grat = document.createElement('canvas');
    g.width = w;
    g.height = h;
    const c = g.getContext('2d');
    c.fillStyle = '#000000';
    c.fillRect(0, 0, w, h);
    const m = /#?([0-9a-f]{6})/i.exec(getComputedStyle(cv).getPropertyValue('--chart-line'));
    const hex = m ? m[1] : '1B3510';
    const ink = (k) => `rgb(${[0, 2, 4].map((i) => Math.round(parseInt(hex.slice(i, i + 2), 16) * k)).join(',')})`;
    const cell = Math.max(40, Math.round(Math.min(w, h) / 5)), cx = w / 2, cy = h / 2;
    c.fillStyle = ink(0.55);
    for (let x = ((cx - cell / 2) % cell + cell) % cell; x < w; x += cell) c.fillRect(Math.floor(x), 0, 1, h);
    for (let y = ((cy - cell / 2) % cell + cell) % cell; y < h; y += cell) c.fillRect(0, Math.floor(y), w, 1);
    c.fillStyle = ink(0.5);
    c.fillRect(cx - 0.75, 0, 1.5, h);
    c.fillRect(0, cy - 0.75, w, 1.5);
    c.fillStyle = ink(0.6);
    const tick = cell * 0.2;
    for (let k = -Math.ceil(cx / tick); k <= Math.ceil(cx / tick); k++) c.fillRect(Math.floor(cx + k * tick), cy - 3, 1, 6);
    for (let k = -Math.ceil(cy / tick); k <= Math.ceil(cy / tick); k++) c.fillRect(cx - 3, Math.floor(cy + k * tick), 6, 1);
    return g;
  }

  /** Reduced motion: one frame, at the state as it stands. */
  function atomRedraw() {
    if (!atom.still || !atom.cv) return;
    atom.shown = atom.target;
    requestAnimationFrame((now) => atomFrame(now, 0));
  }

  /** Waiting to write: dim at standby, warmer once armed, and whole when the
   *  plan in view is what the game holds already. */
  function atomIdle(armed, here) {
    if (!atom.cv) return;
    Object.assign(atom, { phase: here ? 'here' : armed ? 'ready' : 'standby', target: here ? 1 : 0, tEnd: 0 });
    atomRedraw();
  }

  /** A run starts: from nothing, as the server reports it. */
  function atomRun() {
    if (!atom.cv) return;
    Object.assign(atom, { phase: 'running', target: 0, shown: 0, tEnd: 0 });
    atomRedraw();
  }

  /** The server's stage fraction. The atom only grows: a stage that reports
   *  a lower count than the last one does not shrink it. */
  function atomProgress(frac) {
    if (atom.phase === 'running') atom.target = Math.max(atom.target, Math.min(1, Math.max(0, frac)));
    atomRedraw();
  }

  /** Play an ending. Success resolves once the rings are back, so the
   *  dialog can close on the finished picture; a fault stays on screen. */
  function atomFinish(kind) {
    if (!atom.cv) return Promise.resolve();
    atom.phase = kind;
    atom.target = kind === 'done' ? 1 : atom.target;
    atom.tEnd = performance.now() + (kind === 'done' ? ATOM_WAIT : 0);
    atom.waves = null;
    atomRedraw();
    if (kind !== 'done') return Promise.resolve();
    const ms = ATOM_WAIT + Math.max(ATOM_COLLAPSE + ATOM_FLASH + ATOM_RETURN, ATOM_WAVES.OUT0 + ATOM_WAVES.OUT) * 1000
      + ATOM_HOLD;
    return new Promise((r) => setTimeout(r, ms));
  }

  function atomStop() {
    cancelAnimationFrame(atom.raf);
    pace.drop(atom.tick);
    if (atom.ro) atom.ro.disconnect();
    if (atom.cv) atom.cv.closest('.fu-atom').remove();
    Object.assign(atom, { cv: null, scene: null, grat: null, waves: null, raf: 0, ro: null, phase: 'idle' });
  }

  const METHOD_NAME = { mod_folder: 'mod folder', core_patch: 'core patch' };
  function paintStatusBar() {
    let bar = document.getElementById('fuStatus');
    if (!isFieldUnit()) {
      if (bar) bar.remove();
      return;
    }
    if (!bar) {
      bar = el('footer', 'fu-status');
      bar.id = 'fuStatus';
      for (const k of ['mod', 'counts', 'stock', 'installed', 'note']) {
        const cell = el('span', 'fu-status-' + k);
        bar.append(cell);
      }
      document.body.append(bar);
    }
    const cell = (k) => bar.querySelector('.fu-status-' + k);
    const lamp = (state) => el('span', 'fu-lamp' + (state ? ' is-' + state : ''));
    const fill = (k, state, text) => {
      const c = cell(k);
      c.textContent = '';
      if (state !== undefined) c.append(lamp(state));
      c.append(document.createTextNode(text));
      c.title = text;
    };

    const s = S.session || {};
    const cc = S.changeCounts || {};
    const counted = cc.baseVersion !== null && cc.baseVersion !== undefined;
    if (s.open) {
      const opt = $('#modSelect').selectedOptions[0];
      const unsaved = counted ? cc.session : (s.dirty ? 1 : 0);
      fill('mod', unsaved ? 'warn' : 'ok',
        `${opt ? opt.textContent : s.modId} · v${s.baseVersion}${unsaved ? ' + unsaved' : ''}`);
      fill('counts', undefined, `${(S.weapons || []).length} weapons · ${cc.stock || 0} changes from stock`
        + (counted ? ` · ${cc.session || 0} unsaved` : ''));
    } else {
      fill('mod', '', 'No mod open');
      fill('counts', undefined, '');
    }
    const g = (S.games || []).find((x) => x.id === S.game);
    const src = g && g.stockSource;
    const srcLamp = !src ? '' : !src.ok ? 'bad' : src.externalWarning ? 'warn' : 'ok';
    fill('stock', srcLamp, src ? (src.externalWarning ? src.detail : 'Stock values ' + src.detail) : 'Stock source unknown');
    const inst = g && g.installed;
    const ext = !inst && g && g.externalInstall;
    fill('installed', undefined, inst
      ? `Installed: ${installedName(inst)}${inst.method ? ' as ' + (METHOD_NAME[inst.method] || inst.method) : ''}`
      : ext
        ? `External install: ${ext.modName || ext.modId || (ext.corePatch ? 'core patch' : 'legacy Weapon Lab files')}`
        : 'Nothing installed');
    fill('note', undefined, S.lastNote || '');
  }

  function knob(k, spec, editing) {
    const id = 'knob-' + k.field;
    const root = el('div', 'knob');
    const head = el('div', 'knob-head');
    const lamp = el('span', 'knob-lamp');
    const lab = el('label', '', k.short);
    lab.htmlFor = id;
    head.append(lamp, lab);

    const dial = el('div', 'knob-dial');
    dial.tabIndex = 0;
    dial.setAttribute('role', 'slider');
    dial.setAttribute('aria-label', (spec.label || spec.name) + ' knob');
    const svg = svgEl('svg', { width: 96, height: 96, viewBox: '0 0 96 96', 'aria-hidden': 'true' });
    knobFace(svg);
    const refMark = svgEl('path', { class: 'knob-refmark' });
    const arc = svgEl('path', { class: 'knob-arc' });
    svg.append(arc, refMark);
    knobBody(svg);
    const ptr = svgEl('g', {});
    ptr.append(svgEl('line', { class: 'knob-pointer', x1: 48, y1: 40, x2: 48, y2: 20 }));
    svg.append(ptr);
    dial.append(svg);

    const win = el('div', 'knob-window');
    const delta = el('span', 'knob-delta');
    const input = el('input', 'knob-readout');
    input.id = id;
    input.type = 'text';
    input.inputMode = 'decimal';
    input.autocomplete = 'off';
    input.spellcheck = false;
    win.append(delta, input);
    const sub = el('span', 'knob-sub');
    const ref = el('span', 'knob-ref');
    root.append(head, dial, win, sub, ref);

    const r = { k, spec, root, dial, arc, refMark, ptr, input, delta, sub, ref,
                drag: null, timer: null, shown: null, rg: null };
    S._stats.knobs.push(r);

    // Against the knob's own range, which showKnob keeps current and holds
    // still while the knob is in the hand.
    const stepOf = () => knobStep(spec, r.rg);
    const snap = (v) => {
      const step = stepOf(), rg = r.rg;
      const places = (String(step).split('.')[1] || '').length;
      const s = rg.lo + Math.round((v - rg.lo) / step) * step;
      return Number(Math.min(rg.hi, Math.max(rg.lo, s)).toFixed(places));
    };
    // `v` is in the knob's units (a rate, for a field with a view); the check
    // is in the field's, so a turn that lands back on the same millisecond
    // commits nothing.
    const send = guard(async (v) => {
      clearTimeout(r.timer);
      r.timer = null;
      if (near(Number(fromCtl(spec, v)), Number(S.composed.stats[spec.name]))) { paintKnobs(); return; }
      await commitCtl(spec, editing, v);
    });

    // Drag up or right to turn it up. The whole range is 300px of travel, and
    // Shift makes it ten times finer; switching mid-drag re-anchors, so the
    // value does not leap when the key goes down.
    dial.addEventListener('pointerdown', (e) => {
      if (e.button !== 0) return;
      e.preventDefault();
      dial.focus();
      dial.setPointerCapture(e.pointerId);
      const v = Number(r.shown);
      r.drag = { x: e.clientX, y: e.clientY, v0: v, start: v, fine: e.shiftKey };
    });
    dial.addEventListener('pointermove', (e) => {
      const d = r.drag;
      if (!d) return;
      if (e.shiftKey !== d.fine) {
        Object.assign(d, { x: e.clientX, y: e.clientY, v0: Number(r.shown), fine: e.shiftKey });
      }
      const px = (e.clientX - d.x) - (e.clientY - d.y);
      showKnob(r, snap(d.v0 + px * (r.rg.hi - r.rg.lo) / (d.fine ? 3000 : 300)));
    });
    const end = (e) => {
      const d = r.drag;
      if (!d) return;
      r.drag = null;
      try { dial.releasePointerCapture(e.pointerId); } catch (x) { /* already released */ }
      if (!near(Number(r.shown), d.start)) send(r.shown);
    };
    dial.addEventListener('pointerup', end);
    dial.addEventListener('pointercancel', end);

    // Keys move it a step (Shift or Page for ten) and commit once they stop,
    // not once per press: each commit is a round trip and a chart redraw.
    // No Home/End: one stray key sending damage to 0 is not worth the symmetry.
    dial.addEventListener('keydown', (e) => {
      const big = e.shiftKey || e.key === 'PageUp' || e.key === 'PageDown';
      const dir = { ArrowUp: 1, ArrowRight: 1, PageUp: 1, ArrowDown: -1, ArrowLeft: -1, PageDown: -1 }[e.key];
      if (!dir) return;
      e.preventDefault();
      showKnob(r, snap(Number(r.shown) + dir * stepOf() * (big ? 10 : 1)));
      clearTimeout(r.timer);
      r.timer = setTimeout(() => send(r.shown), 450);
    });
    dial.addEventListener('blur', () => { if (r.timer !== null) send(r.shown); });

    input.addEventListener('change', guard(() => commitCtl(spec, editing, input.value)));
    return root;
  }

  /** Draw one knob at a value, committed or not: a drag shows every step it
   *  passes through and commits only where it lets go. `v`, the range and the
   *  mark are all in the knob's units (ctlRange, ctlRef). */
  function showKnob(r, v) {
    const spec = r.spec;
    r.shown = v;
    const ref = ctlRef(spec);
    // The sweep covers the class's band, the committed value and the mark. Held
    // still while the knob is in the hand: a range that followed the value
    // being dragged would move the ground under the pointer.
    if (!r.rg || !(r.drag || r.timer !== null)) {
      r.rg = ctlRange(spec, S.composed.stats[spec.name], knobRef(spec.name).value);
      r.dial.setAttribute('aria-valuemin', r.rg.lo);
      r.dial.setAttribute('aria-valuemax', r.rg.hi);
    }
    const a = knobAngle(r.rg, v);
    r.ptr.setAttribute('transform', `rotate(${a.toFixed(2)} 48 48)`);
    const changed = ref.value !== null && !near(Number(v), Number(ref.value));
    if (ref.value === null) {
      r.arc.setAttribute('d', '');
      r.refMark.setAttribute('d', '');
    } else {
      const a0 = knobAngle(r.rg, ref.value);
      r.arc.setAttribute('d', knobArc(a0, a, KNOB.track));
      r.refMark.setAttribute('d', knobLine(a0, 35, 47));
    }
    r.root.classList.toggle('is-changed', changed);
    r.root.classList.toggle('is-unsaved', unsavedShown().has(spec.name));
    if (document.activeElement !== r.input) r.input.value = ctlText(spec, v);
    const d = Number(v) - Number(ref.value);
    r.delta.textContent = changed ? (d > 0 ? '+' : '') + ctlText(spec, d) : '';
    // The field's own value for the sub-line and the tape: for a view, what
    // this rate would commit as; for a standing hip spread knob, with the
    // stances that would follow it.
    const fv = fromCtl(spec, v);
    const st = Object.assign({}, S.composed.stats, stanceWrites(spec.name, fv, S.composed.stats));
    r.sub.textContent = r.k.sub(st);
    r.ref.textContent = ref.value === null ? ref.label : ref.label + ' ' + ctlText(spec, ref.value);
    const units = viewOf(spec) ? viewOf(spec).units : spec.units;
    r.dial.setAttribute('aria-valuenow', v);
    r.dial.setAttribute('aria-valuetext', ctlText(spec, v) + (units ? ' ' + units : ''));
    // What the knob does, with its live numbers: the hover help (on tape).
    setHelp(r.root, [KNOB_NOTES[spec.name] ? KNOB_NOTES[spec.name](st) : '',
                     r.rg ? rangeNote(spec.name, r.rg) : ''].filter(Boolean).join(' '));
  }

  /** Set a control's help text. While a theme tip has borrowed the title it is
   *  the borrowed copy that is updated, or the browser's own tooltip would
   *  come up under the tip. */
  function setHelp(node, text) {
    if (node.dataset.helpTitle !== undefined) node.dataset.helpTitle = text;
    else node.title = text;
  }

  function paintKnobs() {
    if (!S._stats || !S._stats.knobs.length || !S.composed) return;
    for (const r of S._stats.knobs) {
      // A knob in the hand keeps what the hand says until it lets go.
      if (r.drag || r.timer !== null) continue;
      showKnob(r, toCtl(r.spec, S.composed.stats[r.spec.name]));
    }
    const c = S._stats.frontCount;
    if (c) {
      const n = S._stats.knobs.filter((r) => r.root.classList.contains('is-changed')).length;
      const layered = S.attachments.length || S.profs.length;
      const stock = S.stockVals[S.weapon.name];
      // Until the stock values land every knob reads unmoved, and "0 of 12"
      // would be a claim about the gun rather than about the wait.
      c.textContent = layered ? `${n} of ${S._stats.knobs.length} off the bare gun`
        : stock === undefined ? 'reading stock...'
        : stock === null ? 'new in this mod, no stock to compare'
        : stock === false ? 'stock unknown'
        : `${n} of ${S._stats.knobs.length} off stock`;
    }
  }

  /** Where a knob's sweep came from, so it is plain why fire time stops at
   *  0.18 on a rifle: the class's stock band when there is one. */
  function rangeNote(field, rg) {
    // A field with a view says both in its units: the band is fire times, the
    // knob turns in rpm. The band's ends swap, since a shorter time is a
    // faster rate.
    const w = VIEWS[field];
    const say = (x) => (w ? w.text(x) + ' ' + w.units : fmt(x));
    const turns = `this knob turns ${say(rg.lo)} to ${say(rg.hi)}.`;
    const cat = S.weapon && S.weapon.category;
    const raw = bandFor(cat, field);
    if (!raw) return turns.charAt(0).toUpperCase() + turns.slice(1);
    let band = raw;
    if (w) {
      const a = w.show(raw.min, S.composed.stats), b = w.show(raw.max, S.composed.stats);
      band = { min: Math.min(a, b), max: Math.max(a, b) };
    }
    const name = ((S.schema.categories || {})[cat] || cat).toLowerCase();
    return band.min === band.max
      ? `Stock ${name}: all ${say(band.min)}; ${turns}`
      : `Stock ${name}: ${say(band.min)} to ${say(band.max)}; ${turns}`;
  }

  /* A paper meter beside each bloom scope (Field Unit only). The needle is the
     edited gun's cone at the instant the animation is showing, read from the
     chart's own frame rather than simulated again, with a black mark where it
     rests and a red one at the widest it gets in the cycle. No damping: a
     needle that lagged would point at a number the cone is not at. */
  const gauges = new WeakMap();
  const GAUGE = { cx: 75, cy: 96, sweep: 50 };
  const gPt = (a, r) => {
    const t = a * Math.PI / 180;
    return [(GAUGE.cx + r * Math.sin(t)).toFixed(2), (GAUGE.cy - r * Math.cos(t)).toFixed(2)];
  };
  // A dial reads 5, not 5.00: plain numbers, at most two places.
  const gnum = (v) => String(Math.round(v * 100) / 100);
  const gLine = (a, r0, r1) => {
    const [x0, y0] = gPt(a, r0), [x1, y1] = gPt(a, r1);
    return `M${x0} ${y0}L${x1} ${y1}`;
  };

  function buildGauge() {
    const root = el('div', 'fu-gauge');
    // The chart's corner labels already say the same number in words.
    root.setAttribute('aria-hidden', 'true');
    const svg = svgEl('svg', { width: 150, height: 108, viewBox: '0 0 150 108' });
    const t = (cls, x, y) => svgEl('text', { class: cls, x, y });
    const g = {
      root,
      scale: svgEl('g', {}),
      rest: svgEl('path', { class: 'fu-gauge-rest' }),
      peak: svgEl('path', { class: 'fu-gauge-peak' }),
      who: t('fu-gauge-who', 6, 12),
      lo: t('fu-gauge-lo', 6, 104),
      hi: t('fu-gauge-hi', 144, 104),
      needle: svgEl('g', { class: 'fu-gauge-needle-g' }),
    };
    const unit = t('fu-gauge-unit', GAUGE.cx, 80);
    unit.textContent = 'DEG';
    g.needle.append(svgEl('line', { class: 'fu-gauge-needle',
      x1: GAUGE.cx, y1: GAUGE.cy, x2: GAUGE.cx, y2: GAUGE.cy - 70 }));
    svg.append(svgEl('rect', { class: 'fu-gauge-face', x: 0, y: 0, width: 150, height: 108 }),
      g.scale, g.rest, g.peak, unit, g.who, g.lo, g.hi, g.needle,
      svgEl('circle', { class: 'fu-gauge-pivot', cx: GAUGE.cx, cy: GAUGE.cy, r: 5 }));
    root.append(svg);
    return g;
  }

  function fuGauge(canvas, chart, series) {
    const card = canvas && canvas.closest('.chart-card');
    if (!card) return;
    const want = isFieldUnit()
      ? (series.find((s) => s.color === editColor()) || series[0]) : null;
    let g = gauges.get(card);
    if (!want || !want.points || !want.points.length) {
      if (g) { g.root.remove(); card.classList.remove('has-gauge'); gauges.delete(card); }
      chart.onFrame = null;
      return;
    }
    if (!g) {
      g = buildGauge();
      gauges.set(card, g);
      card.append(g.root);
      card.classList.add('has-gauge');
    }
    const degs = want.points.map((p) => p.deg);
    const rest = Math.min(...degs), peak = Math.max(...degs);
    const tk = Charts.ticks(0, Math.max(peak, 0.1), 4);
    const step = tk.length > 1 ? tk[1] - tk[0] : Math.max(peak, 1);
    const top = Math.max(step, Math.ceil(peak / step - 1e-9) * step);
    const ang = (v) => -GAUGE.sweep + 2 * GAUGE.sweep * Math.min(1, Math.max(0, v / top));

    g.scale.textContent = '';
    let major = '', minor = '';
    for (let i = 0; i * step <= top + 1e-9; i++) {
      const v = i * step;
      major += gLine(ang(v), 56, 66);
      const [x, y] = gPt(ang(v), 47);
      const n = svgEl('text', { class: 'fu-gauge-num', x, y: (Number(y) + 3).toFixed(2) });
      n.textContent = gnum(v);
      g.scale.append(n);
      if (v + step <= top + 1e-9) {
        for (let k = 1; k < 5; k++) minor += gLine(ang(v + step * k / 5), 61, 66);
      }
    }
    const [ax, ay] = gPt(-GAUGE.sweep, 66), [bx, by] = gPt(GAUGE.sweep, 66);
    g.scale.append(
      svgEl('path', { class: 'fu-gauge-arc', d: `M${ax} ${ay}A66 66 0 0 1 ${bx} ${by}` }),
      svgEl('path', { class: 'fu-gauge-major', d: major }),
      svgEl('path', { class: 'fu-gauge-minor', d: minor }));
    g.rest.setAttribute('d', gLine(ang(rest), 66, 74));
    g.peak.setAttribute('d', gLine(ang(peak), 66, 74));
    g.who.textContent = want.label.length > 26 ? want.label.slice(0, 25) + '…' : want.label;
    g.lo.textContent = 'REST ' + gnum(rest);
    g.hi.textContent = 'PEAK ' + gnum(peak);
    chart.onFrame = (frame) => {
      const f = frame.find((x) => x.label === want.label);
      if (f) g.needle.setAttribute('transform',
        `rotate(${ang(f.deg).toFixed(2)} ${GAUGE.cx} ${GAUGE.cy})`);
    };
  }

  async function commit(spec, editing, raw) {
    if (await writeField(spec, editing, raw)) await afterEdit();
  }

  /** commit() without the refresh after it, so several fields can be written
   *  and the pane redrawn once (commitStances). False when `raw` is not a
   *  number the field can take, which it has already said. */
  async function writeField(spec, editing, raw) {
    let value = raw;
    if (spec.type === 'int') value = parseInt(raw, 10);
    else if (spec.type === 'float') value = parseFloat(raw);
    if ((spec.type === 'int' || spec.type === 'float') && !isFinite(value)) {
      toast(`${spec.name}: ${raw} is not a number`, 'bad');
      return false;
    }
    if (!editing) {
      await post('/session/master', { weapon: S.weapon.name, field: spec.name, value });
      return true;
    }

    const token = editing.token;
    const isProf = editing.kind === 'proficiency';
    const nonNumeric = spec.type === 'bool' || spec.type === 'string' || spec.enum.length;

    // Held two at a time the game reads the gun's own *Akimbo fields, which no
    // attachment can change, so with Akimbo on they are written to the gun
    // whatever layer is being edited. The Fire rate row is one of them in
    // disguise: what it shows is fireTimeAkimbo through the akimbo rule
    // (S.composed.dual), so a rate typed there has to land on that field.
    const dual = !isProf && S.composed && S.composed.dual;
    const mappedAkimbo = dual && dual.fieldMap && dual.fieldMap[spec.name];
    if (dual && !nonNumeric && (spec.name === 'fireTime' || mappedAkimbo || /Akimbo$/.test(spec.name))) {
      let field = mappedAkimbo || spec.name, secs = value;
      if (spec.name === 'fireTime') {
        const k = Math.fround(dual.scale), want = Math.round(value * 1000);
        let ms = akimboMsFor(want, k);
        if (ms === dual.baseMs && want !== dual.perHandMs) ms += want < dual.perHandMs ? -1 : 1;
        field = dual.fireTimeField;
        secs = Math.max(1, ms) / 1000;
      }
      await post('/session/master', { weapon: S.weapon.name, field, value: secs });
      // An offset left on the attachment's copy from before this rule would
      // sit on top of the value just written, and the game never reads it.
      const stray = S.weapon.deltas[dual.token];
      if (stray && stray.changes[field]) {
        await post('/session/delta/clear', { weapon: S.weapon.name, attachment: dual.token, field });
      }
      return true;
    }

    if (nonNumeric) {
      await setLayer(isProf, token, spec.name, 'set', value);
      return true;
    }

    if (refusesShared(spec, editing)) return false;

    // A number this attachment already sets outright stays a set. MW3's Akimbo
    // carries its own hip spread and the game puts it in place of the gun's, so
    // an offset from the bare gun would follow edits the game ignores, and the
    // attachment asset has no slot to export an offset into.
    if (layerSets(isProf, token, spec.name)) {
      await setLayer(false, token, spec.name, 'set', value);
      return true;
    }

    // Work out the change that lands on the number the user typed, given
    // everything the *other* selected layers already contribute.
    const otherAtts = S.attachments.filter((a) => !(!isProf && a === token));
    const otherProfs = S.profs.filter((t) => !(isProf && t === token));
    const q = otherProfs.length ? '?prof=' + encodeURIComponent(otherProfs.join(',')) : '';
    const without = await api('/session/variant/'
      + encodeURIComponent(variantName(S.weapon, otherAtts)) + q);
    const start = without.stats[spec.name];
    // Proficiencies are perks that scale a weapon, so they are multiplicative
    // by nature; attachments follow whatever the field prefers.
    const op = isProf ? 'mul' : (spec.preferOp === 'mul' ? 'mul' : 'add');
    const dv = (op === 'mul' && start) ? value / start : value - start;
    if (Math.abs(op === 'mul' ? dv - 1 : dv) < 1e-9) {
      await clearLayer(isProf, token, spec.name);
    } else {
      await setLayer(isProf, token, spec.name, op, dv);
    }
    return true;
  }

  /** "Each gun keeps its own cone": the attachment holds no value for a hip
   *  spread field, so there is nothing of its to edit. Said here as well as by
   *  the server, so the row goes straight back to what the gun does instead of
   *  keeping the typed number. True when the edit was refused. */
  function refusesShared(spec, editing) {
    if (!editing || editing.kind !== 'attachment') return false;
    const shared = S.composed.shared && S.composed.shared[editing.token];
    if (!shared || shared.mode !== 'scaled' || !shared.fields.includes(spec.name)) return false;
    toast(`${shared.label} is set to "each gun keeps its own cone x ${fmt(shared.penalty)}", so `
      + `${shared.label}'s hip spread comes from the gun's own. Change the bare gun's spread, or the `
      + `${shared.label} penalty, instead.`, 'bad', 9000);
    updateStatRows();
    return true;
  }

  /** Whether the open gun's copy of an attachment sets this field outright,
   *  rather than offsetting or scaling the gun's own value. */
  function layerSets(isProf, token, field) {
    if (isProf || !S.weapon) return false;
    const d = S.weapon.deltas[token];
    const c = d && d.changes[field];
    return !!c && c.op === 'set' && typeof c.value === 'number';
  }

  const setLayer = (isProf, token, field, op, value) => isProf
    ? post('/session/proficiency', { token, field, op, value })
    : post('/session/delta', { weapon: S.weapon.name, attachment: token, field, op, value });

  const clearLayer = (isProf, token, field) => isProf
    ? post('/session/proficiency/clear', { token, field })
    : post('/session/delta/clear', { weapon: S.weapon.name, attachment: token, field });

  async function afterEdit() {
    touchData();
    S.session = await api('/session');
    renderSessionChrome();
    renderProfbar();
    refreshChangeCount();
    const r = await api('/session/weapon/' + encodeURIComponent(S.weapon.name));
    S.weapon = r.weapon;
    const wl = S.weapons.find((w) => w.name === S.weapon.name);
    if (wl) {
      wl.deltaCount = Object.values(S.weapon.deltas).reduce((a, d) => a + Object.keys(d.changes).length, 0);
      wl.overrideCount = Object.keys(S.weapon.overrides).length;
    }
    // refreshComposed already calls renderTree() and renderPane().
    await refreshComposed();
  }

  /* ── panes ──────────────────────────────────────────────────── */

  async function renderPane() {
    if (S.tab === 'stats') renderStats();
    else if (S.tab === 'variants') await renderVariants();
    else if (S.tab === 'range') renderRange();
    else if (S.tab === 'changes') { /* on demand */ }
    else await refreshCharts();
  }

  let _gameSettingsGame = null;
  async function ensureGameSettings() {
    const g = S.game || 'iw5';
    if (S.gameSettings && _gameSettingsGame === g) return S.gameSettings;
    _gameSettingsGame = g;
    try {
      const cfg = await api('/game/settings?game=' + encodeURIComponent(g));
      S.gameSettings = cfg;
      if (S.range) S.range.setGameSettings(cfg);
      const sl = $('#rangeSens');
      const valEl = $('#rangeSensVal');
      const fsl = $('#rangeFovScale');
      const fovEl = $('#rangeFovInfo');
      if (sl && isFinite(Number(cfg.sensitivity))) {
        const sv = Number(cfg.sensitivity);
        if (sv > Number(sl.max)) sl.max = String(Math.ceil(sv));
        sl.value = String(sv);
        if (valEl) valEl.textContent = sv.toFixed(1);
      }
      const fov = Number(cfg.cg_fov) || 65;
      const sc = Number(cfg.cg_fovScale) || 1;
      if (fsl) {
        if (sc > Number(fsl.max)) fsl.max = String(Math.ceil(sc * 10) / 10);
        if (sc < Number(fsl.min)) fsl.min = String(Math.floor(sc * 10) / 10);
        fsl.value = String(sc);
      }
      if (fovEl) {
        const eff = Math.round(fov * sc);
        fovEl.textContent = `${sc.toFixed(2)} (${eff}°)`;
        const gameLabel = g === 't4' ? 'World at War' : 'MW3';
        fovEl.title = (cfg.found ? `From ${cfg.path}\n` : `Default ${gameLabel} settings\n`)
          + `cg_fov ${fov} · cg_fovScale ${sc} · sensitivity ${cfg.sensitivity} · m_yaw ${cfg.m_yaw}`;
      }
    } catch (_e) {
      /* keep stock defaults */
    }
    return S.gameSettings;
  }

  function syncRangeStance() {
    const cur = S.range ? S.range.stance : 'stand';
    const blocksProne = !!(S.range && S.range.stats && S.range.stats.blocksProne);
    for (const [id, st] of [['#btnRangeStand', 'stand'], ['#btnRangeCrouch', 'crouch'], ['#btnRangeProne', 'prone']]) {
      const b = $(id);
      if (!b) continue;
      const on = cur === st;
      b.classList.toggle('is-on', on);
      b.setAttribute('aria-pressed', String(on));
      if (st === 'prone') {
        b.disabled = blocksProne;
        b.title = blocksProne
          ? 'Blocked by this weapon (blocksProne)'
          : 'Prone (Z or Ctrl) — tightest hip spread, lowest sway & eye height';
      }
    }
  }

  function syncRangeWallDist(dist) {
    const d = Math.round(Number(dist) || 12);
    const sl = $('#rangeWallDist');
    if (sl && String(sl.value) !== String(d)) sl.value = String(d);
    const val = $('#rangeWallDistVal');
    if (val) val.textContent = `${d}m`;
  }

  function renderRange() {
    const cv = $('#rangeCanvas');
    if (!cv || !window.ShootingRange || !S.weapon || !S.composed) return;
    if (!S.range) {
      S.range = new window.ShootingRange(cv, {
        onStanceChange: () => syncRangeStance(),
        onWallDistChange: (d) => syncRangeWallDist(d),
      });
      const wsl = $('#rangeWallDist');
      if (wsl) S.range.setWallDistance(parseFloat(wsl.value) || 12);
    }
    if (S.gameSettings) S.range.setGameSettings(S.gameSettings);
    ensureGameSettings();
    syncSightButtons();
    const model3d = resolveSightAsset(
      getSightModel(S.weapon.name, S.attachments, S.chartOpts.sight.reticle),
      S.composed.stats,
    );
    const bits = S.attachments.map(attLabel).concat((S.profs || []).map(layerLabel));
    const label = (S.weapon.display || S.weapon.name) + (bits.length ? ' + ' + bits.join(' + ') : '');
    S.range.setWeapon({
      weapon: S.weapon.name,
      category: S.weapon.category || '',
      label,
      stats: S.composed.stats,
      silenced: S.attachments.some((t) => t.startsWith('silence')),
      model3d,
      figure: sightFigure(),
    });
    syncRangeStance();
    syncRangeWallDist(S.range.wall.dist);
    S.range.start();
  }

  function renderEmpty() {
    const host = $('#statGroups');
    host.innerHTML = '';
    const e = el('div', 'empty');
    e.append(el('h2', '', 'No mod open'));
    e.append(el('p', '', S.mods.length
      ? 'Open one of your mods, or start a new one from the stock game values.'
      : 'Create a mod to start from the stock game values.'));

    const row = el('div');
    row.style.cssText = 'display:flex;gap:8px;justify-content:center;flex-wrap:wrap';
    // A one-click way in. Relying on the dropdown alone is a trap: it shows a
    // mod name whether or not anything is loaded, so "select the mod you can
    // already see" is a no-op.
    for (const m of S.mods.slice(0, 3)) {
      const o = el('button', 'btn btn-primary', 'Open ' + m.name);
      o.onclick = guard(() => openMod(m.id));
      row.append(o);
    }
    const b = el('button', S.mods.length ? 'btn' : 'btn btn-primary', 'New mod');
    b.onclick = () => $('#btnNewMod').click();
    row.append(b);
    e.append(row);
    host.append(e);
    $('#weaponTitle').textContent = 'No mod open';
    $('#weaponSubtitle').textContent = '';
    if (receipt) receipt.root.hidden = true;
    dropModelView();
    dropRail();
    $('#attachbar').hidden = true;
    $('#profbar').hidden = true;
    $('#conflictBox').hidden = true;
    $('#dataGapBox').hidden = true;
    $('#graphGap').hidden = true;
    S.weapon = null;
    S.composed = null;
    syncAkimboControl();
    paintFieldsToggle();
  }

  /* ── variants table ─────────────────────────────────────────── */

  let variantRows = null;

  async function renderVariants() {
    const table = $('#variantTable');
    table.innerHTML = '<tbody><tr><td>Composing…</td></tr></tbody>';
    const r = await api('/session/weapon/' + encodeURIComponent(S.weapon.name));
    const names = r.variants;
    // Prefer the curated summary columns; fall back to whatever is gameplay.
    const summary = S.schema.fields.filter((f) => f.summary !== undefined && f.summary !== null)
      .sort((a, b) => a.summary - b.summary);
    const cols = summary.length ? summary
      : S.schema.fields.filter((f) => f.gameplay && f.type !== 'string' && !f.enum.length).slice(0, 16);
    const rows = [];
    for (const n of names) {
      const c = await api('/session/variant/' + encodeURIComponent(n));
      rows.push({ name: n, atts: c.attachments, stats: c.stats });
    }
    variantRows = { rows, cols };
    paintVariants();
  }

  function paintVariants() {
    if (!variantRows) return;
    const { rows, cols } = variantRows;
    const q = ($('#variantFilter').value || '').toLowerCase();
    const chips = S.attachOnlyInVariants ? S.attachments : [];
    const shown = rows.filter((r) => (!q || r.name.toLowerCase().includes(q))
      && chips.every((a) => r.atts.includes(a)));
    const base = rows.find((r) => !r.atts.length);
    const table = $('#variantTable');
    table.innerHTML = '';
    const thead = el('thead');
    const hr = el('tr');
    hr.append(el('th', '', 'variant'));
    for (const c of cols) { const th = el('th', '', c.label || c.name); th.title = c.name; hr.append(th); }
    thead.append(hr);
    const tbody = el('tbody');
    for (const r of shown) {
      const tr = el('tr');
      tr.append(el('td', '', r.name));
      for (const c of cols) {
        const v = r.stats[c.name];
        const td = el('td', '', fmt(v));
        if (base && base.stats[c.name] !== v) td.classList.add('is-diff');
        tr.append(td);
      }
      tbody.append(tr);
    }
    table.append(thead, tbody);
    const filtered = S.attachOnlyInVariants && S.attachments.length;
    $('#variantCount').textContent = `${shown.length} of ${rows.length} variants`
      + (filtered ? ` · showing only those with ${S.attachments.join(' + ')}` : '');
  }

  /* ── diff ───────────────────────────────────────────────────── */

  // Ticked rows live outside the render so undoing one change does not clear
  // the dozen you had lined up for the next click.
  const diffPicked = new Set();

  /**
   * The two baselines the Changes tab reads against.
   *
   * Same list, same rows, same descriptors — only what they are measured from
   * differs, and with it every verb on the page. Undoing an unsaved edit puts
   * the *saved* value back, which is not discarding anything: the version it
   * came from is still there. Discarding a mod's change really does throw it
   * away, and the wording had better not be the same.
   */
  const DIFF_SCOPES = {
    session: {
      label: 'Unsaved',
      verb: 'Undo',
      past: 'Undid',
      loading: 'Comparing with the version you opened…',
      note: (v, n) => n === 0 ? `Nothing unsaved. This session matches v${v} exactly.`
        : `Edited since v${v} and not saved yet. Save version writes ${n === 1 ? 'this' : 'these'} into v${v + 1}.`,
      empty: (v) => `Nothing unsaved. This session matches v${v} exactly.`,
      confirmAll: (n, v) => `Undo all ${n} unsaved changes and go back to v${v} `
        + 'as it was saved? The version itself is not affected.',
      confirmOne: (what, n, v) => `Undo the ${n} unsaved change${n === 1 ? '' : 's'} to `
        + `${what} and put it back as v${v} saved it? The version itself is not affected.`,
      toastAll: 'Undid every unsaved change',
    },
    stock: {
      label: 'Whole mod',
      verb: 'Discard',
      past: 'Discarded',
      loading: 'Comparing with the stock game files…',
      note: () => 'Everything this mod changes, compared with the untouched game files.',
      empty: () => 'Nothing changed yet. This mod matches the stock game exactly.',
      confirmAll: (n) => `Discard all ${n} changes and return this mod to the `
        + 'stock game values? Saved versions are not affected.',
      confirmOne: (what, n) => `Discard the ${n} change${n === 1 ? '' : 's'} this mod `
        + `makes to ${what} and return it to the stock game values? Saved versions are `
        + 'not affected.',
      toastAll: 'Discarded every change',
    },
  };

  /** Paint the scope switch: which one is on, and what each holds. */
  function renderDiffScope() {
    const c = S.changeCounts;
    $$('#diffScope .seg').forEach((b) => {
      const on = b.dataset.scope === S.diffScope;
      b.classList.toggle('is-on', on);
      b.setAttribute('aria-pressed', String(on));
      b.disabled = S.noScopes && b.dataset.scope === 'session';
      b.title = b.disabled
        ? 'The running app is older than this page. Restart Weapon Lab.'
        : '';
      const n = c[b.dataset.scope];
      const badge = b.querySelector('.seg-count');
      if (badge) { badge.textContent = n ? String(n) : ''; badge.hidden = !n; }
    });
    $('#dirtyFlag').disabled = !!S.noScopes;
    // With nothing open there is no version to be measured since, and a note
    // reading "since vnull" is worse than no note at all.
    const open = S.session && S.session.open;
    $('#diffScopeNote').textContent = open
      ? DIFF_SCOPES[S.diffScope].note(c.baseVersion, c[S.diffScope]) : '';
  }

  let diffRenderSeq = 0;
  async function renderDiff(opt) {
    const seq = ++diffRenderSeq;
    const host = $('#diffView');
    const pane = host.closest('.view-main');
    // Discarding one row rebuilds this whole list, and rebuilding it used to
    // fling you back to the top -- which, when you are working down a long
    // list of changes undoing a few, is the single most annoying thing the
    // page can do. Hold the scroll position across the rebuild.
    const scroll = pane ? pane.scrollTop : 0;
    const quiet = !!(opt && opt.quiet);
    const scope = S.diffScope;
    const sc = DIFF_SCOPES[scope];
    renderDiffScope();
    const index = $('#diffIndex');
    if (!S.session || !S.session.open) {
      host._cards = null;
      host.replaceChildren(el('p', 'muted', 'Open a mod to see what it changes.'));
      index.replaceChildren();
      undressDiff();
      return;
    }
    if (!quiet) {
      host._cards = null;
      host.replaceChildren(el('p', 'muted', sc.loading));
    }
    const diff = await api('/session/diff?scope=' + scope);
    // An older comparison must not put saved rows back over the empty state.
    if (seq !== diffRenderSeq || S.diffScope !== scope) return;
    host._cards = null; // the resize observer must not reinsert the old cards
    host.replaceChildren();
    // The rail lists the same blocks as the page, so it is rebuilt with them.
    index.replaceChildren();
    const restore = () => {
      if (!pane || !quiet) return;
      pane.scrollTop = Math.min(scroll, Math.max(0, pane.scrollHeight - pane.clientHeight));
    };

    if (!diff.count) {
      diffPicked.clear();
      host.append(el('p', 'muted', sc.empty(S.changeCounts.baseVersion)));
      dressDiff(host, []);
      restore();
      return;
    }

    // Every row is individually selectable, because "discard my changes" is
    // almost never all-or-nothing: you want the one experiment gone and the
    // rest of an afternoon's tuning kept.
    const selected = diffPicked;
    const toolbar = el('div', 'diff-toolbar');
    const count = el('span', 'muted');
    const btnSel = el('button', 'btn btn-sm btn-danger', sc.verb + ' selected');
    const btnAll = el('button', 'btn btn-sm btn-hazard', sc.verb + ' everything');
    const btnNone = el('button', 'btn btn-ghost btn-sm', 'Clear selection');

    const refreshToolbar = () => {
      count.textContent = `${diff.count} change${diff.count === 1 ? '' : 's'}`
        + (selected.size ? ` · ${selected.size} selected` : '');
      btnSel.disabled = !selected.size;
      btnNone.hidden = !selected.size;
    };

    btnSel.onclick = guard(async () => {
      await discard(Array.from(selected).map((k) => byKey.get(k)),
        `${selected.size} change${selected.size === 1 ? '' : 's'}`);
    });
    btnAll.onclick = guard(async () => {
      if (!await confirmDanger({
        title: `${sc.verb} every change?`,
        body: sc.confirmAll(diff.count, S.changeCounts.baseVersion),
        action: `${sc.verb} all ${diff.count}`,
      })) return;
      await discard([{ kind: 'all' }], 'every change');
    });
    btnNone.onclick = guard(() => { selected.clear(); return renderDiff({ quiet: true }); });
    toolbar.append(count, el('span', 'diff-toolbar-gap'), btnNone, btnSel, btnAll);
    host.append(toolbar);

    const byKey = new Map();
    // `cls` is in the chain for the mod-wide bot settings, which belong to no
    // weapon and no proficiency token -- without it every one of them keyed as
    // "undefined" and only stayed unique by accident of the field name.
    const keyOf = (c) => [c.kind, c.weapon || c.token || c.cls || '',
                          c.attachment || c.variant || '', c.field].join('|');

    let sectionN = 0;
    const cards = [];
    const section = (title, subtitle, changes, wholeTarget) => {
      const card = el('div', 'diff-weapon');
      card.id = 'diff-section-' + (sectionN++);
      const head = el('h3');
      head.append(el('span', '', title));
      if (subtitle) head.append(el('span', 'diff-sub', subtitle));
      // The way back to editing what this block lists. Only a weapon has one:
      // a proficiency or a bot class default is not a gun in the list.
      if (wholeTarget && wholeTarget.kind === 'weapon') {
        const open = el('button', 'btn btn-ghost btn-sm', 'Open in Weapons');
        open.onclick = guard(() => openInWeapons(wholeTarget.weapon));
        head.append(open);
      }
      const link = el('button', 'rail-item');
      link.append(el('span', null, title), el('small', null, String(changes.length)));
      // Acid shows one block at a time, so its index picks rather than scrolls.
      card._acid = { title, subtitle, changes };
      link._card = card;
      link.onclick = () => (isAcid() ? focusDiff(host, cards, card) : card.scrollIntoView({ block: 'start' }));
      index.append(link);
      const drop = el('button', 'btn btn-sm btn-hazard', `${sc.verb} all ${changes.length}`);
      drop.onclick = guard(async () => {
        const n = changes.length;
        if (!await confirmDanger({
          title: `${sc.verb} all ${n} on ${title}?`,
          body: sc.confirmOne(title, n, S.changeCounts.baseVersion),
          action: `${sc.verb} ${n} change${n === 1 ? '' : 's'}`,
        })) return;
        await discard(wholeTarget ? [wholeTarget] : changes, title);
      });
      head.append(drop);
      card.append(head);

      const rows = el('div', 'diff-rows');
      if (isAcid()) {
        // The concept's table has column heads; the other looks read without.
        const head = el('div', 'diff-row diff-head');
        head.setAttribute('aria-hidden', 'true');
        head.append(el('span'), el('span', null, 'Layer'), el('span', null, 'Field'),
          el('span', null, scope === 'stock' ? 'Stock' : 'v' + S.changeCounts.baseVersion),
          el('span', null, 'Now'), el('span', null, 'Δ'), el('span'));
        rows.append(head);
      }
      for (const c of changes) {
        const k = keyOf(c);
        byKey.set(k, c);
        rows.append(diffRow(c, k, selected, refreshToolbar));
      }
      card.append(rows);
      cards.push(card);
    };

    for (const [name, info] of Object.entries(diff.weapons)) {
      section(info.display || name, name, info.changes, { kind: 'weapon', weapon: name });
    }
    for (const [token, info] of Object.entries(diff.proficiencies)) {
      section(layerLabel(token), 'proficiency', info.changes, null);
    }
    // Mod-wide bot settings. Its own card because a per-class default is
    // precisely the thing that is *not* an edit to any one weapon — smearing
    // it across the thirty guns it affects would be six rows pretending to be
    // one decision.
    if (diff.bot && diff.bot.changes && diff.bot.changes.length) {
      section('Bot settings', 'bot',
              diff.bot.changes, null);
    }
    layoutDiffCards(host, cards);
    dressDiff(host, cards);
    // Anything that has since been discarded is no longer selectable.
    for (const k of Array.from(selected)) if (!byKey.has(k)) selected.delete(k);
    refreshToolbar();
    restore();
  }

  /* ── Acid: the Changes sleeve ──────────────────────────────────
     Paper and ultramarine, as the concept's Changes board. One block at a
     time, picked in the index: its changed fields as spokes on a rose (blue
     raised, red lowered, the length the size of the change against what the
     scope measures from, capped at 100%), its table beside it, two blue
     frames with the counts both scopes hold, the open version stamped at the
     foot of the rail, and a red card saying what Save version would write.
     Every block is still built and wired; the sleeve only shows the one. */

  /** A change's number: a bare value, or the value of an {op, value}. */
  const diffNum = (v) => (typeof v === 'number' ? v
    : v && typeof v.value === 'number' ? v.value : null);

  function undressDiff() {
    $$('#viewChanges .ac-frames, #viewChanges .ac-verstamp, #viewChanges .ac-edge, #diffView > .ac-rose-col, .topbar > .ac-credit').forEach((n) => n.remove());
  }

  /** What the open version changed against the one before it, by weapon;
   *  fetched once per version (versions never change). */
  const sinceCache = new Map();
  function versionSince(older, newer) {
    const key = S.session.modId + '|' + older + '|' + newer;
    if (!sinceCache.has(key)) {
      const p = api('/session/version-changes?older=' + older + '&newer=' + newer);
      p.catch(() => sinceCache.delete(key));
      sinceCache.set(key, p);
    }
    return sinceCache.get(key);
  }

  function dressDiff(host, cards) {
    undressDiff();
    if (!isAcid()) return;
    const c = S.changeCounts || {};
    const s = S.session || {};
    // The sheet's top line of type, as the concept sets it: what the page is
    // measured against, an arrow, and the mod's name in the serif.
    const credit = el('div', 'ac-credit');
    const arrow = svgEl('svg', { width: 60, height: 10, viewBox: '0 0 60 10', 'aria-hidden': 'true' });
    arrow.append(svgEl('path', { d: 'M0 5 L54 5 M48 1 L56 5 L48 9' }));
    const modSel = $('#modSelect');
    credit.append(el('span', 'ac-credit-kicker', S.diffScope === 'stock' ? 'measured against stock'
      : 'measured against v' + c.baseVersion), arrow,
      el('span', 'ac-credit-mod', modSel && modSel.selectedOptions[0] ? modSel.selectedOptions[0].textContent : s.modId));
    $('.topbar').append(credit);
    // Two blue frames: what the open version changed against the one before
    // it, and how much of the game the mod touches.
    const frames = el('div', 'ac-frames');
    const nums = (s.versions || []).map((v) => v.number).filter((n) => n < s.baseVersion);
    const prev = nums.length ? Math.max(...nums) : null;
    const since = el('div', 'ac-frame ac-frame-since');
    const list = el('div', 'ac-frame-list');
    since.append(el('span', 'ac-frame-kicker', prev === null ? 'The first version' : 'Since v' + prev), list);
    const stockN = typeof c.stockWeapons === 'number' ? c.stockWeapons : null;
    const whole = el('div', 'ac-frame');
    whole.append(el('span', 'ac-frame-kicker', 'Whole mod'),
      el('strong', 'ac-frame-big', String(stockN === null ? c.stock || 0 : stockN)),
      el('span', 'ac-frame-line', (stockN === null ? 'changes' : stockN === 1 ? 'weapon' : 'weapons')
        + ` against stock, ${(s.versions || []).length} versions in`));
    frames.append(since, whole);
    $('#viewChanges .view-head').append(frames);
    if (prev !== null) {
      versionSince(prev, s.baseVersion).then((r) => {
        const ws = Object.values(r.weapons || {}).sort((a, b) => b.fields.length - a.fields.length);
        const rows = ws.slice(0, 2).map((w) => {
          const f = w.fields.slice(0, 3).join(', ') + (w.fields.length > 3 ? ` +${w.fields.length - 3}` : '');
          return [el('span', 'ac-frame-name', w.display), el('span', 'ac-frame-fields', f)];
        }).flat();
        if (!ws.length) rows.push(el('span', 'ac-frame-fields', 'nothing: saved as it was'));
        if (ws.length > 2) rows.push(el('span', 'ac-frame-more', `+ ${ws.length - 2} more weapon${ws.length === 3 ? '' : 's'}`));
        list.replaceChildren(...rows);
      }).catch(() => { list.replaceChildren(el('span', 'ac-frame-fields', 'could not compare')); });
    } else {
      list.append(el('span', 'ac-frame-fields', 'nothing came before it'));
    }
    const ver = (s.versions || []).find((v) => v.number === s.baseVersion);
    const stamp = el('div', 'ac-verstamp');
    stamp.setAttribute('aria-hidden', 'true');
    stamp.append(burstSvg(), el('span', 'ac-verstamp-num', String(s.baseVersion || 0).padStart(3, '0')),
                 el('span', 'ac-verstamp-name', ver ? ver.label : ''));
    $('#viewChanges .rail').append(stamp);
    // Down the page's left edge, as the concept prints it: how many changes,
    // blocks and versions, two arrows, and three dashed rings at the foot.
    const total = cards.reduce((a, k) => a + k._acid.changes.length, 0);
    const edge = el('div', 'ac-edge');
    edge.setAttribute('aria-hidden', 'true');
    const edgeArrow = (filled) => {
      const a = svgEl('svg', { width: 20, height: 30, viewBox: '0 0 20 30' });
      a.append(svgEl('path', { d: 'M6 1 H14 V17 H19 L10 29 L1 17 H6 Z', class: filled ? 'is-filled' : '' }));
      return a;
    };
    const rings = el('div', 'ac-edge-rings');
    for (let k = 0; k < 3; k++) {
      const r = svgEl('svg', { width: 18, height: 18, viewBox: '0 0 18 18' });
      r.append(svgEl('circle', { cx: 9, cy: 9, r: 7 }));
      rings.append(r);
    }
    edge.append(el('span', 'ac-edge-text', `.. (${total} · ${cards.length} · ${(s.versions || []).length})`), edgeArrow(false), edgeArrow(true), rings);
    $('#viewChanges').append(edge);
    const pick = cards.find((k) => k._acid.title === S.acidDiffPick) || cards[0] || null;
    focusDiff(host, cards, pick);
  }

  function focusDiff(host, cards, pick) {
    S.acidDiffPick = pick ? pick._acid.title : null;
    for (const k of cards) k.classList.toggle('is-pick', k === pick);
    $$('#diffIndex .rail-item').forEach((b) => {
      const on = b._card === pick;
      b.classList.toggle('is-on', on);
      if (on) b.setAttribute('aria-current', 'true'); else b.removeAttribute('aria-current');
    });
    host.querySelectorAll(':scope > .ac-rose-col').forEach((n) => {
      if (n._ro) n._ro.disconnect();
      n.remove();
    });
    const col = el('div', 'ac-rose-col');
    const total = cards.reduce((a, k) => a + k._acid.changes.length, 0);
    const deco = { left: 280 };
    const disk = diskFor(pick, deco);
    disk.append(diskDeco(pick, disk._counts, total, S.diffScope),
      el('p', 'ac-disk-legend', 'Blue: raised · red: lowered · length: size of the change, up to the dashed ring at 100%'));
    const cta = ctaCard();
    col.append(disk, cta);
    host.prepend(col);
    // Drawn once it has the column's width, and again whenever that changes;
    // a column too narrow for the tallies and the dial gives their corner
    // back to the labels. The red card is clipped on at the window's foot,
    // under the disk, running off the edge (the concept's place for it).
    const lay = () => {
      if (!col.isConnected) return;
      const lean = col.clientWidth < 1100;
      disk.classList.toggle('is-lean', lean);
      deco.left = lean ? 0 : 280;
      // The disk's height is what the window leaves above the red card.
      disk._rose = Math.max(300, Math.min(540, (innerHeight - col.getBoundingClientRect().top - 256) * 540 / 640));
      disk._paint();
      const r = col.getBoundingClientRect(), w = Math.min(480, r.width - 16);
      cta.style.width = w + 'px';
      cta.style.left = Math.round(Math.max(r.left + 8, Math.min(r.left + r.width / 2 - 130, r.right - w - 8))) + 'px';
    };
    lay();
    if ('ResizeObserver' in window) {
      const ro = new ResizeObserver(lay);
      ro.observe(col);
      col._ro = ro;
    }
  }

  function burstSvg() {
    let d = '';
    for (let i = 0; i < 28; i++) {
      const a = i / 28 * Math.PI * 2 - Math.PI / 2;
      const r = i % 2 === 0 ? (i % 4 === 0 ? 58 : 44) : 18;
      const tw = i % 2 === 0 ? 0.12 : 0;
      d += (i ? 'L' : 'M') + (r * Math.cos(a + tw)).toFixed(1) + ' ' + (r * Math.sin(a + tw)).toFixed(1);
    }
    const svg = svgEl('svg', { class: 'ac-burst', width: 120, height: 120, viewBox: '-60 -60 120 120' });
    svg.append(svgEl('path', { d: d + 'Z' }));
    return svg;
  }

  /** The picked block as a disk (design canvas, "The changes disk: name on
   *  the ring, words outside"). One spoke per changed field, clockwise from
   *  the top in the table's order, as long as its change against what the
   *  scope measures from -- blue raised, red lowered, dotted not a number --
   *  up to the dashed ring at 100%. The block's name runs round the band
   *  outside that ring, as on a record's label; the middle holds the count,
   *  or the change of the bar pointed at; the fields' names stand outside,
   *  in a column either side, the biggest changes first while a side has
   *  lines for them, each on a leader to its bar. The pointer, the arrow keys
   *  and the table's rows walk the bars together. Drawn on a canvas as wide
   *  as the column, so the words have the column's room. */
  const DISK = { ULTRA: '#2A30C8', SCAR: '#E23B24', SINK: '#B3230F', CARD: '#D9D8D2', SOOT: '#1A1A1A' };
  const DISK_SERIF = "'Bodoni Moda', 'Didot', 'Bodoni 72', 'Times New Roman', serif";

  /** A change as a spoke of the disk: how long (the change as a share of
   *  what it was, 4% to 100%; a quarter when it is not a number) and which
   *  way. A value that was not set before counts as 100%. */
  function diskSpoke(ch) {
    const f = diffNum(ch.from), t = diffNum(ch.to);
    const numeric = t !== null && (f !== null || ch.from === null || ch.from === undefined);
    const p = !numeric ? null : f === null || f === 0 ? 1 : Math.min(1, Math.abs(t - f) / Math.abs(f));
    return { f, t, numeric, p, len: p === null ? 0.25 : Math.max(0.04, p),
             kind: p === null ? 'odd' : t >= (f || 0) ? 'up' : 'down' };
  }

  function diskFor(card, deco) {
    const changes = card ? card._acid.changes : [];
    const N = changes.length;
    const wrap = el('figure', 'ac-disk');
    const cv = el('canvas', 'ac-disk-cv');
    const live = el('p', 'ac-disk-live');
    live.setAttribute('aria-live', 'polite');
    wrap.append(cv, live);
    const name = card ? card._acid.title : 'Clean';
    const scopeWord = S.diffScope === 'session' ? 'unsaved' : 'changed';
    const rows = card ? Array.from(card.querySelectorAll('.diff-row:not(.diff-head)')) : [];
    const sp = changes.map((ch, i) => {
      const { f, t, numeric, p, len, kind } = diskSpoke(ch);
      const pe = rows[i] && rows[i].querySelector('.diff-pct');
      const le = rows[i] && rows[i].querySelector('.diff-scope');
      const pct = pe ? pe.textContent : '';
      return {
        i, a: -Math.PI / 2 + (i + 0.5) / N * Math.PI * 2, p, len, kind,
        // Uncapped, for which bars keep a label: a value that was not set
        // before counts as 100%, not as its raw jump.
        mag: !numeric ? -1 : f === null || f === 0 ? 1 : Math.abs(t - f) / Math.abs(f),
        field: ch.field, layer: le ? le.textContent : '', from: showValue(ch, ch.from), to: showValue(ch, ch.to),
        pct: pct === 'new' ? 'NEW' : pct,
      };
    });
    const cnt = { up: 0, down: 0, odd: 0 };
    sp.forEach((x) => { cnt[x.kind] += 1; });
    cv.setAttribute('role', 'img');
    cv.setAttribute('aria-label', card
      ? `${name}: ${N} field${N === 1 ? '' : 's'} ${scopeWord}, ${cnt.up} raised and ${cnt.down} lowered. Arrow keys step through them.`
      : 'Nothing ' + scopeWord);
    if (card) cv.tabIndex = 0;
    const st = { hover: null, src: '', focus: false };
    let boxes = [], laid = [], geo = null;

    // A label's lines: the change nearest the disk, then the field; a field
    // too long for its column breaks at the last capital that still fits
    // (hipSpread / MoveAdd), past two lines it is cut.
    const wrapLabel = (g, x, lp, maxW) => {
      const fR = lp + "px 'Space Mono', monospace", fB = '700 ' + fR;
      g.font = fB;
      const wP = x.pct ? g.measureText(x.pct).width + lp * 0.8 : 0;
      g.font = fR;
      const w = (t) => g.measureText(t).width, f = x.field, room = maxW - wP;
      const cut = (t, r) => {
        if (w(t) <= r) return t;
        let s = t;
        while (s.length > 1 && w(s + '…') > r) s = s.slice(0, -1);
        return s + '…';
      };
      if (w(f) <= room) return { wP, lines: [f] };
      let k0 = 0;
      for (let k = 2; k < f.length - 1; k++) {
        const c = f[k], prev = f[k - 1];
        if (((c >= 'A' && c <= 'Z' && !(prev >= 'A' && prev <= 'Z')) || c === '_') && w(f.slice(0, k)) <= room) k0 = k;
      }
      if (!k0) return { wP, lines: [cut(f, room)] };
      return { wP, lines: [f.slice(0, k0), cut(f.slice(k0), room)] };
    };

    const paint = () => {
      const W = Math.max(320, Math.round(wrap.clientWidth || 0));
      // As big as the concept's (540) where the window has the height; the
      // room left above the red card at the window's foot where it has not
      // (wrap._rose, from focusDiff's layout).
      let rose = wrap._rose || Math.max(300, Math.min(540, innerHeight - 600));
      rose = Math.min(rose, W - 40);
      const H = Math.round(rose * 640 / 540), CX = W / 2, CY = Math.round(H * 350 / 640);
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      if (cv.width !== Math.round(W * dpr) || cv.height !== Math.round(H * dpr)) { cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr); }
      cv.style.width = W + 'px';
      cv.style.height = H + 'px';
      wrap.style.setProperty('--disk-cx', CX + 'px');
      wrap.style.setProperty('--disk-h', H + 'px');
      const g = cv.getContext('2d');
      g.setTransform(dpr, 0, 0, dpr, 0, 0);
      g.clearRect(0, 0, W, H);
      const { ULTRA, SCAR, SINK, CARD, SOOT } = DISK;
      const s = rose / 600, U = (u) => u * s, rim = U(200), room = W / 2 - rim;
      const hov = st.hover !== null && st.hover < N ? st.hover : null;
      const spacing = (px) => { try { g.letterSpacing = px + 'px'; } catch (e) { /* older canvas */ } };
      geo = { CX, CY, s, rim };
      g.save();
      g.translate(CX, CY);
      // The halftone field, stopping at the 100% ring so the name sits in a
      // clean band.
      const dotR = U(166);
      g.fillStyle = 'rgba(42,48,200,0.06)';
      g.beginPath(); g.arc(0, 0, dotR, 0, Math.PI * 2); g.fill();
      const buckets = new Map();
      for (let y = -Math.floor(dotR / 7) * 7; y <= dotR; y += 7) {
        for (let x = -Math.floor(dotR / 7) * 7; x <= dotR; x += 7) {
          const r = Math.hypot(x, y);
          if (r > dotR - 1.5) continue;
          const k = r / dotR, b = Math.round((k < 0.55 ? 1 : 1 - 0.65 * (k - 0.55) / 0.45) * 10);
          if (!buckets.has(b)) buckets.set(b, []);
          buckets.get(b).push(x, y);
        }
      }
      buckets.forEach((pts, b) => {
        g.fillStyle = 'rgba(42,48,200,' + (0.42 * b / 10).toFixed(3) + ')';
        g.beginPath();
        for (let j = 0; j < pts.length; j += 2) { g.moveTo(pts[j] + 1.2, pts[j + 1]); g.arc(pts[j], pts[j + 1], 1.2, 0, Math.PI * 2); }
        g.fill();
      });
      // The rim, the 100% ring and the one round the hub.
      g.strokeStyle = ULTRA;
      g.lineWidth = U(1.5);
      g.beginPath(); g.arc(0, 0, rim, 0, Math.PI * 2); g.stroke();
      g.lineWidth = U(1); g.setLineDash([U(2), U(4)]);
      for (const r of [168, 70]) { g.beginPath(); g.arc(0, 0, U(r), 0, Math.PI * 2); g.stroke(); }
      g.setLineDash([]);
      // The spokes.
      const sw = U(Math.max(2, Math.min(9, 320 / Math.max(1, N))));
      const tip = (x) => U(72 + x.len * 92);
      for (const x of sp) {
        g.globalAlpha = hov !== null && x.i !== hov ? 0.22 : 1;
        const c = Math.cos(x.a), n = Math.sin(x.a);
        g.beginPath(); g.moveTo(U(72) * c, U(72) * n); g.lineTo(tip(x) * c, tip(x) * n);
        g.lineCap = 'butt';
        if (x.kind === 'odd') { g.setLineDash([U(2), U(3)]); g.lineWidth = U(2); g.strokeStyle = ULTRA; }
        else { g.setLineDash([]); g.lineWidth = sw + (x.i === hov ? 2 : 0); g.strokeStyle = x.kind === 'up' ? ULTRA : SCAR; }
        g.stroke();
      }
      g.globalAlpha = 1; g.setLineDash([]);
      if (hov !== null) {
        // The bar pointed at, carried on to the rim for the eye to follow out.
        const x = sp[hov], c = Math.cos(x.a), n = Math.sin(x.a);
        g.strokeStyle = x.kind === 'down' ? SCAR : ULTRA; g.lineWidth = 1; g.setLineDash([2, 3]);
        g.beginPath(); g.moveTo((tip(x) + 3) * c, (tip(x) + 3) * n); g.lineTo(rim * c, rim * n); g.stroke();
        g.setLineDash([]);
      }
      // The hub, and the keyboard's ring round the rim.
      g.fillStyle = CARD; g.strokeStyle = ULTRA; g.lineWidth = U(1.5);
      g.beginPath(); g.arc(0, 0, U(64), 0, Math.PI * 2); g.fill(); g.stroke();
      if (st.focus) {
        g.strokeStyle = SCAR; g.lineWidth = 2; g.setLineDash([4, 4]);
        g.beginPath(); g.arc(0, 0, rim + 6, 0, Math.PI * 2); g.stroke(); g.setLineDash([]);
      }
      // The name round the band, centred on the top.
      {
        const rb = U(171), track = 0.06, chars = Array.from(name);
        let fs = U(28);
        const setF = () => { g.font = 'italic 500 ' + fs.toFixed(2) + 'px ' + DISK_SERIF; };
        const total = () => chars.reduce((w, ch) => w + g.measureText(ch).width + fs * track, 0) - fs * track;
        setF();
        let tw = total();
        const maxArc = rb * Math.PI * 200 / 180;
        if (tw > maxArc) { fs *= maxArc / tw; setF(); tw = total(); }
        g.fillStyle = ULTRA; g.textBaseline = 'alphabetic'; g.textAlign = 'left';
        let at = -tw / 2;
        for (const ch of chars) {
          const cw = g.measureText(ch).width, th = -Math.PI / 2 + (at + cw / 2) / rb;
          g.save(); g.rotate(th + Math.PI / 2); g.translate(0, -rb); g.fillText(ch, -cw / 2, 0); g.restore();
          at += cw + fs * track;
        }
      }
      // The middle: the count, or the change of the bar pointed at, in
      // Anton as the page's other big figures (the Bodoni's hairlines lose a
      // minus).
      const hubW = U(106);
      let big, bigFont, bigColor = ULTRA, sub;
      if (hov !== null) {
        const x = sp[hov];
        big = x.pct ? x.pct.replace('-', '−') : '≠';
        bigColor = x.kind === 'down' ? SINK : ULTRA;
        sub = x.kind === 'odd' ? 'Not a number' : x.pct === 'NEW' ? 'Was not set' : x.kind === 'down' ? 'Under stock' : 'Over stock';
        if (S.diffScope === 'session' && x.kind !== 'odd' && x.pct !== 'NEW') sub = x.kind === 'down' ? 'Under saved' : 'Over saved';
        bigFont = U(50);
      } else {
        big = String(N);
        sub = N === 1 ? 'Edit' : 'Edits';
        bigFont = U(78);
      }
      const setBig = () => { g.font = bigFont.toFixed(2) + 'px Anton, Impact, sans-serif'; };
      setBig();
      if (g.measureText(big).width > hubW) { bigFont *= hubW / g.measureText(big).width; setBig(); }
      const m = g.measureText(big);
      const asc = m.actualBoundingBoxAscent || bigFont * 0.7, desc = m.actualBoundingBoxDescent || 0;
      const top = -(asc + desc + 15) / 2;
      g.fillStyle = bigColor; g.textAlign = 'center'; g.textBaseline = 'alphabetic';
      g.fillText(big, 0, top + asc);
      g.font = "10px 'Space Mono', monospace"; spacing(1); g.fillStyle = ULTRA;
      g.fillText(sub.toUpperCase(), 0, top + asc + desc + 15);
      spacing(0);
      // The words outside, in a column either side of the rim. The left
      // column gives the tallies and the dial their corner when they are up.
      boxes = [];
      const lp = 11, lh = Math.round(lp * 1.55);
      const colOff = room < 250 ? 24 : 34;
      const eR = rim + 12, colX = rim + colOff, maxW = Math.max(60, room - colOff - 12);
      const yTop = -rose / 2 + 8, yBot = rose / 2 - 20;
      const sideOf = (x) => (Math.cos(x.a) > 1e-6 ? 1 : Math.cos(x.a) < -1e-6 ? -1 : (x.i % 2 ? -1 : 1));
      const wOf = (side) => (side < 0 && deco && deco.left ? Math.max(60, Math.min(maxW, CX - colX - deco.left)) : maxW);
      const cap = Math.floor((yBot - yTop) / lh) + 1;
      const rank = sp.slice().sort((x, y) => (y.mag - x.mag) || (x.i - y.i));
      const used = { '1': 0, '-1': 0 }, keep = new Set();
      for (const x of rank) {
        const side = sideOf(x), n = wrapLabel(g, x, lp, wOf(side)).lines.length;
        if (used[side] + n <= cap) { used[side] += n; keep.add(x.i); }
      }
      laid = [];
      for (const side of [1, -1]) {
        const col = sp.filter((x) => keep.has(x.i) && sideOf(x) === side)
          .map((x) => Object.assign({ side, want: eR * Math.sin(x.a) }, x, wrapLabel(g, x, lp, wOf(side))))
          .sort((a, b) => a.want - b.want);
        let y = -Infinity;
        for (const L of col) { L.y = Math.max(L.want, y); y = L.y + lh * L.lines.length; }
        let floor = yBot;
        for (let k = col.length - 1; k >= 0; k--) {
          const L = col[k], h = lh * (L.lines.length - 1);
          if (L.y + h > floor) L.y = floor - h;
          floor = L.y - lh;
        }
        laid.push(...col);
      }
      for (const L of laid) {
        const c = Math.cos(L.a), n = Math.sin(L.a);
        g.globalAlpha = hov !== null && L.i !== hov ? 0.25 : 1;
        g.strokeStyle = ULTRA; g.lineWidth = 1;
        g.beginPath(); g.moveTo(rim * c, rim * n); g.lineTo(eR * c, eR * n); g.lineTo(L.side * (colX - 5), L.y); g.stroke();
        g.fillStyle = L.kind === 'down' ? SCAR : ULTRA;
        g.beginPath(); g.arc(rim * c, rim * n, 2.2, 0, Math.PI * 2); g.fill();
        g.textBaseline = 'middle';
        const x0 = L.side * colX;
        g.textAlign = L.side > 0 ? 'left' : 'right';
        if (L.pct) {
          g.font = '700 ' + lp + "px 'Space Mono', monospace"; g.fillStyle = L.kind === 'down' ? SINK : ULTRA;
          g.fillText(L.pct, x0, L.y);
        }
        g.font = lp + "px 'Space Mono', monospace"; g.fillStyle = ULTRA;
        let wMax = 0;
        L.lines.forEach((t, k) => { g.fillText(t, L.side > 0 ? x0 + L.wP : x0 - L.wP, L.y + k * lh); wMax = Math.max(wMax, g.measureText(t).width); });
        const w = L.wP + wMax;
        boxes.push({ i: L.i, x0: L.side > 0 ? x0 - 4 : x0 - w - 4, x1: L.side > 0 ? x0 + w + 4 : x0 + 4, y0: L.y - lh / 2, y1: L.y + lh * (L.lines.length - 0.5) });
      }
      g.globalAlpha = 1;
      // The bar pointed at, tagged: its change, its field, and from -> to.
      if (hov !== null) {
        const x = sp[hov], side = sideOf(x), L = laid.find((q) => q.i === hov);
        const wl = wrapLabel(g, x, lp, wOf(side));
        const show = (v) => (v === '' || v === null || v === undefined ? '(none)' : v);
        let vals = show(x.from) + ' → ' + show(x.to) + (x.layer && x.layer.toLowerCase() !== 'base weapon' ? ' · ' + x.layer : '');
        const lines = wl.lines.length;
        const y = L ? L.y : Math.max(yTop, Math.min(yBot - lh * lines, eR * Math.sin(x.a)));
        g.font = lp + "px 'Space Mono', monospace";
        let wMax = 0;
        wl.lines.forEach((t) => { wMax = Math.max(wMax, g.measureText(t).width); });
        g.font = (lp - 1) + "px 'Space Mono', monospace";
        const mw = wOf(side);
        if (g.measureText(vals).width > mw) {
          while (vals.length > 1 && g.measureText(vals + '…').width > mw) vals = vals.slice(0, -1);
          vals += '…';
        }
        const w = Math.max(wl.wP + wMax, g.measureText(vals).width) + 16, h = lh * (lines + 1) + 8;
        const bx = side > 0 ? colX - 8 : -colX + 8 - w, by = y - lh / 2 - 4;
        const fill = x.kind === 'down' ? SCAR : ULTRA, ink = x.kind === 'down' ? SOOT : CARD;
        const c = Math.cos(x.a), n = Math.sin(x.a);
        g.strokeStyle = fill; g.lineWidth = 1.5;
        g.beginPath(); g.moveTo(rim * c, rim * n); g.lineTo(eR * c, eR * n); g.lineTo(side > 0 ? bx : bx + w, y); g.stroke();
        g.fillStyle = fill; g.beginPath(); g.arc(rim * c, rim * n, 3, 0, Math.PI * 2); g.fill();
        g.fillRect(bx, by, w, h);
        g.fillStyle = ink; g.textBaseline = 'middle'; g.textAlign = 'left';
        const tx = bx + 8;
        if (x.pct) { g.font = '700 ' + lp + "px 'Space Mono', monospace"; g.fillText(x.pct, tx, y); }
        g.font = lp + "px 'Space Mono', monospace";
        wl.lines.forEach((t, k) => g.fillText(t, tx + wl.wP, y + k * lh));
        g.font = (lp - 1) + "px 'Space Mono', monospace";
        g.fillText(vals, tx, y + lines * lh + 2);
        boxes.push({ i: hov, x0: bx, x1: bx + w, y0: by, y1: by + h });
      }
      g.restore();
    };

    const hitAt = (x, y) => {
      if (!geo || !N) return null;
      for (let k = boxes.length - 1; k >= 0; k--) {
        const b = boxes[k];
        if (x >= b.x0 && x <= b.x1 && y >= b.y0 && y <= b.y1) return b.i;
      }
      const r = Math.hypot(x, y);
      if (r >= 64 * geo.s && r <= geo.rim + 14) {
        let a = Math.atan2(y, x) + Math.PI / 2;
        a = ((a % (Math.PI * 2)) + Math.PI * 2) % (Math.PI * 2);
        return Math.min(N - 1, Math.floor(a / (Math.PI * 2 / N)));
      }
      return null;
    };
    const setHover = (h, src) => {
      if (h === st.hover && src === st.src) return;
      st.hover = h;
      st.src = src;
      rows.forEach((r, k) => r.classList.toggle('is-hot', k === h));
      const cur = h === null ? null : sp[h];
      live.textContent = cur ? `${cur.field}, ${cur.pct || 'not a number'}, ${cur.from} to ${cur.to}` : '';
      paint();
    };
    const pointer = (e) => {
      const rc = cv.getBoundingClientRect();
      const h = geo ? hitAt(e.clientX - rc.left - geo.CX, e.clientY - rc.top - geo.CY) : null;
      cv.style.cursor = h === null ? 'default' : 'pointer';
      if (h !== st.hover) setHover(h, 'disk');
    };
    cv.addEventListener('pointermove', pointer);
    cv.addEventListener('pointerdown', pointer);
    cv.addEventListener('pointerleave', () => { if (st.src === 'disk') setHover(null, ''); });
    cv.addEventListener('keydown', (e) => {
      if (!N) return;
      let h = st.hover;
      if (e.key === 'ArrowRight' || e.key === 'ArrowDown') h = h === null ? 0 : (h + 1) % N;
      else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') h = h === null ? N - 1 : (h - 1 + N) % N;
      else if (e.key === 'Home') h = 0;
      else if (e.key === 'End') h = N - 1;
      else if (e.key === 'Escape') h = null;
      else return;
      e.preventDefault();
      setHover(h, 'key');
      if (h !== null && rows[h]) rows[h].scrollIntoView({ block: 'nearest' });
    });
    cv.addEventListener('focus', () => {
      let kb = true;
      try { kb = cv.matches(':focus-visible'); } catch (err) { kb = true; }
      if (kb) { st.focus = true; paint(); }
    });
    cv.addEventListener('blur', () => { st.focus = false; if (st.src === 'key') setHover(null, ''); else paint(); });
    rows.forEach((r, k) => {
      r.addEventListener('mouseenter', () => setHover(k, 'row'));
      r.addEventListener('mouseleave', () => { if (st.src === 'row') setHover(null, ''); });
    });
    wrap._paint = paint;
    wrap._counts = cnt;
    // Where the disk is and what it shows, for the press (pressRecord).
    wrap._press = () => ({ cv, geo, sp, name });
    // The canvas sets its own type: again once the page's fonts are in.
    if (document.fonts && document.fonts.status !== 'loaded') document.fonts.ready.then(() => { if (wrap.isConnected) paint(); });
    return wrap;
  }

  /** The disk's company, after the concept: the block's raised and lowered
   *  fields as tallies, its share of every change in the scope on a dial, a
   *  stamp naming what is measured against, a line in red, and the reading
   *  of it under the disk. Printed matter only (aria-hidden); placed from
   *  the disk's centre (--disk-cx) and height (--disk-h). */
  function diskDeco(card, counts, total, scope) {
    const N = card ? card._acid.changes.length : 0;
    const box = el('div', 'ac-deco');
    box.setAttribute('aria-hidden', 'true');
    const NS = 'http://www.w3.org/2000/svg';
    const svg = (w, h, vb) => { const s = svgEl('svg', { width: w, height: h, viewBox: vb || `0 0 ${w} ${h}` }); return s; };
    // Tallies: a slash a field, gated in fives.
    const tallies = el('div', 'ac-deco-tallies');
    const rowsT = [['Raised', counts.up, DISK.ULTRA, DISK.ULTRA, false], ['Lowered', counts.down, DISK.SCAR, DISK.SINK, false]];
    if (counts.odd) rowsT.push(['Not numbers', counts.odd, DISK.ULTRA, DISK.ULTRA, true]);
    for (const [label, n, ink, word, dotted] of rowsT) {
      let d = '';
      for (let k = 0; k < n; k++) { const x = k * 7 + Math.floor(k / 5) * 9 + 2; d += `M${x} 2 L${x + 6} 18 `; }
      const w = n ? (n - 1) * 7 + Math.floor((n - 1) / 5) * 9 + 10 : 1;
      const s = svg(w, 20);
      const p = svgEl('path', { d, fill: 'none', stroke: ink, 'stroke-width': 3 });
      if (dotted) p.setAttribute('stroke-dasharray', '3 2');
      s.append(p);
      const line = el('div', 'ac-deco-tally');
      const num = el('span', 'ac-deco-tally-n', String(n));
      num.style.color = word;
      line.append(el('span', 'ac-deco-tally-label', label), s, num);
      tallies.append(line);
    }
    // The dial: this block's share of all the changes the scope holds.
    const share = total ? N / total : 0;
    const th = share * Math.PI * 2 - Math.PI / 2, c0 = Math.cos(th), s0 = Math.sin(th);
    let ticks = '';
    for (let k = 0; k < 36; k++) {
      const a = k / 36 * Math.PI * 2, r1 = k % 9 === 0 ? 74 : 70;
      ticks += `M${(66 * Math.cos(a)).toFixed(1)} ${(66 * Math.sin(a)).toFixed(1)} L${(r1 * Math.cos(a)).toFixed(1)} ${(r1 * Math.sin(a)).toFixed(1)} `;
    }
    const dial = el('div', 'ac-deco-dial');
    const ds = svg(200, 200, '-100 -100 200 200');
    const ring = (r, dash) => { const c = svgEl('circle', { cx: 0, cy: 0, r, fill: 'none', stroke: DISK.ULTRA, 'stroke-width': 1 }); if (dash) c.setAttribute('stroke-dasharray', '2 3'); return c; };
    const txt = (x, y, t, attrs) => { const n = document.createElementNS(NS, 'text'); for (const [k, v] of Object.entries(Object.assign({ x, y }, attrs || {}))) n.setAttribute(k, v); n.textContent = t; return n; };
    ds.append(ring(66), ring(48, true), ring(22),
      svgEl('path', { d: ticks, fill: 'none', stroke: DISK.ULTRA, 'stroke-width': 1 }),
      svgEl('path', { d: 'M-92 0 H-74 M74 0 H92 M0 -92 V-74 M0 74 V92 M-5 0 H5 M0 -5 V5', fill: 'none', stroke: DISK.ULTRA, 'stroke-width': 1 }),
      svgEl('path', { d: share >= 0.999 ? 'M0 -58 A58 58 0 1 1 0 58 A58 58 0 1 1 0 -58' : `M0 -58 A58 58 0 ${share > 0.5 ? 1 : 0} 1 ${(58 * c0).toFixed(1)} ${(58 * s0).toFixed(1)}`, fill: 'none', stroke: DISK.SCAR, 'stroke-width': 5 }),
      svgEl('path', { d: `M0 0 L${(66 * c0).toFixed(1)} ${(66 * s0).toFixed(1)}`, fill: 'none', stroke: DISK.ULTRA, 'stroke-width': 1.3 }),
      svgEl('circle', { cx: (66 * c0).toFixed(1), cy: (66 * s0).toFixed(1), r: 3.2, fill: DISK.ULTRA }),
      txt(6, 90, String(total).padStart(4, '0'), { class: 'ac-deco-dial-t' }),
      txt((82 * c0).toFixed(1), (82 * s0 + 3).toFixed(1), String(N).padStart(4, '0'), { class: 'ac-deco-dial-n', 'text-anchor': c0 >= -0.05 ? 'start' : 'end' }));
    dial.append(ds, el('span', 'ac-deco-dial-cap', `${N} of ${total} changes · ${(share * 100).toFixed(1)}% of the ${scope === 'session' ? 'unsaved' : 'mod'}`));
    // The stamp: what it is measured against, and the mod's name in it.
    const s = S.session || {};
    const words = String(s.modName || s.modId || '').split(/\s+/).filter(Boolean);
    const stamp = el('div', 'ac-deco-stamp');
    const mark = el('div', 'ac-deco-stamp-mark');
    const oval = svg(180, 60);
    oval.append(svgEl('ellipse', { cx: 84, cy: 27, rx: 78, ry: 17, transform: 'rotate(-9 84 27)', fill: 'none', stroke: DISK.SCAR, 'stroke-width': 1.6 }));
    mark.append(el('span', 'ac-deco-stamp-a', words[0] || ''), oval, el('span', 'ac-deco-stamp-b', words.slice(1).join(' ')));
    const against = el('span', 'ac-deco-stamp-k');
    const kick = scope === 'session' ? ['Measured', 'against', 'v' + s.baseVersion, 'as it was', 'saved…'] : ['Measured', 'against', 'the', 'untouched', 'game…'];
    kick.forEach((w, i) => { if (i) against.append(el('br')); against.append(document.createTextNode(w)); });
    stamp.append(against, mark);
    // Targets, as a printer's registration marks.
    const targets = [];
    for (const cls of ['t1', 't2', 't3', 't4']) {
      const t = svg(20, 20, '-10 -10 20 20');
      t.setAttribute('class', 'ac-deco-target is-' + cls);
      t.append(svgEl('circle', { cx: 0, cy: 0, r: 5.5, fill: 'none', stroke: DISK.ULTRA, 'stroke-width': 1.2 }),
        svgEl('path', { d: 'M-10 0 H10 M0 -10 V10', stroke: DISK.ULTRA, 'stroke-width': 1.2 }));
      targets.push(t);
    }
    box.append(tallies, dial, stamp, ...targets,
      el('span', 'ac-deco-quote', 'Where there is a buff, there must also be a nerf.'),
      el('p', 'ac-deco-guide', 'Read clockwise from the top. Bar length shows the change '
        + (scope === 'session' ? 'from the saved version' : 'from stock') + '; the dashed ring marks 100%. Larger changes continue past the ring.'),
      el('p', 'ac-deco-small', 'Use Whole mod before installing. Use Unsaved while you work.'),
      el('span', 'ac-deco-xx', '✕✕'));
    return box;
  }

  /* ── Acid: saving presses the record ─────────────────────────────
     The canvas's "Saving a version: pressing the record" board, at its
     defaults. Saved from the red card, every unsaved change leaves the rail
     for the disk, which is renamed with the version and its label and spins
     up until each change is a groove; the press comes down once the file is
     written (until then it keeps spinning), and the pressed record goes out
     of the sleeve. The page renders its saved state behind it, the fresh
     disk comes in and the card is stamped. One canvas over the page, on the
     page's clock (pace), placed from the disk's own geometry (diskFor). In
     seconds: LAB the labels go and the band is renamed; G0 the changes fly,
     SPIN, PRESS, OUT, and SETTLE, when the page is drawn again. */
  const PRESS = { labFade: 0.25, name0: 0.08, name1: 0.3, type1: 0.75, g0: 0.15, gFly: 0.55, gStag: 0.06, gSpan: 0.42,
                  spin0: 1.05, spinT: 1.25, turns: 4, press0: 2.3, out0: 2.75, outT: 0.85, settle: 3.5, fade: 0.45 };

  function pressRecord(version, label) {
    if (!isAcid() || calmMotion()) return null;
    const disk = $('#diffView > .ac-rose-col .ac-disk');
    const info = disk && disk._press ? disk._press() : null;
    if (!info || !info.geo || !info.sp.length) return null;
    const cards = $$('#diffView .diff-weapon').filter((k) => k._acid && k._acid.changes.length);
    const pick = cards.findIndex((k) => k.classList.contains('is-pick'));
    if (pick < 0) return null;
    const rc = info.cv.getBoundingClientRect();
    const { s, rim } = info.geo, U = (u) => u * s;
    const CX = rc.left + info.geo.CX, CY = rc.top + info.geo.CY;
    // Every change in the version, in the page's order: its card, and its
    // place on the record of all of them and on its own card's disk.
    const all = [];
    cards.forEach((k, b) => k._acid.changes.forEach((ch, j) => {
      all.push(Object.assign({ b, j, n: k._acid.changes.length }, diskSpoke(ch)));
    }));
    const N = all.length;
    let fly = 0;
    all.forEach((x, i) => {
      x.A = -Math.PI / 2 + (i + 0.5) / N * Math.PI * 2;
      x.a0 = -Math.PI / 2 + (x.j + 0.5) / x.n * Math.PI * 2;
      if (x.b !== pick) x.fly = fly++;
    });
    const stag = Math.min(PRESS.gStag, PRESS.gSpan / Math.max(1, fly - 1));
    const launch = (x) => (x.b === pick ? PRESS.g0 : PRESS.g0 + x.fly * stag);
    // Where each card's changes fly from: its line on the rail.
    const rails = new Map($$('#diffIndex .rail-item').map((r) => [r._card, r]));
    const from = cards.map((k) => {
      const r = rails.get(k), b = r && r.getBoundingClientRect();
      return b && b.width ? [b.right - 10, b.top + b.height / 2] : [rc.left, CY];
    });

    const ov = el('canvas', 'ac-press-cv');
    ov.setAttribute('aria-hidden', 'true');
    document.body.append(ov);
    const W = innerWidth, H = innerHeight, dpr = Math.min(2, devicePixelRatio || 1);
    ov.width = Math.round(W * dpr);
    ov.height = Math.round(H * dpr);
    // The disk as it was, labels and all, to fade out as the press begins.
    const snap = document.createElement('canvas');
    snap.width = info.cv.width;
    snap.height = info.cv.height;
    snap.getContext('2d').drawImage(info.cv, 0, 0);
    info.cv.style.visibility = 'hidden';
    $('#diffView').classList.add('is-pressing');

    const T = PRESS, st = { t0: performance.now(), saved: false, hold: 0, holdAt: 0, out: false, end: 0 };
    const clamp = (v) => Math.max(0, Math.min(1, v));
    const ease = (q) => { q = clamp(q); return q * q * (3 - 2 * q); };
    const Wmax = 3 * T.turns * Math.PI * 2 / T.spinT;
    // The press waits for the file: until it is written the clock stops at
    // the impression, and the record spins on at full speed.
    const clock = (now) => {
      const t = (now - st.t0 - st.hold) / 1000;
      if (!st.saved && t >= T.press0) { if (!st.holdAt) st.holdAt = now; return T.press0; }
      return t;
    };
    const held = (now) => (st.hold + (st.holdAt ? now - st.holdAt : 0)) / 1000;
    const thetaAt = (x, extra) => {
      if (x <= T.spin0) return 0;
      const u = Math.min(1, (x - T.spin0) / T.spinT);
      let th = Wmax * T.spinT * u * u * u / 3;
      if (x <= T.spin0 + T.spinT) return th;
      th += Wmax * (Math.min(x, T.out0) - T.spin0 - T.spinT + extra);
      if (x <= T.out0) return th;
      const y = Math.min(x - T.out0, T.outT);
      return th + Wmax * (y - 0.35 * y * y / T.outT);
    };
    const omegaAt = (x) => {
      if (x <= T.spin0) return 0;
      if (x <= T.spin0 + T.spinT) { const u = (x - T.spin0) / T.spinT; return Wmax * u * u; }
      if (x <= T.out0) return Wmax;
      return Wmax * (1 - 0.7 * clamp((x - T.out0) / T.outT));
    };
    const ink = (x) => (x.kind === 'down' ? DISK.SCAR : DISK.ULTRA);
    const sw = U(Math.max(2, Math.min(9, 320 / Math.max(1, N))));
    let dots = null;

    // The page's disk: the halftone field, which spinning smears toward a
    // flat tint, the rim, the 100% ring and the hub's.
    const paper = (g, th, speed) => {
      const dotR = U(166), blur = Math.min(1, speed * 1.6), base = g.globalAlpha;
      g.fillStyle = 'rgba(42,48,200,0.06)';
      g.beginPath(); g.arc(0, 0, dotR, 0, Math.PI * 2); g.fill();
      if (blur < 1) {
        if (!dots) {
          dots = new Map();
          for (let y = -Math.floor(dotR / 7) * 7; y <= dotR; y += 7) {
            for (let x = -Math.floor(dotR / 7) * 7; x <= dotR; x += 7) {
              const r = Math.hypot(x, y);
              if (r > dotR - 1.5) continue;
              const k = r / dotR, b = Math.round((k < 0.55 ? 1 : 1 - 0.65 * (k - 0.55) / 0.45) * 10);
              if (!dots.has(b)) dots.set(b, []);
              dots.get(b).push(x, y);
            }
          }
        }
        g.save(); g.rotate(th); g.globalAlpha = base * (1 - blur);
        dots.forEach((pts, b) => {
          g.fillStyle = 'rgba(42,48,200,' + (0.42 * b / 10).toFixed(3) + ')';
          g.beginPath();
          for (let j = 0; j < pts.length; j += 2) { g.moveTo(pts[j] + 1.2, pts[j + 1]); g.arc(pts[j], pts[j + 1], 1.2, 0, Math.PI * 2); }
          g.fill();
        });
        g.restore();
      }
      if (blur > 0) {
        g.save(); g.globalAlpha = base * blur;
        const gr = g.createRadialGradient(0, 0, 0, 0, 0, dotR);
        gr.addColorStop(0, 'rgba(42,48,200,0.3)'); gr.addColorStop(0.55, 'rgba(42,48,200,0.3)'); gr.addColorStop(1, 'rgba(42,48,200,0.1)');
        g.fillStyle = gr; g.beginPath(); g.arc(0, 0, dotR, 0, Math.PI * 2); g.fill();
        g.restore();
      }
      g.strokeStyle = DISK.ULTRA; g.lineWidth = U(1.5); g.setLineDash([]);
      g.beginPath(); g.arc(0, 0, rim, 0, Math.PI * 2); g.stroke();
      g.lineWidth = U(1); g.setLineDash([U(2), U(4)]);
      for (const r of [168, 70]) { g.beginPath(); g.arc(0, 0, U(r), 0, Math.PI * 2); g.stroke(); }
      g.setLineDash([]);
    };
    // A change: its bar out from the hub; spinning, the bar thins out and its
    // tip draws a groove behind it, a full ring at full speed.
    const spoke = (g, x, a, sweep) => {
      const r0 = U(72), r1 = U(72 + x.len * 92), base = g.globalAlpha, body = 1 - Math.min(1, sweep / Math.PI);
      g.lineCap = 'butt';
      if (body > 0) {
        g.globalAlpha = base * body;
        g.beginPath(); g.moveTo(r0 * Math.cos(a), r0 * Math.sin(a)); g.lineTo(r1 * Math.cos(a), r1 * Math.sin(a));
        if (x.kind === 'odd') { g.setLineDash([U(2), U(3)]); g.lineWidth = U(2); } else { g.setLineDash([]); g.lineWidth = sw; }
        g.strokeStyle = ink(x); g.stroke(); g.setLineDash([]);
      }
      if (sweep > 0.02) {
        const rt = r1 - Math.min(sw, r1 - r0) / 2;
        g.lineWidth = Math.max(1.5, Math.min(sw, r1 - r0) * 0.7);
        g.strokeStyle = ink(x);
        if (sweep >= Math.PI * 2 - 1e-3) {
          g.globalAlpha = base * 0.85;
          g.beginPath(); g.arc(0, 0, rt, 0, Math.PI * 2); g.stroke();
        } else {
          for (let k = 0; k < 10; k++) {
            g.globalAlpha = base * (1 - k / 10) * 0.9;
            g.beginPath(); g.arc(0, 0, rt, a - sweep * (k + 1) / 10, a - sweep * k / 10); g.stroke();
          }
        }
      }
      g.globalAlpha = base;
    };
    // Words round the band, centred on the top; `fit` sizes the type for the
    // whole of a text that is still being typed.
    const band = (g, text, a, th, fit) => {
      const rb = U(171), track = 0.06, base = g.globalAlpha;
      let fs = U(28);
      const setF = () => { g.font = 'italic 500 ' + fs.toFixed(2) + 'px ' + DISK_SERIF; };
      const widthOf = (t) => Array.from(t).reduce((w, ch) => w + g.measureText(ch).width + fs * track, 0) - fs * track;
      setF();
      const maxArc = rb * Math.PI * 200 / 180;
      let tw = widthOf(fit || text);
      if (tw > maxArc) { fs *= maxArc / tw; setF(); tw = widthOf(fit || text); }
      g.save(); g.rotate(th); g.globalAlpha = base * a;
      g.fillStyle = DISK.ULTRA; g.textBaseline = 'alphabetic'; g.textAlign = 'left';
      let at = -tw / 2;
      for (const ch of Array.from(text)) {
        const cw = g.measureText(ch).width, ang = -Math.PI / 2 + (at + cw / 2) / rb;
        g.save(); g.rotate(ang + Math.PI / 2); g.translate(0, -rb); g.fillText(ch, -cw / 2, 0); g.restore();
        at += cw + fs * track;
      }
      g.restore();
    };
    const hub = (g, big, sub, th) => {
      g.save(); g.rotate(th);
      g.fillStyle = DISK.CARD; g.strokeStyle = DISK.ULTRA; g.lineWidth = U(1.5);
      g.beginPath(); g.arc(0, 0, U(64), 0, Math.PI * 2); g.fill(); g.stroke();
      let fs = U(78);
      const setF = () => { g.font = fs.toFixed(2) + 'px Anton, Impact, sans-serif'; };
      setF();
      if (g.measureText(big).width > U(106)) { fs *= U(106) / g.measureText(big).width; setF(); }
      const m = g.measureText(big);
      const asc = m.actualBoundingBoxAscent || fs * 0.7, desc = m.actualBoundingBoxDescent || 0;
      const top = -(asc + desc + 15) / 2;
      g.fillStyle = DISK.ULTRA; g.textAlign = 'center'; g.textBaseline = 'alphabetic';
      g.fillText(big, 0, top + asc);
      g.font = "10px 'Space Mono', monospace";
      try { g.letterSpacing = '1px'; } catch (e) { /* older canvas */ }
      g.fillText(sub, 0, top + asc + desc + 15);
      try { g.letterSpacing = '0px'; } catch (e) { /* older canvas */ }
      g.restore();
    };
    // The pressed record: solid ink with fine grooves, each change a groove
    // of its own, a red label with the version, a spindle hole, and the light
    // across it, which does not turn with it.
    const title = `v${version} · ${label}`, labelWord = label.toUpperCase();
    const modWord = ((S.session && S.session.modName) || '').toUpperCase() + ' · 33⅓';
    const vinyl = (g, th) => {
      g.fillStyle = DISK.ULTRA;
      g.beginPath(); g.arc(0, 0, rim, 0, Math.PI * 2); g.fill();
      g.strokeStyle = 'rgba(217,216,210,0.16)'; g.lineWidth = 0.8;
      for (let r = U(72); r < rim - 5; r += 3.2) { g.beginPath(); g.arc(0, 0, r, 0, Math.PI * 2); g.stroke(); }
      g.strokeStyle = 'rgba(217,216,210,0.45)'; g.lineWidth = 1.2;
      g.beginPath(); g.arc(0, 0, rim - 3, 0, Math.PI * 2); g.stroke();
      for (const x of all) {
        g.strokeStyle = x.kind === 'down' ? DISK.SCAR : 'rgba(217,216,210,0.85)';
        g.lineWidth = 1.6;
        g.beginPath(); g.arc(0, 0, U(72 + x.len * 92) - U(4), 0, Math.PI * 2); g.stroke();
      }
      for (const a0 of [-Math.PI * 0.32, Math.PI * 0.68]) {
        const gr = g.createRadialGradient(0, 0, U(70), 0, 0, rim);
        gr.addColorStop(0, 'rgba(217,216,210,0)'); gr.addColorStop(0.5, 'rgba(217,216,210,0.13)'); gr.addColorStop(1, 'rgba(217,216,210,0.04)');
        g.fillStyle = gr;
        g.beginPath(); g.moveTo(0, 0); g.arc(0, 0, rim, a0 - 0.22, a0 + 0.22); g.closePath(); g.fill();
      }
      g.save(); g.rotate(th);
      g.fillStyle = DISK.SCAR;
      g.beginPath(); g.arc(0, 0, U(66), 0, Math.PI * 2); g.fill();
      g.strokeStyle = DISK.SOOT; g.lineWidth = 1; g.setLineDash([2, 3]);
      g.beginPath(); g.arc(0, 0, U(58), 0, Math.PI * 2); g.stroke(); g.setLineDash([]);
      g.fillStyle = DISK.SOOT; g.textAlign = 'center'; g.textBaseline = 'alphabetic';
      g.font = U(34).toFixed(1) + 'px Anton, Impact, sans-serif';
      g.fillText('V' + version, 0, -U(12));
      let fs = 9;
      g.font = "700 9px 'Space Mono', monospace";
      if (g.measureText(labelWord).width > U(96)) { fs *= U(96) / g.measureText(labelWord).width; g.font = '700 ' + fs.toFixed(2) + "px 'Space Mono', monospace"; }
      g.fillText(labelWord, 0, U(26));
      g.font = "7px 'Space Mono', monospace";
      g.fillText(modWord, 0, U(40));
      g.fillStyle = DISK.CARD;
      g.beginPath(); g.arc(0, 0, 4, 0, Math.PI * 2); g.fill();
      g.restore();
    };

    const frame = (now) => {
      if (!ov.isConnected) return;
      // Away from Changes it goes on unseen, so the save still lands.
      ov.style.visibility = document.documentElement.dataset.view === 'changes' ? '' : 'hidden';
      const t = clock(now), extra = held(now);
      const g = ov.getContext('2d');
      g.setTransform(dpr, 0, 0, dpr, 0, 0);
      g.clearRect(0, 0, W, H);
      const th = thetaAt(t, extra), om = omegaAt(t);
      const sweep = Math.min(Math.PI * 2, om * (Math.PI * 2 / Wmax));
      const vinylA = clamp((t - T.press0) / 0.08);
      const sq = t >= T.press0 ? 1 - 0.035 * Math.sin(Math.PI * clamp((t - T.press0) / 0.35)) : 1;
      const e = Math.pow(clamp((t - T.out0) / T.outT), 3);
      const dx = e * (W - CX + rim + 80), dy = -e * 36;
      // the old disk, labels and all, going as the press begins
      const snapA = 1 - clamp(t / T.labFade);
      if (snapA > 0) { g.globalAlpha = snapA; g.drawImage(snap, rc.left, rc.top, rc.width, rc.height); g.globalAlpha = 1; }
      // crop marks, printed round the record at the impression
      if (t >= T.press0 + 0.08) {
        const L = 22 * ease((t - T.press0 - 0.08) / 0.3), fade = 1 - clamp((t - T.settle) / T.fade), r0 = rim + 28;
        g.globalAlpha = fade; g.strokeStyle = DISK.ULTRA; g.lineWidth = 1.5; g.beginPath();
        for (const [sx, sy] of [[-1, -1], [1, -1], [-1, 1], [1, 1]]) {
          const x = CX + sx * r0, y = CY + sy * r0;
          g.moveTo(x + sx * 6, y); g.lineTo(x + sx * (6 + L), y);
          g.moveTo(x, y + sy * 6); g.lineTo(x, y + sy * (6 + L));
        }
        g.stroke(); g.globalAlpha = 1;
      }
      // the record
      if (e < 1) {
        g.save();
        g.translate(CX + dx, CY + dy); g.scale(sq, sq);
        g.globalAlpha = 1 - snapA * 0.999;
        if (vinylA < 1) {
          paper(g, th, clamp(om / Wmax));
          for (const x of all) {
            let a;
            if (x.b === pick) a = x.a0 + (x.A - x.a0) * ease((t - T.g0) / T.gFly);
            else if (t >= launch(x) + T.gFly) a = x.A;
            else continue;
            spoke(g, x, a + th, sweep);
          }
          const oldA = 1 - clamp((t - T.name0) / (T.name1 - T.name0));
          if (oldA > 0) band(g, info.name, oldA, th);
          const typed = Math.floor(clamp((t - T.name1) / (T.type1 - T.name1)) * title.length + 1e-6);
          if (typed > 0) band(g, title.slice(0, typed), 1, th, title);
          const landed = all.filter((x) => x.b !== pick && t >= launch(x) + T.gFly).length;
          const n = cards[pick]._acid.changes.length + landed;
          hub(g, String(n), n === 1 ? 'EDIT' : 'EDITS', th);
        }
        if (vinylA > 0) { g.globalAlpha = vinylA; vinyl(g, th); }
        g.restore();
      }
      // the changes in flight, off the rail and onto the record
      for (const x of all) {
        if (x.b === pick) continue;
        const q = (t - launch(x)) / T.gFly;
        if (q <= 0 || q >= 1) continue;
        const k = ease(q), rM = U(72 + x.len * 46), p0 = from[x.b];
        const p1 = [CX + Math.cos(x.A) * rM, CY + Math.sin(x.A) * rM];
        const c = [(p0[0] + p1[0]) / 2, Math.min(p0[1], p1[1]) - 150 - 40 * (x.fly % 3)];
        const bx = (1 - k) * (1 - k) * p0[0] + 2 * (1 - k) * k * c[0] + k * k * p1[0];
        const by = (1 - k) * (1 - k) * p0[1] + 2 * (1 - k) * k * c[1] + k * k * p1[1];
        const len = U(x.len * 92);
        g.save(); g.translate(bx, by); g.rotate(x.A * k);
        g.strokeStyle = ink(x); g.lineCap = 'butt';
        if (x.kind === 'odd') { g.setLineDash([U(2), U(3)]); g.lineWidth = U(2); } else g.lineWidth = sw;
        g.beginPath(); g.moveTo(-len / 2, 0); g.lineTo(len / 2, 0); g.stroke();
        g.restore();
      }
      // the rail: a card's line is struck once its changes have left it
      cards.forEach((k, b) => {
        const r = rails.get(k);
        if (r && !r.classList.contains('is-pressed') && t >= Math.min(...all.filter((x) => x.b === b).map(launch))) {
          r.classList.add('is-pressed');
        }
      });
      // The old list leaves with the record. The fresh comparison is drawn
      // at settle, once the save has finished; never flash the saved rows.
      if (t >= T.out0 && !st.out) {
        st.out = true;
        ++diffRenderSeq;
        const view = $('#diffView');
        view._cards = null;
        view.querySelectorAll(':scope > .diff-toolbar, :scope > .diff-columns').forEach((n) => n.remove());
      }
      if (t >= T.settle && st.onSettle) { const go = st.onSettle; st.onSettle = null; go(); }
      if (t >= T.settle + T.fade) stop();
    };
    const stop = () => {
      pace.drop(frame);
      ov.remove();
    };
    // The first frame now: the page's disk is already hidden under it.
    frame(performance.now());
    pace.add(frame, 60);
    return {
      /** The file is written: the press may come down. */
      saved() {
        st.saved = true;
        if (st.holdAt) { st.hold += performance.now() - st.holdAt; st.holdAt = 0; }
        // Never deadlock Save if the window lost focus while saving (pace paused).
        if (document.hidden || !document.hasFocus()) {
          stop();
          if (st.onSettle) { const go = st.onSettle; st.onSettle = null; go(); }
        }
      },
      /** When the record is out of the sleeve and the page may be drawn again. */
      settled: new Promise((r) => { st.onSettle = r; }),
      /** The page is drawn again: the fresh disk comes in, the card and the
       *  version at the foot of the rail are stamped. */
      landed() {
        $('#diffView').classList.remove('is-pressing');
        const fresh = $('#diffView > .ac-rose-col .ac-disk');
        if (fresh) fresh.classList.add('is-fresh');
        const verstamp = $('#viewChanges .ac-verstamp');
        if (verstamp) verstamp.classList.add('is-fresh');
        const card = $('#diffView > .ac-rose-col .ac-cta');
        if (card) {
          const d = new Date(), MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
          const stamp = el('span', 'ac-cta-stamp', `Pressed · v${version} · ${String(d.getDate()).padStart(2, '0')} ${MON[d.getMonth()]}`);
          stamp.setAttribute('aria-hidden', 'true');
          card.append(stamp);
        }
      },
      /** The save failed: the press is called off and the page is as it was. */
      abort() {
        stop();
        info.cv.style.visibility = '';
        $('#diffView').classList.remove('is-pressing');
        $$('#diffIndex .rail-item.is-pressed').forEach((r) => r.classList.remove('is-pressed'));
      },
    };
  }

  /** The red card: the one thing to do next with what the page is showing.
   *  The two scopes are the two questions the Changes view answers, and each
   *  has its own verb: Unsaved is what the next version will hold, so the
   *  card saves it, named right there; Whole mod is what an install puts in
   *  the game, so the card installs -- the saved version, which is why it
   *  says so when unsaved changes would be left out. In this look this card
   *  is where saving happens: the top bar has no Save button. */
  function ctaCard() {
    const s = S.session || {};
    const c = S.changeCounts || {};
    const n = c.session || 0;
    const next = nextVersion();
    const saving = S.diffScope === 'session';
    const card = el('section', 'ac-cta ' + (saving ? 'is-save' : 'is-install'));
    const kicker = el('span', 'ac-cta-kicker');
    const line = el('p', 'ac-cta-line');
    // The concept's card: two crosses and a ring over it, an arrow up its
    // right edge (print only).
    const top = el('div', 'ac-cta-top');
    top.setAttribute('aria-hidden', 'true');
    const ring = svgEl('svg', { width: 36, height: 36, viewBox: '0 0 36 36' });
    ring.append(svgEl('circle', { cx: 18, cy: 18, r: 16.5 }));
    top.append(el('span', 'ac-cta-xx', '✕✕'), ring);
    const up = svgEl('svg', { class: 'ac-cta-arrow', width: 12, height: 150, viewBox: '0 0 12 150', 'aria-hidden': 'true' });
    up.append(svgEl('path', { d: 'M6 150 V3 M1.5 11 L6 2.5 L10.5 11' }));
    card.append(top, kicker, line, up);
    const scopeLink = (scope, text) => {
      const b = el('button', 'ac-cta-link', text);
      b.type = 'button';
      b.onclick = () => { const seg = $(`#diffScope [data-scope="${scope}"]`); if (seg) seg.click(); };
      return b;
    };
    if (saving) {
      card.setAttribute('aria-label', 'Save version');
      kicker.textContent = `Save version · v${s.baseVersion} → v${next}`;
      if (!n) {
        line.textContent = `Nothing unsaved. v${s.baseVersion} is clean: edit a weapon and it lands here first.`;
        card.append(scopeLink('stock', `Whole mod: install v${s.baseVersion} →`));
        return card;
      }
      line.textContent = `The ${n} change${n === 1 ? '' : 's'} listed here, written as v${next}. Nothing else.`;
      const form = el('form', 'ac-cta-form');
      const name = el('input');
      name.name = 'label';
      name.required = true;
      name.placeholder = 'name it: buffed SMGs';
      name.setAttribute('aria-label', `Name for v${next}`);
      const note = el('input');
      note.name = 'note';
      note.placeholder = 'why, if you like';
      note.setAttribute('aria-label', 'Note');
      const go = el('button', 'ac-cta-go', `Save v${next}`);
      go.type = 'submit';
      form.append(name, note, go);
      form.onsubmit = guard(async (e) => {
        e.preventDefault();
        if (!name.value.trim()) { name.focus(); return; }
        const label = name.value.trim();
        go.disabled = true;
        name.readOnly = true;
        note.readOnly = true;
        // The record is pressed while the file is written (pressRecord);
        // under reduced motion, or with no disk to press, it just saves.
        const press = pressRecord(next, label);
        go.textContent = press ? `Pressing v${next}…` : 'Saving…';
        try {
          await post('/session/save', { label, note: note.value.trim() });
        } catch (err) {
          if (press) press.abort();
          go.disabled = false;
          name.readOnly = false;
          note.readOnly = false;
          go.textContent = `Save v${next}`;
          throw err;
        }
        // The page is drawn again once the record is out of the sleeve.
        if (press) { press.saved(); await press.settled; }
        await refreshSession();
        await refreshChangeCount();
        toast(`Saved v${next}`, 'good');
        await renderDiff({ quiet: true });
        if (press) press.landed();
      });
      card.append(form);
      return card;
    }
    card.setAttribute('aria-label', 'Install');
    kicker.textContent = `Install · v${s.baseVersion} → the game`;
    line.textContent = `Writes v${s.baseVersion} into the game: ${c.stock || 0} change${c.stock === 1 ? '' : 's'} against stock.`
      + (n ? ` The ${n} unsaved ${n === 1 ? 'one is' : 'ones are'} not in it.` : '');
    const go = el('button', 'ac-cta-go', `Install v${s.baseVersion}`);
    go.type = 'button';
    go.onclick = () => $('#btnInstall').click();
    card.append(go);
    if (n) card.append(scopeLink('session', `Save the ${n} first →`));
    return card;
  }

  /** Deal the Changes view's cards into as many columns as fit (three at
   *  most), each to whichever column is shortest so far, so the paper packs
   *  tightly and still reads roughly left to right, top to bottom. One
   *  column was 1040px of a 2560px window. Heights are estimated from row
   *  counts, which needs no layout; the cards re-deal only when the number
   *  of columns would change. */
  const DIFF_COL_MIN = 620, DIFF_COL_GAP = 14;
  const diffColumns = (w) => Math.max(1, Math.min(3, Math.floor((w + DIFF_COL_GAP) / (DIFF_COL_MIN + DIFF_COL_GAP))));
  function layoutDiffCards(host, cards) {
    host._cards = cards;
    const n = diffColumns(host.clientWidth);
    host._cols = n;
    const box = el('div', 'diff-columns');
    box.dataset.n = String(n);
    const cols = Array.from({ length: n }, () => el('div', 'diff-col'));
    const load = new Array(n).fill(0);
    for (const card of cards) {
      const i = load.indexOf(Math.min(...load));
      cols[i].append(card);
      load[i] += 46 + 22 * card.querySelectorAll('.diff-row').length;
    }
    box.append(...cols);
    const old = host.querySelector(':scope > .diff-columns');
    if (old) old.replaceWith(box); else host.append(box);
    if (!host._ro && 'ResizeObserver' in window) {
      host._ro = new ResizeObserver(() => {
        if (host._cards && diffColumns(host.clientWidth) !== host._cols) layoutDiffCards(host, host._cards);
      });
      host._ro.observe(host);
    }
  }

  /** Ask before something destructive, in the app's own dialog rather than
   *  the browser's confirm(), which looks nothing like it and which the own
   *  window's engine may not show. Cancel is the default: it has the focus,
   *  and Escape, the close box and a click on Cancel all say no. */
  function confirmDanger({ title, body, action }) {
    const dlg = $('#dlgConfirm');
    $('#confirmTitle').textContent = title;
    $('#confirmBody').textContent = body;
    const go = $('#btnConfirmGo'), no = $('#btnConfirmCancel');
    go.textContent = action;
    return new Promise((resolve) => {
      let settled = false;
      const finish = (ok) => {
        if (settled) return;
        settled = true;
        go.removeEventListener('click', yes);
        no.removeEventListener('click', nope);
        dlg.removeEventListener('close', nope);
        if (dlg.open) dlg.close();
        resolve(ok);
      };
      const yes = () => finish(true);
      const nope = () => finish(false);
      go.addEventListener('click', yes);
      no.addEventListener('click', nope);
      dlg.addEventListener('close', nope);
      dlg.showModal();
      no.focus();
    });
  }

  async function discard(targets, what) {
    const sc = DIFF_SCOPES[S.diffScope];
    // The scope goes with it: these descriptors say which field, not which
    // value to put back, so undoing an unsaved edit and discarding a mod's
    // change are the same request against a different baseline.
    const r = await post('/session/discard', { targets, scope: S.diffScope });
    toast(r.reverted === -1 ? sc.toastAll : `${sc.past} ${what}`, 'good');
    S.session = await api('/session');
    renderSessionChrome();
    // The edit surfaces are now showing stale numbers, so rebuild them.
    await loadWeapons();
    await refreshChangeCount();
    await renderDiff({ quiet: true });
  }

  function describeOp(c) {
    if (!c) return '-';
    return c.op === 'add' ? (c.value >= 0 ? '+' : '') + fmt(c.value)
      : c.op === 'mul' ? '×' + fmt(c.value) : '=' + fmt(c.value);
  }

  /** A delta/proficiency entry carries {op,value}; a master value is bare. */
  const showValue = (c, v) => (c.kind === 'delta' || c.kind === 'proficiency')
    ? describeOp(v) : (v === null || v === undefined ? '-' : fmt(v));

  function diffRow(c, key, selected, onToggle) {
    const r = el('div', 'diff-row');
    const box = el('input');
    box.type = 'checkbox';
    box.checked = selected.has(key);
    box.onchange = () => {
      box.checked ? selected.add(key) : selected.delete(key);
      r.classList.toggle('is-picked', box.checked);
      onToggle();
    };
    r.classList.toggle('is-picked', box.checked);

    // A value an attachment shares across guns is listed under each of them;
    // its row says so, since undoing it here undoes it on all of them.
    const label = c.kind === 'master' ? 'base weapon'
      : c.kind === 'delta' ? layerLabel(c.attachment) + (c.shared ? ` · all ${c.shared} guns` : '')
      : c.kind === 'proficiency' ? 'proficiency'
      : c.scope;

    const undo = el('button', 'stat-reset', '↺');
    undo.title = S.diffScope === 'session'
      ? 'Put this one field back to its saved value'
      : 'Discard this one change';
    undo.onclick = guard(() => discard(
      [c], `${c.field} on ${c.weapon || c.token || c.cls || 'this mod'}`));

    r.append(box, el('span', 'diff-scope', label), el('span', '', c.field),
      el('span', 'diff-from', showValue(c, c.from)),
      el('span', 'diff-to', showValue(c, c.to)));
    // Acid's table has the concept's fourth column: the change in percent.
    if (isAcid()) {
      const a = diffNum(c.from), b = diffNum(c.to);
      const p = a === null || b === null ? null : a === 0 ? (b === 0 ? 0 : null) : (b - a) / Math.abs(a) * 100;
      r.append(el('span', 'diff-pct' + (a !== null && b !== null ? (b > a ? ' is-up' : b < a ? ' is-down' : '') : ''),
        p === null ? (b === null ? '' : 'new') : (p > 0 ? '+' : '') + Math.round(p) + '%'));
    }
    r.append(undo);
    return r;
  }

  /* ── comparison tray ────────────────────────────────────────── */

  /** The first palette slot nobody in the comparison is using.
   *
   * Colours used to be handed out by position, so dropping one gun recoloured
   * every gun after it -- you look away for a second and the blue line is a
   * different weapon. A colour is claimed when a weapon joins the comparison
   * and released only when it leaves, which also keeps it identical on every
   * tab, since every tab reads the colour off the same entry.
   */
  function freeColor() {
    const used = new Set(S.compare.map((c) => c.color));
    const pool = Charts.PALETTE.filter((c) => c !== EDIT_COLOR
      && !(isFieldUnit() && FU_NEAR_EDIT.has(c)));
    for (const c of pool) if (!used.has(c)) return c;
    return pool[S.compare.length % pool.length];
  }

  function toggleCompare(weapon, atts) {
    const key = weapon + '|' + atts.join(',');
    const i = S.compare.findIndex((c) => c.key === key);
    if (i >= 0) S.compare.splice(i, 1);
    else {
      const w = S.weapons.find((x) => x.name === weapon);
      S.compare.push({
        key, weapon, attachments: atts,
        label: (w ? (w.display || w.name) : weapon) + (atts.length ? ' + ' + atts.join('+') : ''),
        color: freeColor(),
      });
    }
    renderMode();
  }

  /** Everything that has to follow a change to the comparison set. */
  async function afterCompareChange() {
    renderMode();
    renderTree();
    await loadCompareStats();
    if (S.tab === 'stats') renderStats();
    else await refreshCharts();
  }

  /* There was a tray on the right for the comparison; the sticky legends list
     every compared gun and the weapon list marks them, so of what only it
     could do, pinning the edited gun lives in the legends and clearing beside
     the list's mode switch (#btnClearCompare). */

  /** Pin the gun in the editor, attachments and all, so it stays when you
   *  edit another -- the weapon list pins guns bare. Placed after its entry. */
  function legendPin() {
    const b = el('button', 'btn btn-ghost btn-sm legend-pin', 'Pin');
    b.type = 'button';
    b.title = 'Keep this one in the comparison when you edit another gun';
    b.onclick = guard(async () => {
      toggleCompare(S.weapon.name, S.attachments.slice());
      await afterCompareChange();
    });
    return b;
  }

  /** Whether a chart target is the gun open in the editor, attachments and all. */
  const isEditorTarget = (t) => !!S.weapon && t.weapon === S.weapon.name
    && (t.attachments || []).join(',') === S.attachments.join(',');

  /** How the weapon in the editor is being used, shared by every target. */
  function chartExtras() {
    return {
      proficiencies: S.profs,
      dualWield: S.chartOpts.shared.dualWield,
      oneHandOnly: S.chartOpts.shared.oneHandOnly,
    };
  }

  const compareKey = (weapon, atts) => weapon + '|' + atts.join(',');

  /** The comparison key of whatever is open in the editor, attachments and all.
   *  Matching on the weapon name alone hid a pinned bare gun while you edited
   *  the silenced version of it -- a comparison worth seeing. */
  const selfKey = () => (S.weapon ? compareKey(S.weapon.name, S.attachments) : null);

  /** Orange belongs to the gun open in the editor, and to nothing else.
   *
   *  Colours used to be handed out first-free to everyone, so the edited gun
   *  took orange while it was alone and the first gun pinned beside it took
   *  orange away -- the graph you were looking at changed colour the moment
   *  you added something to compare it with. Pinned guns now draw from the rest
   *  of the palette, and whichever gun is in the editor is orange, pinned or
   *  not: edit a pinned gun and it turns orange, and the one you left goes back
   *  to the colour it was pinned with. */
  const EDIT_COLOR = Charts.PALETTE[0];
  // In the Field Unit look the gun in the editor is the lit phosphor trace on
  // every scope, the same green as a knob's arc: only live values glow.
  const FU_EDIT_COLOR = '#B7F24A';
  const ACID_EDIT_COLOR = '#C6FF2E';
  const editColor = () => (isFieldUnit() ? FU_EDIT_COLOR : isAcid() ? ACID_EDIT_COLOR : EDIT_COLOR);
  // Pinned guns keep away from it there; these two read as the same green on black.
  const FU_NEAR_EDIT = new Set(['#56c271', '#9ab04b']);
  const colorOf = (c) => (c.key === selfKey() ? editColor() : c.color);

  /**
   * The gun currently open in the editor, as a chart series.
   *
   * It rides along with the pinned comparison rather than replacing it, so you
   * can hold a reference group and walk down the weapon list seeing each gun
   * against the same yardstick. It is transient by nature: picking another gun
   * to edit swaps it out, where a pinned entry stays until you remove it.
   *
   * Returns null when there is nothing to add -- no weapon open, or this exact
   * weapon-and-attachment combination is already pinned, in which case a second
   * identical series would just draw on top of the first.
   */
  function editingTarget() {
    if (!S.weapon) return null;
    if (S.compare.some((c) => c.key === compareKey(S.weapon.name, S.attachments))) return null;
    const bits = S.attachments.map(attLabel).concat(S.profs.map(layerLabel));
    return Object.assign({
      weapon: S.weapon.name,
      attachments: S.attachments,
      label: (S.weapon.display || S.weapon.name) + (bits.length ? ' + ' + bits.join(' + ') : ''),
      color: editColor(),
      editing: true,
    }, chartExtras());
  }

  // The edited gun is drawn beside the pinned set in both modes. It used to be
  // dropped in Compare mode once anything was pinned, on the theory that the
  // list being curated was the whole picture -- which meant that picking guns
  // to compare against the one you were editing took that gun off the chart.
  // Clicking it in Compare mode pins it, and editingTarget() then stands down,
  // so it is never drawn twice.

  function chartTargets() {
    const extras = chartExtras();
    const pinned = S.compare.map((c) => Object.assign({
      weapon: c.weapon, attachments: c.attachments, label: c.label,
      color: colorOf(c) }, extras));
    const mine = editingTarget();
    return mine ? pinned.concat([mine]) : pinned;
  }

  /* ── charts ─────────────────────────────────────────────────── */

  /** The three analyses, so a caller can name one rather than branch on it.
   *
   *  They are three requests because they are three simulations, not because
   *  they are three tabs -- the Graphs tab draws all of them at once, and a
   *  stat drawer picks whichever one its rows feed. */
  const ANALYSIS = {
    recoil: { path: '/analysis/recoil', opts: () => S.chartOpts.recoil,
              paint: (d, o) => paintRecoil(d, o) },
    spread: { path: '/analysis/spread', opts: () => S.chartOpts.spread,
              paint: (d, o) => paintSpread(d, o) },
    damage: { path: '/analysis/damage', opts: () => S.chartOpts.damage,
              paint: (d, o) => paintDamage(d, o) },
  };

  /**
   * Everything a response depends on, as a string.
   *
   * Weapon stats are the one input not in here, because they are not something
   * the front end can hash -- so `S.dataStamp` stands in for them and is bumped
   * whenever the session changes. Getting that wrong is how a chart ends up
   * quietly showing yesterday's numbers, so it is bumped generously.
   */
  function sigOf(kind, targets) {
    return JSON.stringify([
      S.dataStamp,
      targets.map((t) => [t.weapon, t.attachments, t.label, t.color]),
      ANALYSIS[kind].opts(), S.profs, S.chartOpts.shared,
    ]);
  }

  /** Fetch an analysis, or hand back the one already in memory if it still
   *  answers the same question. The stats tab draws two or three of these at
   *  once, and refetching all of them every time a drawer opens is wasteful. */
  async function ensureData(kind, targets) {
    const ghosts = stockGhosts(kind, targets);
    const all = ghosts.size ? targets.concat(Array.from(ghosts.values(), (g) => g.target)) : targets;
    const sig = sigOf(kind, all);
    const held = S.chartData[kind];
    if (held && held.sig === sig) return held;
    const a = ANALYSIS[kind];
    const r = await post(a.path, Object.assign({ targets: all }, a.opts()));
    const d = { r, colors: targetColors(all), sig,
                ghosts: new Map(Array.from(ghosts, ([label, g]) => [label, g.of])) };
    S.chartData[kind] = d;
    return d;
  }

  /** The Field Unit scopes' dashed "stock" trace: the gun in the editor as the
   *  stock game had it, same attachments and proficiencies, drawn dim under
   *  the live one. Damage charts only (damage, shots and time to kill), where
   *  "what did I change" is one line against another. Keyed by its own label,
   *  pointing at the gun it shadows, so hiding that gun hides its ghost. */
  const FU_STOCK_COLOR = '#5E8A1F';
  // Acid draws it too, in the drawing's grey, as the concept's dashed stock line.
  const ACID_STOCK_COLOR = '#A8A8A2';
  function stockGhosts(kind, targets) {
    const out = new Map();
    if (kind !== 'damage' || !hasInstruments()) return out;
    const t = targets.find((x) => x.color === editColor());
    if (!t) return out;
    const label = t.label + ' · stock';
    out.set(label, { of: t.label, target: Object.assign({}, t, {
      label, color: isAcid() ? ACID_STOCK_COLOR : FU_STOCK_COLOR, baseline: 'stock', editing: false }) });
    return out;
  }

  /** Anything that changes a weapon invalidates every cached analysis. */
  function touchData() { S.dataStamp++; }

  // Every fetch is stamped, and only the newest one is allowed to paint. Five
  // compared weapons take long enough to compose that a burst of edits can see
  // its responses come back out of order, and the loser used to win.
  let chartSeq = 0;
  const stale = (seq) => seq !== chartSeq;

  //: Every analysis the Graphs tab draws, in the order its sections appear.
  const GRAPH_KINDS = ['recoil', 'spread', 'damage'];

  /**
   * Bring the Graphs tab up to date.
   *
   * The three requests go out together rather than one after another: they are
   * independent simulations answered on separate threads, so waiting for the
   * recoil cloud before asking about damage only made the tab slower. Only one
   * of the three usually costs anything anyway -- `ensureData` serves the other
   * two from memory, because a spread control cannot change a damage curve.
   */
  async function refreshCharts() {
    const targets = chartTargets();
    if (!targets.length) return;
    renderDataGap();
    if (S.tab === 'stats') return drawStatsCharts();
    if (S.tab !== 'graphs') return;
    const seq = ++chartSeq;
    paintLegend(targets);
    const held = await Promise.all(GRAPH_KINDS.map(
      (k) => ensureData(k, targets).catch((e) => ({ error: e }))));
    if (stale(seq)) return;
    let failed = null;
    GRAPH_KINDS.forEach((kind, i) => {
      const d = held[i];
      // One analysis failing must not blank the other two.
      if (d.error) { failed = failed || d.error; return; }
      ANALYSIS[kind].paint(d, {});
    });
    // A tall card's canvas takes the card's stretch (surface() in charts.js),
    // and the stretch is only right once its neighbours are drawn: the first
    // chart in a section saw them at the browser's default canvas size and
    // drew 621px tall in a 424px box. So a section whose box has since moved
    // is painted once more, animations carrying on rather than restarting.
    GRAPH_KINDS.forEach((kind, i) => {
      if (held[i].error) return;
      const off = $$(`#${GRAPH_SECTION[kind]} .chart-fill`).some((box) => {
        const cv = box.querySelector('canvas');
        return cv && Math.abs(cv.clientHeight - Math.floor(box.getBoundingClientRect().height)) >= 1;
      });
      if (off) ANALYSIS[kind].paint(held[i], { resume: true });
    });
    if (failed) toast(failed.message, 'bad');
  }

  /**
   * Where a paint call draws and how big.
   *
   * `prefix` picks the canvases: 'chart' is the Graphs tab's full-size set,
   * 'stats' the compact copies beside the stat drawers.
   */
  function mount(opt, name) { return $('#' + ((opt && opt.prefix) || 'chart') + name); }

  const hgt = (opt, key, full) => ((opt && opt.heights && opt.heights[key]) || full);

  /** The series to draw: everything the legend has not muted. Read from state
   *  rather than passed in, so every mount agrees without being told. */
  function shownSeries(d) {
    const of = d.ghosts || new Map();
    return d.r.series.filter((s) => !S.hiddenSeries.has(s.label)
      && !(of.has(s.label) && S.hiddenSeries.has(of.get(s.label))));
  }

  /** Redraw whichever tab is showing from the responses already in hand -- no
   *  server round trip. Used by legend hover, which must feel instant and must
   *  not disturb the bloom or burst animation's clock. */
  function repaintCharts() {
    if (S.tab === 'graphs') {
      for (const kind of GRAPH_KINDS) {
        const d = S.chartData[kind];
        if (d) ANALYSIS[kind].paint(d, { resume: true });
      }
    } else if (S.tab === 'stats' && S._stats) {
      // Only the drawers that are open: a canvas inside a closed <details> has
      // no width, and the charts in there are not being looked at anyway.
      for (const g of S._stats.groups) {
        if (!g.charts || !g.details.open) continue;
        const d = S.chartData[g.charts.kind];
        if (d) ANALYSIS[g.charts.kind].paint(
          d, Object.assign({ resume: true }, groupMount(g.charts)));
      }
      if (rail && rail.root.isConnected) {
        for (const kind of RAIL_KINDS) {
          const d = S.chartData[kind];
          if (d) ANALYSIS[kind].paint(d, Object.assign({ resume: true }, RAIL_MOUNTS[kind]));
        }
      }
    }
  }

  /** Lift one weapon above the others while the pointer is on its legend
   *  entry. One highlight for the app, so this reaches every chart on either
   *  tab -- and both legends, which show it as the lit entry. */
  function setHighlight(label) {
    if (S.highlight === label) return;
    S.highlight = label;
    $$('.chart-legend .legend-entry').forEach((e) => {
      e.classList.toggle('is-lit', !!label && e.dataset.label === label);
    });
    repaintCharts();
  }

  function colorFor(i) { return Charts.PALETTE[i % Charts.PALETTE.length]; }

  /** Stable label -> colour for the current chart targets.
   *
   * The colour rides on the target itself, claimed once when the weapon joined
   * the comparison, so recoil, spread, damage and the stat rows all agree and
   * nothing is recoloured by a weapon leaving the list.
   */
  function targetColors(targets) {
    const m = new Map();
    targets.forEach((t, i) => m.set(t.label, t.color || colorFor(i)));
    return m;
  }

  /**
   * Draw the one legend that governs every chart.
   *
   * Built from the chart targets rather than from a response, so it is up
   * before the first simulation comes back and does not disappear if one of
   * the three fails. Clicking an entry mutes that weapon everywhere it is
   * drawn -- all ten charts here and the copies beside the stat rows.
   */
  function paintLegend(targets) {
    const host = $('#graphsLegend');
    const hidden = S.hiddenSeries;
    const colors = targetColors(targets);
    host.innerHTML = '';
    // One weapon needs no legend: the title already names it, and neither
    // gesture means anything with nothing to bring it in front of. The stats
    // tab's bar hides on the same rule. The exception is a lone weapon that is
    // muted -- left over when the others leave the comparison after it was
    // hidden -- because the legend is the only way to show it again.
    const lone = targets.length === 1 && !hidden.has(targets[0].label);
    host.hidden = !targets.length || lone;
    if (host.hidden) return;

    host.append(el('span', 'legend-title', 'Weapons'));
    for (const t of targets) {
      host.append(legendEntry(t, colors.get(t.label) || colorFor(0)));
      if (S.compare.length && isEditorTarget(t) && editingTarget()) host.append(legendPin());
    }
    if (targets.length > 1) {
      host.append(el('span', 'legend-hint', 'hover to bring to front · click to show or hide'));
    }
    // A muted weapon must not stay highlighted, or the charts dim everything.
    if (S.highlight && hidden.has(S.highlight)) S.highlight = null;
  }

  /**
   * One weapon in a legend, wherever that legend is drawn.
   *
   * Both legends carry the same two gestures, so they are one piece of code:
   * hover lifts this weapon above the others everywhere it appears, and a click
   * takes it out of the picture until you click it again. Muting is deliberately
   * not the same as unpinning it -- the colour is held, the entry
   * stays put, and nothing is recoloured while you look at the rest.
   */
  function legendEntry(t, colour, tag) {
    const off = S.hiddenSeries.has(t.label);
    const entry = el('span', 'legend-entry' + (off ? ' is-off' : '')
      + (S.highlight === t.label ? ' is-lit' : ''));
    entry.dataset.label = t.label;
    const key = el('span', 'legend-key');
    key.style.color = colour;
    key.style.background = off ? 'transparent' : colour;
    entry.append(key, document.createTextNode(t.label));
    if (tag) entry.append(el('span', 'legend-tag', tag));
    entry.title = off ? 'Show this weapon' : 'Hide this weapon · hover to bring it to the front';
    entry.onclick = guard(async () => {
      off ? S.hiddenSeries.delete(t.label) : S.hiddenSeries.add(t.label);
      S.highlight = null;
      await afterLegendToggle();
    });
    if (!off) {
      entry.onmouseenter = () => setHighlight(t.label);
      entry.onmouseleave = () => setHighlight(null);
    }
    return entry;
  }

  /** Muting a weapon changes the charts on either tab, and on the stats tab it
   *  changes the rows as well -- which is a patch, not a rebuild. */
  async function afterLegendToggle() {
    if (S.tab !== 'stats') { await refreshCharts(); return; }
    if (S._stats && S.composed) updateStatRows();
    else renderCompareBar();
    scheduleStatsCharts(0);
  }

  /* ── animation gating ───────────────────────────────────────── */

  /**
   * An animated chart runs only while it is both wanted and on screen.
   *
   * Two different things stop a loop and they do not mean the same thing. You
   * paused it: a decision, and the chart should then show the finished picture
   * rather than a frozen half of one. Or you scrolled past it: nobody's
   * decision at all, so the clock is simply held and picked up where it was
   * when the chart comes back. Only the first belongs in a button.
   *
   * The second one is not a nicety. A stat drawer three screens up, the Graphs
   * tab's burst below the fold, four canvases at once -- all of them were
   * painting sixty times a second for nobody. Membership is keyed on the canvas
   * element, which is also how chart instances are keyed, so a rebuilt chart
   * column simply drops out (see the orphaned-loop trap in NOTES §4).
   */
  const anims = new Map();

  const animIO = ('IntersectionObserver' in window)
    ? new IntersectionObserver((rows) => {
      for (const row of rows) {
        const a = anims.get(row.target);
        if (!a || a.seen === row.isIntersecting) continue;
        a.seen = row.isIntersecting;
        applyAnim(row.target, a);
      }
    }, { threshold: 0 })
    : null;

  function applyAnim(canvas, a) {
    if (!canvas.isConnected) return;
    if (!a.wanted) a.ctl.pause();          // asked to stop: show the whole thing
    else if (a.seen) a.ctl.play();
    else a.ctl.park();                     // off screen: freeze, keep the clock
  }

  /**
   * Put one animated canvas under the gate, and bring it into line.
   *
   * `channel` names the animation rather than the canvas, because the same one
   * is drawn twice -- the Graphs tab's copy and a stat drawer's -- and pausing
   * is a statement about the animation, not about one picture of it.
   */
  function animate(canvas, channel, ctl, wanted) {
    if (!canvas) return;
    // Prune detached canvases so weapon/drawer switches never leak them.
    for (const [old] of Array.from(anims)) {
      if (!old.isConnected) {
        anims.delete(old);
        if (animIO) animIO.unobserve(old);
      }
    }
    let a = anims.get(canvas);
    if (!a) {
      // Optimistic until the observer reports back a frame later: a couple of
      // frames drawn off screen cost nothing, where starting parked would leave
      // a chart you are looking at sitting still until you scrolled it.
      a = { seen: true };
      anims.set(canvas, a);
      if (animIO) animIO.observe(canvas);
    }
    a.channel = channel; a.ctl = ctl; a.wanted = wanted;
    canvas.dataset.animClick = channel;
    applyAnim(canvas, a);
  }

  // Clicking an animated chart pauses or resumes it, the same as its caption's
  // button: one listener for every canvas that carries a channel, the Graphs
  // tab's and every stat drawer's alike.
  document.addEventListener('click', (e) => {
    const channel = e.target instanceof HTMLCanvasElement && e.target.dataset.animClick;
    if (channel) setAnimPlaying(channel, !animWanted(channel));
  });

  /** Every live canvas on one channel. Canvases the editor has since replaced
   *  are dropped here, which is the whole of this map's housekeeping. */
  function eachAnim(channel, fn) {
    for (const [canvas, a] of Array.from(anims)) {
      if (!canvas.isConnected) {
        anims.delete(canvas);
        if (animIO) animIO.unobserve(canvas);
        continue;
      }
      if (a.channel === channel) fn(canvas, a);
    }
  }

  const animWanted = (channel) => (channel === 'burst'
    ? S.chartOpts.recoil.animateBurst !== false
    : S.chartOpts.spread.animate !== false);

  /** Pause or resume one animation everywhere it is drawn. */
  function setAnimPlaying(channel, on) {
    if (channel === 'burst') S.chartOpts.recoil.animateBurst = on;
    else S.chartOpts.spread.animate = on;
    eachAnim(channel, (canvas, a) => { a.wanted = on; applyAnim(canvas, a); });
    syncAnimButtons();
  }

  /** Every copy of a play/pause button says the same thing, because there is
   *  only one thing for them to say. */
  function syncAnimButtons() {
    $$('[data-anim]').forEach((b) => {
      const on = animWanted(b.dataset.anim);
      b.textContent = on ? 'Pause' : 'Play';
      b.setAttribute('aria-pressed', String(on));
      b.title = on ? 'Stop the animation and show the whole thing'
                   : 'Play it again';
    });
  }

  // A new trigger pull: a fresh seed changes the cache key, so the burst is
  // re-simulated while everything else on the tab is served from memory.
  const rollAgain = guard(async () => {
    S.chartOpts.recoil.burstSeed = Math.floor(Math.random() * 1e9);
    await refreshCharts();
  });

  // `Charts.at`, not `Charts.bloom`: asking for a chart by kind reconfigures it,
  // and part of that is stopping its loop -- so Restart used to stop the very
  // animation it was restarting.
  const restartBloom = () => eachAnim('bloom', (c) => Charts.at(c).seek(0));

  /** The buttons in an animated panel's caption. */
  function animActions(channel) {
    const wrap = el('span', 'cap-actions');
    const play = el('button', 'btn btn-ghost btn-sm');
    play.dataset.anim = channel;
    play.onclick = () => setAnimPlaying(channel, !animWanted(channel));
    const again = el('button', 'btn btn-ghost btn-sm',
                     channel === 'burst' ? 'Fire again' : 'Restart');
    again.onclick = channel === 'burst' ? rollAgain : restartBloom;
    wrap.append(play, again);
    // It is not in the document yet, so it cannot be found by the sync pass.
    const on = animWanted(channel);
    play.textContent = on ? 'Pause' : 'Play';
    play.setAttribute('aria-pressed', String(on));
    return wrap;
  }

  // Cache of extracted 3D weapon + attachment meshes for Sight Preview's 3D modes.
  // Keyed by `${game}:${weapon}:${reticle}:${attachments}` so side-by-side
  // comparisons and 3D Iron Sights vs 3D Red Dot toggles work instantly.
  const sightModels = new Map();
  const sightRedDotAvail = new Map(); // `${game}:${weapon}` -> boolean
  const SIGHT_OPTIC_TAGS = new Set([
    'tag_red_dot', 'tag_eotech', 'tag_acog_2', 'tag_thermal_scope',
    'tag_hamr_hybrid', 'tag_cheytac_scope',
  ]);

  const FLAT_FIRE_ANIM = { fps: 30, frames: [[0, 0, 0, 0, 0, 0], [0, 0, 0, 0, 0, 0]] };
  const sightFireAnims = new Map(); // `${game}:${animLower}` -> { loading, anim }

  function getSwappedFireAnim(animName) {
    const nm = String(animName || '').trim().toLowerCase();
    const gameId = (S.session && S.session.game) || S.game || '';
    if (!nm || (gameId !== 'iw5' && gameId !== 't4')) return null;
    const key = `${gameId}:${nm}`;
    const hit = sightFireAnims.get(key);
    if (hit) return hit.anim || null;
    const entry = { loading: true, anim: null };
    sightFireAnims.set(key, entry);
    (async () => {
      try {
        const r = await api('/weaponart/' + gameId + '/fireanim/' + encodeURIComponent(nm));
        entry.anim = r && r.anim ? r.anim : null;
      } catch (e) {
        entry.anim = null;
      }
      entry.loading = false;
      if (entry.anim) {
        repaintCharts();
        if (S.tab === 'range' && S.range && S.weapon && S.composed) {
          const m = getSightModel(S.weapon.name, S.attachments, S.chartOpts.sight.reticle);
          if (m) S.range.setModel(resolveSightAsset(m, S.composed.stats), sightFigure());
        }
      }
    })();
    return null;
  }

  function resolveSightAsset(asset, stats) {
    if (!asset || !stats) return asset;
    let adsAnim = asset.adsFireAnim;
    let hipAnim = asset.hipFireAnim;
    if ('adsFireAnim' in stats) {
      const nm = String(stats.adsFireAnim || '').trim().toLowerCase();
      if (!nm || (asset.idleAnimName && nm === asset.idleAnimName)) {
        adsAnim = FLAT_FIRE_ANIM;
      } else if (nm !== (asset.adsFireAnimName || '')) {
        const swapped = getSwappedFireAnim(nm);
        if (swapped) adsAnim = swapped;
        else if (nm.includes('idle')) adsAnim = FLAT_FIRE_ANIM;
      }
    }
    if ('fireAnim' in stats) {
      const nm = String(stats.fireAnim || '').trim().toLowerCase();
      if (!nm || (asset.idleAnimName && nm === asset.idleAnimName)) {
        hipAnim = FLAT_FIRE_ANIM;
      } else if (nm !== (asset.hipFireAnimName || '')) {
        const swapped = getSwappedFireAnim(nm);
        if (swapped) hipAnim = swapped;
        else if (nm.includes('idle')) hipAnim = FLAT_FIRE_ANIM;
      }
    }
    if (adsAnim === asset.adsFireAnim && hipAnim === asset.hipFireAnim) return asset;
    return Object.assign({}, asset, { adsFireAnim: adsAnim, hipFireAnim: hipAnim });
  }

  function getSightModel(weaponName, attachments, reticleMode) {
    if (!weaponName || (S.game !== 'iw5' && S.game !== 't4')) return null;
    const mode = reticleMode === 'reddot3d' ? 'reddot3d' : 'irons3d';
    const atts = (attachments || []).slice().sort();
    const isT4 = S.game === 't4';
    // T4 attachments are baked into the gun's viewmodel and controlled per
    // variant via hideTags + variant adsUpAnim, so pass the active attachment
    // token as ?variant=... (honouring any selected attachment in the bar, or
    // falling back to Aperture Sight when toggling 3D aperture on a bare gun).
    let t4Variant = '';
    if (isT4) {
      if (atts.length > 0) {
        t4Variant = atts[0];
      } else if (mode === 'reddot3d' && S.weapon && S.weapon.name === weaponName
          && (S.weapon.attachments || []).includes('aperture')) {
        t4Variant = 'aperture';
      }
    }
    const key = isT4
      ? `${S.game}:${weaponName}:v:${t4Variant}`
      : `${S.game}:${weaponName}:${mode}:${atts.join(',')}`;
    const hit = sightModels.get(key);
    if (hit) return hit.asset || null;
    const entry = { loading: true, asset: null };
    sightModels.set(key, entry);
    (async () => {
      try {
        const vq = t4Variant ? '?variant=' + encodeURIComponent(t4Variant) : '';
        const plan = await api('/weaponart/' + S.game + '/weapon/' + encodeURIComponent(weaponName) + vq);
        if (plan.state !== 'ready' || !plan.mesh) {
          entry.loading = false;
          if (plan.state === 'extracting') {
            sightModels.delete(key);
            sightFireAnims.clear();
            setTimeout(() => {
              repaintCharts();
              if (S.tab === 'range' && S.range && S.weapon && S.weapon.name === weaponName) renderRange();
            }, 1500);
          }
          return;
        }
        const baseMesh = plan.viewMesh || plan.mesh;
        const baseModel = plan.viewModel || plan.model || weaponName;
        const attMap = plan.viewMesh ? (plan.viewAttachments || {}) : (plan.attachments || {});
        const reflexTok = Object.keys(attMap).find((t) => attMap[t] && attMap[t].tag === 'tag_red_dot');
        if (isT4) {
          const hasAp = !!(S.weapon && S.weapon.name === weaponName
            && (S.weapon.attachments || []).includes('aperture'));
          sightRedDotAvail.set(`${S.game}:${weaponName}`, hasAp);
        } else {
          sightRedDotAvail.set(`${S.game}:${weaponName}`, !!reflexTok);
        }

        const mesh = Object.assign({ name: baseModel }, baseMesh);
        let tokens = atts.filter((t) => attMap[t]);
        if (!isT4) {
          if (mode === 'reddot3d' && reflexTok) {
            // Force the gun's 3D red dot onto tag_red_dot (replacing any other optic).
            tokens = tokens.filter((t) => !SIGHT_OPTIC_TAGS.has(attMap[t].tag));
            tokens.push(reflexTok);
          } else if (mode === 'irons3d') {
            // Pure 3D iron sights: drop optic mounts while keeping silencers/underbarrels.
            tokens = tokens.filter((t) => !SIGHT_OPTIC_TAGS.has(attMap[t].tag));
          }
        }

        const mounts = [];
        let hasOptic = !!plan.opticKind;
        for (const t of tokens) {
          const info = attMap[t];
          try {
            const am = await modelMesh(info.model);
            if (am) {
              mounts.push({ tag: info.tag, mesh: Object.assign({ name: info.model }, am) });
              if (SIGHT_OPTIC_TAGS.has(info.tag)) hasOptic = true;
            }
          } catch (e) { /* skip missing attachment mesh */ }
        }
        entry.asset = {
          mesh, mounts, hasOptic, hasRedDot: isT4 ? (plan.opticKind === 'aperture') : !!reflexTok,
          hideTags: plan.hideTags || null,
          exactAdsPose: !!plan.exactAdsPose,
          opticKind: plan.opticKind || null,
          opticBone: plan.opticBone || null,
          adsOverlayShader: plan.adsOverlayShader || null,
          adsFireAnim: plan.adsFireAnim || null,
          hipFireAnim: plan.hipFireAnim || null,
          restPose: plan.restPose || null,
          hipPose: plan.hipPose || null,
          adsPose: plan.adsPose || null,
          adsFireAnimName: plan.adsFireAnimName || null,
          hipFireAnimName: plan.hipFireAnimName || null,
          idleAnimName: plan.idleAnimName || null,
        };
        entry.loading = false;
        syncSightButtons();
        repaintCharts();
        if (S.tab === 'range' && S.range && S.weapon && S.weapon.name === weaponName) {
          const curAtts = (S.attachments || []).slice().sort().join(',');
          if (curAtts === atts.join(',')) {
            S.range.setModel(resolveSightAsset(entry.asset, S.composed && S.composed.stats), sightFigure());
          }
        }
      } catch (e) {
        entry.loading = false;
      }
    })();
    return null;
  }

  function currentGunHasRedDot() {
    if (!S.weapon) return true;
    const k = `${S.game}:${S.weapon.name}`;
    if (sightRedDotAvail.has(k)) return sightRedDotAvail.get(k);
    if (S.game === 't4') {
      return (S.weapon.attachments || []).includes('aperture');
    }
    // Before model metadata loads, infer from the weapon's own attachment list.
    return (S.weapon.attachments || []).some((t) => t === 'reflex' || t.startsWith('reflex'));
  }

  function syncSightButtons() {
    const so = S.chartOpts.sight;
    const isT4 = S.game === 't4';
    const t4Att = isT4 && (S.attachments || []).length ? S.attachments[0] : '';
    const t4OpticLabel = t4Att === 'aperture' ? '3D aperture'
      : t4Att === 'telescopic' ? '3D telescopic'
      : t4Att === 'scoped' ? '3D scope' : '';
    const canRedDot = currentGunHasRedDot();
    if (!canRedDot && so.reticle === 'reddot3d') so.reticle = 'irons3d';
    const modeLabel = { combined: 'Combined', gun: 'Gun kick', view: 'View kick' };
    $$('[data-sight="mode"], #btnSightMode').forEach((b) => {
      b.textContent = modeLabel[so.channel] || 'Combined';
      b.classList.toggle('is-on', so.channel !== 'view');
    });
    $$('[data-sight="reticle"], #btnSightReticle').forEach((b) => {
      if (isT4 && t4OpticLabel) {
        b.disabled = true;
        b.textContent = t4OpticLabel;
        b.classList.add('is-on');
        b.title = 'Showing the selected attachment optic on the 3D weapon model';
        return;
      }
      const altLabel = isT4 ? '3D aperture' : '3D red dot';
      b.disabled = !canRedDot || (isT4 && !!t4Att);
      b.textContent = (!canRedDot || (isT4 && !!t4Att))
        ? '3D irons' : (so.reticle === 'reddot3d' ? altLabel : '3D irons');
      b.classList.toggle('is-on', canRedDot && !(isT4 && !!t4Att) && so.reticle === 'reddot3d');
      b.title = isT4
        ? (t4Att ? 'Showing selected attachment (clear attachment to preview Aperture Sight)'
          : canRedDot ? 'Switch between 3D iron sights and 3D Aperture Sight'
          : 'Aperture Sight is not available on this weapon')
        : (canRedDot
          ? 'Switch between 3D iron sights and 3D red-dot sight'
          : 'Red dot sight is not available on this weapon');
    });
    $$('[data-sight="hold"], #btnSightHold').forEach((b) => {
      b.setAttribute('aria-pressed', String(!!so.hold));
      b.classList.toggle('is-on', !!so.hold);
    });
    $$('[data-sight="speed"], #btnSightSpeed').forEach((b) => {
      b.textContent = so.speed + '×';
      b.classList.toggle('is-on', so.speed < 0.99);
    });
  }

  function cycleSightMode() {
    const order = ['combined', 'gun', 'view'];
    const cur = S.chartOpts.sight.channel || 'combined';
    S.chartOpts.sight.channel = order[(order.indexOf(cur) + 1) % order.length];
    syncSightButtons();
    repaintCharts();
  }
  function toggleSightReticle() {
    if (!currentGunHasRedDot()) return;
    S.chartOpts.sight.reticle = S.chartOpts.sight.reticle === 'reddot3d' ? 'irons3d' : 'reddot3d';
    syncSightButtons();
    repaintCharts();
    if (S.tab === 'range') renderRange();
  }
  function toggleSightHold() {
    S.chartOpts.sight.hold = !S.chartOpts.sight.hold;
    syncSightButtons();
    repaintCharts();
  }
  function cycleSightSpeed() {
    const speeds = [1, 0.5, 0.25];
    const i = speeds.indexOf(S.chartOpts.sight.speed);
    S.chartOpts.sight.speed = speeds[(i + 1) % speeds.length];
    syncSightButtons();
    repaintCharts();
  }

  /** Compact sight-preview action strip for the Stats drawer copy too. */
  function sightActions() {
    const wrap = animActions('burst');
    const mk = (kind, text, title, fn) => {
      const b = el('button', 'btn btn-ghost btn-sm', text);
      b.type = 'button';
      b.dataset.sight = kind;
      b.title = title;
      b.onclick = fn;
      return b;
    };
    const mode = mk('mode', 'Combined', 'Switch between combined, gun kick only, and view kick only', cycleSightMode);
    const ret = mk('reticle', '3D irons', 'Switch between 3D iron sights and 3D red-dot sight (when available)', toggleSightReticle);
    const hold = mk('hold', 'Hold aim', 'Counter the average climb like pulling down on the mouse', toggleSightHold);
    const spd = mk('speed', '1×', 'Cycle playback speed (1x / 0.5x / 0.25x)', cycleSightSpeed);
    wrap.prepend(mode, ret, hold, spd);
    // Sync initial state since the node isn't in the document yet.
    const so = S.chartOpts.sight;
    const canRedDot = currentGunHasRedDot();
    const modeLabel = { combined: 'Combined', gun: 'Gun kick', view: 'View kick' };
    mode.textContent = modeLabel[so.channel] || 'Combined';
    mode.classList.toggle('is-on', so.channel !== 'view');
    ret.disabled = !canRedDot;
    ret.textContent = !canRedDot ? '3D irons' : (so.reticle === 'reddot3d' ? '3D red dot' : '3D irons');
    ret.classList.toggle('is-on', canRedDot && so.reticle === 'reddot3d');
    hold.setAttribute('aria-pressed', String(!!so.hold));
    hold.classList.toggle('is-on', !!so.hold);
    spd.textContent = so.speed + '×';
    spd.classList.toggle('is-on', so.speed < 0.99);
    return wrap;
  }

  function sightFigure() {
    if (!ensureFigure()) return null;
    return isFieldUnit()
      ? (h, t) => S.figure.wire(h, t.accent, t.glow, 0.35)
      : (h, t) => S.figure.image(h, t.dim, true);
  }

  function currentEditLabel() {
    const t = editingTarget();
    if (t) return t.label;
    const pinned = S.compare.find((c) => c.key === selfKey());
    return pinned ? pinned.label : null;
  }

  function paintRecoil(d, opt) {
    const { r, colors } = d;
    const shown = shownSeries(d);
    const hi = S.highlight;
    const editLbl = currentEditLabel();
    const sync = ((opt && opt.prefix) || 'chart') + ':recoil';
    const ch = r.channel || S.chartOpts.recoil.channel || 'view';
    const chWords = { view: 'view kick', gun: 'gun kick (visual)', combined: 'combined recoil' };
    const chName = chWords[ch] || 'view kick';

    // Live first-person visual recoil & sight simulator
    const withBurst = shown.filter((s) => s.burst);
    const sightCanvas = mount(opt, 'RecoilSight');
    if (sightCanvas && Charts.sight) {
      if (!S.gameSettings) ensureGameSettings().then(() => repaintSightCharts());
      const so = S.chartOpts.sight;
      syncSightButtons();
      // Map each series label back to its weapon name + attachments so 3D Irons
      // and 3D Red Dot modes load the exact viewmodel & attachments per weapon.
      const tByLabel = new Map(chartTargets().map((t) => [t.label, t]));
      const sightInst = Charts.sight(sightCanvas).draw({
        height: hgt(opt, 'tall', 330),
        series: withBurst.map((s) => {
          const tgt = tByLabel.get(s.label);
          return {
            label: s.label,
            color: colors.get(s.label),
            editing: s.label === editLbl,
            adsZoomFov: (s.label === editLbl && S.composed && S.composed.stats)
              ? Number(S.composed.stats.adsZoomFov) || 50 : 50,
            model3d: tgt ? resolveSightAsset(
              getSightModel(tgt.weapon, tgt.attachments, so.reticle),
              s.label === editLbl && S.composed ? S.composed.stats : null,
            ) : null,
            burst: s.burst,
            mean: s.mean || s.shots,
          };
        }),
        gameSettings: S.gameSettings,
        channel: so.channel,
        sight: so.reticle,
        holdOnTarget: so.hold,
        speed: so.speed,
        distance: so.distance,
        ads: r.mode === 'ads',
        figure: sightFigure(),
        onLoop: rollBurst,
        highlight: hi,
        playing: false,
        resume: !!(opt && opt.resume),
      });
      if (withBurst.length) {
        let restartS = !(opt && opt.resume);
        animate(sightCanvas, 'burst', {
          play: () => {
            if (restartS) sightInst.seek(0);
            restartS = false;
            sightInst.setPlaying(true);
            prefetchBurst();
          },
          park: () => sightInst.stopAnim(),
          pause: () => sightInst.showAll(),
        }, animWanted('burst'));
      }
      const sn = mount(opt, 'SightNote');
      if (sn) {
        sn.textContent = withBurst.length >= 2
          ? 'side-by-side comparison · new pattern every loop'
          : withBurst.length
            ? `live 5 ms spring · peak visual kick ${Charts.fmtNum(withBurst[0].burst.peakGunPitchDeg)}°↑`
            : '';
      }
    }

    const cone = shown.map((s) => ({
      label: s.label, color: colors.get(s.label), path: true,
      points: (s.mean || s.shots).map((p) => ({ x: p.yaw, y: p.pitch, shot: p.shot })),
      cloud: shown.length <= 2 ? (s.cloud || []) : [],
      envelope: s.envelope || [],
    }));
    Charts.scatter(mount(opt, 'RecoilCone'), {
      height: hgt(opt, 'tall', 400), xLabel: 'horizontal offset (degrees)',
      yLabel: 'vertical offset (degrees)', yZero: false, highlight: hi, sync,
    }).draw(cone);

    // One trigger pull, at the gun's own rate. The envelope above is what the
    // weapon does on average; this is what it did that time, which is the only
    // thing a player ever actually sees.
    const burst = Charts.scatter(mount(opt, 'RecoilBurst'), {
      height: hgt(opt, 'tall', 400), xLabel: 'horizontal offset (degrees)',
      yLabel: 'vertical offset (degrees)', yZero: false, highlight: hi, sync,
      padB: 46,
    }).draw(withBurst.map((s) => ({
      label: s.label, color: colors.get(s.label), path: true,
      points: s.burst.points.map((p) => ({ x: p.yaw, y: p.pitch, shot: p.shot, t: p.t })),
    })));
    // Play it back at the gun's own rate, then hold the finished pattern for a
    // beat before going round again.
    const cycle = Math.max(0.3, ...withBurst.map((s) => s.burst.durationMs / 1000)) + 1.0;
    if (withBurst.length) {
      burst.opt.onLoop = rollBurst;
      // A fresh paint pulls the trigger again from the top; every later start
      // -- unpausing, or scrolling the chart back into view -- carries on from
      // where the clock was left.
      let restart = !(opt && opt.resume);
      animate(mount(opt, 'RecoilBurst'), 'burst', {
        play: () => {
          burst.play(cycle, !restart);
          restart = false;
          // Line the next pattern up now, so the swap at the wrap costs nothing.
          prefetchBurst();
        },
        park: () => burst.stopAnim(),
        pause: () => burst.showAll(),
      }, animWanted('burst'));
    }

    const bn = mount(opt, 'BurstNote');
    if (bn) {
      const first = withBurst[0];
      // A server started before this analysis existed still answers, just
      // without the burst -- and an empty chart looks like a bug rather than
      // stale code, so say which it is.
      const locked = S.chartOpts.recoil.lockBurst;
      bn.textContent = first
        ? `${first.burst.points.length} rounds at ${Charts.fmtNum(first.burst.rpm)} rpm `
          + `over ${(first.burst.durationMs / 1000).toFixed(2)}s · `
          + (locked ? `locked to seed ${first.burst.seed}` : 'a new pattern every loop')
        : (shown.length ? 'the running app is out of date: restart Weapon Lab to see this'
                        : '');
      bn.classList.toggle('is-warn', !first && shown.length > 0);
    }

    const pct = Math.round((shown[0] && shown[0].containment || 0.9) * 100);
    const mode = r.mode === 'ads' ? 'aiming' : 'hipfire';
    const note = mount(opt, 'RecoilNote');
    if (note) {
      note.textContent = `${mode} ${chName} · line is the average pattern, dust is every `
        + `simulated shot, dashed outline holds ${pct}% of them`;
      note.title = r.note || '';
    }
    renderRecoilReadout(mount(opt, 'RecoilReadout'), shown, colors, mode, ch);

    // Line is the average shot; the band is where the middle 90% of them
    // landed. Averages alone flatter a gun -- two weapons can climb the same
    // 1.1 degrees while one does it the same way every time and the other is a
    // coin toss, and that difference is the whole of how they feel.
    const band = (s, lo, hi) => (s.band || []).map((p) => ({
      x: p.shot, lo: p[lo], hi: p[hi] }));

    Charts.line(mount(opt, 'RecoilClimb'), {
      height: hgt(opt, 'short', 190), xLabel: 'shot', yLabel: 'vertical (deg)',
      highlight: hi, sync,
    }).draw(shown.map((s) => ({
      label: s.label, color: colors.get(s.label), markers: shown.length === 1,
      points: s.climb.map((p) => ({ x: p.x, y: p.y })),
      band: band(s, 'low', 'high'),
    })));

    // Drift used to plot the *width* of that band as a line, which threw away
    // which side the gun pulls to. Plotting the band itself keeps the width --
    // it is the thickness -- and adds the asymmetry back.
    Charts.line(mount(opt, 'RecoilDrift'), {
      height: hgt(opt, 'short', 190), xLabel: 'shot',
      yLabel: 'horizontal (deg)', yZero: true, highlight: hi, sync,
    }).draw(shown.map((s) => ({
      label: s.label, color: colors.get(s.label), markers: shown.length === 1,
      points: (s.band || []).map((p) => ({ x: p.shot, y: (p.left + p.right) / 2 })),
      band: band(s, 'left', 'right'),
    })));
  }

  // One roll at a time: both the tab's chart, the sight simulator and the
  // drawer's copy sit in the same loop, so guard against two wrapping back-to-back.
  let burstRolling = false;
  let lastRollAt = 0;
  //: The next pattern, fetched during the loop that precedes it.
  let burstNext = null;

  const targetSig = (targets) => targets.map((t) => t.label).join('|');

  /**
   * Fetch the pattern the *next* loop will use, while this one is still
   * playing.
   *
   * Rolling at the moment the loop wrapped meant the trace started redrawing
   * the old pattern, then jumped back to zero when the response landed -- it
   * looked like the chart stuttering rather than the gun being fired again.
   * A round trip is a few milliseconds and a loop is a few seconds, so there
   * is no reason to be waiting for it at the moment it is needed.
   */
  async function prefetchBurst() {
    const o = S.chartOpts.recoil;
    if (burstRolling || o.lockBurst || burstNext) return;
    const targets = chartTargets();
    if (!targets.length) return;
    burstRolling = true;
    try {
      const seed = Math.floor(Math.random() * 1e9);
      const r = await post('/analysis/burst',
        { targets, shots: o.shots, useMagSize: !!o.useMagSize, mode: o.mode, channel: o.channel, burstSeed: seed });
      burstNext = { seed, series: r.series, sig: targetSig(targets) };
    } catch (e) {
      // A dropped burst just means the next loop replays the current one.
      console.warn('burst:', e);
    } finally {
      burstRolling = false;
    }
  }

  /**
   * Swap in the waiting pattern as the loop comes round, then line up another.
   *
   * The fresh burst is patched into the cached recoil response rather than
   * replacing it, so the envelope, the cloud and the climb curves -- none of
   * which changed -- are not recomputed three hundred samples at a time every
   * three seconds.
   */
  function rollBurst() {
    const o = S.chartOpts.recoil;
    const d = S.chartData.recoil;
    if (o.lockBurst || !d) { burstNext = null; return; }
    const tNow = performance.now();
    if (tNow - lastRollAt < 250) return;
    lastRollAt = tNow;
    const targets = chartTargets();
    if (burstNext && targets.length && burstNext.sig === targetSig(targets)) {
      for (const s of d.r.series) {
        const m = burstNext.series.find((x) => x.label === s.label);
        if (m) s.burst = m.burst;
      }
      o.burstSeed = burstNext.seed;
      burstNext = null;
      // The seed is part of the cache key, so keep them in step or the next
      // paint would decide the whole analysis is stale and refetch it.
      d.sig = sigOf('recoil', targets);
      // resume: the clock is at the top of a fresh loop already, and resetting
      // it here is exactly the jump this rework is removing.
      if (S.tab === 'graphs') paintRecoil(d, { resume: true });
      else if (S.tab === 'stats') drawStatsCharts();
    } else if (burstNext) {
      burstNext = null;          // it was for a different set of weapons
    }
    prefetchBurst();
  }

  const fmtRange = (v) => (Array.isArray(v)
    ? `${Charts.fmtNum(v[0])} … ${Charts.fmtNum(v[1])}` : '-');

  /**
   * The numbers the simulation actually read, printed under the plot.
   *
   * The cone rescales itself to whatever it is given, so doubling a weapon's
   * kick draws a picture that looks much the same with different numbers up
   * the side -- it is very easy to conclude the chart is ignoring your edits.
   * Printing the inputs makes the connection to the stat rows unmissable, and
   * says plainly which fields are not wired to this plot at all.
   */
  function renderRecoilReadout(host, shown, colors, mode, ch) {
    if (!host) return;
    host.innerHTML = '';
    if (!shown.length) { host.hidden = true; return; }
    host.hidden = false;
    for (const s of shown) {
      const sm = s.summary || {};
      const row = el('div', 'readout-row');
      const k = el('span', 'legend-key');
      const c = colors.get(s.label);
      k.style.color = c; k.style.background = c;
      const stats = el('span', 'readout-stats');
      row.append(k, el('span', 'readout-name', s.label), stats);
      const add = (label, value) => {
        const b = el('span', 'readout-stat');
        b.append(el('span', 'readout-label', label), el('span', 'readout-value', value));
        stats.append(b);
      };
      if (ch !== 'gun') {
        add('view pitch', fmtRange(sm.pitchRange));
        add('view yaw', fmtRange(sm.yawRange));
        add('recentre', Charts.fmtNum(sm.centerSpeed));
      }
      if (ch !== 'view') {
        add('gun pitch', fmtRange(sm.gunKickPitch));
        add('gun yaw', fmtRange(sm.gunKickYaw));
        add('gun accel', Charts.fmtNum(sm.gunKickAccel));
      }
      add('climb', Charts.fmtNum(sm.totalClimbDeg) + '°');
      add('spread', Charts.fmtNum(sm.horizontalRangeDeg) + '°');
      host.append(row);
    }
    const p = mode === 'aiming' ? 'ads' : 'hip';
    const other = mode === 'aiming' ? 'hip' : 'ads';
    const bits = ch === 'gun'
      ? [`Driven by ${p}GunKick* (5 ms spring-damper) and gunMaxPitch/Yaw — plotting peak visual jolt per shot.`,
         'Negative gunKickPitch kicks the muzzle up; positive dips it down against camera climb.']
      : ch === 'combined'
        ? [`Driven by ${p}ViewKick* + ${p}GunKick* and fireTime.`,
           `${other}* fields show in ${mode === 'aiming' ? 'Hipfire' : 'Aiming'} mode.`]
        : [`Driven by ${p}ViewKick* and fireTime.`,
           `${other}ViewKick* only shows in ${mode === 'aiming' ? 'Hipfire' : 'Aiming'} mode.`,
           'Switch Channel to Gun kick or Combined to include visual weapon-model recoil.'];
    if (ch !== 'gun' && identicalKick()) {
      bits.push('This weapon\u2019s hip and ADS view kick are identical, so the Aim control'
                + ' will not change the view-kick pattern.');
    }
    host.append(el('div', 'readout-hint', bits.join(' ')));
  }

  // Plenty of weapons use exactly the same view kick hipfire and aiming; without
  // saying so, toggling the control looks like it does nothing.
  function identicalKick() {
    if (!S.composed) return false;
    const st = S.composed.stats;
    return ['ViewKickPitchMin', 'ViewKickPitchMax', 'ViewKickYawMin',
            'ViewKickYawMax', 'ViewKickCenterSpeed']
      .every((k) => st['hip' + k] === st['ads' + k]);
  }

  const STANCE_LABEL = { stand: 'standing', crouch: 'crouched', prone: 'prone' };

  function paintSpread(d, opt) {
    const { r, colors } = d;
    const shown = shownSeries(d);
    const hi = S.highlight;
    const o = S.chartOpts.spread;

    // The stance comparison used to be a chart of its own, which spent a whole
    // card restating three numbers. As rings on the reticle the same three
    // numbers are something you can actually judge by eye.
    const rings = [];
    shown.forEach((s) => {
      const c = colors.get(s.label);
      if (o.allStances) {
        (s.stances || []).forEach((st, k) => {
          const a = [1, 0.72, 0.48][k] || 0.48;
          rings.push({ key: s.label, gap: st.maxPx, color: c, alpha: a * 0.45,
                       dashed: true, width: 1.2 });
          rings.push({ key: s.label, gap: st.minPx, color: c, alpha: a, width: 2,
            label: `${s.label} · ${STANCE_LABEL[st.stance]}: `
              + `${Charts.fmtNum(st.min)}° → ${Charts.fmtNum(st.max)}°` });
        });
      } else {
        rings.push({ key: s.label, gap: s.crosshair.maxPx, color: c, alpha: 0.35,
                     dashed: true, width: 1.5,
                     label: `${s.label} · max${Charts.fmtNum(s.maxDeg)}°` });
        rings.push({ key: s.label, gap: s.crosshair.minPx, color: c, alpha: 1, width: 2,
                     label: `${s.label} · rest${Charts.fmtNum(s.minDeg)}°` });
      }
    });
    // Drawn further down, once the bloom beside it has its size: the two
    // share one scale (see below).
    const crossAt = mount(opt, 'Crosshair');
    const ref = withFigure(r.reference);
    const crossSpec = { height: hgt(opt, 'tall', 250), rings, reference: ref, highlight: hi };
    const cnote = mount(opt, 'CrosshairNote');
    if (cnote) {
      cnote.textContent = o.allStances
        ? 'all three stances · solid is at rest, dashed is the cap'
        : `${STANCE_LABEL[o.stance] || o.stance}${o.moving ? ', moving' : ''}`
          + ' · solid is at rest, dashed is the cap';
    }

    // Straight segments, not steps: each round is a jump at a single instant
    // (two samples share that x) and the gap after it is a linear slide as the
    // scale decays, which together is the engine's actual sawtooth.
    const spreadTime = Charts.line(mount(opt, 'SpreadTime'), {
      height: hgt(opt, 'short', 250), xLabel: 'seconds of continuous fire',
      yLabel: 'spread (deg)', highlight: hi,
    }).draw(shown.map((s) => ({
      label: s.label, color: colors.get(s.label),
      points: s.overTime.map((p) => ({ x: p.x, y: p.y })),
    })));

    const bloomSeries = shown.filter((s) => s.bloom).map((s) => ({
      label: s.label, color: colors.get(s.label),
      points: s.bloom.points, shots: s.bloom.shots, cycle: s.bloom.cycle,
    }));
    const bloomAt = mount(opt, 'Bloom');
    const bloom = Charts.bloom(bloomAt);
    // Before the draw: the meter takes a column from the canvas, and a canvas
    // sized before losing it would stay stretched until its next frame.
    fuGauge(bloomAt, bloom, bloomSeries);

    // One scale for both reticles. Each used to shrink by its own amount to
    // fit its own card ("shown at 93%" beside "shown at 79%"), which drew
    // the same player at two sizes; now both take the smaller, so the player
    // box is the same in each and one can be read against the other. Worked
    // out after the meter has taken its column, since that sets the bloom's
    // width.
    const bloomBase = { height: hgt(opt, 'tall', 560), padBottom: 34 };
    // The player counts too, both ways: a cone too big to show shrinks him
    // with it, and a cone smaller than him no longer lets him run off the
    // card (the box only ever fitted the cone).
    const reach = refReach(ref);
    const shared = Math.min(
      Charts.reticleFit(crossAt, crossSpec, Math.max(0, reach, ...rings.map((g) => g.gap))),
      Charts.reticleFit(bloomAt, bloomBase, reach,
        Math.max(0, ...bloomSeries.map((x) => Math.max(0, ...x.points.map((q) => q.px))))));
    Charts.drawCrosshair(crossAt, Object.assign(crossSpec, { scale: shared, fit: false }));
    // Field Unit: the spread-over-time scope plays along with the bloom, off
    // the bloom's own clock, so the lit trace and the growing cone are the
    // same instant. Both start at the first round, so the clock is the x.
    // A mount without this chart (Acid's rail) gets Charts' stand-in, which
    // has no canvas and no playhead.
    if (isFieldUnit() && spreadTime && spreadTime.canvas) {
      const gauge = bloom.onFrame;
      bloom.onFrame = (frame, clock) => {
        if (gauge) gauge(frame, clock);
        spreadTime.setPlayhead(clock);
      };
      // Its trace runs on the bloom's clock, so a click on it is a click on that.
      spreadTime.canvas.dataset.animClick = 'bloom';
    } else if (spreadTime && spreadTime.canvas) {
      spreadTime.setPlayhead(null);
      delete spreadTime.canvas.dataset.animClick;
    }
    bloom.draw({
      // Both reticles stay the same height in a stat drawer. On Graphs, Bloom
      // uses the tall slot and the crosshair takes the smaller card.
      height: bloomBase.height,
      padBottom: bloomBase.padBottom,
      scale: shared,
      fit: false,
      series: bloomSeries,
      reference: ref,
      firing: Math.max(0, ...shown.map((s) => (s.bloom ? s.bloom.firing : 0))),
      highlight: hi,
      // Whether it runs is the gate's call, not the draw's -- it depends on
      // being on screen as well as on the button.
      playing: false,
      resume: !!(opt && opt.resume),
    });
    // Freezing and pausing are the same thing for a bloom: the ring is where
    // the cone is at that instant either way, which is a picture worth holding.
    animate(bloomAt, 'bloom', {
      play: () => bloom.setPlaying(true),
      park: () => bloom.setPlaying(false),
      pause: () => bloom.setPlaying(false),
    }, animWanted('bloom'));
    const bnote = mount(opt, 'BloomNote');
    if (bnote) {
      bnote.textContent = 'the cone at real speed, held for '
        + `${Charts.fmtNum(o.duration)}s then released`;
    }
  }

  function paintDamage(d, opt) {
    const { r, colors } = d;
    const o = S.chartOpts.damage;
    const dnote = mount(opt, 'DamageNote');
    if (dnote) dnote.textContent = r.note || '';
    const unit = o.units === 'm' ? ' m' : ' in';
    // Where a pellet gun stops being able to kill is the number that matters
    // for a shotgun, and it is nowhere near where its damage curve flattens.
    const hi = S.highlight;
    const sync = ((opt && opt.prefix) || 'chart') + ':damage';
    const shown = shownSeries(d);
    // A stock ghost (Field Unit) is drawn dashed and thin, first so the live
    // trace lies over it, and never counts as a gun: no fill decision, no
    // effective-range mark.
    const isGhost = (s) => !!(d.ghosts && d.ghosts.has(s.label));
    const real = shown.filter((s) => !isGhost(s));
    const ordered = shown.filter(isGhost).concat(real);
    const style = (s) => (isGhost(s) ? { dashed: true, width: 1.5 } : {});
    // Each gun's own markers, carrying its name and colour, so a line says
    // whose it is and the chart can decide which labels to print. The flat
    // r.marks had neither and drew every gun's lines in one grey. The gun in
    // the editor is marked primary, so its labels are placed first.
    const mine = (x) => colors.get(x.label) === editColor();
    const marks = real.flatMap((x) => (x.marks || []).map((m) => Object.assign({}, m, {
      key: x.label, color: colors.get(x.label), primary: mine(x) })));
    const eff = real
      .filter((x) => x.summary.effectiveRange !== null && x.summary.effectiveRange !== undefined)
      .map((x) => ({ x: x.summary.effectiveRange, label: 'effective range',
                     key: x.label, color: colors.get(x.label), primary: mine(x) }));

    Charts.line(mount(opt, 'Damage'), {
      height: hgt(opt, 'tall', 400), xLabel: 'range (' + o.units + ')',
      yLabel: r.hasShotgun ? 'expected damage per shot' : 'damage per bullet',
      xUnit: unit, marks: marks.concat(eff), highlight: hi, sync,
    }).draw(ordered.map((s) => Object.assign({
      label: s.label, color: colors.get(s.label), points: s.damage,
      fill: real.length === 1 && !isGhost(s),
    }, style(s))));

    Charts.line(mount(opt, 'Stk'), {
      height: hgt(opt, 'short', 190), xLabel: 'range (' + o.units + ')',
      yLabel: 'bullets', step: true, highlight: hi, sync,
    }).draw(ordered.map((s) => Object.assign({
      label: s.label, color: colors.get(s.label), step: true, points: s.stk,
    }, style(s))));

    Charts.line(mount(opt, 'Ttk'), {
      height: hgt(opt, 'short', 190), xLabel: 'range (' + o.units + ')',
      yLabel: 'milliseconds', step: true, highlight: hi, sync,
    }).draw(ordered.map((s) => Object.assign({
      label: s.label, color: colors.get(s.label), step: true, points: s.ttk,
    }, style(s))));
  }

  /* ── charts beside the stat rows ────────────────────────────── */

  /**
   * Which charts sit beside which stat drawer.
   *
   * The keys are the schema's own group names, and they line up with the chart
   * tabs almost exactly -- which is what makes this worth doing: the numbers
   * you are editing and the picture they produce end up on one screen. Fire
   * rate gets the kill-time charts because fireTime is what moves them, even
   * though they come out of the damage analysis.
   */
  /**
   * Short hints at the top of a drawer, for groups where the field names alone
   * mislead. Each is a tip, one or two lines: what belongs to one block of
   * rows is on that block instead (GROUP_SUBGROUPS `hints`), so it is read
   * where it applies. Field Unit puts them on masking tape.
   */
  const GROUP_HELP = {
    recoil: ['Pitch is up and down, yaw is sideways. Each shot rolls between Min '
      + 'and Max, so a yaw of 30/−60 wanders both ways, leaning left.'],
    'spread/accuracy': ['Hipfire cone size, in degrees of half-angle. Fire add and '
      + 'decay rate are the exception: they act on the engine’s normalised 0–1 '
      + 'spread scale, not on degrees.'],
  };
  const ADS_GUN_KICK_HINTS = [
    'Pitches and yaws the sights on a 5 ms spring-damper (negative pitch kicks the muzzle up, positive dips it down; Accel is return-spring strength).',
    'Shown live in the Sight preview and Gun kick / Combined channels. In MW3 while aiming, leftover gun kick also rotates the bullet trace.',
  ];
  const HIP_GUN_KICK_HINTS = [
    'Pitches and yaws the weapon model on a 5 ms spring-damper (negative pitch kicks up, positive dips down; Accel is return-spring strength). Cosmetic from the hip.',
  ];
  const VIEW_KICK_HINTS = [
    'Rotates your camera, and the bullets follow. Shown as real recoil in the charts and Sight preview.',
  ];
  const REDUCED_KICK_HINTS = [
    'Scales both view kick and gun kick on the opening rounds of a magazine (despite the GunKick field name).',
  ];

  /** One or more hints as notes: tape in Field Unit, the drawer's note in
   *  classic. Built per render, and the stats pane rebuilds on a theme switch. */
  function statHints(texts) {
    return texts.map((t) => {
      const n = el('div', (isFieldUnit() ? 'tape-note' : 'stat-group-note') + ' stat-hint');
      n.append(el('p', '', t));
      return n;
    });
  }

  /**
   * Blocks a drawer's rows are split into, matched on the field-name prefix.
   *
   * Keeping Reduced kick in its own block ensures all four kick groups start
   * identically on [Pitch Min | Pitch Max] and [Yaw Min | Yaw Max] instead of
   * getting staggered by opening-round fields.
   */
  const GROUP_SUBGROUPS = {
    recoil: [
      { key: 'adsGunKick', label: 'ADS gun kick', note: 'visual sight kick · affects ADS aim in MW3',
        hints: ADS_GUN_KICK_HINTS,
        also: ['gunMaxPitch', 'gunMaxYaw', 'adsFireAnim'] },
      { key: 'adsViewKick', label: 'ADS view kick', note: 'moves your camera & aim',
        hints: VIEW_KICK_HINTS },
      { key: 'hipGunKick', label: 'Hip gun kick', note: 'visual model kick · cosmetic from hip',
        hints: HIP_GUN_KICK_HINTS },
      { key: 'hipViewKick', label: 'Hip view kick', note: 'moves your camera & aim',
        hints: VIEW_KICK_HINTS },
      { key: 'reducedKick', label: 'Reduced kick', note: 'opening rounds · scales view & gun kick',
        hints: REDUCED_KICK_HINTS,
        also: ['adsGunKickReducedKickBullets', 'adsGunKickReducedKickPercent',
               'hipGunKickReducedKickBullets', 'hipGunKickReducedKickPercent'] },
    ],
  };

  /**
   * Split one group's fields into its blocks, or null for a group that has
   * none and should stay a flat list.
   *
   * Anything matching no prefix lands in a final "Other" block rather than
   * being dropped: a field added to the schema later must still reach the
   * editor, even if nobody remembered to put it in a block here.
   */
  function splitSubgroups(key, fields) {
    const specs = GROUP_SUBGROUPS[key];
    if (!specs) return null;
    // Named fields are claimed first, before any prefix gets a chance: the
    // whole point of `also` is to pull a field out of the block its name would
    // otherwise put it in.
    const claimed = new Map();
    for (const spec of specs) {
      for (const name of spec.also || []) claimed.set(name, spec);
    }
    const taken = new Set();
    const out = [];
    for (const spec of specs) {
      const mine = fields.filter((f) => (claimed.has(f.name)
        ? claimed.get(f.name) === spec
        : f.name.startsWith(spec.key)));
      if (!mine.length) continue;
      mine.sort((a, b) => (a.name === 'adsFireAnim' ? 1 : 0) - (b.name === 'adsFireAnim' ? 1 : 0));
      mine.forEach((f) => taken.add(f.name));
      out.push(Object.assign({}, spec, { fields: mine }));
    }
    const rest = fields.filter((f) => !taken.has(f.name));
    if (rest.length) out.push({ key: 'other', label: 'Other', fields: rest });
    // One block is not a grouping, just an extra click.
    return out.length > 1 ? out : null;
  }

  const GROUP_CHARTS = {
    'damage & range': { kind: 'damage', prefix: 'sdmg', panels: [
      { name: 'Damage', title: 'Damage vs range', tall: true },
      { name: 'Stk', title: 'Shots to kill' },
      { name: 'Ttk', title: 'Time to kill' }] },
    'fire rate & burst': { kind: 'damage', prefix: 'srate', panels: [
      { name: 'Ttk', title: 'Time to kill' },
      { name: 'Stk', title: 'Shots to kill' }] },
    recoil: { kind: 'recoil', prefix: 'srec', panels: [
      { name: 'RecoilSight', title: 'Sight & visual recoil', tall: true, anim: 'burst' },
      { name: 'RecoilCone', title: 'Shot pattern', tall: true },
      { name: 'RecoilBurst', title: 'One burst', tall: true, anim: 'burst' },
      { name: 'RecoilClimb', title: 'Vertical climb' },
      { name: 'RecoilDrift', title: 'Horizontal drift' }] },
    // The crosshair says how wide the cone gets; the bloom says how fast, which
    // is the half that decides whether a gun can be held on a target -- and it
    // is the picture the fire-add and decay-rate rows in this very drawer move.
    'spread/accuracy': { kind: 'spread', prefix: 'sspr', panels: [
      { name: 'Crosshair', title: 'Hipfire crosshair', tall: true, pair: 'reticle' },
      { name: 'Bloom', title: 'Bloom', tall: true, anim: 'bloom',
        pair: 'reticle' },
      { name: 'SpreadTime', title: 'Spread while firing' }] },
  };

  //: Compact enough to sit beside the rows without pushing them off screen.
  const STATS_HEIGHTS = { tall: 250, short: 140 };

  /** Each drawer is its own mount, with its own canvas-id prefix.
   *
   * That is what lets shots-to-kill hang beside damage *and* beside fire rate:
   * a canvas id can only be used once, so the same panel in two drawers has to
   * be two canvases. Painting twice costs nothing -- both reads come out of the
   * one cached analysis.
   */
  const groupMount = (spec) => ({ prefix: spec.prefix, heights: STATS_HEIGHTS });

  //: Which section of the Graphs tab a drawer's charts came from.
  const GRAPH_SECTION = { recoil: 'secRecoil', spread: 'secSpread', damage: 'secDamage' };

  /** A drawer's charts fill the space beside its rows (.stat-charts in
   *  app.css), so anything that resizes a chart's box -- the window, a block
   *  opened among the rows, a taller compare bar -- repaints it from the
   *  analyses already in hand. Not before this build's first paint: until
   *  then the cached analyses may be the last gun's. */
  const statsFit = 'ResizeObserver' in window ? new ResizeObserver(debounce(() => {
    if (S._stats && S._stats.painted) repaintCharts();
  }, 80)) : null;

  /** The chart column for one drawer -- its readout. Collapses with it,
   *  because it lives inside the <details> -- no extra bookkeeping needed.
   *  The column sticks beside the rows no taller than the pane shows; the
   *  charts sit in a box of their own inside it, which scrolls by itself
   *  when they need more height than that. */
  function statChartColumn(spec, groupKey) {
    const col = el('div', 'stat-charts');
    const scroll = el('div', 'stat-charts-scroll');
    col.append(scroll);
    // Consecutive panels sharing a `pair` name go in one row, which the CSS
    // then splits in two wherever there is room for it. The reticle views are
    // the case: they are square by nature, and a square in a wide short card
    // is mostly empty card. Where the column is narrow the row falls back to
    // one per line on its own.
    let pair = null, pairKey = null;
    for (const panel of spec.panels) {
      const fig = el('figure', 'chart-card' + (panel.tall ? ' is-tall' : ''));
      const cap = el('figcaption');
      cap.append(el('span', '', panel.title));
      // An animated panel gets the same buttons as its full-size twin, and
      // they drive the same state: pausing here pauses it there.
      if (panel.name === 'RecoilSight') cap.append(sightActions());
      else if (panel.anim) cap.append(animActions(panel.anim));
      fig.append(cap);
      const cv = el('canvas');
      cv.id = spec.prefix + panel.name;
      // Out of the flow in a box that takes the column's stretch, which
      // surface() draws to. The box has the chart's own height from the
      // start, so the column is laid out before the first chart is drawn.
      const fill = el('div', 'chart-fill');
      fill.style.minHeight = (panel.tall ? STATS_HEIGHTS.tall : STATS_HEIGHTS.short) + 'px';
      fill.append(cv);
      fig.append(fill);
      if (statsFit) statsFit.observe(fill);
      if (panel.pair) {
        if (pairKey !== panel.pair) {
          pairKey = panel.pair;
          pair = el('div', 'chart-pair');
          scroll.append(pair);
        }
        pair.append(fig);
      } else {
        pairKey = null;
        scroll.append(fig);
      }
    }
    const more = el('button', 'stat-charts-more',
                    'open these full size, with controls →');
    more.onclick = guard(() => selectTab('graphs', GRAPH_SECTION[spec.kind]));
    col.append(more);
    col.dataset.group = groupKey;
    return col;
  }

  /** Park any animation running in the stat drawers -- one group's, or all. */
  function stopStatsAnimation(only) {
    for (const [, spec] of Object.entries(GROUP_CHARTS)) {
      if (only && spec !== only) continue;
      for (const panel of spec.panels) {
        Charts.at($('#' + spec.prefix + panel.name)).stopAnim();
      }
    }
    if (!only) {
      Charts.at($('#acrRecoilSight')).stopAnim();
      Charts.at($('#acrRecoilBurst')).stopAnim();
    }
  }

  let statsChartTimer = null;

  /** Redraw after the dust settles. Committing a value refreshes the rows
   *  immediately, but refetching three analyses on every keystroke would make
   *  the editor crawl, so the pictures follow a beat later. */
  function scheduleStatsCharts(delay) {
    clearTimeout(statsChartTimer);
    statsChartTimer = setTimeout(() => {
      drawStatsCharts().catch((e) => console.warn('stat charts:', e));
    }, delay === undefined ? 350 : delay);
  }

  async function drawStatsCharts() {
    if (S.tab !== 'stats' || !S._stats) return;
    const built = S._stats;
    const targets = chartTargets();
    if (!targets.length) return;
    // Only open drawers: a canvas inside a closed <details> has no width, and
    // sizing one from that would draw it wrong for when it is opened.
    for (const g of S._stats.groups) {
      if (!g.charts || !g.details.open) continue;
      try {
        const d = await ensureData(g.charts.kind, targets);
        ANALYSIS[g.charts.kind].paint(d, groupMount(g.charts));
      } catch (e) {
        // One analysis failing must not take the editor down with it.
        console.warn(g.charts.kind + ' chart:', e);
      }
    }
    if (S._stats === built) built.painted = true;
    if (rail && rail.root.isConnected) {
      for (const kind of RAIL_KINDS) {
        try {
          const d = await ensureData(kind, targets);
          ANALYSIS[kind].paint(d, RAIL_MOUNTS[kind]);
          if (kind === 'damage') paintRailReads(d);
          if (kind === 'spread') railBloomData(d);
        } catch (e) {
          console.warn('rail ' + kind + ':', e);
        }
      }
    }
  }

  /* ── chart controls ─────────────────────────────────────────── */

  function buildControls() {
    // How the weapon is held is not a property of any one simulation -- it
    // changes all ten charts -- so it sits with the legend rather than three
    // times over, once per section, as it did when these were three tabs.
    ctrl($('#sharedControls'), [
      toggle('Akimbo (both hands)', 'shared', 'dualWield'),
    ]);
    syncAkimboControl();
    const recoilShots = range('Shots', 'recoil', 'shots', 1, 100, 1);
    const recoilMag = toggle('Use mag size', 'recoil', 'useMagSize');
    const rShotsInput = recoilShots.querySelector('input');
    const rMagInput = recoilMag.querySelector('input');
    if (rShotsInput && rMagInput) {
      const origChange = rShotsInput.onchange;
      rShotsInput.onchange = guard(async (e) => {
        if (S.chartOpts.recoil.useMagSize) {
          S.chartOpts.recoil.useMagSize = false;
          rMagInput.checked = false;
        }
        await origChange.call(rShotsInput, e);
      });
    }
    ctrl($('#recoilControls'), [
      recoilMag,
      recoilShots,
      choice('Aim', 'recoil', 'mode', [['hip', 'Hipfire'], ['ads', 'Aiming']]),
      choice('Channel', 'recoil', 'channel', [
        ['combined', 'Combined'], ['view', 'View kick'], ['gun', 'Gun kick (visual)'],
      ]),
      range('Samples', 'recoil', 'samples', 1, 300, 1),
      toggle('Lock burst pattern', 'recoil', 'lockBurst'),
    ]);
    const spreadDur = range('Fire for', 'spread', 'duration', 0.2, 6, 0.1, 's');
    const spreadMag = toggle('Use mag size', 'spread', 'useMagSize');
    const sDurInput = spreadDur.querySelector('input');
    const sMagInput = spreadMag.querySelector('input');
    if (sDurInput && sMagInput) {
      const origChange = sDurInput.onchange;
      sDurInput.onchange = guard(async (e) => {
        if (S.chartOpts.spread.useMagSize) {
          S.chartOpts.spread.useMagSize = false;
          sMagInput.checked = false;
        }
        await origChange.call(sDurInput, e);
      });
    }
    ctrl($('#spreadControls'), [
      choice('Stance', 'spread', 'stance', [['stand', 'Standing'], ['crouch', 'Crouched'], ['prone', 'Prone']]),
      toggle('All stances on crosshair', 'spread', 'allStances'),
      toggle('Moving', 'spread', 'moving'),
      spreadMag,
      spreadDur,
      range('FOV', 'spread', 'fov', 65, 110, 1),
      range('Screen height', 'spread', 'screenHeight', 480, 2160, 60, 'px'),
      range('Target at', 'spread', 'distance', 2, 60, 1, 'm'),
    ]);
    ctrl($('#damageControls'), [
      range('Max range', 'damage', 'maxRange', 10, 200, 5, 'm'),
      choice('Units', 'damage', 'units', [['m', 'metres'], ['in', 'game units']]),
      range('Health', 'damage', 'health', 30, 250, 5),
      choice('Hit', 'damage', 'region', [['torso', 'Torso'], ['head', 'Head'], ['limb', 'Limb']]),
      toggle('Every pellet hits', 'damage', 'allPellets'),
    ]);
  }

  /** The Graphs Akimbo option follows the open gun's noDualWield stat. */
  function syncAkimboControl() {
    const shared = $('#sharedControls');
    const v = S.composed && S.composed.stats && S.composed.stats.noDualWield;
    shared.hidden = !(v === false || v === 0);
    if (shared.hidden && S.chartOpts.shared.dualWield) {
      S.chartOpts.shared.dualWield = false;
      shared.querySelector('input').checked = false;
    }
  }

  function ctrl(host, nodes) { host.innerHTML = ''; nodes.forEach((n) => host.append(n)); }

  function range(label, group, key, min, max, step, unit) {
    const l = el('label');
    l.append(document.createTextNode(label));
    const i = el('input'); i.type = 'range'; i.min = min; i.max = max; i.step = step;
    i.value = S.chartOpts[group][key];
    const v = el('span', 'val', S.chartOpts[group][key] + (unit || ''));
    i.oninput = () => { v.textContent = i.value + (unit || ''); };
    i.onchange = guard(async () => {
      S.chartOpts[group][key] = parseFloat(i.value);
      await refreshCharts();
    });
    l.append(i, v);
    return l;
  }

  function choice(label, group, key, options) {
    const l = el('label');
    l.append(document.createTextNode(label));
    const s = el('select');
    for (const [val, text] of options) s.append(new Option(text, val));
    s.value = S.chartOpts[group][key];
    s.onchange = guard(async () => { S.chartOpts[group][key] = s.value; await refreshCharts(); });
    l.append(s);
    return l;
  }

  function toggle(label, group, key) {
    const l = el('label');
    const i = el('input'); i.type = 'checkbox'; i.checked = !!S.chartOpts[group][key];
    i.onchange = guard(async () => { S.chartOpts[group][key] = i.checked; await refreshCharts(); });
    l.append(i, document.createTextNode(label));
    return l;
  }

  /* ── chrome wiring ──────────────────────────────────────────── */

  function wireChrome() {
    buildControls();
    renderMode();
    wireFuPicker();
    wireHoverTips();
    wireAppFrame();
    dressDialogs();

    $('#gameSelect').onchange = guard(async (e) => {
      S.game = e.target.value;
      paintFrameTitle();
      reportChecks();
      await loadSchema();
      await refreshMods();
      await refreshSession();
    });

    $('#modSelect').onchange = guard(async (e) => {
      // Kept the unsaved edits: the picker goes back to the mod that holds them.
      if (!(await openMod(e.target.value))) {
        e.target.value = S.session && S.session.open ? S.session.modId : '';
      }
    });

    // Every stat row or only the ones worth reading, for this session. What a
    // session starts with is the Settings default.
    $('#allFields').onchange = (e) => setAllFields(e.target.checked);

    $('#versionSelect').onchange = guard(async (e) => {
      if (!e.target.value) return;
      if (!(await okToLeaveUnsaved('v' + e.target.value))) {
        e.target.value = String(S.session.baseVersion);
        return;
      }
      await post('/session/revert', { version: parseInt(e.target.value, 10) });
      await refreshSession();
      toast('Loaded version ' + e.target.value);
    });

    $('#weaponSearch').oninput = (e) => { S.search = e.target.value; renderTree(); };
    let fieldSearchTimer = 0;
    const fieldSearchEl = $('#fieldSearch');
    if (fieldSearchEl) {
      fieldSearchEl.oninput = (e) => {
        S.fieldSearch = e.target.value;
        clearTimeout(fieldSearchTimer);
        const delay = S.fieldSearch.trim() ? 60 : 0;
        fieldSearchTimer = setTimeout(() => renderStats(), delay);
      };
      fieldSearchEl.onkeydown = (e) => {
        if (e.key === 'Escape' && fieldSearchEl.value) {
          e.preventDefault();
          S.fieldSearch = '';
          fieldSearchEl.value = '';
          clearTimeout(fieldSearchTimer);
          renderStats();
        }
      };
    }
    $('#variantFilter').oninput = () => paintVariants();
    $('#variantUseChips').onchange = (e) => {
      S.attachOnlyInVariants = e.target.checked;
      paintVariants();
    };

    $('#btnModeEdit').onclick = () => setMode(false);
    $('#btnModeCompare').onclick = () => setMode(true);
    $('#btnClearCompare').onclick = guard(async () => { S.compare = []; await afterCompareChange(); });
    $('#btnClearAtt').onclick = guard(async () => { S.attachments = []; await refreshComposed(); });

    $$('#tabs .tab').forEach((t) => {
      t.onclick = guard(() => selectTab(t.dataset.tab));
    });
    $$('#viewSwitch .seg').forEach((b) => {
      b.onclick = () => selectView(b.dataset.view);
    });
    $$('#botPages .rail-item').forEach((b) => {
      b.onclick = () => selectBotPage(b.dataset.bpage);
    });
    $('#botFilter').oninput = (e) => { S.botFilter = e.target.value; applyBotFilter(); };
    $('#botTunedOnly').onchange = (e) => { S.botTunedOnly = e.target.checked; applyBotFilter(); };
    $('#botShowStock').onchange = (e) => { S.botShowStock = e.target.checked; applyBotFilter(); };
    // Unsaved is the one table state whose fix is not in the Bots view, so
    // the strip hands over to the top bar's button rather than copying it.
    $('#btnBotSaveFirst').onclick = () => $('#btnSave').click();
    $$('#graphJump .jump').forEach((b) => {
      b.onclick = () => jumpTo(b.dataset.sec);
    });
    $('#btnRefreshDiff').onclick = guard(() => renderDiff());

    // Which baseline the list is read against. Selections are per-list -- the
    // same field means a different change in the other scope -- so they go.
    $$('#diffScope .seg').forEach((b) => {
      b.onclick = guard(async () => {
        if (S.diffScope === b.dataset.scope) return;
        S.diffScope = b.dataset.scope;
        diffPicked.clear();
        await renderDiff();
      });
    });

    $('#btnRefreshBots').onclick = guard(() => renderBots());
    $('#btnBotBwrUpdater').onclick = guard(async () => {
      const r = await post('/bots/updater', {});
      if (r && r.ok) toast('Opened Bot Warfare Reborn Updater', 'good');
      else toast((r && r.error) || 'Could not launch Bot Warfare Reborn Updater', 'bad');
    });
    $('#btnRunBotSim').onclick = guard(() => runBotSim());
    $('#btnBotInstall').onclick = guard(() => installBots());
    // One control, both surfaces: the table's weights and the simulated spread
    // have to be computed under the same assumption or "weight" means two
    // things on one screen. Re-render the table; the spread is on a button
    // because it costs a couple of seconds, so it just gets marked stale.
    $('#botSimConvergence').onchange = guard(async () => {
      const out = $('#botSimOut');
      if (out && out.children.length) {
        $('#botSimLean').textContent =
          'pick lean changed: run again to update the spread';
        $('#botSimNote').textContent = 'out of date';
      }
      $('#botSimFlat').hidden = botLean() !== 'flat';
      if (S.session && S.session.open) {
        await post('/bots/settings', { convergence: botLean() });
        await refreshChangeCount();
      }
      await renderBots();
    });

    $$('#botMode .seg').forEach((b) => {
      b.onclick = guard(async () => {
        if (S.botMode === b.dataset.mode) return;
        S.botMode = b.dataset.mode;
        $$('#botMode .seg').forEach((x) => {
          const on = x.dataset.mode === S.botMode;
          x.classList.toggle('is-on', on);
          x.setAttribute('aria-pressed', on ? 'true' : 'false');
        });
        if (S.session && S.session.open) {
          await post('/bots/settings', { mode: S.botMode });
          await refreshChangeCount();
        }
        await renderBots();
      });
    });

    // The settings strip, explained in the same panel as the table. Each text
    // was checked against botcal.py: the baseline only reaches kick, hip and
    // range (profiles' baseline()), and quality is normalised against this
    // mod's own class median whatever the baseline says.
    const botStrip = [
      [$('#botMode').closest('.bot-setting'), 'Baseline',
        'What a multiplier of 1.0 means in the "fights at", "hipfires to" and '
        + '"burst" columns. Every other column comes out the same whichever '
        + 'you pick.'
        + '\nvs stock: each gun is compared with its own stock version. A gun '
        + 'you have not edited comes out at 1.0 in those columns, so the bots '
        + 'react only to what you changed. A gun this mod adds has no stock '
        + 'version and is compared with its class instead.'
        + '\nvs class: each gun is compared with the typical stock gun in its '
        + 'class. The bots also pick up how guns already differed in the stock '
        + 'game, so a stock AK-47 is no longer fought exactly like an ACR. Most '
        + 'guns change even in an untouched game, which makes it harder to see '
        + 'what your own edits did.'
        + '\nBoth are measured against stock numbers, so if this mod calms '
        + 'every gun, the bots notice that too.'
        + '\nChanging it re-measures the table here. The game only sees it '
        + 'after Calibrate & install.'],
      [$('#botSimConvergence').closest('.bot-setting'), 'Pick lean',
        'How strongly bots favour guns with a higher Quality when they choose '
        + 'a weapon. Quality compares a gun with the other guns of its class in '
        + 'this mod, so buffing a whole class together does not make bots '
        + 'carry that class more.'
        + '\nflat (off): Quality is ignored. Only the multipliers typed in the '
        + '"carried" column change how often a gun is picked.'
        + '\nsoft, linear, hard: a gun 40% above its class median gets about '
        + '18%, 40% or 96% more pick weight, and a gun below it gets less.'
        + '\nA share, not a winner. Pick weight stays between 0.15 and 3. '
        + 'Among the guns an archetype likes equally, each is carried in '
        + 'proportion to its weight: a gun weighted 1.4 beside guns at 1.0 is '
        + 'carried about 1.4 times as often as each of them, and the lightest '
        + 'still turns up. Which gun a given bot gets follows from its fixed '
        + 'taste, not a fresh roll. Guns the archetype likes less are not in '
        + 'that draw at all, so the share holds within what it likes. '
        + 'The Lobby simulation page shows what a setting actually does.'
        + '\nChanging it re-measures the table here. The game only sees it '
        + 'after Calibrate & install.'],
      [$('#btnRefreshBots'), 'Refresh',
        'Measures the open mod again, unsaved edits included, and re-reads '
        + 'which table is installed. It does not calibrate or install anything.'],
      [$('#btnBotInstall'), 'Calibrate & install',
        'Builds the bot table from the mod as it is open now, unsaved edits '
        + 'included, using the Baseline and Pick lean selected here. Then it '
        + 'replaces the weapon table inside the bot pack that is in '
        + 'Plutonium’s storage folder. Nothing else in that pack changes, and '
        + 'the pack that was there is kept beside it.'
        + '\nNothing is changed while MW3 or a test server is running, or if '
        + 'the table does not pass the bot mod’s own checks. A table of a kind '
        + 'the game has not been loaded with yet is kept for a test server '
        + 'and not installed.'
        + '\nRestart the game afterwards. A running game keeps the table it '
        + 'started with.'
        + '\nThe button reads "Recalibrate" when the installed table already '
        + 'matches, and "Calibrate anyway" when there are unsaved edits: the '
        + 'table can only be stamped with a saved version, so it would name a '
        + 'version it does not match.'],
      [$('#btnBotSaveFirst'), 'Save version',
        'Saves your edits as a new version, the same as Save at the top. Do '
        + 'this before calibrating, so the table’s stamp names the version '
        + 'it was built from.'],
    ];
    for (const [node, title, text] of botStrip) {
      if (!node) continue;
      node.dataset.whyTitle = title;
      explain(node, text);
      // The wrappers hold a real control that already takes focus, and focusin
      // bubbles to them; an extra tab stop on the label would be noise.
      if (!node.matches('button')) node.tabIndex = -1;
    }

    // The unsaved pill is the shortest way to "what am I about to save".
    $('#dirtyFlag').onclick = guard(async () => {
      S.diffScope = 'session';
      diffPicked.clear();
      await selectView('changes');
    });

    // The full-size copies of the animated panels. Their buttons do exactly
    // what a stat drawer's do, because it is the same animation.
    $('#btnBloomPlay').onclick = () => setAnimPlaying('bloom', !animWanted('bloom'));
    $('#btnBloomRestart').onclick = restartBloom;
    $('#btnBurstPlay').onclick = () => setAnimPlaying('burst', !animWanted('burst'));
    $('#btnBurstRoll').onclick = rollAgain;
    if ($('#btnSightPlay')) $('#btnSightPlay').onclick = () => setAnimPlaying('burst', !animWanted('burst'));
    if ($('#btnSightRoll')) $('#btnSightRoll').onclick = rollAgain;
    if ($('#btnSightMode')) $('#btnSightMode').onclick = cycleSightMode;
    if ($('#btnSightReticle')) $('#btnSightReticle').onclick = toggleSightReticle;
    if ($('#btnSightHold')) $('#btnSightHold').onclick = toggleSightHold;
    if ($('#btnSightSpeed')) $('#btnSightSpeed').onclick = cycleSightSpeed;
    if ($('#btnRangeReticle')) $('#btnRangeReticle').onclick = toggleSightReticle;
    if ($('#btnRangeStrafe')) $('#btnRangeStrafe').onclick = () => {
      if (!S.range) renderRange();
      if (!S.range) return;
      S.range.strafe = !S.range.strafe;
      const b = $('#btnRangeStrafe');
      b.classList.toggle('is-on', S.range.strafe);
      b.setAttribute('aria-pressed', String(S.range.strafe));
    };
    if ($('#btnRangeSound')) $('#btnRangeSound').onclick = () => {
      if (!S.range) renderRange();
      if (!S.range) return;
      S.range.audio.muted = !S.range.audio.muted;
      const on = !S.range.audio.muted;
      const b = $('#btnRangeSound');
      b.textContent = on ? 'Sound on' : 'Sound off';
      b.classList.toggle('is-on', on);
      b.setAttribute('aria-pressed', String(on));
    };
    if ($('#btnRangeAmmo')) $('#btnRangeAmmo').onclick = () => {
      if (!S.range) renderRange();
      if (!S.range) return;
      const on = !S.range.unlimitedAmmo;
      S.range.setUnlimitedAmmo(on);
      const b = $('#btnRangeAmmo');
      b.classList.toggle('is-on', on);
      b.setAttribute('aria-pressed', String(on));
    };
    for (const [id, st] of [['#btnRangeStand', 'stand'], ['#btnRangeCrouch', 'crouch'], ['#btnRangeProne', 'prone']]) {
      const b = $(id);
      if (b) b.onclick = (e) => {
        if (e.currentTarget && e.currentTarget.blur) e.currentTarget.blur();
        if (!S.range) renderRange();
        if (!S.range) return;
        S.range.setStance(st);
        syncRangeStance();
      };
    }
    if ($('#rangeWallDist')) $('#rangeWallDist').oninput = (e) => {
      const d = Math.round(parseFloat(e.target.value) || 12);
      if ($('#rangeWallDistVal')) $('#rangeWallDistVal').textContent = `${d}m`;
      if (S.range) S.range.setWallDistance(d);
    };
    if ($('#rangeWallDist')) $('#rangeWallDist').onchange = (e) => {
      if (e.currentTarget && e.currentTarget.blur) e.currentTarget.blur();
    };
    if ($('#rangeSens')) $('#rangeSens').oninput = (e) => {
      const v = parseFloat(e.target.value) || 1.0;
      if ($('#rangeSensVal')) $('#rangeSensVal').textContent = v.toFixed(1);
      if (S.range) S.range.gameSens = v;
    };
    if ($('#rangeFovScale')) $('#rangeFovScale').oninput = (e) => {
      const sc = parseFloat(e.target.value) || 1.0;
      const fov = (S.gameSettings && Number(S.gameSettings.cg_fov)) || 65;
      if (S.gameSettings) S.gameSettings.cg_fovScale = sc;
      else S.gameSettings = { cg_fov: fov, cg_fovScale: sc, sensitivity: 1.0, m_yaw: 0.022, m_pitch: 0.022 };
      if ($('#rangeFovInfo')) $('#rangeFovInfo').textContent = `${sc.toFixed(2)} (${Math.round(fov * sc)}°)`;
      if (S.range) S.range.setGameSettings({ cg_fovScale: sc });
      repaintSightCharts();
    };
    if ($('#btnRangeClearWall')) $('#btnRangeClearWall').onclick = () => { if (S.range) S.range.clearWall(); };
    if ($('#btnRangeReset')) $('#btnRangeReset').onclick = () => { if (S.range) S.range.resetRange(); };
    syncSightButtons();
    syncAnimButtons();

    // new mod
    const openNewMod = () => {
      const sel = $('#newModGame');
      sel.innerHTML = '';
      for (const g of S.games) sel.append(new Option(g.display, g.id));
      sel.value = S.game;
      // Same reasoning as the top bar's game picker: one game is not a choice.
      // The select keeps its value, so the form still submits a game.
      $('#newModGameField').hidden = S.games.length < 2;
      renderStockNote();
      $('#dlgNewMod').showModal();
    };
    $('#btnNewMod').onclick = openNewMod;
    // "Start from the stock game values" means different files depending on
    // what is installed, so the note follows the checkbox.
    $('#newModFromStock').onchange = renderStockNote;
    $('#newModGame').onchange = renderStockNote;
    $('#dlgNewMod').addEventListener('close', guard(async (e) => {
      const dlg = $('#dlgNewMod');
      if (dlg.returnValue !== 'ok') return;
      const f = new FormData(dlg.querySelector('form'));
      // Asked before anything is made: the schema below switches to the new
      // mod's game before it opens, so a no after that would leave the kept
      // session under the wrong schema. The form keeps what was typed.
      if (!(await okToLeaveUnsaved('the new mod'))) return;
      toast('Importing stock weapon data. This can take a moment…');
      const game = f.get('game') || S.game;
      const mod = await post('/mods', {
        name: f.get('name'), game,
        description: f.get('description') || '', fromStock: f.get('fromStock') === 'on',
      });
      S.game = game;
      $('#gameSelect').value = S.game;
      await loadSchema();
      await openMod(mod.id, { confirmed: true });
      toast('Created ' + mod.name, 'good');
      dlg.querySelector('form').reset();
    }));

    // save
    $('#btnSave').onclick = guard(async () => {
      const dlg = $('#dlgSave');
      clearSaveFeed(dlg);
      $('#saveSummary').textContent = 'Counting what has changed…';
      dlg.showModal();
      if (isFieldUnit()) saveFeedState(dlg, 'ready');
      // Naming a version is easier when the dialog says what is going into it,
      // and the count is the one thing you cannot see from here.
      await refreshChangeCount();
      const n = S.changeCounts.session;
      const v = S.changeCounts.baseVersion;
      const next = nextVersion();
      dialogSub('dlgSave', `v${v} → v${next}`);
      $('#saveSummary').textContent = n
        ? (n === 1 ? `1 change made since v${v} goes into v${next}.`
                   : `${n} changes made since v${v} go into v${next}.`)
        : `Nothing has changed since v${v}. This saves an identical v${next}.`;
      if (isFieldUnit()) await printSaveFeed(dlg);
    });
    // Enter in a field saves. Implicit submission uses the form's first
    // button, which here is Cancel: Enter in the label threw the dialog away.
    $('#dlgSave form').addEventListener('keydown', (e) => {
      if (e.key !== 'Enter' || e.isComposing || e.target.tagName !== 'INPUT') return;
      e.preventDefault();
      const ok = $('#dlgSave button[value="ok"]');
      if (!ok.disabled) e.currentTarget.requestSubmit(ok);
    });
    // Field Unit saves from inside the dialog, so the paper can be fed in.
    $('#dlgSave form').addEventListener('submit', (e) => {
      if (!isFieldUnit() || !e.submitter || e.submitter.value !== 'ok') return;
      e.preventDefault();
      guard(feedSave)($('#dlgSave'));
    });
    $('#dlgSave').addEventListener('cancel', (e) => {
      if ($('#dlgSave').dataset.feed === 'feeding') e.preventDefault();
    });
    $('#dlgSave').addEventListener('close', guard(async () => {
      const dlg = $('#dlgSave');
      const filed = dlg.dataset.feed === 'saved';
      clearSaveFeed(dlg);
      if (filed) { dlg.querySelector('form').reset(); return; }
      if (dlg.returnValue !== 'ok') return;
      const f = new FormData(dlg.querySelector('form'));
      await post('/session/save', { label: f.get('label'), note: f.get('note') || '' });
      await refreshSession();
      toast('Saved', 'good');
      dlg.querySelector('form').reset();
    }));

    // install
    $('#btnInstall').onclick = guard(async () => {
      const btn = $('#btnInstall');
      if (btn.disabled) return;
      btn.disabled = true;
      try {
        const activeGame = S.game || 'iw5';
        const gameLabel = activeGame === 't4' ? 'World at War' : 'MW3';
        const [plan, allRunning] = await Promise.all([
          post('/install/plan', { modId: S.session.modId, version: S.session.baseVersion }),
          runningGames(),
          botsAvailable() ? refreshBotMod(false) : Promise.resolve(null),
          api('/games').then((info) => { if (info && info.config) S.config = info.config; }).catch(() => null),
        ]);
        const running = runningForGame(allRunning, activeGame);
        S.installAcknowledged = false;
        S.installPlayerName = '';
        S.installGameRunning = running.length > 0;
        $('#btnInstallLaunch').textContent = running.length ? `Close ${gameLabel} to install` : 'Write and launch';
        renderInstallPlan(plan);
        resetInstallRun();
        const ver = (S.session.versions || []).find((x) => x.number === S.session.baseVersion);
        dialogSub('dlgInstall', isFieldUnit()
          ? `${S.session.modName || S.session.modId} · v${S.session.baseVersion}${ver && ver.label ? ` "${ver.label}"` : ''}`
          : `${S.session.modId} · v${S.session.baseVersion}`);
        if (!$('#dlgInstall').open) $('#dlgInstall').showModal();
        if (isAcid()) installFrameButtons();
        $('#dlgInstall').scrollTop = 0;
        for (const n of $$('#installPlan, #installPlan > .fu-install-left, #installPlan > .fu-install-right')) n.scrollTop = 0;
      } finally {
        btn.disabled = !(S.session && S.session.open);
      }
    });
    $('#btnInstallCancel').onclick = () => $('#dlgInstall').close();
    $('#dlgInstall').addEventListener('install-replan', () => resetInstallRun());
    $('#dlgInstall').addEventListener('cancel', (e) => {
      if ($('#dlgInstall').getAttribute('aria-busy') === 'true') e.preventDefault();
    });
    $('#dlgInstall').addEventListener('close', () => {
      const dlg = $('#dlgInstall');
      if (dlg._printer) { dlg._printer.destroy(); dlg._printer = null; }
      atomStop();
      clearInstallRun();
      acidFrame();
      document.documentElement.classList.remove('ac-installing');
    });
    /** Back to waiting: no run state, no ending buttons. Field Unit's scope
     *  stays, idling; only closing the dialog stops it. */
    function clearInstallRun() {
      const dlg = $('#dlgInstall');
      delete dlg.dataset.atom;
      dlg.style.height = '';
      dlg.style.removeProperty('--ac-p');
      dlg.querySelectorAll('.fu-install-end').forEach((n) => n.remove());
      if (fuI) fuI.launching = false;
    }
    /** The atom's ending stays on screen until the user is done with it:
     *  Close, or -- when only the files were written -- Play, which runs them
     *  the way Write and launch would have. After Write and launch the game is
     *  already on its way, so there is nothing to play. */
    function installFinished(installed, launching) {
      const dlg = $('#dlgInstall');
      dlg.dataset.atom = 'done';
      if (fuI) fuI.launching = launching;
      fuInstallPaint();
      const menu = dlg.querySelector('menu');
      const close = el('button', 'btn fu-install-end', 'Close');
      close.type = 'button';
      close.onclick = () => dlg.close();
      menu.append(close);
      if (launching) { close.focus(); return; }
      const play = el('button', 'btn btn-accent fu-install-end', 'Play');
      play.type = 'button';
      play.onclick = guard(async () => {
        dlg.close();
        await playInstalled(installed, await runningGames());
      });
      menu.append(play);
      play.focus();
    }
    function resetInstallRun() {
      clearInstallRun();
      fuInstallPaint();
      fuLogClear();
      $('#installRun').hidden = true;
      $('#installRunError').hidden = true;
      $('#installRunError').textContent = '';
      $('#installRunMessage').textContent = 'Starting installation…';
      $('#installRunPercent').textContent = '0%';
      $('#installProgress').value = 0;
    }
    function setInstallBusy(busy) {
      $('#dlgInstall').setAttribute('aria-busy', String(busy));
      $('#btnInstallCancel').disabled = busy;
      $('#btnInstallConfirm').disabled = busy;
      $('#btnInstallLaunch').disabled = busy;
      // The switch is locked armed while the files are written.
      $$('#dlgInstall .fu-guard-switch, #dlgInstall .install-bots-opt input, #dlgInstall .install-name-opt input').forEach((b) => { b.disabled = busy; });
    }
    /** An arming covers one write: once a run is over, Field Unit's guard
     *  switch throws itself back to safe and the other looks' box unticks, so
     *  writing again asks again. */
    function disarmInstall() {
      const dlg = $('#dlgInstall');
      if (!dlg.open) return;
      const g = dlg.querySelector('.fu-guard');
      if (g && g._safe) { g._safe(); return; }
      const box = dlg.querySelector('.install-acknowledgement input');
      if (box && box.checked) {
        box.checked = false;
        box.dispatchEvent(new Event('change', { bubbles: true }));
      }
    }
    /** The install's status as the server has it. Not api(): a failed run's
     *  status carries its error, and api() throws on that, which lost where
     *  the run stopped and what had happened to each file. */
    async function installStatus(since) {
      const r = await fetch('/api/install/status' + (typeof since === 'number' ? '?since=' + since : ''));
      if (!r.ok) throw new Error('HTTP ' + r.status);
      return r.json();
    }
    function renderInstallProgress(status) {
      const total = Math.max(1, Number(status.total) || 1);
      const percent = Math.max(0, Math.min(100,
        Math.round((Number(status.done) || 0) * 100 / total)));
      $('#installRun').hidden = false;
      $('#installRunMessage').textContent = status.message || 'Working…';
      $('#installRunPercent').textContent = `${percent}%`;
      $('#installProgress').value = percent;
      atomProgress((Number(status.done) || 0) / total);
      fuInstallPaint(status);
      if (isAcid()) acidInstallReport(status, total);
      if (isFieldUnit()) fuLogReport(status);
      if (status.error) {
        $('#installRunError').textContent = status.error;
        $('#installRunError').hidden = false;
      }
    }
    /** Write the files. The caller decides what, if anything, then runs them;
     *  `launching` says whether it is about to, which decides the ending the
     *  Field Unit dialog offers. */
    async function writeInstall({ launching = false } = {}) {
      resetInstallRun();
      setInstallBusy(true);
      // Field Unit's scope is on screen from the moment the dialog opens and
      // now runs; Acid's sleeve runs its own atom (dressInstall). Both keep the
      // ending on screen.
      const scope = isFieldUnit() && Boolean(fuI);
      const sleeve = isAcid();
      if (scope) {
        $('#dlgInstall').dataset.atom = 'running';
        atomRun();
        fuLogStart();
      } else if (sleeve) {
        $('#dlgInstall').dataset.atom = 'running';
      }
      // Every report the installer logs from here on (InstallProgress keeps
      // them numbered): the last number before this run, then after each poll
      // the last one seen. A server that numbers nothing leaves it null, and
      // the page reads the latest message as it always did.
      let since = null;
      try { const st = await installStatus(); if (typeof st.seq === 'number') since = st.seq; }
      catch (_statusError) { /* then no log: the latest message only */ }
      const poll = async () => {
        const st = await installStatus(since);
        if (st.events && st.events.length) since = st.events[st.events.length - 1].n;
        return st;
      };
      const before = installedNow();
      // With a log, what the receipt prints is the installer's own reports;
      // this page's placeholder is not one of them.
      renderInstallProgress({ message: 'Starting installation…', done: 0, total: 10,
                              events: since === null ? undefined : [] });
      let settled = false;
      const request = post('/install', {
        modId: S.session.modId,
        version: S.session.baseVersion,
        acknowledged: S.installAcknowledged,
      });
      request.then(() => { settled = true; }, () => { settled = true; });
      // When the switch goes back to safe: after the success ending, once the
      // rings are back; straight away after a fault. Either way after the
      // buttons are released below, so it is what disables them again.
      let disarm = null;
      try {
        while (!settled) {
          await new Promise(resolve => setTimeout(resolve, 200));
          try { renderInstallProgress(await poll()); }
          catch (_statusError) { /* The install request carries the real error. */ }
        }
        const installed = await request;
        try { renderInstallProgress(await poll()); }
        catch (_statusError) { /* Install succeeded; ignore transient status poll error. */ }
        // Optional one-swoop bot calibration: update the installed bot weapon
        // table right after the mod writes (while the game is still closed).
        let botFailedMsg = null;
        if (S.installIncludeBots && botsAvailable() && S.botMod && S.botMod.canCalibrate) {
          renderInstallProgress({
            message: 'Calibrating bots (updating bot weapon config)…',
            done: 9, total: 10,
          });
          try {
            const botRes = await post('/bots/install', {
              game: S.game || 'iw5',
              mode: S.botMode,
              convergence: botLean(),
            });
            if (botRes && botRes.ok) {
              installed._bots = botRes;
              renderInstallProgress({
                message: botRes.stamp ? `Bots calibrated (${botRes.stamp})` : 'Bots calibrated',
                done: 10, total: 10,
              });
              try { await refreshBotMod(false); } catch (_e) { /* best-effort */ }
            } else {
              botFailedMsg = (botRes && botRes.message) || 'Bot calibration did not complete';
            }
          } catch (botErr) {
            botFailedMsg = botErr.message || String(botErr);
          }
        }
        if (botFailedMsg) {
          const msg = `Weapon mod installed, but bot calibration stopped: ${botFailedMsg}`;
          renderInstallProgress({ message: 'Mod written · bot calibration stopped', done: 10, total: 10, error: msg });
          toast(msg, 'bad');
        }
        if (scope || sleeve) {
          const ending = atomFinish('done');
          fuLogFinish('done');
          // The switch throws back, then the printout is torn off.
          disarm = () => ending.then(() => {
            if ($('#dlgInstall').dataset.atom !== 'done') return;
            disarmInstall();
            setTimeout(fuLogTear, 450);
          });
          installFinished(installed, launching && !botFailedMsg);
        } else if (!botFailedMsg) {
          $('#dlgInstall').close();
        }
        const info = await api('/games');
        S.games = info.games;
        reportChecks();
        paintInstallRoutes();
        return botFailedMsg ? null : installed;
      } catch (e) {
        try {
          const status = await poll();
          status.error = status.error || e.message || String(e);
          renderInstallProgress(status);
        } catch (_statusError) {
          renderInstallProgress({
            message: 'Installation stopped', done: 0, total: 10,
            error: e.message || String(e),
          });
        }
        if (scope || sleeve) {
          $('#dlgInstall').dataset.atom = 'failed';
          atomFinish('failed');
          fuInstallPaint();
          disarm = () => { disarmInstall(); setTimeout(fuLogTear, 900); };
        }
        // The previous installation comes out before the build (App.install),
        // so a run that stops can leave the game with none: say so.
        try {
          S.games = (await api('/games')).games;
          reportChecks();
          paintInstallRoutes();
          if (before && !installedNow()) {
            const err = $('#installRunError');
            err.textContent += ` The previous installation (${before.modId} v${before.version}) `
              + 'was taken out before the build, so the game has none installed now.';
            err.hidden = false;
          }
        } catch (_gamesError) { /* the error above is what matters */ }
        fuLogFinish('failed', $('#installRunError').textContent);
        console.error(e);
        return null;
      } finally {
        setInstallBusy(false);
        if (disarm) disarm();
      }
    }

    // Writes and stops. The files on disk are inert until fs_game points at
    // them, so this says so rather than pretending the job is done.
    $('#btnInstallConfirm').onclick = guard(async () => {
      const installed = await writeInstall();
      if (!installed) return;
      // Field Unit's dialog is still open and offers Play instead.
      if ($('#dlgInstall').open) return;
      const botSuffix = installed._bots ? ' · Bots calibrated' : '';
      toast((installed.method === 'core_patch'
        ? 'Core patch installed. Start MW3 to load it'
        : 'Installed. Use Game ▸ Launch, or Write and launch next time') + botSuffix, 'good');
    });

    // Writes and runs — the whole job in one action.
    $('#btnInstallLaunch').onclick = guard(async () => {
      const running = await runningGames();
      const installed = await writeInstall({ launching: true });
      if (!installed) return;
      await playInstalled(installed, running);
    });

    /** Run what was just written: select it in the game that is up, or start
     *  one. `running` is read before the write, since the write can take long
     *  enough for that to change and the core patch needs the game closed. */
    async function playInstalled(installed, running) {
      const activeGame = S.game || 'iw5';
      const gameLabel = activeGame === 't4' ? 'World at War' : 'MW3';
      const matching = runningForGame(running, activeGame);
      const typedName = (S.installPlayerName || '').trim();
      const launchPayload = typedName ? { game: activeGame, name: typedName } : { game: activeGame };
      if (activeGame === 't4') {
        if (matching.length) {
          toast('World at War is already running and loads mods at startup — close it and launch World at War to load the rebuilt mod.', 'bad');
          return;
        }
        const r = await post('/game/client', launchPayload);
        if (typedName) {
          api('/games').then((info) => { if (info && info.config) S.config = info.config; }).catch(() => {});
        }
        toast(`${gameLabel} starting (pid ${r.pid}) with mod folder loaded`, 'good');
        return;
      }
      if (matching.length) {
        reportApply(await applyInstalled());
        return;
      }
      const r = await post('/game/client', launchPayload);
      if (typedName) {
        api('/games').then((info) => { if (info && info.config) S.config = info.config; }).catch(() => {});
      }
      const botNote = installed._bots ? ' (bots calibrated)' : '';
      const plutoNote = r.plutoniumPatch?.reapplied ? ' · re-applied AK-74u / Intervention patch' : '';
      toast((installed.method === 'core_patch'
        ? `${gameLabel} starting (pid ${r.pid}) with the rebuilt patch${botNote}`
        : `${gameLabel} starting (pid ${r.pid}). The mod is selected at the main menu${botNote}`) + plutoNote, 'good');
      if (r.plutoniumPatch?.state === 'updated_upstream') {
        toast(r.plutoniumPatch.detail, 'bad');
      }
      // A cold start takes the better part of a minute to reach the menu, and
      // the mod cannot be selected before then.
      reportApply(await applyInstalled({ waitMs: 180000 }));
    }

    // managing mods
    $('#btnManageMods').onclick = guard(async () => {
      $('#dlgMods').showModal();
      await renderMods();
    });
    $('#btnModsClose').onclick = () => $('#dlgMods').close();
    $('#btnModsNew').onclick = () => { $('#dlgMods').close(); openNewMod(); };
    $('#btnModsImport').onclick = () => { $('#dlgMods').close(); openImportDialog(); };
    $('#btnImportCancel').onclick = () => $('#dlgImportMod').close();
    $('#btnDeleteModCancel').onclick = () => $('#dlgDeleteMod').close();

    // the running game
    $('#btnGame').onclick = guard(async () => {
      $('#dlgGame').showModal();
      await renderGamePanel();
    });
    $('#btnGameClose').onclick = () => $('#dlgGame').close();

    // settings
    $('#btnSettings').onclick = guard(async () => {
      const btn = $('#btnSettings');
      if (btn.disabled) return;
      btn.disabled = true;
      try {
        await renderSettings();
        if (!$('#dlgSettings').open) $('#dlgSettings').showModal();
      } finally {
        btn.disabled = false;
      }
    });
    $('#btnSettingsClose').onclick = () => $('#dlgSettings').close();

    global_resize();
    window.addEventListener('resize', debounce(global_resize, 180));
    // How much of the stats pane shows at once, and how much of that the
    // sticky compare bar covers: the stat charts fill the rest (.stat-charts).
    const statsPane = $('.pane[data-pane="stats"]'), bar = $('#statsCompareBar');
    const fitVars = () => {
      // Hidden on another tab the pane reads 0; keep the last real height.
      if (statsPane.clientHeight) statsPane.style.setProperty('--pane-h', statsPane.clientHeight + 'px');
      const b = bar.hidden ? 0 : bar.offsetHeight + (parseFloat(getComputedStyle(bar).marginBottom) || 0);
      statsPane.style.setProperty('--bar-h', b + 'px');
    };
    if ('ResizeObserver' in window) {
      const ro = new ResizeObserver(fitVars);
      ro.observe(statsPane);
      // The bar too: it grows a line as weapons join, and goes when they leave.
      ro.observe(bar);
    }
  }

  /* ── the bots tab's inspector ────────────────────────────────────
   *
   * Every explanation on the Bots tab used to be a native `title`: 513 of them
   * on one surface, median 260 characters, the longest 729 over five lines,
   * and 480 sitting on elements no keyboard could reach. A `title` has no
   * keyboard path at all, does not exist on touch, waits about a second,
   * vanishes on mouse-out so it cannot be read slowly or referred back to,
   * cannot be selected, and is styled by the OS -- so the arithmetic these
   * strings are mostly made of arrives as prose.
   *
   * That matters more here than it would anywhere else in the app, because the
   * translation *is* the feature: `botcal.preview()` exists to turn a `kick` of
   * 1.515 into "bursts of 5 rounds instead of 8", and the panel was delivering
   * that translation through the weakest channel a browser has.
   *
   * So: a docked panel rather than a popover. A 729-character popover floats
   * over the rows you are comparing this row against, and comparing rows is
   * the one thing this table is for.
   */

  /* Where an explanation lives now that it is not an attribute.
   *
   * A WeakMap rather than a `data-` attribute: these strings run to 729
   * characters, there are 500 of them, and writing them into the DOM would
   * treble the markup of the table to store text only JavaScript ever reads.
   * It also keeps them out of the copy buffer when a user selects the table.
   */
  const WHY = new WeakMap();

  /** Attach an explanation to a node, for the inspector to render.
   *
   *  This is the replacement for `node.title = ...` on the Bots tab, and it
   *  deliberately does NOT also set `title`. Keeping both would put the same
   *  text on screen twice, one copy of it covering the rows the panel exists
   *  to keep visible.
   */
  function explain(node, text) {
    if (!text) return node;
    WHY.set(node, String(text));
    node.classList.add('has-why');
    return node;
  }

  const BotInspect = (() => {
    let shown = null;

    /** The heading: which column, and which weapon.
     *
     *  Free, and the `title` never had it -- a tooltip appears at the pointer,
     *  so it is self-locating, while a panel at the bottom of the screen has
     *  to say what it is describing. Read out of the grid rather than passed
     *  in, so a column added to the table is labelled without being registered
     *  anywhere.
     */
    function where(node) {
      // A control in the settings strip is in no grid, so it names itself.
      if (node.dataset.whyTitle) return { col: 'setting', row: node.dataset.whyTitle };
      const row = node.closest('.bot-row, .bot-head, .bot-sim-row');
      if (!row) return { col: '', row: '' };
      const cell = node.closest('.bot-cell, .bot-h, .bot-name') || node;
      const idx = Array.from(row.children).indexOf(cell);
      // The heading row is looked for in the row's own parent, not in a
      // `.bot-grid`: the lobby-spread table has no grid wrapper, and scoping
      // this to one would have labelled every cell in it with an empty string.
      const scope = row.parentElement;
      const head = scope && scope.querySelector('.bot-head, .bot-sim-row.is-head');
      const col = head && idx >= 0 && head.children[idx]
        ? head.children[idx].textContent.trim() : '';
      const name = row.querySelector('.bot-name');
      // A heading row describes itself, so it goes in the value slot; naming
      // it after its own first cell would read as "weapon - weapon".
      const isHead = row.classList.contains('bot-head')
                     || row.classList.contains('is-head');
      if (isHead) return { col: 'column', row: cell.textContent.trim() };
      return { col: col, row: name ? (name.dataset.label || name.textContent.trim()) : '' };
    }

    /** Render one explanation as the layout it has always secretly been.
     *
     *  Every one of these strings is built as "arithmetic, then measurement,
     *  then caveat", newline-separated, by `calc()` and its callers. A `title`
     *  flattens that into one OS-styled blob. Here the arithmetic gets a
     *  monospace box and the rest gets paragraphs -- no content is invented or
     *  reworded, only the structure that was already in the string is honoured.
     */
    function body(text) {
      const frag = document.createDocumentFragment();
      const lines = String(text).split('\n').map((s) => s.trim()).filter(Boolean);
      lines.forEach((line, i) => {
        // Only the opening line is ever a sum, and only when it actually
        // contains one -- `calc()` returns prose ("...unchanged: nothing in
        // this mod moved the measurement this multiplies") whenever the
        // multiplier is 1, and boxing that as arithmetic would be a lie.
        const isSum = i === 0 && /[×÷=]/.test(line);
        frag.append(el('p', isSum ? 'bot-inspect-sum' : null, line));
      });
      return frag;
    }

    // What the paragraph above the table used to say. It was in the way on
    // every visit, and the panel has nothing else to show until a cell is
    // pointed at, so this is where it lives now.
    const GLOSSARY = [
      ['Numbers', 'are what the bots will do. The ▲ or ▼ beside one is how '
        + 'far it moved from what they did before. That is the direction of a '
        + 'change, not better or worse: a shotgun that fights closer, or stops '
        + 'going for heads it gains nothing from, has moved the right way. Tick '
        + '"Show old values" to see the previous number instead.'],
      ['Quality', 'is the exception, the one number that is a judgement: how '
        + 'many kills a second this gun manages across the ranges a match is '
        + 'fought at, over its class median among the guns in this mod. Green '
        + 'is above par, red below. Pick rate uses it.'],
      ['Back up in', 'is how long until the gun can shoot again. On anything '
        + 'fed shell by shell that is the first shell, not the last.'],
      ['Reloads at', 'is how empty the magazine gets before a bot reloads with '
        + 'somebody in front of it. "cover" means it walks out of the line of '
        + 'fire to do it, "banks" how many rounds it feeds in before breaking '
        + 'off to fight, and "<Nu" the distance inside which there is no time '
        + 'to reload at all, so it fires what it has or draws its other gun.'],
    ];

    function hint() {
      const frag = document.createDocumentFragment();
      const p = el('p', 'bot-inspect-hint');
      p.append('Hover a cell, or tab into the table and use the ');
      p.append(el('kbd', null, '←↑↓→'));
      p.append(' keys, to see how its number was arrived at.');
      frag.append(p);
      const g = el('div', 'bot-glossary');
      g.append(el('h4', null, 'Reading the table'));
      for (const [term, text] of GLOSSARY) {
        const line = el('p');
        line.append(el('b', null, term), ' ' + text);
        g.append(line);
      }
      frag.append(g);
      return frag;
    }

    /** What you can do about the weapon being described.
     *
     *  In the panel rather than in the row: a row already holds eleven cells,
     *  and two buttons on each of forty rows would be noise. Only rows of the
     *  calibration table name a weapon; the lobby sim's rows do not.
     */
    function actions(node) {
      const host = $('#botInspectActions');
      if (!host) return;
      const row = node && node.closest('.bot-row[data-weapon]');
      if (!row) { host.replaceChildren(); delete host.dataset.weapon; return; }
      const weapon = row.dataset.weapon;
      if (host.dataset.weapon === weapon && host.children.length) return;
      host.dataset.weapon = weapon;
      const open = el('button', 'btn btn-sm', 'Open ' + displayName(weapon) + ' in Weapons');
      open.onclick = guard(() => openInWeapons(weapon));
      const block = el('button', 'btn btn-ghost btn-sm', 'Blocklist for this gun');
      block.onclick = () => {
        S.botExclScope = weapon;
        selectBotPage('blocklist');
        if (S.botData) renderExclusions(S.botData);
      };
      host.replaceChildren(open, block);
    }

    function show(node) {
      const panel = $('#botInspector');
      if (!panel) return;
      const text = WHY.get(node);
      // A cell with nothing to say must *clear* the panel, not leave the last
      // cell's explanation standing under a new cursor. Caught in the browser:
      // arrowing from a heading onto a cell left the heading's text and the
      // heading's highlight in place, which reads as an explanation of the
      // cell you are now on. A tooltip could not make this mistake, because it
      // was attached to the thing it described; a panel is not, so it has to
      // keep itself honest.
      if (!text) { reset(); return; }
      if (shown === node) return;
      if (shown) shown.classList.remove('is-explaining');
      shown = node;
      node.classList.add('is-explaining');
      const w = where(node);
      $('#botInspectWhere').textContent = w.col || '';
      $('#botInspectValue').textContent = w.row || '';
      $('#botInspectBody').replaceChildren(body(text));
      actions(node);
    }

    function reset() {
      const panel = $('#botInspector');
      if (!panel) return;
      if (shown) shown.classList.remove('is-explaining');
      shown = null;
      $('#botInspectWhere').textContent = '';
      $('#botInspectValue').textContent = '';
      $('#botInspectBody').replaceChildren(hint());
      actions(null);
    }

    /** Roving tabindex over one grid, plus the pointer path into the panel.
     *
     *  One tab stop for the whole grid rather than one per cell. Making all
     *  400 cells tabbable would make every explanation reachable and the tab
     *  order useless, which is trading one accessibility problem for another;
     *  a roving tabindex is the documented pattern for `role=grid` and costs
     *  the keyboard user one stop per weapon class.
     *
     *  The weight column is the exception and needs no help: it holds a real
     *  `<input>`, which is already a tab stop, so its explanation is wired to
     *  the input's own focus instead.
     */
    function wire(grid) {
      const cells = () => Array.from(
        grid.querySelectorAll('.bot-h, .bot-name, .bot-cell'))
        .filter((c) => c.parentElement.classList.contains('bot-head')
                    || c.parentElement.classList.contains('bot-row')
                    || c.parentElement.classList.contains('bot-sim-row'));

      const all = cells();
      all.forEach((c, i) => { c.tabIndex = i === 0 ? 0 : -1; });

      function move(from, to) {
        if (!to) return;
        from.tabIndex = -1;
        to.tabIndex = 0;
        to.focus();
      }
      grid.addEventListener('keydown', (e) => {
        const cur = e.target.closest('.bot-h, .bot-name, .bot-cell');
        if (!cur || !grid.contains(cur)) return;
        const row = cur.parentElement;
        const rows = Array.from(grid.children)
          .filter((r) => r.children.length && !r.hidden
                      && r.matches('.bot-head, .bot-row, .bot-sim-row'));
        const ri = rows.indexOf(row);
        const ci = Array.from(row.children).indexOf(cur);
        let to = null;
        if (e.key === 'ArrowRight') to = row.children[ci + 1];
        else if (e.key === 'ArrowLeft') to = row.children[ci - 1];
        // Column index is kept across rows, which is what makes this useful:
        // holding Down reads one quantity all the way down a class.
        else if (e.key === 'ArrowDown' && rows[ri + 1])
          to = rows[ri + 1].children[Math.min(ci, rows[ri + 1].children.length - 1)];
        else if (e.key === 'ArrowUp' && rows[ri - 1])
          to = rows[ri - 1].children[Math.min(ci, rows[ri - 1].children.length - 1)];
        else if (e.key === 'Home') to = e.ctrlKey ? rows[0].children[0] : row.children[0];
        else if (e.key === 'End')
          to = e.ctrlKey ? rows[rows.length - 1].children[rows[rows.length - 1].children.length - 1]
                         : row.children[row.children.length - 1];
        else return;
        e.preventDefault();
        move(cur, to);
      });
    }

    /** Focus and hover, delegated once over the whole tab.
     *
     *  Delegated rather than bound per grid, and that is the fix for the trap
     *  this conversion has: the Bots tab has *two* producers of these cells.
     *  `renderBots` builds the calibration grids and `runBotSim` builds the
     *  lobby-spread table, and they share the `bot-h` / `bot-cell` / `bot-name`
     *  classes -- so anything wired per-grid works on one and silently not on
     *  the other. One listener on the pane covers both, plus the class-weight
     *  box in each group's `<summary>`, which is inside no grid at all.
     *
     *  Keyed on `.has-why` rather than on a class list, so an element only has
     *  to be registered with `explain()` to be reachable.
     *
     *  Neither event ever *clears* the panel, which is the whole gain over a
     *  `title`: the text stays put long enough to be read, compared against
     *  the row it explains, and selected.
     */
    function delegate() {
      const pane = $('#viewBots');
      if (!pane || pane.dataset.inspectWired) return;
      pane.dataset.inspectWired = '1';
      const hit = (e) => {
        const c = e.target.closest('.has-why');
        if (c) show(c);
      };
      // Hover is what a `title` trained every user of this tab to expect;
      // focus is what makes it work without a mouse.
      pane.addEventListener('focusin', hit);
      pane.addEventListener('mouseover', hit);
    }

    /** Tab stops for explained elements that are in no grid.
     *
     *  The lobby-spread table is the case: four column headings and a dozen
     *  row names, built by `runBotSim` rather than by `renderBots`, with no
     *  grid to rove a cursor over. There are few enough of them that plain tab
     *  stops are the right answer -- the reason `renderBots` needs a grid is
     *  that it has four hundred, not that tab stops are wrong.
     */
    function focusables(root) {
      const scope = root || $('#viewBots');
      if (!scope) return;
      for (const n of $$('.has-why', scope)) {
        if (n.closest('.bot-grid')) continue;                 // the grid roves
        if (n.matches('a, button, input, select, textarea, [tabindex]')) continue;
        n.tabIndex = 0;
      }
    }

    return { show, reset, wire, delegate, focusables };
  })();

  /* ── bots ───────────────────────────────────────────────────── */

  // Only the newest renderBots call may paint. The profile takes seconds, and
  // Refresh, the baseline and lean controls, every weight or blocklist edit and
  // a session reload all start one, so they overlap. Before this, the class
  // list in the rail was cleared when a call started and appended to when it
  // finished, so three overlapping calls left it three times over, and the
  // table showed whichever response landed last rather than the one asked for.
  let botRenderSeq = 0;

  /** What the Bot Warfare fork will do with these weapons.
   *
   * Built with DOM nodes rather than an HTML string: weapon names come from
   * the mod and end up in the page, and `el(tag, cls, text)` sets textContent,
   * so nothing here can be made to inject markup.
   *
   * Every tuned number is shown as "what it becomes" next to "what it was".
   * A multiplier on its own tells a reader nothing -- `kick 1.515` is not a
   * fact anybody can act on, but "bursts of 6 instead of 9" is the whole
   * point of the feature.
   */
  /* Acid's Bots sleeve (the design canvas's "Bots, hazard yellow / ink"):
     the headline at the head of the rail, the table's state under it as a
     stamp (the same #botDeploy, moved; it goes back above the pages in the
     other looks), and each class's quality as a row of bars. The rest is
     the stylesheet's. */
  function dressBots() {
    const rail = $('#viewBots .rail');
    const deploy = $('#botDeploy');
    let head = rail.querySelector(':scope > .ac-bots-head');
    if (!isAcid()) {
      if (head) head.remove();
      if (deploy.parentElement === rail) $('#botDrift').after(deploy);
      return;
    }
    if (!head) {
      head = el('div', 'ac-bots-head');
      head.append(el('span', 'ac-bots-word', 'Bots'),
        el('p', 'ac-bots-sub', 'What the Bot Warfare fork will fight with, weapon by weapon: each gun a '
          + 'multiplier on its class, generated from this mod and stamped with its version.'));
      rail.prepend(head);
    }
    if (deploy.parentElement !== rail) head.after(deploy);
    for (const band of $$('#viewBots .bot-page-head')) {
      moving(band, 30, (n, t) => { n.style.setProperty('--ac-slide', ((t % 1.6) / 1.6 * 28.28 - 28.28).toFixed(2) + 'px'); },
        () => S.view === 'bots' && !band.closest('[hidden]'));
    }
  }

  function qualityBars(rows) {
    const bars = el('span', 'ac-qbars');
    bars.setAttribute('aria-hidden', 'true');
    for (const r of rows.slice().sort((a, b) => (b.qClass || 0) - (a.qClass || 0))) {
      const q = Number(r.qClass) || 1;
      const b = el('i', q < 1 ? 'is-under' : '');
      b.style.height = Math.max(3, Math.min(26, Math.round((q - 0.6) / 0.85 * 26))) + 'px';
      bars.append(b);
    }
    return bars;
  }

  async function renderBots(opt) {
    dressBots();
    const host = $('#botView');
    const note = $('#botNote');
    const drift = $('#botDrift');
    if (!host) return;

    // No table means nothing to inspect. Reset on every path that bails out
    // below, so the panel never describes a cell from the mod that was open
    // a moment ago.
    BotInspect.reset();
    const seq = ++botRenderSeq;

    if (!S.session || !S.session.open) {
      S.botData = null;
      $('#botClassIndex').replaceChildren();
      host.replaceChildren(el('p', 'muted', 'Open a mod to see what the bots make of it.'));
      note.textContent = '';
      drift.hidden = true;
      $('#botDeploy').hidden = true;
      paintBotDot(null);
      return;
    }

    // What bot mod is here, before anything is measured for it. Profiling
    // first and asking afterwards is how the tab came to report a calibration
    // for bots that were not installed.
    await refreshBotMod();
    if (seq !== botRenderSeq) return;
    renderBotModPanel(S.botMod);
    if (botModBlocks()) {
      S.botData = null;
      $('#botClassIndex').replaceChildren();
      host.replaceChildren();
      note.textContent = '';
      drift.hidden = true;
      $('#botDeploy').hidden = true;
      // The filters and the how-to-read-it panel are furniture for a table
      // that is not there. Left up, they are the same lie in a quieter voice:
      // a filter box over nothing, and a column guide for columns that do not
      // exist.
      setBotFurniture(false);
      paintBotDot(null);
      return;
    }
    setBotFurniture(true);

    if (!(opt && opt.quiet)) note.textContent = 'measuring…';

    let d;
    try {
      d = await post('/bots/profile',
                     { mode: S.botMode, convergence: botLean() });
    } catch (e) {
      if (seq !== botRenderSeq) return;
      host.replaceChildren(el('p', 'muted', 'Could not read the bot profile: ' + e.message));
      note.textContent = '';
      return;
    }
    if (seq !== botRenderSeq) return;   // a newer call has taken over
    S.botData = d;

    // MOD_CONSTANTS mirrors the mod's own per-class numbers so this pane can
    // say what a multiplier does. If it has drifted, every "was" figure below
    // is wrong -- say so loudly rather than rendering a confident lie.
    if (d.drift && d.drift.length) {
      drift.replaceChildren(
        el('strong', null, 'Bot constants have drifted.'),
        el('span', null, d.drift.join('; ') +
          '. The "was" values below are measured against a stale copy.'));
      drift.hidden = false;
    } else {
      drift.hidden = true;
    }

    renderBotDeploy(d.table);

    if (!d.rows || !d.rows.length) {
      host.replaceChildren(el('p', 'muted', d.note || 'No weapons the bots can carry.'));
      note.textContent = '';
      return;
    }

    note.textContent = `${d.calibrated} of ${d.rows.length} tuned`;

    renderExclusions(d);

    const byClass = new Map();
    for (const r of d.rows) {
      // Banded by the class the bots *draw* a gun as -- the one its quality,
      // pick weight and class default belong to -- so the Dragunov sits with
      // the snipers. The combat tooltips keep r.class: that is what the bots
      // fight it as, and whose constants they quote.
      const band = r.qualityClass || r.class;
      if (!byClass.has(band)) byClass.set(band, []);
      byClass.get(band).push(r);
    }

    // Rows here are *what the bot will do*, and every one of them is a class
    // constant times a measured multiplier. The header says what the quantity
    // is; the cell (below) shows that multiplication with this weapon's own
    // numbers in it, because a reader who wants to know where 252u came from
    // is not helped by being told what "fights at" means.
    //
    // One grid for the whole roster, with the classes as bands inside it. It
    // used to be one card per class, which meant six copies of an eleven-column
    // heading and six tab stops. Now there is one sticky heading and one tab
    // stop, the arrow keys still read a column all the way down, and the bands
    // are not rows the cursor visits.
    //
    // "shoots out to" is on every row as a result, not only on spread weapons.
    // The rest show a faint dot, which costs less than columns that stop lining
    // up from one class to the next.
    const COLS = [
      ['weapon', ''],
      ['quality', 'Pick'], ['carried', 'Pick'],
      // "shoots out to" sits next to "fights at" because the pair is the
      // sentence §15.1 asked for: "fights at 299u, shoots out to 617u".
      ['fights at', 'Range'], ['shoots out to', 'Range'],
      ['hipfires to', 'Range'], ['engage ×', 'Range'],
      ['burst', 'Firing'], ['head', 'Firing'],
      ['back up in', 'Reload'], ['reloads at', 'Reload'],
    ];
    const grid = el('div', 'bot-grid');
    grid.setAttribute('role', 'grid');
    grid.setAttribute('aria-label', 'What the bots do with each weapon');
    grid.setAttribute('aria-colcount', String(COLS.length));

    // The families the eleven columns fall into. Presentation only: hidden
    // from assistive tech, and not a row the grid cursor visits.
    const families = el('div', 'bot-groups');
    families.setAttribute('aria-hidden', 'true');
    const runs = [];
    for (const [, fam] of COLS) {
      const last = runs[runs.length - 1];
      if (last && fam && last.fam === fam) last.n++;
      else runs.push({ fam, n: 1 });
    }
    for (const run of runs) {
      const s = el('span', run.fam ? 'bot-group-h' : null, run.fam);
      s.style.gridColumn = 'span ' + run.n;
      families.append(s);
    }
    grid.append(families);

    const head = el('div', 'bot-head');
    head.setAttribute('role', 'row');
    for (const [h] of COLS) {
      const th = el('span', 'bot-h', h);
      th.setAttribute('role', 'columnheader');
      // These are the only place the columns are defined anywhere, and
      // until now they were 61 tooltips no keyboard could reach.
      explain(th, COL_HELP[h] || '');
      head.append(th);
    }
    grid.append(head);

    // Built off the page and swapped in with the table, so the rail and the
    // table are always the same response.
    const index = document.createDocumentFragment();
    let rowCount = 1;
    for (const [cls, rows] of byClass) {
      const tuned = rows.filter((r) => r.calibrated).length;
      const band = el('div', 'bot-class');
      band.setAttribute('role', 'row');
      const bandCell = el('span', 'bot-class-cell');
      bandCell.setAttribute('role', 'rowheader');
      bandCell.setAttribute('aria-colspan', String(COLS.length));
      // The class default (§6): one action instead of six, and unlike a bulk
      // edit it writes nothing onto the weapons. A gun given its own weight
      // keeps it, and a gun added later inherits this.
      bandCell.append(el('span', 'bot-class-name', cls),
                      el('span', 'bot-count', `${tuned} of ${rows.length} tuned`),
                      classWeightBox(cls, d));
      band.append(bandCell);
      grid.append(band);

      // Every class is listed, including one nothing touched: "the bots treat
      // these exactly as before" is a real answer, and leaving it out would
      // look like the weapons went missing.
      const link = el('button', 'rail-item');
      link.append(el('span', null, cls), el('small', null, `${tuned}/${rows.length}`));
      const meter = el('span', 'rail-meter');
      const fill = el('i');
      fill.style.width = (rows.length ? (100 * tuned) / rows.length : 0).toFixed(0) + '%';
      meter.append(fill);
      link.append(meter);
      // Acid: the class's spread of quality, one bar a gun (the Bots board).
      if (isAcid()) link.append(qualityBars(rows));
      link.onclick = () => {
        if (S.botPage !== 'calibration') selectBotPage('calibration');
        band.scrollIntoView({ block: 'start' });
      };
      index.append(link);

      for (const r of rows) {
        const row = el('div', 'bot-row' + (r.calibrated ? '' : ' is-untuned'));
        row.setAttribute('role', 'row');
        // What the filters and the inspector's actions key on, so neither has
        // to read it back out of a cell's text.
        row.dataset.weapon = r.weapon;
        row.dataset.search = (r.weapon + ' ' + displayName(r.weapon)).toLowerCase();
        row.append(nameCell(r));
        row.append(qualityCell(r));
        row.append(weightCell(r, d));
        row.append(cell(r.preferredRange, r.preferredRangeStock, 'u',
          calc(r.classRange, r.range, r.preferredRange, 'u',
               r.class + ' class baseline')
          + '\nHow close the bot walks in once the fight has started. Applied '
          + 'once, because bot_preferred_range is in world units.'
          // §15 wants engagement distance shown against what the gun does AT
          // that distance, and this is that number: the distance above is a
          // choice, and what it costs in rounds is the consequence. Free —
          // preview() has computed it since the range work and nothing has
          // ever rendered it.
          + (r.shotsToKillAtRange
              ? '\nAt that distance it needs ' + r.shotsToKillAtRange
                + ' round' + (r.shotsToKillAtRange === 1 ? '' : 's') + ' to kill.'
              : '\nIt cannot kill at that distance at all. The bot still walks '
                + 'there, because bot_preferred_range is where it wants to stand, '
                + 'not a judgement of whether it should.')));
        row.append(reachCell(r));
        row.append(cell(r.hipfireCutoff, r.hipfireCutoffStock, 'u',
          calc(r.noAdsDistance, r.hip, r.hipfireCutoff, 'u',
               'no-ADS distance, shared by every class')
          + '\nBeyond this it aims down sights. The multiplier is the mean hip '
          + 'cone over a 5-round burst, inverted so that tighter is higher. '
          + 'canAds compares squared distances, so the mod applies it twice '
          + 'there and once here.'));
        row.append(cell(r.burstRounds, r.burstRoundsStock, '', burstWhy(r)));
        row.append(cell(fmt(r.engageMulti), undefined, '',
          calc(fmt(r.engageMulti / (r.range || 1)), r.range, fmt(r.engageMulti),
               '', r.class + ' class default')
          + '\nSetWeaponDistMulti: how far off it engages at all. Its result '
          + 'is squared downstream, so a cut here bites harder than it reads.'));
        row.append(headCell(r));
        // Seconds until the gun can shoot again -- which on a shell-by-shell
        // reload is the first shell, not the twelfth, so the tag in the next
        // cell matters as much as this number does.
        row.append(cell(r.botReloadSecs, r.botReloadSecsStock, 's',
          calc(r.classReloadSecs, r.reload, r.botReloadSecs, 's',
               r.class + ' stock class median')
          + '\nMeasured on this gun: ' + r.reloadUsable + 's to the first '
          + 'usable round, ' + r.reloadFull + 's to a full magazine'
          + (r.segmentedReload ? ', fed shell by shell.' : '.')
          + '\nThis class median is one of only two constants in the mod that '
          + 'are not free to be retuned: the product has to come out as real '
          + 'seconds, because GSC compares it against a clock.'));
        row.append(reloadCell(r));
        // Set here rather than in the cell producers, so a producer added
        // later cannot forget it and quietly drop its column out of the
        // grid's row model.
        for (const c of row.children) c.setAttribute('role', 'gridcell');
        grid.append(row);
        rowCount++;
      }
    }
    grid.setAttribute('aria-rowcount', String(rowCount));
    host.replaceChildren(grid);
    $('#botClassIndex').replaceChildren(index);
    applyBotFilter();
    // After the grid is in the document, so `closest()` and `focus()` in the
    // wiring see a real tree.
    BotInspect.wire(grid);
    BotInspect.delegate();
    // Covers the blocklist labels, which are in the view but in no grid.
    BotInspect.focusables();
    BotInspect.reset();

    /** A value, and how far it moved.
     *
     *  Both readings of the move are rendered and CSS shows one: the delta by
     *  default, because "▲59" scans down a column and "299u from 240u" does
     *  not, and the old value when "Show old values" is ticked. Neither is
     *  coloured. The direction of a change is not a verdict, and the green and
     *  red this used to carry said it was, which a paragraph of legend then
     *  had to take back.
     */
    function cell(now, was, unit, why) {
      const moved = was !== undefined && was !== null && now !== was;
      const n = el('span', 'bot-cell' + (moved ? '' : ' bot-flat'));
      n.append(el('span', 'bot-now', String(now) + unit));
      if (moved) {
        const a = Number(now), b = Number(was);
        const numeric = isFinite(a) && isFinite(b);
        if (numeric) {
          const diff = Math.round((a - b) * 100) / 100;
          n.append(el('span', 'bot-delta',
            (a > b ? '▲' : '▼') + (Math.abs(diff) || '<0.01')));
        }
        n.append(el('span', 'bot-from' + (numeric ? '' : ' is-only'),
                    'from ' + String(was) + unit));
      }
      if (why) explain(n, why);
      return n;
    }
    /** "240u × 1.051 = 252u", or just the baseline when nothing moved.
     *
     *  The arithmetic rather than the result, because every number in this
     *  table is a class constant times a measured multiplier and which half
     *  moved is the actionable part: a shotgun fighting further out because
     *  the mod gave it reach is a different fact from one fighting further out
     *  because the class baseline changed.
     */
    function calc(base, mult, now, unit, what) {
      const b = String(base) + unit;
      if (mult === 1) return `${b}, the ${what}, unchanged: nothing in this ` +
        'mod moved the measurement this multiplies.';
      return `${b} (${what}) × ${fmt(mult)} = ${now}${unit}`;
    }
    /** How good this gun is against the other guns in *this mod*.
     *
     *  The cell is the class figure, which is what pick rate actually uses.
     *  The whole-roster figure is in the panel only: it is a readout, because
     *  a globally-best gun is not allowed to drain the lobby, so nothing
     *  consumes it.
     */
    function qualityCell(r) {
      if (!r.scored || r.qClass === null) {
        const n = el('span', 'bot-cell bot-flat');
        n.append(el('span', 'bot-tag', 'no data'));
        // Abstention is a distinct answer from a bad score, and saying so is
        // the point: two stock weapons ship with no WeaponCompleteDef, and
        // scoring them anyway produced 0.08 for one gun and 1.82 -- top of the
        // game -- for the same gun under a different guard. Neither number
        // was about the gun.
        explain(n, 'Not scoreable: this weapon has no WeaponCompleteDef, so '
          + 'fire rate and magazine size are missing. It gets the neutral pick '
          + 'weight rather than the floor, because a floor would be a verdict '
          + 'and there is no evidence here to reach one.');
        return n;
      }
      const good = r.qClass >= 1;
      const n = el('span', 'bot-cell bot-quality ' + (good ? 'bot-good' : 'bot-bad'));
      n.append(el('span', 'bot-now', fmt(r.qClass) + '×'));
      // Centred on par and clamped at twice it, so one outlier does not
      // flatten every other bar in the column.
      const bar = el('span', 'bot-qbar');
      const fill = el('i');
      const x = Math.max(0, Math.min(2, r.qClass)) * 50;
      fill.style.left = Math.min(50, x) + '%';
      fill.style.right = (100 - Math.max(50, x)) + '%';
      bar.append(fill);
      n.append(bar);
      explain(n, (r.engageTtk !== null
          ? r.engageTtk + 's to kill this gun’s average target, weighted over '
            + 'the distances a match is actually fought at.\n'
          : '')
        + fmt(r.qClass) + '× its ' + (r.qualityClass || r.class) + ' class median'
        + (r.qGame !== null ? ', ' + fmt(r.qGame) + '× the whole roster’s' : '')
        + '. Pick rate uses the class figure only, so no single gun can drain '
        + 'a lobby however good it is.'
        + '\nRecoil counts twice: as a rate (how fast the sights recentre) '
        + 'and as accuracy. Everything is measured against this mod’s own '
        + 'guns, not stock, so a pass that buffs every gun should leave the '
        + 'ordering alone.');
      return n;
    }
    /** How far the pellets actually reach — §15.1's sentence.
     *
     *  Deliberately not `cell()` + `calc()`, and the KSG is why. Its measured
     *  reach is 522u against a stock class median of 500, which the 10%
     *  deadband snaps to a multiplier of 1.000 — and `calc()` renders a
     *  multiplier of 1 as "nothing in this mod moved the measurement this
     *  multiplies", which here is false. The mod moved it by 22 units and the
     *  export decided that was close enough to leave alone. Those are
     *  different statements and the panel has to make the second one.
     *
     *  So: the gate the bot will use, the measurement behind it, and the wall
     *  past which the pellets do not exist at all.
     */
    function reachCell(r) {
      if (r.reachUnits === null || r.reachUnits === undefined) {
        // A faint dot rather than "no wall": every rifle and pistol has this
        // cell now, and forty copies of a phrase are noise.
        const n = el('span', 'bot-cell bot-flat', '\u00b7');
        explain(n, 'Nothing bounds this weapon\u2019s reach, so the export '
          + 'abstains and the bot uses the flat class cut. Only spread '
          + 'weapons have a pellet-trace limit to measure against.');
        return n;
      }
      const n = cell(r.shotgunCutoff, r.shotgunCutoffStock, 'u');
      const snapped = r.reach === 1 && r.reachUnits !== r.shotgunCutoff;
      explain(n, r.shotgunCutoffStock + 'u (the shotgun cut, shared by every '
        + 'spread weapon) \u00d7 ' + fmt(r.reach) + ' = ' + r.shotgunCutoff + 'u'
        + (snapped
            ? '\nMeasured at ' + r.reachUnits + 'u, which is inside the 10% '
              + 'deadband, so the export left it alone rather than emitting a '
              + 'row. Not "unchanged": the mod moved it by '
              + Math.abs(r.reachUnits - r.shotgunCutoffStock) + 'u and that was '
              + 'judged close enough.'
            : '\nMeasured: its pellets still kill out to ' + r.reachUnits + 'u.')
        + '\nPast ' + r.reachWall + 'u the pellets stop existing: the engine '
        + 'stops tracing them there, so that is the hard ceiling on this number.'
        + (r.reachShots
            ? '\nOver the ' + r.reachBudget + 's engagement budget it gets '
              + fmt(r.reachShots) + ' of its ' + r.reachMagazine + ' rounds'
              + (r.reachShots >= r.reachMagazine
                  ? ', so the magazine limits it, not the clock.'
                  : ', so the magazine is not what limits it.')
            : '')
        + '\nThis is the one weapon number made of magnitude rather than '
        + 'shape. isInRange compares squared distances, so the mod applies '
        + 'the multiplier twice there and once here.');
      return n;
    }
    /** What a bot does about reloading this gun, in rounds and in words.
     *
     *  Deliberately not a multiplier: the whole point of the reload work is
     *  that "reload 2.195" is unreadable and "only when it is empty, and it
     *  walks out of the line to do it" is not. The tags are the three
     *  behaviours that differ per weapon, so a row with no tags is a gun the
     *  bots treat as ordinary.
     */
    function reloadCell(r) {
      const n = el('span', 'bot-cell');
      n.append(el('span', 'bot-now', r.botReloadInFightRounds + ' rd'));
      explain(n, 'Reloads with a threat in front of it once the magazine is '
        + 'under ' + Math.round(r.botReloadInFight * 100) + '% ('
        + r.botReloadInFightRounds + ' of ' + r.clipSize + ' rounds).'
        + (r.botReloadInFightRounds === 0
            ? ' Zero is a real answer: it means only when empty.'
            : '')
        + '\nThe threshold comes off "back up in": under 1.5s it reloads '
        + 'freely, over 4s almost never, and anything fed shell by shell takes '
        + 'the fast branch whatever its seconds say.'
        + (r.botReloadBank
            ? '\nbanks ' + r.botReloadBank + ': loads that many shells, then '
              + 'turns back to fight instead of finishing the tube. That is '
              + Math.ceil(r.botKillRounds)
              + (Math.ceil(r.botKillRounds) === 1 ? ' round' : ' rounds')
              + ' for a kill at this range, plus the spare the dvar adds.'
            : '')
        + (r.botReloadInCover
            ? '\ncover: the reload is long enough that it walks out of the '
              + 'line of fire first.'
            : '')
        + (r.botReloadCloseRange
            ? '\n<' + r.botReloadCloseRange + 'u: inside this distance there '
              + 'is no time to reload. It fires what it has, or draws its '
              + 'other gun.'
            : ''));
      const tags = [];
      if (r.botReloadBank) tags.push('banks ' + r.botReloadBank);
      if (r.botReloadInCover) tags.push('cover');
      // "shell" only ever coincides with "banks", which already implies it --
      // and the pair pushed the cell to two lines, so rows in the spread group
      // came out taller than everything else.
      if (r.segmentedReload && !r.botReloadBank) tags.push('shell');
      // The one distance in the reload policy: inside it there is no time to
      // load, so the bot fires what it has or draws its other gun.
      if (r.botReloadCloseRange) tags.push('<' + r.botReloadCloseRange + 'u');
      if (tags.length) {
        const chips = el('span', 'bot-chips');
        for (const t of tags) chips.append(el('span', 'bot-chip', t));
        n.append(chips);
      }
      return n;
    }
    /** The §6 override: a hand multiplier on how often bots carry this gun.
     *
     *  A number box rather than a slider, and it shows the *emitted* weight
     *  beside it rather than only what was typed — the two differ whenever a
     *  class default is standing behind the weapon or the clamp bit, and a
     *  control that hides the difference is one you cannot tell has worked.
     *
     *  Empty means "no override", which is not the same as 1.0: a cleared
     *  weapon falls back to its class default and a weapon pinned at 1.0 does
     *  not. The placeholder says which one you are looking at.
     */
    function weightCell(r, data) {
      const n = el('span', 'bot-cell bot-weight');
      const box = document.createElement('input');
      box.type = 'number';
      box.step = '0.05';
      box.min = String(data.weightRange[0]);
      box.max = String(data.weightRange[1]);
      box.className = 'bot-weight-box';
      box.value = r.manualFrom === 'weapon' ? String(r.manual) : '';
      // With no override of its own the placeholder *is* the answer -- the
      // inherited class default, or else whatever the calibration computed --
      // so there is nothing left for the "was" span below to add.
      box.placeholder = round2(r.manualFrom === 'class' ? r.manual : r.weight);
      // On both the input and the cell around it, and they need to be both.
      // The input is what focus lands on -- it is a real tab stop and always
      // was -- while the cell is what a mouse is over and what the grid cursor
      // addresses. Explaining only one of them makes the panel go blank
      // halfway across a column, which reads as a bug in the panel.
      const wWhy = weightWhy(r, data);
      explain(box, wWhy);
      explain(n, wWhy);
      // An accessible name, since the explanation is no longer a `title` and
      // `title` was the only thing naming this input.
      box.setAttribute('aria-label', 'How often bots carry ' + r.weapon);
      if (r.manualFrom) box.classList.add('is-set-' + r.manualFrom);
      box.onchange = guard(async () => {
        const raw = box.value.trim();
        await post('/bots/weight',
                   { weapon: r.weapon, value: raw === '' ? null : Number(raw) });
        S.session = await api('/session');
        renderSessionChrome();
        await refreshChangeCount();
        await renderBots({ quiet: true });
      });
      n.append(box);
      // The emitted number, quietly, and **only where it differs from what was
      // typed** -- which happens when the pick lean lets measured quality in,
      // or when the clamp bit. Showing it unconditionally duplicated the
      // placeholder on every uncustomised row and overflowed the column.
      if (r.manualFrom === 'weapon'
          && Math.abs(r.weight - r.manual) > 0.005)
        n.append(el('span', 'bot-emitted', '= ' + round2(r.weight)));
      return n;
    }
    function round2(v) { return (Math.round(v * 100) / 100).toString(); }
    /** "every gun of this class, unless it says otherwise". */
    function classWeightBox(cls, data) {
      const wrap = el('span', 'bot-class-weight');
      wrap.append(el('span', 'bot-count', 'carried'));
      const box = document.createElement('input');
      box.type = 'number';
      box.step = '0.05';
      box.min = String(data.weightRange[0]);
      box.max = String(data.weightRange[1]);
      box.className = 'bot-weight-box';
      const set = data.classWeights[cls];
      box.value = set === undefined ? '' : String(set);
      box.placeholder = '1';
      explain(box, 'How often bots carry ' + cls + ' weapons as a whole, unless '
        + 'a gun carries its own number. A default rather than a bulk edit: it '
        + 'writes nothing onto the weapons, so a gun you have already set keeps '
        + 'its value and a gun added later inherits this.'
        + '\nClear the box to remove it. Range ' + data.weightRange[0] + '–'
        + data.weightRange[1] + '.');
      box.setAttribute('aria-label', 'How often bots carry ' + cls + ' weapons');
      // The summary is a click target that toggles the <details>; typing in a
      // box inside it must not also collapse the group.
      box.onclick = (e) => e.stopPropagation();
      box.onchange = guard(async (e) => {
        e.stopPropagation();
        const raw = box.value.trim();
        await post('/bots/weight',
                   { class: cls, value: raw === '' ? null : Number(raw) });
        S.session = await api('/session');
        renderSessionChrome();
        await refreshChangeCount();
        await renderBots({ quiet: true });
      });
      wrap.append(box);
      return wrap;
    }
    function weightWhy(r, data) {
      const flat = data.convergence === 'flat';
      return 'How often bots end up carrying this, as a multiplier. '
        + (r.manualFrom === 'weapon'
            ? 'Set on this weapon.'
            : r.manualFrom === 'class'
              ? 'Inherited from the ' + (r.qualityClass || r.class) + ' class default ('
                + fmt(r.manual) + '×). Type here to override it for this gun '
                + 'alone.'
              : 'No override: leave it empty to keep whatever the calibration '
                + 'computed.')
        + '\nEmitted: ' + fmt(r.weight) + '×'
        + (flat
            ? ', and at the "flat" pick lean the calibration contributes '
              + 'nothing, so this multiplier is the whole of the weight.'
            : ', which is your multiplier times the measured quality raised to '
              + 'the pick-lean exponent.')
        + '\nWeight is a share of the pick among the guns an archetype likes '
        + 'equally: twice the weight, about twice as often, never all or '
        + 'nothing. Guns it likes less are not in that draw, so the weight '
        + 'cannot pull a bot onto them. Run the lobby simulation to see what '
        + 'it actually did.'
        + '\nRange ' + data.weightRange[0] + '–' + data.weightRange[1] + '; '
        + 'clear the box to remove the override.';
    }
    function nameCell(r) {
      const label = displayName(r.weapon);
      const n = el('span', 'bot-name');
      // Read by the inspector's heading, which would otherwise take the whole
      // cell's text and print the asset name glued onto the display name.
      n.dataset.label = label;
      const main = el('span', 'bot-name-main', label);
      n.append(main, el('span', 'bot-name-asset', r.weapon));
      let why = r.calibrated
        ? 'Carries a calibration row, looked up as "' + baseName(r.weapon)
          + '". getbaseweaponname strips the _mp, so the table is keyed on '
          + 'base names, not on the asset name shown here.'
        : 'No calibration row. The bots treat this exactly like the stock '
          + 'weapon and every multiplier below is 1.0. That is by design: in '
          + '"vs stock" mode an untouched game emits nothing.';
      // A gun with its own blocklist has to be visible in the table, or the
      // only place it exists is on another page -- and an exclusion that
      // nobody can see is the failure mode §6.1 is entirely about. Named when
      // there is one and counted when there are several, so the name column
      // does not wrap. The names are in the panel either way.
      if (r.excluded && r.excluded.length) {
        const tag = el('span', 'bot-tag bot-tag-block',
                       r.excluded.length === 1
                         ? 'no ' + r.excluded[0]
                         : r.excluded.length + ' blocked');
        // Appended to the cell's own explanation rather than carried on the
        // tag, which the grid cursor could never reach. One cell, one
        // explanation; the panel has room for both paragraphs.
        why += '\nNever given to a bot with this gun: ' + r.excluded.join(', ')
             + '.\nChange it on the Blocklist page.';
        main.append(tag);
      }
      explain(n, why);
      return n;
    }
    /** Rounds before the scripted recoil model makes the bot let go.
     *
     *  Worth spelling out because it is the least obvious number in the table:
     *  bots never experience engine recoil at all (bot_lookat rewrites the view
     *  angle every tick, so view kick is overwritten before it can matter), and
     *  this heat model is the *only* path a recoil edit has to reach them.
     */
    function burstWhy(r) {
      return calc(r.classKick, r.kick, fmt(r.heatPerShot), '',
                  r.class + ' heat per shot')
        + '\nThe bot stops firing past ' + r.letgoHeat + ' heat and gets one '
        + 'more round off on the tick it crosses, so ' + r.burstRounds
        + (r.burstRounds === 1 ? ' round' : ' rounds') + ' a burst.'
        + '\nBots never feel engine recoil (bot_lookat overwrites the view '
        + 'angle every tick), so this scripted model is the only way a recoil '
        + 'edit reaches them.';
    }
    /** How much the bot leans toward the head, and why it is not locHead.
     *
     *  The distinction is the finding: what a bot gains by aiming higher is not
     *  the damage multiplier but whether that multiplier crosses a
     *  shots-to-kill breakpoint. Every stock sniper carries locHead 1.5 and a
     *  payoff of exactly 1.00, because they already one-shot the body.
     */
    function headCell(r) {
      const n = el('span', 'bot-cell' + (r.head === 1 ? ' bot-flat' : ''),
                   r.head === 1 ? '-' : fmt(r.head) + '×');
      // The whole sum, not half of it: a payoff of 1.00 next to a lean of
      // 0.696 reads as a contradiction until you can see it divided by the
      // 1.44 the median weapon manages.
      explain(n, 'Headshot payoff ' + fmt(r.headPayoff) + '×'
        + (r.headNorm
            ? ' ÷ ' + fmt(r.headNorm) + '× (the stock game’s median) = '
              + fmt(r.head) + '×'
              // Only say "clamped" when it actually hit a bound. The raw
              // quotient and the emitted value differ by rounding on almost
              // every row, and calling that a clamp would cry wolf on all of
              // them and hide the handful that really were pinned.
              + (r.head <= 0.5 || r.head >= 1.8
                  ? ' (pinned at the [0.5, 1.8] clamp; the raw quotient is '
                    + fmt(r.headPayoff / r.headNorm) + '×)'
                  : '')
            : '')
        + '\nPayoff is the ratio of shots-to-kill body versus head, sampled at '
        + 'four ranges and averaged, not the raw damage multiplier. A gun '
        + 'that already one-shots the body gains nothing by aiming higher, and '
        + 'locHead would have said otherwise: every stock sniper carries 1.5 '
        + 'and pays exactly 1.00.'
        + '\nMeasured against the game-wide stock median rather than this '
        + 'class, because whether a headshot pays is a physical fact. Per-class '
        + 'medians would call shotguns normal among shotguns and cancel the '
        + 'finding.'
        + '\nApplied as a lean on the bone list the bot’s difficulty level '
        + 'already chose, clamped to [0.5, 1.8], so even a shotgun bot still '
        + 'takes the occasional head.');
      return n;
    }
    function fmt(v) { return (Math.round(v * 1000) / 1000).toString(); }
    /** maps\\mp\\_utility::getbaseweaponname, for the readout only. */
    function baseName(s) {
      const p = s.split('_');
      return p[0] === 'iw5' && p.length > 1 ? 'iw5_' + p[1] : p[0];
    }
  }

  /** Each loadout slot, and what decides it. Keyed on the slot names the
   *  simulator reports, so a slot added there shows up unexplained rather than
   *  breaking. */
  const SLOT_HELP = {
    'primary': 'The archetype’s best gun: one its weapon string or measured '
      + 'shape fits. Among the guns it likes equally, each is taken in '
      + 'proportion to its calibration weight, and which one a bot gets '
      + 'follows from its fixed taste. Nothing is re-rolled.',
    'secondary': 'Character first (the Camper wants a pistol, the Rusher a '
      + 'machine pistol), then range coverage: the sidearm furthest from where '
      + 'the primary wants to fight, so one primary gets the same sidearm in '
      + 'every bot that likes it. Anti-air carriers take the Stinger.',
    'perk1': 'The perk matching the most of the archetype’s intents, plus '
      + 'any the weapon implies; between equals the bot’s taste.',
    'perk2': 'Shape before preference: whether the bot carries two primaries '
      + 'is settled here, because it decides what goes in the second slot and '
      + 'how many attachments that slot may keep. Scored, not rolled: the '
      + 'intents first, then the archetype’s Overkill taste, so most '
      + 'archetypes take Overkill always or never.',
    'perk3': 'Same intent scoring as perk1. Stalker and Steady Aim both live '
      + 'here, which is why close-range archetypes concentrate hard on it.',
    'proficiency': 'Counters what is measurably wrong with the gun: recoil '
      + 'attracts Marksman and Focus (both of which are recoil perks despite '
      + 'their names), short reach attracts Range. Attachments score nothing, '
      + 'so they are the bot’s taste among every legal pair, and only Bling '
      + 'allows a second one. "null" wins only where nothing scores above it.',
    'lethal': 'Toward the archetype’s equipment string (the Camper’s '
      + 'claymore, Rambo’s throwing knife) over the six items the game files '
      + 'as valid lethal equipment; between equals the bot’s taste.',
  };

  /** How hard pick rate follows measured quality, for the whole Bots tab. */
  const botLean = () => ($('#botSimConvergence') || {}).value || 'flat';

  /** What each blockable group is, and where its items come from. */
  const EXCL_GROUP_HELP = {
    'perk1': 'Perk slot 1. Mod-wide only: the perk belongs to the class, and a '
      + 'bot with Overkill carries two guns, so "for this weapon" has no answer.',
    'perk2': 'Perk slot 2. Overkill lives here, and it is the one worth '
      + 'blocking in a mod where every primary is a cannon.',
    'perk3': 'Perk slot 3.',
    'proficiency': 'Weapon proficiencies. The likeliest thing to break a tuned '
      + 'gun, because each one multiplies a stat you have already pushed.',
    'equipment': 'Lethals and tacticals together. The game files them in one '
      + 'slot and each picker rejects the other’s items, which is why '
      + 'blocking all four lethals can empty the grenade slot while nine '
      + 'items are still in the pool.',
    'attachment': 'Attachments, from the game’s own statstable columns. This '
      + 'is what the bots actually draw from, not what the editor can '
      + 'compose.',
  };

  /** How each blockable group is headed on the page. */
  const EXCL_GROUP_NAME = {
    'perk1': 'Perk 1', 'perk2': 'Perk 2', 'perk3': 'Perk 3',
    'proficiency': 'Proficiency', 'equipment': 'Equipment',
    'attachment': 'Attachments',
  };

  /** A blockable item in words, where the Lab already has the words.
   *
   *  Attachments and proficiencies carry labels in the schema, which is the
   *  same source the editor's chips use. Perks and equipment have none, so
   *  those only lose their prefix and suffix rather than being given names
   *  nothing here can check.
   */
  function exclLabel(group, item) {
    if (group === 'attachment') return attLabel(item);
    if (group === 'proficiency') {
      const p = (S.profSpecs || []).find((x) => x.token === item);
      if (p) return p.label;
    }
    return item.replace(/^_?specialty_/, '').replace(/_mp$/, '').replace(/_/g, ' ');
  }

  /** §6.1's blocklists: mod-wide, or for one gun.
   *
   *  One control for both scopes rather than a popover per row. The scope
   *  selector decides which item space is offered, and it is genuinely
   *  different: only the two slots the game asks about a *named* weapon
   *  (attachments and the proficiency) can be blocked per gun, and the control
   *  says so rather than showing ticks that would do nothing. A thing that
   *  silently does nothing looks exactly like a thing that works, which is how
   *  a third of the perk fragment table stayed dead for the life of §7.10.
   */
  function renderExclusions(d) {
    const scopeSel = $('#botExclScope');
    const host = $('#botExclItems');
    const note = $('#botExclNote');
    const hint = $('#botExclHint');
    if (!scopeSel || !host) return;

    const perWeapon = d.rows.filter((r) => r.excluded && r.excluded.length);
    const total = (d.excludeAll || []).length
      + perWeapon.reduce((n, r) => n + r.excluded.length, 0);
    note.textContent = total
      ? `${total} blocked` + (perWeapon.length
          ? ` (${perWeapon.length} weapon${perWeapon.length > 1 ? 's' : ''})`
          : ' mod-wide')
      : 'nothing blocked';

    // Rebuilt every render, so the marker beside a weapon's name stays true.
    // Selection is kept in S rather than read back off the element, because
    // replaceChildren would otherwise reset it to the first option on every
    // tick of an edit.
    const keep = S.botExclScope;
    scopeSel.replaceChildren();
    const all = el('option', null, 'every weapon (mod-wide)');
    all.value = '';
    scopeSel.append(all);
    for (const r of d.rows) {
      const o = el('option', null,
                   displayName(r.weapon) + (r.excluded && r.excluded.length
                     ? '  • ' + r.excluded.length : ''));
      o.value = r.weapon;
      scopeSel.append(o);
    }
    scopeSel.value = keep && d.rows.some((r) => r.weapon === keep) ? keep : '';
    S.botExclScope = scopeSel.value || null;
    scopeSel.onchange = () => {
      S.botExclScope = scopeSel.value || null;
      renderExclusions(d);
    };

    // The guns that carry their own list, so a per-gun block can be found
    // without stepping through forty scopes.
    const guns = $('#botExclGuns');
    guns.replaceChildren();
    if (perWeapon.length) {
      guns.append(el('span', 'muted', 'Guns with their own list:'));
      for (const r of perWeapon) {
        const b = el('button', 'chip' + (r.weapon === S.botExclScope ? ' is-on' : ''),
                     displayName(r.weapon) + ' \u00b7 ' + r.excluded.length);
        b.onclick = () => { S.botExclScope = r.weapon; renderExclusions(d); };
        guns.append(b);
      }
    }

    const weapon = S.botExclScope;
    const row = weapon ? d.rows.find((r) => r.weapon === weapon) : null;
    const groups = weapon ? (row ? row.excludeItems : {}) : (d.excludeItems || {});
    const on = new Set(weapon ? (row ? row.excluded : []) : (d.excludeAll || []));

    hint.textContent = weapon
      ? 'Attachments and the proficiency only: those are the two the game '
        + 'asks about a named gun. Perks and equipment are mod-wide.'
      : 'Blocked for every bot in the mod. Weapons are not on this list: '
        + 'the pick weight decides which guns are carried, and since it is '
        + 'compared, a gun weighted below its peers is already left out.';

    const frag = document.createDocumentFragment();
    const names = Object.keys(groups).filter((k) => (groups[k] || []).length);
    if (!names.length) {
      frag.append(el('p', 'muted', weapon
        ? 'This gun has no attachments or proficiencies to block.'
        : 'The game’s stringtables are not in the import cache, so there '
          + 'is nothing to offer. Re-import the game.'));
    }
    for (const group of names) {
      const box = el('div', 'bot-excl-group');
      const h = el('span', 'bot-excl-label', EXCL_GROUP_NAME[group] || group);
      explain(h, EXCL_GROUP_HELP[group] || '');
      box.append(h);
      const items = el('div', 'bot-excl-row');
      box.append(items);
      for (const item of groups[group]) {
        const lab = el('label', 'bot-excl-item' + (on.has(item) ? ' is-off' : ''));
        const cb = document.createElement('input');
        cb.type = 'checkbox';
        cb.checked = on.has(item);
        cb.onchange = guard(async () => {
          await post('/bots/exclude',
                     { weapon: weapon || null, item: item, on: cb.checked });
          S.session = await api('/session');
          renderSessionChrome();
          await refreshChangeCount();
          await renderBots({ quiet: true });
        });
        const label = exclLabel(group, item);
        lab.append(cb, el('span', null, label));
        // The game's own id as well, where the label is not just the id again:
        // it is what a console command or a log line will call it.
        if (label.toLowerCase() !== item.toLowerCase()) lab.append(el('small', null, item));
        items.append(lab);
      }
      frag.append(box);
    }
    host.replaceChildren(frag);
  }

  /** What each column of the bot profile table is, in one breath.
   *
   *  On the header rather than on every cell: the header answers "what is this
   *  quantity", the cell answers "where did *this* number come from", and
   *  putting both in one tooltip made a paragraph nobody would read. */
  const COL_HELP = {
    'weapon': 'The weapon as Weapon Lab names it. The mod keys its table on '
      + 'the base name instead. Hover a row to see which.',
    'quality': 'How good this gun is against the other guns in THIS mod: '
      + 'engagement-weighted seconds to kill, inverted, over its class median. '
      + 'Its whole-roster figure, shown in this panel, is a '
      + 'readout only. Nothing consumes it, so a globally-best gun cannot '
      + 'drain the lobby. This is the one number here that is a judgement '
      + 'rather than a measurement.',
    'carried': 'A hand multiplier on how often bots pick this gun (the §6 '
      + 'override). Empty inherits the class default shown in the group '
      + 'heading, or the calibration’s own number if there is none. It is '
      + 'compared, not sampled: among the guns an archetype likes equally the '
      + 'heaviest is taken every time, so a multiplier below its peers can '
      + 'remove a weapon from the game. Use the Lobby simulation page to see '
      + 'what a change actually did.',
    'fights at': 'How close the bot wants to be once the fight has started. '
      + 'Class baseline times the measured range multiplier, which comes from '
      + 'the engagement-weighted median of expected damage over distance.',
    'hipfires to': 'How far out it will shoot without aiming down sights. '
      + 'From the mean hip cone over a 5-round burst, inverted so a tighter '
      + 'cone reads as a bigger number.',
    'burst': 'How many rounds it fires before letting the trigger go, in the '
      + 'mod’s scripted recoil model. Bots never feel engine recoil, so '
      + 'this is the only route a recoil edit has to them.',
    'engage ×': 'How far off it is willing to engage at all, as a '
      + 'multiplier on the class default. Separate from "fights at": one is '
      + 'whether a fight starts, the other is where it happens.',
    'head': 'How much more often it goes for the head than its difficulty '
      + 'level already made it. From whether a headshot crosses a '
      + 'shots-to-kill breakpoint, not from the damage multiplier.',
    'back up in': 'Seconds until the gun can shoot again. On anything fed '
      + 'shell by shell that is the FIRST shell, not the last.',
    'reloads at': 'How empty the magazine gets before it reloads with someone '
      + 'in front of it, plus what else it does about reloading: banks a few '
      + 'rounds and turns back round, backs out of the line of fire, or has no '
      + 'time to reload at all inside a given distance.',
    'shoots out to': 'The shotgun cut: past this a bot will not pull the '
      + 'trigger at all. Spread weapons only. It is the one column made of '
      + 'MAGNITUDE rather than shape, so damage, pellet count and cone all '
      + 'move it, which "fights at" cannot see. Every shotgun in the game has '
      + 'the same falloff shape, so the range multiplier said nothing here. '
      + 'Hover a cell for the measurement behind it.',
  };


  /** Short labels for the six states table_status can report. */
  const BOT_TABLE_STATE = {
    ok: 'calibrated',
    stale: 'STALE',
    foreign: 'WRONG MOD',
    unsaved: 'unsaved edits',
    missing: 'not calibrated',
    unstamped: 'unstamped',
    unknown: 'cannot compare',
    // The headless queue has the pack swapped: the file in the game folder is
    // a job's for as long as it runs, so nothing about it is judged.
    busy: 'in use',
  };

  /** Whether the generated bot table is about the mod that is open — §18.
   *
   * The stamp in `_bot_weapondata.gsc` and the workspace's version number are
   * two independent facts and nothing compared them until now. That matters
   * because a stale table has no symptom: the in-game readout prints a row
   * count and a stamp and looks perfectly healthy, since a table generated
   * from v18 is a *valid* table full of correct-looking numbers.
   *
   * `unsaved` is its own state and not a flavour of `stale` because the fix is
   * different. Stale wants this button; unsaved wants Save first, since the
   * stamp can only name a version and recalibrating on top of unsaved edits
   * writes a table stamped with a version it does not match.
   */
  function renderBotDeploy(t) {
    const box = $('#botDeploy');
    if (!box) return;
    paintBotDot(t);
    const rail = $('#botPageCal');
    if (!t) { box.hidden = true; rail.textContent = ''; return; }
    box.hidden = false;
    for (const k of Object.keys(BOT_TABLE_STATE)) box.classList.remove('is-' + k);
    box.classList.add('is-' + t.state);
    const label = BOT_TABLE_STATE[t.state] || t.state;
    $('#botDeployState').textContent = label;
    rail.textContent = label;
    rail.className = 'rail-state is-' + t.state;
    explain($('#botDeployState'), t.stamp
      ? 'The table in game reports exactly this: ' + t.stamp
      : 'No stamp to compare against.');
    BotInspect.delegate();
    BotInspect.focusables();
    $('#botDeployMsg').textContent = t.message || '';
    // Cleared rather than kept: the message above now describes the file on
    // disk, and leaving the previous run's log under a fresh reading of it
    // invites reading them as one statement.
    $('#botDeployOut').replaceChildren();

    // The button follows the state, because the fix does. A stale table or
    // one from another mod wants this button, loudly. Unsaved wants Save
    // first -- the stamp can only name a saved version, so calibrating now
    // writes a table stamped with a version it does not match -- so Save is
    // offered and calibrating stays possible, but quiet.
    const btn = $('#btnBotInstall');
    const v = S.session && S.session.baseVersion;
    // The table's own state decides how this button is worded; whether there
    // is a mod to install into decides whether it works at all. The second is
    // the harder condition, so it wins -- an enabled Calibrate with no mod
    // behind it is the exact promise this whole change exists to stop making.
    const mod = S.botMod;
    const noMod = Boolean(mod) && !mod.canCalibrate;
    btn.disabled = noMod;
    btn.title = noMod ? (mod.blockedReason || '') : '';
    btn.textContent = t.state === 'ok' ? 'Recalibrate'
      : t.state === 'unsaved' ? 'Calibrate anyway'
      : 'Calibrate & install' + (v ? ' v' + v : '');
    btn.className = 'btn ' + ({
      stale: 'btn-danger', foreign: 'btn-danger',
      missing: 'btn-accent', unstamped: 'btn-accent',
      ok: 'btn-ghost', unsaved: 'btn-ghost',
    }[t.state] || '');
    // Assigning className drops the has-why that init's explain() put there,
    // and the inspector finds explanations by that class alone.
    btn.classList.add('has-why');
    $('#btnBotSaveFirst').hidden = t.state !== 'unsaved';
    const bwrBtn = $('#btnBotBwrUpdater');
    if (bwrBtn) {
      if (mod && mod.bwrUpdaterPath) {
        const bver = mod.bwrInstalledVersion ? (' (v' + String(mod.bwrInstalledVersion).replace(/^v/i, '') + ')') : '';
        bwrBtn.textContent = 'Check BWR Updates' + bver;
        bwrBtn.title = 'Launch ' + mod.bwrUpdaterPath;
        bwrBtn.hidden = false;
      } else {
        bwrBtn.hidden = true;
      }
    }
  }

  /** Generate the weapon calibration table and update the installed bot pack.
   *
   * Nothing is rebuilt from source: `botcal.deploy` replaces the one table
   * member inside the pack that is in the game folder, after showing that the
   * table fits that pack and passes the mod's own checks in it, and only
   * while no game, no server and no queue run has the pack. The server says
   * which of five things happened (`stage`): installed, held (something has
   * the pack), candidate (a new kind of table, kept for a test server), fit
   * or compile (the table and the pack do not go together). Every one comes
   * with a headline and its own sentences, and they are shown as sent.
   *
   * Slow (the mod's checks compile every script of the pack), so the button
   * says so and disables itself rather than letting a second click start a
   * second run over the same files.
   *
   * On success the stamp is shown on its own line: *"43 weapons, mw3-mod-1
   * v47"* is the only confirmation the game can give — and **restart the
   * game**, because GSC is compiled at map load and a running match is still
   * on the old table.
   */
  async function installBots() {
    const btn = $('#btnBotInstall');
    const out = $('#botDeployOut');
    if (!S.session) { toast('Open a mod first', 'bad'); return; }
    const label = btn.textContent;
    btn.disabled = true;
    btn.textContent = 'Calibrating…';
    out.replaceChildren(el('p', 'muted',
      'Generating the table, then checking it inside the bot pack that is in '
      + 'your game. This takes a while.'));
    let d;
    try {
      d = await post('/bots/install',
                     { mode: S.botMode, convergence: botLean() });
    } catch (e) {
      out.replaceChildren(el('div', 'notice notice-bad',
                             'Could not calibrate: ' + e.message));
      return;
    } finally {
      btn.disabled = false;
      btn.textContent = label;
    }

    const frag = document.createDocumentFragment();
    // One box whatever happened: the headline, then the server's own
    // sentences in its order. Held is a warning and not a failure -- a queue
    // run that has the pack is the machine working as meant.
    const box = el('div', 'notice '
      + (d.ok ? 'notice-info' : d.stage === 'held' ? 'notice-warn' : 'notice-bad'));
    box.dataset.stage = d.stage || '';
    box.append(el('div', 'step-text', d.message));
    // The stamp on its own line: it is the string the in-game readout prints,
    // so it is the one thing a reader can carry across to the game and check.
    if (d.stage === 'installed' && d.stamp) box.append(el('div', 'step-cmd', d.stamp));
    for (const line of d.lines || []) box.append(el('div', 'step-text', line));
    if (d.candidate) {
      // Whole, so it can be copied: the coordinator picks the file up by this.
      box.append(el('div', 'step-cmd', d.candidate.path));
      box.append(el('div', 'step-cmd', 'sha256 ' + d.candidate.sha256));
    }
    frag.append(box);
    if (d.stage === 'installed') {
      // Scope, said out loud because §18 asks for it to be. The per-class
      // constants in the fork still describe stock MW3; §18.0 established
      // that is the right answer for all of them but `bot_reload_secs`, and
      // `class_drift` below is what catches that one.
      frag.append(el('p', 'muted',
        'This calibrated the per-weapon multipliers. The fork\u2019s per-class '
        + 'constants still describe stock MW3. That is deliberate: they are '
        + 'what the multipliers are relative to.'));
    }
    for (const w of d.warnings || []) {
      frag.append(el('div', 'notice notice-warn', w));
    }
    if (d.output) {
      const log = el('details');
      log.append(el('summary', 'muted', 'what the bot mod’s checks said'));
      log.append(el('pre', 'bot-deploy-log', d.output));
      log.open = d.stage === 'compile';
      frag.append(log);
    }

    // Re-read the panel FIRST, so the state line above reflects what just
    // happened rather than what was true when the tab was opened. It clears
    // this log area on its way past -- which is why the result is written
    // after it and not before: a DocumentFragment empties when it is
    // appended, so writing it twice writes nothing the second time.
    // `quiet` so it does not put "measuring…" over a finished result.
    await renderBots({ quiet: true });
    out.replaceChildren(frag);
    toast(d.stage === 'installed' ? d.rows + ' weapons calibrated. Restart the game'
               : d.stage === 'same' ? 'That table is already in the game'
               : d.stage === 'candidate' ? 'Not installed: it needs a test server first'
               : 'Nothing was changed', d.ok ? 'good' : 'bad');
  }
  /** The predicted lobby spread.
   *
   * The whole point is that a goal-driven class builder cannot be checked by
   * watching one fight; it needs a lobby's worth of classes. So this runs the
   * mod's own pickers over 12 bots × N matches in Python and shows what came
   * out, per archetype.
   *
   * On a button rather than on tab open, because it is 18,000 class builds and
   * a couple of seconds. Everything it reports that is *not* a frequency —
   * dead intent fragments, a slot that came back empty, the loadout/behaviour
   * mismatch — is above the frequencies, because a spread measured through a
   * broken pick is a confident lie and the diagnosis is the more useful half.
   */
  let botSimSeq = 0;
  async function runBotSim() {
    const out = $('#botSimOut');
    const note = $('#botSimNote');
    const btn = $('#btnRunBotSim');
    if (!out) return;
    if (!S.session) {
      out.replaceChildren(el('p', 'muted', 'Open a mod first.'));
      return;
    }
    const seq = ++botSimSeq;
    if (btn) btn.disabled = true;
    note.textContent = 'running…';
    $('#botSimSummary').textContent = '';
    out.replaceChildren(el('p', 'muted', 'Building classes…'));
    let d;
    try {
      d = await post('/bots/simulate', {
        mode: S.botMode,
        matches: Number($('#botSimMatches').value) || 300,
        convergence: botLean(),
      });
      if (seq !== botSimSeq) return;
      $('#botSimLean').textContent = '';
    } catch (e) {
      if (seq !== botSimSeq) return;
      note.textContent = '';
      out.replaceChildren(el('p', 'muted', 'Could not simulate: ' + e.message));
      return;
    } finally {
      if (btn && seq === botSimSeq) btn.disabled = false;
    }
    if (d.note) {
      note.textContent = '';
      out.replaceChildren(el('p', 'muted', d.note));
      return;
    }

    note.textContent = `${d.matches} matches`;
    $('#botSimSummary').textContent = `${d.classesBuilt.toLocaleString()} classes, ` +
      `${d.bots} bots × ${d.matches} matches`;

    const frag = document.createDocumentFragment();

    // -- what needs fixing, before what it produced -----------------------
    const bad = [];
    if (d.drift && d.drift.length) {
      bad.push('The simulator no longer matches the GSC: ' + d.drift.join('; ') +
        '. Every number below is a prediction about code that has changed.');
    }
    for (const f of d.deadFragments || []) {
      bad.push(`Intent "${f.intent}" has ${f.live} of ${f.of} perk fragments ` +
        `that match anything. Dead: ${f.dead.join(', ')}.`);
    }
    for (const a of d.archetypes || []) {
      if (a.emptySlots && a.emptySlots.length) {
        bad.push(`${a.title} came back with an empty ${a.emptySlots.join(', ')} ` +
          'in every class. In game that is a silently blank slot.');
      }
    }
    for (const c of d.classDisagreements || []) {
      bad.push(`${c.weapon} is chosen as a ${c.loadout.replace('weapon_', '')} ` +
        `and fought with as a ${c.combat}: the statstable decides which slot ` +
        'it goes in and which archetype reaches for it, while the WeaponDef’s ' +
        'weaponClass decides every per-class constant once it is carried. So ' +
        'an archetype can pick it for one reason and then play it as ' +
        'something else.');
    }
    if (bad.length) {
      const box = el('div', 'banner banner-warn bot-sim-warn');
      for (const b of bad) box.append(el('div', null, b));
      frag.append(box);
    }

    // -- the headline: what the pick lean did to each class ----------------
    const lean = d.convergence === 'flat'
      ? '\nAt "flat" the two columns are identical by construction: every pick '
        + 'weight is exactly 1.0 and the lean is off. Raise the pick lean to '
        + 'see it do anything.'
      : '';
    frag.append(el('h4', 'bot-sim-h', 'Weapon classes carried'));
    // Paired bars rather than three columns of percentages: the question is
    // whether the lean moved a class, and two bars one above the other answer
    // it without reading either number.
    const cls = el('div', 'bot-sim-table bot-sim-classes');
    const clsHelp = {
      'class': 'The statstable weapon type, which decides the loadout slot. '
        + 'This is not weaponclass(), which decides how the gun is fought '
        + 'with. The two disagree about machine pistols.',
      'pick lean off': 'Share of the ' + d.classesBuilt.toLocaleString()
        + ' classes built with bots_cal_pick 0: each bot takes a gun its '
        + 'archetype likes, and between guns it likes equally its own taste '
        + 'decides. Every bot plans one class and uses it in all five slots.',
      'on': 'The same bots with the same tastes, with the calibration weight '
        + 'as a score: among the guns an archetype likes equally, the '
        + 'heaviest is taken.' + lean,
      'change': 'Percentage points. Large numbers are possible: a weight is '
        + 'compared, not sampled, so one gun above its peers takes every bot '
        + 'of an archetype that likes them equally. Weight is not pick rate.',
    };
    const clsHead = el('div', 'bot-sim-row bot-sim-crow is-head');
    const hClass = el('span', 'bot-h', 'class');
    const hKey = el('span', 'bot-sim-key');
    const hOff = el('span', 'bot-h', 'pick lean off');
    const hOn = el('span', 'bot-h', 'on');
    // The swatch goes in before the text node, and is empty, so the heading's
    // text -- which the inspector reads back as its name -- is unchanged.
    hOff.prepend(el('i', 'bot-sim-swatch is-off'));
    hOn.prepend(el('i', 'bot-sim-swatch is-on'));
    hKey.append(hOff, hOn);
    const hChange = el('span', 'bot-h', 'change');
    explain(hClass, clsHelp['class']);
    explain(hOff, clsHelp['pick lean off']);
    explain(hOn, clsHelp['on']);
    explain(hChange, clsHelp['change']);
    clsHead.append(hClass, hKey, el('span', 'bot-h', 'share'), hChange);
    cls.append(clsHead);
    const top = Math.max(1, ...d.classes.map((r) => Math.max(r.pct, r.pctBaseline)));
    for (const r of d.classes) {
      const line = el('div', 'bot-sim-row bot-sim-crow');
      line.append(el('span', 'bot-name', r.item.replace(/^weapon_/, '')));
      const pair = el('span', 'bot-sim-pair');
      const off = el('i', 'is-off');
      off.style.width = ((100 * r.pctBaseline) / top).toFixed(1) + '%';
      const on = el('i', 'is-on');
      on.style.width = ((100 * r.pct) / top).toFixed(1) + '%';
      pair.append(off, on);
      line.append(pair);
      line.append(el('span', 'bot-cell',
        r.pctBaseline.toFixed(1) + '% → ' + r.pct.toFixed(1) + '%'));
      line.append(el('span', 'bot-cell' + (Math.abs(r.delta) < 0.05 ? ' bot-flat' : ''),
        (r.delta >= 0 ? '+' : '') + r.delta.toFixed(1)));
      cls.append(line);
    }
    frag.append(cls);

    // -- weapons -----------------------------------------------------------
    frag.append(el('h4', 'bot-sim-h', 'Most carried primaries'));
    const wep = el('div', 'bot-sim-table');
    wep.append(row3('weapon', 'lean off', 'on', 'weight', true, undefined, {
      'weapon': 'The base weapon name, as getPrimaries() reads it from '
        + 'statstable.csv. It has no _mp suffix, which is the same name the '
        + 'calibration table is keyed on.',
      'lean off': 'Share of all classes built, with the pick weights off.',
      'on': 'The same with them on.' + lean,
      'weight': 'The emitted pick weight: quality over the class median, '
        + 'raised to the pick-lean exponent, clamped to [0.15, 3.0]. After the '
        + 'archetype’s liking, it sets each gun’s share among the guns liked '
        + 'equally: carried in proportion to it, never all or nothing.',
    }));
    for (const r of d.weapons.slice(0, 14)) {
      wep.append(row3(r.item, r.pctBaseline.toFixed(2) + '%',
        r.pct.toFixed(2) + '%', r.weight.toFixed(3), false, r.delta,
        undefined, r.calibrated
          ? undefined
          : 'No calibration row, so its weight is the neutral 1.0. Worth '
            + 'knowing when comparing it against a gun that does carry one.'));
    }
    frag.append(wep);

    // -- per archetype -----------------------------------------------------
    frag.append(el('h4', 'bot-sim-h', 'Per archetype'));
    for (const a of d.archetypes) {
      const det = el('details', 'bot-sim-arch');
      const sum = el('summary');
      sum.append(el('strong', null, a.title));
      sum.append(el('span', 'bot-count',
        `${a.share.toFixed(1)}% of the lobby` +
        (a.intents ? ` · wants ${a.intents}` : ' · no intents') +
        (a.weapons ? ` · ${a.weapons}` : ' · any gun')));
      det.append(sum);
      const body = el('div', 'bot-sim-arch-body');
      for (const slot of ['primary', 'secondary', 'perk1', 'perk2', 'perk3',
                          'proficiency', 'lethal']) {
        const rows = (a.slots || {})[slot];
        if (!rows || !rows.length) continue;
        const col = el('div', 'bot-sim-slot');
        const sh = el('div', 'bot-sim-slot-h bot-h', slot);
        // A third producer of `bot-h` cells, after renderBots and row3. Worth
        // saying out loud: this class is the one thing all three have in
        // common and it is exactly what makes a selector-driven conversion of
        // this tab look finished when it is two thirds done.
        // Guns go through kit_lean_pick (primary, and the sidearm as
        // "secondary"); every other slot still breaks ties by the hash alone.
        const leans = slot === 'primary' || slot === 'secondary';
        explain(sh, (SLOT_HELP[slot] || '')
          + '\nShown as a share of this archetype’s classes, top five. '
          + 'Every slot is the best-scoring item for the archetype. '
          + (leans
              ? 'Weapons that score the same share the pick in proportion to '
                + 'their calibration weight, and each bot’s taste (a hash of '
                + 'its taste seed and the slot) is the draw that decides which '
                + 'one it carries: the shares hold across a lobby, not bot by '
                + 'bot.'
              : 'Items that score the same are split by each bot’s taste, '
                + 'through a hash of their names, so equal items need not '
                + 'turn up equally often.'));
        col.append(sh);
        for (const r of rows.slice(0, 5)) {
          const line = el('div', 'bot-sim-slot-row');
          line.append(el('span', 'bot-sim-item', shortItem(r.item)));
          line.append(el('span', 'bot-cell', r.pct.toFixed(1) + '%'));
          line.append(bar(r.pct));
          col.append(line);
        }
        body.append(col);
      }
      det.append(body);
      frag.append(det);
    }

    // -- the things a frequency table cannot say ---------------------------
    const facts = el('div', 'bot-sim-facts');
    // "was", in the label and not only in the tooltip: this is the size of a
    // bug that has been fixed, and 92% next to a present-tense label reads as
    // something wrong with the mod right now.
    facts.append(fact('Loadout built for the wrong archetype (was)',
      d.mismatchPct.toFixed(0) + '%',
      'The archetype is rolled twice, once unbiased at connect and again when ' +
      'the bot’s name arrives, and setClasses ran between them. Fixed: ' +
      'bot_repick_on_name now rebuilds the classes when the second roll ' +
      'differs. This is the rate before the fix, kept as the only measure of ' +
      'what the fix was worth. It is arithmetic on the archetype weights, not ' +
      'sampled, so it will not fall to zero here.'));
    facts.append(fact('Two primaries (Overkill)', d.twoPrimariesPct.toFixed(1) + '%',
      'Scored, not rolled: the perks’ intents first, then the archetype’s ' +
      'Overkill taste, so most archetypes take it in every class or never.'));
    facts.append(fact('Weapon envy fires', d.envy.firedPct.toFixed(1) + '%',
      'Of bot-matches, over ' + d.envy.deathsModelled + ' modelled deaths. ' +
      'Shown apart from the spread because envy bypasses pick weighting ' +
      'entirely (' + d.envy.note + ').'));
    for (const f of d.profileFits || []) {
      facts.append(fact('Cross-class shape (' + f.id + ')',
        (f.crossClass.length ? f.crossClass.join(', ') : 'nothing'),
        `Window ${f.window[0]}–${f.window[1]}u` +
        (f.wantHip ? `, hipfire ≥ ${f.wantHip}` : '') +
        '. Qualifies on shape: ' + (f.qualifies.join(', ') || 'nothing') +
        '. Only the guns its class string would have rejected count as' +
        'cross-class picks.'));
    }
    frag.append(el('h4', 'bot-sim-h', 'And the things a frequency cannot say'));
    frag.append(facts);

    for (const w of d.warnings || []) {
      frag.append(el('p', 'muted bot-sim-note', w));
    }

    out.replaceChildren(frag);
    // The second producer of `bot-h` / `bot-cell` / `bot-name` cells, and the
    // reason the wiring above is delegated on the pane: this table is built
    // here, not by renderBots, and anything hung off the calibration grids
    // would work on that table and silently not on this one.
    BotInspect.delegate();
    BotInspect.focusables(out);

    // The colour goes on the *result* column, not on the last one. Colouring
    // the weight by the share it produced conflates the cause with the effect,
    // and reads as a claim about the weight — a weapon can be weighted up and
    // still lose share to sampling noise, which then looks like a bug.
    function row3(a, b, c, dd, head, delta, help, rowWhy) {
      const n = el('div', head ? 'bot-sim-row is-head' : 'bot-sim-row');
      const first = el('span', head ? 'bot-h' : 'bot-name', a);
      if (rowWhy) explain(first, rowWhy);
      n.append(first);
      n.append(el('span', head ? 'bot-h' : 'bot-cell', b));
      const now = el('span', head ? 'bot-h' : 'bot-cell', c);
      if (!head && delta !== undefined) {
        now.classList.add(Math.abs(delta) < 0.05 ? 'bot-flat'
          : delta > 0 ? 'bot-up' : 'bot-down');
      }
      n.append(now);
      n.append(el('span', head ? 'bot-h' : 'bot-cell', dd));
      // Header cells carry the explanation; a data row carries at most one, on
      // its name. That rule was written when these were tooltips and four on
      // four numbers meant four things to dismiss before reading the row; it
      // survives the move to the panel unchanged, because the panel shows one
      // explanation at a time and four cells competing for it would flicker.
      if (head && help) {
        for (const cellEl of n.children) {
          const t = help[cellEl.textContent];
          if (t) explain(cellEl, t);
        }
      }
      return n;
    }
    function bar(pct) {
      const wrap = el('span', 'bot-sim-bar');
      const fill = el('span', 'bot-sim-bar-fill');
      // Scaled to 60% rather than 100%: a five-way slot tops out near 45% and
      // a bar that never passes a third of its track reads as broken.
      fill.style.width = Math.min(100, (pct / 60) * 100).toFixed(1) + '%';
      wrap.append(fill);
      return wrap;
    }
    function fact(label, value, why) {
      const n = el('div', 'bot-sim-fact');
      n.append(el('span', 'bot-sim-fact-v', value));
      n.append(el('span', 'bot-sim-fact-l', label));
      n.append(el('span', 'bot-sim-fact-w', why));
      return n;
    }
    // specialty_ prefixes on every perk make five rows of noise; the leading
    // underscore on _specialty_blastshield has to go too or it reads as a typo.
    function shortItem(s) {
      return s.replace(/^_?specialty_/, '').replace(/^iw5_/, '')
        .replace(/_mp$/, '');
    }
  }

  /** Show a tab, optionally scrolled to one section of it. The section is how
   *  a stat drawer's "open these full size" link lands on its own charts
   *  rather than at the top of ten of them. */
  const selectTab = guard(async (name, section) => {
    $$('#tabs .tab').forEach((x) => x.classList.toggle('is-active', x.dataset.tab === name));
    S.tab = name;
    $$('.pane').forEach((p) => p.classList.toggle('is-active', p.dataset.pane === name));
    markContent();
    paintFieldsToggle();
    // Nothing is gained by animating a canvas nobody is looking at.
    if (name !== 'graphs') {
      Charts.bloom($('#chartBloom')).stop();
      Charts.at($('#chartRecoilBurst')).stopAnim();
      Charts.at($('#chartRecoilSight')).stopAnim();
    }
    if (name !== 'range' && S.range) S.range.stop();
    if (name !== 'stats') stopStatsAnimation();
    if (name === 'changes') await renderDiff();
    else if (name === 'bots') await renderBots();
    else if (name === 'stats') { await loadCompareStats(); renderStats(); }
    else await renderPane();
    if (section) jumpTo(section);
  });

  /** Fill the window with one of the three views.
   *
   *  Weapons is the editor. Changes and Bots are about the whole mod, which is
   *  why they are views and not tabs: as tabs they sat under one gun's title
   *  and attachment chips, none of which meant anything to them. Views rather
   *  than dialogs, because both are worked back and forth with the editor,
   *  and because the fix for an unsaved bot table is Save version, which a
   *  dialog's backdrop would cover.
   */
  const selectView = guard(async (name) => {
    if (name === 'bots' && !botsAvailable()) name = 'weapons';
    S.view = name;
    // Acid dresses each view as its own sleeve (acid.css), keyed off this.
    document.documentElement.dataset.view = name;
    $('#viewWeapons').hidden = name !== 'weapons';
    $('#viewChanges').hidden = name !== 'changes';
    $('#viewBots').hidden = name !== 'bots';
    $$('#viewSwitch .seg').forEach((b) => {
      const on = b.dataset.view === name;
      b.classList.toggle('is-on', on);
      b.setAttribute('aria-pressed', String(on));
    });
    if (name === 'weapons') {
      // Charts are drawn to the size of their canvas, and a hidden canvas has
      // none, so the tab is entered again rather than just unhidden.
      await selectTab(S.tab);
      syncOrdnance();
      return;
    }
    syncOrdnance();
    // Nothing is gained by animating a canvas nobody is looking at.
    Charts.bloom($('#chartBloom')).stop();
    Charts.at($('#chartRecoilBurst')).stopAnim();
    Charts.at($('#chartRecoilSight')).stopAnim();
    if (S.range) S.range.stop();
    stopStatsAnimation();
    if (name === 'changes') await renderDiff();
    else await renderBots();
  });

  /** One page of the Bots view: the table, the blocklist or the lobby sim. */
  function selectBotPage(name) {
    S.botPage = name;
    $$('#botPages .rail-item').forEach((b) => {
      const on = b.dataset.bpage === name;
      b.classList.toggle('is-on', on);
      if (on) b.setAttribute('aria-current', 'page');
      else b.removeAttribute('aria-current');
    });
    $$('#botsMain .bot-page').forEach((p) => { p.hidden = p.dataset.bpage !== name; });
    $('#botSimFlat').hidden = botLean() !== 'flat';
  }

  /** The calibration table's filters.
   *
   *  They only hide rows of the table already on screen, because fetching the
   *  profile again takes seconds. A class band with every row filtered out is
   *  hidden with them, so "Tuned only" does not leave empty headings behind.
   */
  function applyBotFilter() {
    const grid = $('#botView .bot-grid');
    if (!grid) return;
    grid.classList.toggle('show-stock', S.botShowStock);
    const q = S.botFilter.trim().toLowerCase();
    let band = null, shown = 0;
    const closeBand = () => { if (band) band.hidden = !shown; };
    for (const n of grid.children) {
      if (n.classList.contains('bot-class')) { closeBand(); band = n; shown = 0; continue; }
      if (!n.classList.contains('bot-row')) continue;
      const hide = (q && !n.dataset.search.includes(q))
        || (S.botTunedOnly && n.classList.contains('is-untuned'));
      n.hidden = !!hide;
      if (!hide) shown++;
    }
    closeBand();
  }

  /** From a row in Changes or Bots back to that gun in the editor. */
  async function openInWeapons(weapon) {
    await selectView('weapons');
    if (S.weapons.some((w) => w.name === weapon)) await selectWeapon(weapon);
  }

  /** The name the weapon list uses, for surfaces keyed on asset names. */
  function displayName(asset) {
    const w = S.weapons.find((x) => x.name === asset);
    return (w && w.display) || asset;
  }

  /** Bot Warfare is an MW3 mod; there is nothing to show for another game. */
  /** Whether the Bots *tab* is reachable at all.
   *
   * Deliberately still the game check. Whether a bot mod is installed is a
   * different question with a different answer -- see `botModBlocks` and
   * `renderBotModPanel` -- and it must not close this tab, because the person
   * who most needs what the tab has to say is the one who has not got the mod.
   * A disabled tab with a tooltip is the worst outcome available here: it is
   * the only state that tells a user nothing about what to do next.
   */
  function botsAvailable() {
    return S.game === 'iw5' || S.game === 't4';
  }

  //: The mod's own name, so the install steps do not have to be rebuilt when
  //  it changes. Comes from the server, which is where botmod.MOD_NAME lives.
  const MOD_LABEL = 'Lively Bot Warfare';

  function botModBlocks() {
    // Fail closed. A failed discovery request is still a failure to detect a
    // compatible mod, and running the tools anyway would put the old lie back.
    return !S.botMod || !S.botMod.canUseTools;
  }

  /** Ask what bot mod is installed. Cheap: a zip directory read server-side. */
  async function refreshBotMod(checkGame = true) {
    try {
      const g = encodeURIComponent(S.game || 'iw5');
      S.botMod = await api('/bots/mod?checkGame=' + String(checkGame) + '&game=' + g);
    } catch (e) {
      console.warn('bot mod state unavailable:', e.message);
      S.botMod = {
        state: 'unavailable', canUseTools: false,
        headline: 'Weapon Lab could not check for Bot Warfare',
        detail: 'The bot tools will stay off until Weapon Lab can check the installed mod.',
        blockedReason: e.message,
      };
    }
    return S.botMod;
  }

  /** Show or hide everything that only makes sense beside a real table. */
  function setBotFurniture(on) {
    const tools = $('#botsMain .bot-tools');
    if (tools) tools.hidden = !on;
    const inspector = $('#botInspector');
    if (inspector) inspector.hidden = !on;
    const classes = $('#botClassIndex');
    if (classes && classes.closest('.rail-block')) {
      classes.closest('.rail-block').hidden = !on;
    }
    const reason = (S.botMod && S.botMod.blockedReason)
      || `Install ${MOD_LABEL} to use the bot tools.`;
    $$('#botPages .rail-item').forEach((button) => {
      button.disabled = !on;
      button.title = on ? '' : reason;
    });
    if (on) selectBotPage(S.botPage);
    else $$('#botsMain .bot-page').forEach((page) => { page.hidden = true; });
  }

  /** The panel that says which bot mod is here, and what to do about it. */
  function renderBotModPanel(m) {
    const box = $('#botModPanel');
    if (!box) return;
    if (!m || (!m.needsMenuRebuild && (m.state === 'source' || (m.canCalibrate && !m.blockedReason)))) {
      box.hidden = true;
      box.replaceChildren();
      return;
    }
    box.hidden = false;
    box.className = 'botmod is-' + (m.needsMenuRebuild ? 'stale' : m.state);
    box.replaceChildren();

    const head = el('div', 'botmod-head');
    head.append(el('span', 'botmod-dot'));
    head.append(el('strong', '', m.headline || 'Bot mod'));
    box.append(head);
    const detailText = m.needsMenuRebuild ? (m.menuRebuildHint || m.detail) : m.detail;
    if (detailText) box.append(el('p', 'botmod-detail', detailText));
    // Empty-state details already say why the tools are off. The reason is
    // still kept for disabled-control titles; repeating it in the panel made
    // the install message read like two warnings pasted together.
    if (m.blockedReason && ['lively', 'locked', 'unavailable'].includes(m.state)) {
      box.append(el('p', 'botmod-why', m.blockedReason));
    }

    // What to actually do. Three short lines for the case that needs them,
    // because "install the mod" is not instructions.
    if (m.state === 'absent') {
      const ol = el('ol', 'botmod-steps');
      for (const step of [
        m.link && m.link.url
          ? `Download the latest release of ${MOD_LABEL}.`
          : 'The download link will appear here when the public repository is ready.',
        'Put z_svr_bots.iwd in your Plutonium storage folder for MW3.',
        'Come back here and click Check again.',
      ]) ol.append(el('li', '', step));
      box.append(ol);
    }

    const acts = el('div', 'botmod-actions');
    if (m.link && m.link.url) {
      const a = el('a', 'btn btn-primary btn-sm', m.link.label);
      a.href = m.link.url;
      a.target = '_blank';
      a.rel = 'noreferrer noopener';
      acts.append(a);
    } else if (m.link && m.link.label) {
      // The public repository has not been created yet. Keep the place where
      // its link will go obvious without sending somebody to a made-up URL.
      const pending = el('button', 'btn btn-primary btn-sm', 'Download page coming soon');
      pending.type = 'button';
      pending.disabled = true;
      acts.append(pending);
    }
    if (m.path && m.state !== 'no_plutonium') {
      const show = el('button', 'btn btn-ghost btn-sm', 'Show the folder');
      show.type = 'button';
      show.onclick = guard(() => reveal(m.path));
      acts.append(show);
    }
    if (m.bwrUpdaterPath) {
      const bver = m.bwrInstalledVersion ? (' (v' + String(m.bwrInstalledVersion).replace(/^v/i, '') + ')') : '';
      const bwrUpd = el('button', 'btn btn-ghost btn-sm', 'Check BWR Updates' + bver);
      bwrUpd.type = 'button';
      bwrUpd.onclick = guard(async () => {
        const r = await post('/bots/updater', {});
        if (r && r.ok) toast('Opened Bot Warfare Reborn Updater', 'good');
        else toast((r && r.error) || 'Could not launch Bot Warfare Reborn Updater', 'bad');
      });
      acts.append(bwrUpd);
    }
    const again = el('button', 'btn btn-ghost btn-sm', 'Check again');
    again.type = 'button';
    again.onclick = guard(async () => { await refreshBotMod(); await renderBots(); });
    acts.append(again);
    box.append(acts);
  }

  /** The dot on the Bots switch, so a stale table shows from the editor.
   *
   *  The profile takes seconds, so this is not run after every edit -- only
   *  from refreshSession, which is opening, reverting and saving: the moments
   *  a table goes stale or comes right. The Bots view repaints it itself
   *  whenever it renders.
   */
  let botStateSeq = 0;
  async function refreshBotState() {
    const seq = ++botStateSeq;
    if (!S.session || !S.session.open || !botsAvailable()) { paintBotDot(null); return; }
    try {
      const m = await refreshBotMod(false);
      if (seq !== botStateSeq) return;
      if (botModBlocks()) { paintBotDot(null); return; }
      if (m && m.table) { paintBotDot(m.table); return; }
      const d = await post('/bots/profile', { mode: S.botMode, convergence: botLean() });
      if (seq === botStateSeq) paintBotDot(d.table);
    } catch (e) {
      // The view reports its own errors when it is opened; a dot has no room
      // to say anything useful about one.
    }
  }

  function paintBotDot(t) {
    // Acid's Weapons sleeve prints the same state as a sticker.
    S.botTable = t || null;
    paintRailBot();
    const dot = $('#botStateDot');
    if (!dot) return;
    const state = t && t.state;
    // Unsaved is left to the pill beside Save version, which already says it,
    // and "ok" and "cannot compare" have nothing for you to do.
    const bad = state === 'stale' || state === 'foreign';
    const warn = state === 'missing' || state === 'unstamped';
    dot.className = 'view-dot' + (bad ? ' is-bad' : '');
    dot.hidden = !(bad || warn);
    const sw = dot.closest('.seg');
    if (sw) sw.setAttribute('aria-label', bad || warn
      ? 'Bots (' + (BOT_TABLE_STATE[state] || state) + ')' : 'Bots');
  }

  /** Scroll one section of the Graphs tab to the top of the pane.
   *
   * Not `scrollIntoView`: that lands the section under the sticky bar, which
   * is exactly the height of its heading and controls -- so a jump appeared to
   * land on a nameless row of charts. The bar is measured rather than assumed
   * because the legend inside it wraps once there are enough weapons.
   */
  function jumpTo(id) {
    const sec = $('#' + id);
    if (!sec) return;
    const pane = sec.closest('.pane');
    const bar = pane && pane.querySelector('.graph-bar');
    const top = sec.offsetTop - (bar ? bar.offsetHeight : 0);
    pane.scrollTo({ top: Math.max(0, top), behavior: 'smooth' });
  }

  function global_resize() {
    if (S.view !== 'weapons') return;
    if (S.tab === 'stats') scheduleStatsCharts(0);
    else if (S.tab !== 'variants' && S.tab !== 'changes') refreshCharts();
  }

  function debounce(fn, ms) {
    let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); };
  }

  /** One manual step: the prose, plus the console command it is asking for.
   *
   * A step arrives as `{text, command}` with `command` optional, or as a bare
   * string — adapters convert one at a time, so an unconverted producer has to
   * keep rendering. Both shapes land in the same notice box.
   *
   * The command gets its own row rather than sitting inside the sentence: the
   * old version padded it with double spaces, which reads as styling but
   * isn't, and leaves nothing to click. The leading `/` is added here and not
   * stored, because it is a convention of the console prompt rather than part
   * of the command — the same command execed from a cfg file has no slash.
   */
  function manualStep(step) {
    const s = typeof step === 'string' ? { text: step } : step;
    const box = el('div', 'notice notice-info');
    box.append(el('div', 'step-text', s.text));
    if (s.command) box.append(commandRow('/' + s.command));
    return box;
  }

  /** A copyable console command. `line` already includes the leading slash. */
  function commandRow(line) {
    const row = el('div', 'step-cmd');
    const code = el('code', '', line);
    row.append(code);
    const btn = el('button', 'btn btn-sm', 'copy');
    btn.type = 'button';
    btn.onclick = async () => {
      try {
        await navigator.clipboard.writeText(line);
        toast('Copied ' + line, 'good');
      } catch (e) {
        // The clipboard API is refused outside a secure context and can be
        // denied by policy. Selecting the text leaves it one Ctrl+C away
        // instead of failing silently.
        const r = document.createRange();
        r.selectNodeContents(code);
        const sel = window.getSelection();
        sel.removeAllRanges();
        sel.addRange(r);
        toast('Could not reach the clipboard. The command is selected, press Ctrl+C', 'bad');
      }
    };
    row.append(btn);
    return row;
  }

  /** Plain names for the delivery routes, so the dialog never shows a token.
   *
   * `method` is an internal identifier (`core_patch`, `mod_folder`) and it was
   * rendered verbatim, in monospace, as the first thing in the dialog. It is
   * the single most consequential fact on the screen -- one of these replaces a
   * file belonging to the game -- and it was being communicated in the app's
   * own jargon.
   */
  const INSTALL_ROUTES = {
    core_patch: {
      title: 'Rebuilt core patch',
      gist: 'Replaces common_mp.ff and patch_mp.ff. Every MW3 match on this PC uses '
        + 'the patch, including matches on other servers. Weapon Lab backs up and '
        + 'verifies both originals first.',
      heavy: true,
    },
    mod_folder: {
      title: 'Plutonium mod folder',
      gist: 'Installs under Plutonium and loads through fs_game. It leaves the game '
        + 'files alone and can also be used on a server.',
      heavy: false,
    },
  };

  /** What the open game has installed now, as /games last said: {modId,
   *  modName, version, label, method, installedAt}, or null. One per game,
   *  whichever route; installing anything takes it out first. */
  function installedNow() {
    return ((S.games || []).find((g) => g.id === S.game) || {}).installed || null;
  }

  /** One titled block. The install dialog's whole problem was that everything
   *  in it was a `notice`, so eight unrelated facts arrived with identical
   *  weight and the one that mattered was the same colour as the rest. */
  function planSection(title, note) {
    const s = el('section', 'plan-section');
    const h = el('h3', 'plan-section-head', title);
    if (note) h.append(el('span', 'plan-section-note', note));
    s.append(h);
    return s;
  }

  /** Several short facts as one list instead of N stacked boxes. */
  function planNotes(items, kind) {
    const box = el('ul', 'plan-notes' + (kind ? ' plan-notes-' + kind : ''));
    for (const text of items) box.append(el('li', '', text));
    return box;
  }

  /** Pick how the mod reaches the game on this PC, when that is a choice.
   *
   * Neither route is the server one. A core patch replaces two game files, so
   * it applies to every match this PC plays, other people's servers included,
   * and a server cannot hand it to anybody; a mod folder is selected with
   * fs_game and is the shape a server uses, and a server's copy comes from
   * "Export server package", which installs nothing. The backend supplies
   * the current map-compatible mod limit and explains when the core route is
   * forced, so this menu does not promise an unsupported mod install.
   */
  function routeChooser(plan) {
    const wrap = el('div', 'plan-route');
    const routes = plan.routes || [];
    if (routes.length < 2) return wrap;
    wrap.append(el('div', 'plan-route-label', 'How it gets into the game'));
    const seg = el('div', 'plan-route-options');
    const fu = isFieldUnit() && routes.length === 2;
    const buttons = [];
    routes.forEach((r, i) => {
      const on = r.id === plan.method;
      const forced = Boolean(plan.forcedReason) && r.id !== plan.method;
      const b = el('button', 'plan-route-option' + (on ? ' is-on' : ''));
      b.type = 'button';
      b.dataset.route = r.id;
      b.disabled = on || forced;
      // Field Unit numbers the routes, because the dial between them does, and
      // marks the one in use.
      const title = el('strong', '', (fu ? `${i + 1} · ` : '') + r.title);
      if (fu && on) title.append(el('span', 'fu-route-badge', 'Selected'));
      b.append(title);
      if (fu && forced) {
        // The concept's blocked card: the reason in brief, in red, and a stamp.
        // All of it stays in the title; on MW3's core patch it is also the
        // first thing Worth knowing says.
        b.append(el('span', 'fu-route-why', plan.forcedReason.split(/(?<=\.)\s+/).slice(0, 2).join(' ')));
        b.title = 'Not possible here: ' + plan.forcedReason;
        b.append(el('span', 'fu-stamp', 'Not possible here'));
      } else {
        b.append(el('span', '', r.gist));
        if (r.cost) b.append(el('span', 'plan-route-cost', r.cost));
        if (forced) b.append(el('span', 'plan-route-cost', 'Not possible here: ' + plan.forcedReason));
      }
      buttons.push({ b, r, on, forced });
      b.onclick = guard(async () => {
        const dlg = $('#dlgInstall');
        if (dlg.getAttribute('aria-busy') === 'true') return;
        await post('/settings', { preferCorePatch: r.id === 'core_patch' });
        // Re-plan rather than patching the rendering: the route changes the
        // files, the warnings, the steps and whether an acknowledgement is
        // needed, and a half-updated plan is the one thing this dialog is for
        // preventing. A run that finished belongs to the route it ran on: it
        // is cleared first, or the other route's steps came up struck through
        // and stamped installed.
        S.installAcknowledged = false;
        dlg.dispatchEvent(new CustomEvent('install-replan'));
        renderInstallPlan(await post('/install/plan', {
          modId: S.session.modId, version: S.session.baseVersion,
        }));
      });
      seg.append(b);
    });
    // Between the two cards, built once both exist: it has to know both.
    if (fu) seg.insertBefore(routeDial(buttons, routes, plan), buttons[1].b);
    wrap.append(seg);
    return wrap;
  }

  /** The concept's rotary selector between the two routes: its pointer on the
   *  one in use, and a red stop pin on the side it cannot reach when the edit
   *  forces the other. Turning it presses the other route's card, so the
   *  re-plan that card already does is the only thing that happens. */
  function routeDial(buttons, routes, plan) {
    const at = (a, r) => {
      const t = a * Math.PI / 180;
      return [(60 + r * Math.sin(t)).toFixed(2), (62 - r * Math.cos(t)).toFixed(2)];
    };
    const seg = (a, r0, r1) => { const [x0, y0] = at(a, r0), [x1, y1] = at(a, r1); return `M${x0} ${y0}L${x1} ${y1}`; };
    const second = routes[1].id === plan.method;
    const blocked = Boolean(plan.forcedReason);
    const btn = el('button', 'fu-dial');
    btn.type = 'button';
    const svg = svgEl('svg', { width: 120, height: 104, viewBox: '0 0 120 104', 'aria-hidden': 'true' });
    const [ax, ay] = at(-55, 44), [bx, by] = at(55, 44);
    svg.append(svgEl('path', { class: 'fu-dial-arc', d: `M${ax} ${ay}A44 44 0 0 1 ${bx} ${by}` }),
               svgEl('path', { class: 'fu-dial-ticks', d: seg(-55, 36, 44) + seg(55, 36, 44) }));
    for (const [x, t] of [[14, '1'], [106, '2']]) {
      const n = svgEl('text', { x, y: 34, class: 'fu-dial-num' });
      n.textContent = t;
      svg.append(n);
    }
    if (blocked) {
      // the pin sits just inside the end the pointer cannot turn to
      const [px, py] = at(second ? -38 : 38, 42);
      svg.append(svgEl('circle', { cx: px, cy: py, r: 4.5, class: 'fu-dial-pin' }));
    }
    let knurl = '';
    for (let i = 0; i < 36; i++) knurl += seg(i * 10, 27, 30);
    svg.append(svgEl('circle', { cx: 60, cy: 62, r: 30, class: 'fu-dial-body' }),
               svgEl('path', { class: 'fu-dial-knurl', d: knurl }));
    const ptr = svgEl('g', { transform: `rotate(${second ? 55 : -55} 60 62)` });
    ptr.append(svgEl('path', { d: 'M60 24 L71 58 A12 12 0 1 1 49 58 Z', class: 'fu-dial-pointer' }),
               svgEl('line', { x1: 60, y1: 31, x2: 60, y2: 52, class: 'fu-dial-line' }));
    svg.append(ptr);
    btn.append(svg, el('span', 'fu-dial-legend', blocked ? 'Delivery · stop pin set' : 'Delivery'));
    const other = buttons.find((x) => !x.on);
    btn.disabled = !other || other.forced;
    btn.setAttribute('aria-label', `Delivery: ${routes[second ? 1 : 0].title}.`
      + (btn.disabled ? ' The other route is not possible for this edit.' : ' Press to switch.'));
    btn.onclick = () => { if (other && !other.b.disabled) other.b.click(); };
    return btn;
  }

  /** Writing a version out for a server: its own action, not a third route.
   *  It installs nothing on this PC, so it has no backups, no acknowledgement
   *  and no running-game check. Its result and its errors are shown here
   *  rather than as toasts, which would sit behind this modal dialog. */
  function serverExportSection(info) {
    const s = planSection('Host it on a server',
      'a server hands players only its mod folder');
    const row = el('div', 'plan-export');
    row.append(el('p', '', 'Creates a server-ready folder in the workspace with mod.ff, '
      + 'proficiency files and setup instructions. It does not install anything on this PC. '
      + 'Create-a-class changes are not included.'));
    const btn = el('button', 'btn', 'Export server package');
    btn.type = 'button';
    btn.disabled = !info.available;
    const out = el('div', 'plan-export-out');
    btn.onclick = async () => {
      btn.disabled = true;
      btn.textContent = 'Building the package…';
      out.replaceChildren();
      try {
        const r = await post('/install/export', {
          modId: S.session.modId, version: S.session.baseVersion,
        });
        const where = el('div', 'plan-backup-where');
        where.append(el('code', 'path', r.path));
        const show = el('button', 'btn btn-ghost btn-sm', 'Show');
        show.type = 'button';
        show.onclick = guard(() => reveal(r.path));
        where.append(show);
        out.append(el('p', '', `Written: ${r.files.join(', ')}.`), where);
        // Counted from the file that was written, so it can differ from the
        // plan's prediction; the README lists the same maps for the host.
        if (r.warnings && r.warnings.length) {
          out.append(el('p', '', 'Its README tells the host to leave these maps out of the rotation:'),
                     planNotes(r.warnings, 'warn'));
        }
      } catch (e) {
        out.append(el('div', 'notice notice-bad', e.message || String(e)));
      } finally {
        btn.textContent = 'Export server package';
        btn.disabled = !info.available;
      }
    };
    row.append(btn);
    if (!info.available && info.reason) row.append(el('p', 'plan-export-why', info.reason));
    // Exporting stays allowed even with map warnings; maps it cannot load
    // are shown before the button is pressed, not only in the README.
    if (info.available && info.warnings && info.warnings.length) {
      row.append(el('p', 'plan-export-why', 'A server running this package cannot load:'),
                 planNotes(info.warnings, 'warn'));
    }
    s.append(row, out);
    return s;
  }

  /* ── Field Unit: the install dialog, scope inside ────────────────
     The concept's layout. On the left, the install scope: the atom, idling
     from the moment the dialog opens, its status line, the files the install
     writes with what has happened to each (InstallProgress.files on the
     server), and where the originals go. On the right, the plan, whose build
     steps light up as the server reports its stages (buildStepStages), what
     is worth knowing, and the switch. fuI holds what fuInstallPaint updates. */
  let fuI = null;

  const FU_FILE_STATE = {
    kept: ['', 'Kept'], wrote: ['is-ok', 'Wrote'], failed: ['is-bad', 'Failed'],
    back: ['is-warn', 'Put back'], removed: ['is-warn', 'Removed'], here: ['is-ok', 'In place'],
  };
  // What an install does to a file: writes it new, replaces what is there
  // (backed up first), or writes again one that the installation in place
  // wrote, which comes out first and so leaves nothing to back up.
  const installKind = (f) => (f.replaces ? (f.built ? 'rebuild' : 'replace')
    : f.installed ? 'rewrite' : f.built ? 'build' : 'new');
  const INSTALL_KIND_TITLE = {
    rewrite: 'Written by the current installation. It will be removed and written again.',
    replace: 'Already on disk. Weapon Lab will back it up before replacing it.',
    rebuild: 'Already on disk. Weapon Lab will back it up before rebuilding it.',
  };
  const installPathKey = (p) => String(p).replace(/\//g, '\\').toLowerCase();
  // A path's last three parts: the folder it is known by, and its name. The
  // whole of it goes in the title.
  const pathTail = (p) => {
    const parts = String(p).split(/[\\/]/);
    return parts.length > 3 ? '…\\' + parts.slice(-3).join('\\') : String(p);
  };

  function fuInstallLeft(left, plan) {
    const head = el('div', 'fu-scope-head');
    const lamp = el('span', 'fu-lamp');
    const word = el('span', 'fu-scope-word');
    head.append(el('span', 'fu-scope-title', 'Install scope'), el('span', 'fu-scope-rule'), lamp, word);
    const screen = el('div', 'fu-install-screen');
    const lcd = el('div', 'fu-install-lcd');
    lcd.setAttribute('role', 'status');
    lcd.setAttribute('aria-live', 'polite');
    const lcdText = el('span', 'fu-install-lcd-text'), lcdCount = el('span', 'fu-install-lcd-count');
    lcd.append(lcdText, lcdCount);
    // The run's error, beside the steps it stopped (fuInstallPaper moves it
    // there), or here when the plan has no steps.
    const alert = el('p', 'fu-install-alert');
    alert.setAttribute('role', 'alert');
    alert.hidden = true;
    left.append(head, screen, lcd, alert);

    const writes = plan.writes || [];
    const rows = [];
    let filesHead = null;
    if (writes.length) {
      const paper = el('div', 'fu-install-files');
      filesHead = el('span');
      const top = el('div', 'fu-install-files-head');
      top.append(el('span', '', 'Files'), filesHead);
      paper.append(top);
      for (const f of writes) {
        const row = el('div', 'fu-install-file');
        const kind = installKind(f);
        const path = el('span', 'fu-install-file-path', pathTail(f.path));
        path.title = f.path;
        const fileLamp = el('span', 'fu-lamp'), fileWord = el('span', 'fu-install-file-word');
        const state = el('span', 'fu-install-file-state');
        state.append(fileLamp, fileWord);
        const tag = el('span', 'fu-install-file-kind' + (f.replaces ? ' is-repl' : ''), kind);
        if (INSTALL_KIND_TITLE[kind]) tag.title = INSTALL_KIND_TITLE[kind];
        row.append(tag, path, state);
        paper.append(row);
        rows.push({ key: installPathKey(f.path), lamp: fileLamp, word: fileWord });
      }
      left.append(paper);
    }
    const rewrites = writes.some((f) => f.installed);
    if (writes.length && plan.replaceCount) {
      const n = plan.replaceCount;
      const plate = el('div', 'plan-backup fu-install-backup');
      plate.append(el('span', 'fu-install-backup-label', 'Originals kept in'));
      if (plan.backupRoot) {
        const show = el('button', 'btn btn-ghost btn-sm', 'Show');
        show.type = 'button';
        show.onclick = guard(() => reveal(plan.backupRoot));
        const where = el('code', 'path', pathTail(plan.backupRoot));
        where.title = plan.backupRoot;
        plate.append(where, show);
      }
      left.append(plate, el('p', 'fu-install-backup-note',
        `${n} existing file${n === 1 ? ' is' : 's are'} copied`
        + (plan.method === 'core_patch' ? ' and hash-checked' : '')
        + ` first. Uninstall restores ${n === 1 ? 'it' : 'them'}.`));
    } else if (writes.length) {
      left.append(el('p', 'fu-install-backup-note', rewrites
        ? 'The current installation will be removed and written again. No original game files need a backup.'
        : 'This install does not replace any existing files.'));
    }
    const stamp = el('span', 'fu-install-stamp', 'Installed');
    stamp.setAttribute('aria-hidden', 'true');
    stamp.hidden = true;
    // here: the plan in view is what the game holds (paintInstallRoutes).
    fuI = { plan, lamp, word, lcdText, lcdCount, alert, stamp, rows, filesHead,
            steps: [], stepHead: null, status: null, launching: false, here: null };
    atomStart(screen, S.installAcknowledged ? 'ready' : 'standby');
  }

  /** What it does (folded while idle, auto-opened when a write starts), with
   *  a lamp per step, and any situational notes worth knowing. */
  function fuInstallPaper(main, plan) {
    const steps = plan.buildSteps || [];
    if (steps.length) {
      const s = el('details', 'fu-install-paper fu-install-steps');
      s.setAttribute('aria-label', 'What it does');
      s.open = Boolean(S.installStepsOpen);
      s.addEventListener('toggle', () => {
        if (!fuI || ($('#dlgInstall').dataset.atom || 'idle') === 'idle') {
          S.installStepsOpen = s.open;
        }
      });
      const head = el('summary', 'fu-install-paper-head');
      fuI.stepHead = el('span', 'fu-install-paper-note');
      head.append(el('span', 'fu-install-paper-title', 'What it does'), fuI.stepHead);
      const ol = el('ol');
      steps.forEach((text, i) => {
        const li = el('li');
        const lamp = el('span', 'fu-lamp');
        lamp.setAttribute('aria-hidden', 'true');
        li.append(lamp, el('span', 'fu-install-step-n', `${i + 1}.`), el('span', 'fu-install-step-text', text));
        ol.append(li);
        fuI.steps.push({ li, lamp });
      });
      fuI.stepsBox = s;
      s.append(head, ol, fuI.alert, fuI.stamp);
      main.append(s);
    }
    if (plan.warnings.length) {
      const w = el('section', 'fu-install-paper fu-install-worth');
      w.setAttribute('aria-label', 'Worth knowing');
      const head = el('div', 'fu-install-paper-head');
      head.append(el('span', '', 'Worth knowing'));
      w.append(head, planNotes(plan.warnings, 'warn'));
      main.append(w);
    }
  }

  /** Bring the scope, the files and the steps up to date: from the server's
   *  last status while a run is on or has ended, or the waiting state. The
   *  phase is the dialog's data-atom (running, done, failed; none waiting). */
  function fuInstallPaint(status) {
    if (!fuI || !isFieldUnit()) return;
    if (status) fuI.status = status;
    const dlg = $('#dlgInstall');
    const phase = dlg.dataset.atom || 'idle';
    const s = phase === 'idle' ? null : fuI.status;
    const plan = fuI.plan;
    const armed = Boolean(S.installAcknowledged);
    const blocked = plan.canInstall === false || !(plan.writes || []).length;
    const tick = s ? Math.max(0, Math.min(10, Number(s.done) || 0)) : 0;
    const count = String(tick).padStart(2, '0') + '/10';
    // With no run on screen, the plan in view may be what the game holds:
    // then the scope shows it whole, the lamps lit, the files in place.
    const here = phase === 'idle' ? fuI.here : null;

    const [lampKind, word] = phase === 'running' ? ['is-warn is-blink', 'Writing']
      : phase === 'done' ? ['is-ok', 'Installed'] : phase === 'failed' ? ['is-bad', 'Fault']
      : here && !armed ? ['is-ok', 'Installed'] : ['', armed ? 'Ready' : 'Standby'];
    fuI.lamp.className = 'fu-lamp ' + lampKind;
    fuI.word.textContent = word;
    dlg.dataset.scope = phase === 'idle' ? (armed ? 'ready' : here ? 'here' : 'standby') : phase;
    fuI.lcdText.textContent = phase === 'idle'
      ? (blocked ? 'Standby · nothing to write'
        : here ? (armed ? 'Ready · writes it again' : `In the game · v${here.version}${here.when ? ' · ' + here.when : ''}`)
        : armed ? 'Ready' : 'Standby · arm to write')
      : (s && s.message) || 'Working…';
    fuI.lcdCount.textContent = phase === 'idle' ? (here ? '10/10' : '00/10')
      : phase === 'failed' ? count : `${count} · ${tick * 10}%`;
    if (phase === 'idle') atomIdle(armed, Boolean(here));

    // Each file as the server last reported it. The head counts what the
    // reports say; it does not judge what they add up to. With no run, the
    // ones the installation in view wrote are in place.
    const files = {};
    for (const [k, v] of Object.entries((s && s.files) || {})) files[installPathKey(k)] = v;
    if (here) for (const p of here.written) files[installPathKey(p)] = 'here';
    const tally = { wrote: 0, back: 0, failed: 0, here: 0 };
    for (const r of fuI.rows) {
      const st = files[r.key];
      const [cls, text] = FU_FILE_STATE[st] || ['is-none', '—'];
      r.lamp.className = 'fu-lamp ' + cls;
      r.word.textContent = text;
      if (st === 'wrote') tally.wrote++;
      if (st === 'back' || st === 'removed') tally.back++;
      if (st === 'failed') tally.failed++;
      if (st === 'here') tally.here++;
    }
    const n = fuI.rows.length;
    if (fuI.filesHead) {
      const targets = `${n} target${n === 1 ? '' : 's'}`;
      const stopped = [tally.wrote && `${tally.wrote} written`, tally.back && `${tally.back} put back`,
        tally.failed && `${tally.failed} failed`].filter(Boolean).join(' · ');
      fuI.filesHead.textContent = phase === 'idle'
        ? (here ? `${tally.here} of ${n} in place` : `${targets} · about ${((plan.totalBytes || 0) / 1024 / 1024).toFixed(2)} MB`)
        : phase === 'done' ? `${tally.wrote} of ${n} written`
        : phase === 'failed' ? (stopped || 'Stopped before writing')
        : tally.wrote ? `${tally.wrote} of ${n} written` : tick === 7 ? 'Backing up' : targets;
    }

    // The step each stage belongs to, as the plan says (buildStepStages), or
    // spread evenly over the ten stages when it does not.
    const m = fuI.steps.length;
    const stages = plan.buildStepStages && plan.buildStepStages.length === m
      ? plan.buildStepStages : fuI.steps.map((_, i) => Math.floor(i * 10 / Math.max(1, m)));
    const reached = stages.filter((st) => st <= tick);
    const at = reached.length ? Math.max(...reached) : -1;
    let first = -1;
    fuI.steps.forEach((step, i) => {
      const state = here ? 'here' : phase === 'done' || (phase !== 'idle' && stages[i] < at) ? 'done'
        : phase !== 'idle' && stages[i] === at ? (phase === 'failed' ? 'bad' : 'now') : '';
      step.lamp.className = 'fu-lamp ' + ({ done: 'is-ok', here: 'is-ok', now: 'is-warn is-blink', bad: 'is-bad' }[state] || '');
      step.li.className = state ? 'is-' + state : '';
      if ((state === 'now' || state === 'bad') && first < 0) first = i;
    });
    if (fuI.stepsBox && phase !== 'idle') {
      fuI.stepsBox.open = true;
    }
    if (fuI.stepHead) {
      fuI.stepHead.textContent = here ? `${m} of ${m} done${here.when ? ' · ' + here.when : ''}`
        : phase === 'idle' ? `${m} step${m === 1 ? '' : 's'}`
        : phase === 'done' ? `${m} of ${m} done`
        : phase === 'failed' ? (first >= 0 ? `stopped at step ${first + 1}` : 'stopped')
        : `step ${Math.max(1, first + 1)} of ${m} · ${count}`;
    }

    const err = phase === 'failed' && s && s.error;
    fuI.alert.hidden = !err;
    fuI.alert.textContent = err || '';
    fuI.stamp.hidden = phase !== 'done' && !here;
    const note = dlg.querySelector('.fu-install-note');
    if (note) {
      note.textContent = phase === 'running'
        ? (plan.method === 'core_patch' ? 'Writing. MW3 must stay closed until this finishes.' : 'Writing the mod files.')
        : phase === 'done' ? (fuI.launching ? 'Installed.' : 'Installed. Play runs it.')
        : phase === 'failed' ? 'The files on the left show what happened to each.'
        : here ? 'This version is already installed by this method. Write again replaces the same files.' : '';
    }
  }

  /* ── Field Unit: the install's printout ────────────────────────
     Acid's receipt on this look's paper, the save dialog's continuous feed,
     out of a printer bolted beside the Install dialog (which moves over to
     make room: has-log in fieldunit.css). Every report the installer logs is
     a line, fed out at the slot a step at a time and struck left to right,
     newest at the slot, so the sheet hangs down over the page and runs off
     its foot with the header last. The end prints its lines and a stamp;
     once the atom's ending is over the sheet is torn off at the perforation
     and a stub stays in the slot. fuLog holds the parts. */
  let fuLog = null;
  const FU_LOG_RULE = '- - - - - - - - - - - - - - - - -';
  const FU_LOG_FATE = { kept: 'Kept', wrote: 'Wrote', failed: 'Failed', back: 'Put back', removed: 'Removed' };

  function fuLogBuild(dlg, plan) {
    dlg.querySelectorAll('.fu-log').forEach((n) => n.remove());
    const box = el('section', 'fu-log');
    box.setAttribute('role', 'log');
    box.setAttribute('aria-label', 'Install printout');
    const head = el('div', 'fu-log-head');
    const lamp = el('span', 'fu-lamp'), word = el('span', 'fu-log-word'), count = el('span', 'fu-log-count');
    head.append(lamp, el('span', 'fu-log-title', 'Printer'), word, count);
    const slot = el('div', 'fu-slot');
    slot.append(el('span', 'fu-slot-mouth'));
    // What stays in the slot: a blank lead while it waits, a stub once torn.
    const out = el('div', 'fu-log-out');
    const stub = el('div', 'fu-log-stub');
    const sheet = el('div', 'fu-log-paper');
    const rows = el('div', 'fu-log-rows');
    const stamp = el('span', 'fu-log-stamp');
    stamp.hidden = true;
    sheet.append(rows, stamp);
    out.append(stub, sheet);
    box.append(head, slot, out);
    dlg.append(box);
    dlg.classList.add('has-log');
    fuLog = { box, lamp, word, count, rows, stamp, plan, seen: {}, lines: 0, restored: 0, last: '', endT: null };
    fuLogState('idle');
  }

  function fuLogState(state) {
    if (!fuLog) return;
    fuLog.box.dataset.state = state;
    const [cls, word] = { idle: ['', 'Ready'], printing: ['is-warn is-blink', 'Printing'],
                          done: ['is-ok', 'Done'], failed: ['is-bad', 'Fault'] }[state];
    fuLog.lamp.className = 'fu-lamp ' + cls;
    fuLog.word.textContent = word;
    fuLog.count.textContent = 'Ln ' + String(fuLog.lines).padStart(3, '0');
  }

  /** Back to the blank lead: nothing printed, nothing torn. */
  function fuLogClear() {
    if (!fuLog) return;
    fuLog.rows.replaceChildren();
    Object.assign(fuLog, { seen: {}, lines: 0, restored: 0, last: '', endT: null });
    fuLog.stamp.hidden = true;
    delete fuLog.box.dataset.printed;
    delete fuLog.box.dataset.torn;
    fuLogState('idle');
  }

  /** Seconds into the run by the installer's clock (it keeps hundredths), as
   *  a mission clock: T+00.50. Acid's receipt keeps its +00.5. Padded after
   *  rounding: 9.998 is T+10.00, not T+010.00. */
  const fuLogClock = (t) => (typeof t === 'number' ? 'T+' + t.toFixed(2).padStart(5, '0') : '');

  function fuLogLine(kind, text, sub, meta, time) {
    if (!fuLog) return;
    const row = el('div', 'fu-log-row is-' + kind);
    if (meta || time) {
      const m = el('div', 'fu-log-meta');
      m.append(el('span', '', meta || ''), el('span', '', time || ''));
      row.append(m);
    }
    row.append(el('div', 'fu-log-text', text));
    if (sub) row.append(el('div', 'fu-log-sub', sub));
    fuLog.rows.prepend(row);
    fuLog.lines++;
    fuLog.count.textContent = 'Ln ' + String(fuLog.lines).padStart(3, '0');
  }

  /** A run starts: the header, what is written and where to. */
  function fuLogStart() {
    if (!fuLog) return;
    fuLogClear();
    fuLog.box.dataset.printed = '1';
    fuLogState('printing');
    const s = S.session || {}, plan = fuLog.plan;
    const ver = (s.versions || []).find((x) => x.number === s.baseVersion);
    const route = (INSTALL_ROUTES[plan.method] || {}).title || plan.method || '';
    fuLogLine('head', 'Weapon Lab · install log');
    fuLogLine('head', `${s.modName || s.modId || ''} v${s.baseVersion}`, ver && ver.label ? `"${ver.label}"` : '');
    fuLogLine('head', `→ ${(S.game || '').toUpperCase()} · ${route}`);
    fuLogLine('rule', FU_LOG_RULE);
  }

  function fuLogFate(path, state, sub) {
    if (fuLog.seen[path] === state) return;
    fuLog.seen[path] = state;
    const name = String(path).split(/[\\/]/).pop();
    fuLogLine(state === 'failed' ? 'err' : 'file', `› ${FU_LOG_FATE[state] || state} ${name}`, sub || '');
    if (state === 'back' || state === 'removed') fuLog.restored++;
  }

  /** One poll's worth: every report logged since the last, where the server
   *  logs them (InstallProgress.events), else its latest message. */
  function fuLogReport(status) {
    if (!fuLog || fuLog.box.dataset.state !== 'printing') return;
    const tick = (done, total) => String(Math.round((Number(done) || 0) / Math.max(1, Number(total) || 10) * 10))
      .padStart(2, '0') + '/10';
    if (Array.isArray(status.events)) {
      for (const e of status.events) {
        if (e.kind === 'step') fuLogLine('step', e.text, e.sub, tick(e.done, e.total), fuLogClock(e.t));
        else if (e.kind === 'note') fuLogLine('note', '› ' + e.text, e.sub);
        else if (e.kind === 'file' && e.path) fuLogFate(e.path, e.text, e.sub);
        else if (e.kind === 'done' || e.kind === 'fail') fuLog.endT = e.t;
      }
      return;
    }
    if (status.message && status.message !== fuLog.last) {
      fuLog.last = status.message;
      fuLogLine('step', status.message, '', tick(status.done, status.total));
    }
    for (const [path, state] of Object.entries(status.files || {})) fuLogFate(path, state, '');
  }

  /** The end: its lines and a stamp. The tear is fuLogTear's, later. */
  function fuLogFinish(kind, error) {
    if (!fuLog || fuLog.box.dataset.state !== 'printing') return;
    const time = fuLogClock(fuLog.endT);
    if (kind === 'done') {
      fuLogLine('end', 'Installation complete', '', '10/10', time);
      const fates = Object.values(fuLog.seen), n = (w) => fates.filter((f) => f === w).length;
      if (fates.length) fuLogLine('note', `${n('wrote')} written · ${n('kept')} kept`);
    } else {
      if (error) fuLogLine('err', error);
      fuLogLine('end', 'Installation stopped', '', '', time);
    }
    fuLogLine('rule', FU_LOG_RULE);
    // A blank margin at the head of the sheet, where the stamp lands.
    fuLogLine('gap', '');
    fuLogState(kind === 'done' ? 'done' : 'failed');
    fuLog.stamp.textContent = kind === 'done' ? 'Passed' : fuLog.restored ? 'Rolled back' : 'Not installed';
    fuLog.stamp.classList.toggle('is-bad', kind !== 'done');
    fuLog.stamp.hidden = false;
  }

  /** Torn off at the perforation: the sheet drops, a stub stays in the slot. */
  function fuLogTear() {
    if (fuLog && fuLog.box.isConnected && fuLog.lines) fuLog.box.dataset.torn = '1';
  }

  function renderInstallPlan(plan) {
    const host = $('#installPlan');
    host.innerHTML = '';
    // Field Unit: the scope and the files on the left, the plan on the right.
    const fu = isFieldUnit();
    host.classList.toggle('fu-install', fu);
    const left = fu ? el('div', 'fu-install-left') : null;
    const main = fu ? el('div', 'fu-install-right') : host;
    if (fu) host.append(left, main);
    const menu = $('#dlgInstall menu');
    let note = menu.querySelector('.fu-install-note');
    if (fu && !note) {
      note = el('span', 'fu-install-note');
      menu.prepend(note);
    } else if (!fu && note) {
      note.remove();
    }
    if (!fu) {
      fuI = null;
      fuLog = null;
      $('#dlgInstall').querySelectorAll('.fu-log').forEach((n) => n.remove());
      $('#dlgInstall').classList.remove('has-log');
    }
    // The route in view, against which paintInstallRoutes reads what is installed.
    $('#dlgInstall')._method = plan.method;

    const route = INSTALL_ROUTES[plan.method]
      || { title: plan.method || 'Install', gist: '', heavy: false };
    const chooser = routeChooser(plan);

    // -- what this is, in one strip ---------------------------------------
    // Field Unit's and Acid's route cards say it already, whenever there are two.
    if ((!fu && !isAcid()) || !chooser.childElementCount) {
      const head = el('div', 'plan-head' + (route.heavy ? ' is-heavy' : ''));
      const headText = el('div', 'plan-head-text');
      headText.append(el('strong', '', route.title));
      headText.append(el('span', '', plan.description || route.gist));
      head.append(headText);
      if (route.heavy) head.append(el('span', 'plan-head-tag', 'changes a game file'));
      main.append(head);
    }
    main.append(chooser);

    // A blocked plan is the one thing that stops everything, so it stays a
    // full-weight alert and comes before anything explanatory.
    if (plan.blockedReason) {
      const box = el('div', 'notice notice-bad');
      box.append(el('span', '', plan.blockedReason));
      if (plan.blockedReason.includes('Protect game install')) {
        const unlock = el('button', 'btn btn-sm', 'Turn off protection');
        unlock.type = 'button';
        unlock.style.marginLeft = '10px';
        unlock.onclick = guard(async () => {
          await post('/settings', { protectInstall: false });
          S.installAcknowledged = false;
          $('#dlgInstall').dispatchEvent(new CustomEvent('install-replan'));
          renderInstallPlan(await post('/install/plan', {
            modId: S.session.modId, version: S.session.baseVersion,
          }));
        });
        box.append(unlock);
      }
      main.append(box);
    }
    // Maps this mod will not load (XAssetEntry pool ceiling). Not a hard
    // block so users can still inspect or override them — shown as a warning,
    // ahead of the files so it is read first, with the way out beside it; the
    // switch at the end repeats the maps and the server refuses without it.
    if (plan.mapWarnings && plan.mapWarnings.length) {
      const warn = el('div', 'notice notice-warn plan-map-warning');
      warn.setAttribute('role', 'alert');
      warn.append(el('strong', '', plan.mapWarnings.length === 1
        ? 'One map will not load this mod'
        : `${plan.mapWarnings.length} maps will not load this mod`));
      warn.append(planNotes(plan.mapWarnings.map((w) => w.text)));
      warn.append(el('p', '', 'All other maps will load. Use the rebuilt core patch to '
        + 'play these maps locally, or leave them out of a server’s map rotation.'));
      main.append(warn);
    }

    // -- the files ---------------------------------------------------------
    if (fu) {
      fuInstallLeft(left, plan);
      fuInstallPaper(main, plan);
      fuLogBuild($('#dlgInstall'), plan);
    } else if (plan.writes.length) {
      const n = plan.writes.length;
      const mb = (plan.totalBytes / 1024 / 1024).toFixed(2);
      const s = planSection('Files',
        `${n} file${n === 1 ? '' : 's'}, about ${mb} MB`);
      const files = el('div', 'plan-files');
      for (const f of plan.writes) {
        const row = el('div', 'plan-file');
        row.dataset.path = f.path;
        const kind = el('span', f.replaces ? 'repl' : '', installKind(f));
        if (INSTALL_KIND_TITLE[kind.textContent]) kind.title = INSTALL_KIND_TITLE[kind.textContent];
        row.append(kind);
        row.append(el('span', 'plan-file-path', f.path));
        row.append(el('span', 'size', f.bytes >= 1024 * 1024
          ? (f.bytes / 1024 / 1024).toFixed(1) + ' MB' : (f.bytes / 1024).toFixed(1) + ' KB'));
        files.append(row);
      }
      s.append(files);

      // Where the originals go. Previously the dialog only promised that
      // "anything replaced is backed up first" -- true, and useless to anyone
      // who ever has to find them, which is exactly the person whose game this
      // install is about to change.
      if (plan.replaceCount) {
        const where = el('div', 'plan-backup');
        where.append(el('div', '',
          `${plan.replaceCount} existing file${plan.replaceCount === 1 ? ' is' : 's are'} `
          + 'backed up first. Uninstall restores them. Manual backups are in:'));
        if (plan.backupRoot) {
          const row = el('div', 'plan-backup-where');
          row.append(el('code', 'path', plan.backupRoot));
          const show = el('button', 'btn btn-ghost btn-sm', 'Show');
          show.type = 'button';
          show.onclick = guard(() => reveal(plan.backupRoot));
          row.append(show);
          where.append(row);
        }
        s.append(where);
      } else {
        s.append(el('p', 'muted', plan.writes.some((f) => f.installed)
          ? 'The current installation will be removed and written again. No original game files need a backup.'
          : 'This install does not replace any existing files.'));
      }
      host.append(s);
    }

    // -- afterwards, as a tip ----------------------------------------------
    const steps = plan.manualSteps.map((raw) => (typeof raw === 'string' ? { text: raw } : raw));
    const taped = steps.length && isFieldUnit() && steps.length <= 2
      && !steps.some((st) => st.command);
    if (taped) {
      // A tip rather than a procedure: masking tape, in marker. Steps with a
      // console command go in the help below, which has the copy buttons.
      const tape = el('div', 'tape-note plan-tape');
      for (const st of steps) tape.append(el('p', '', st.text));
      main.append(tape);
    }

    const help = installHelp(plan, taped ? [] : steps);
    // Acid sets the notes, what to do afterwards and hosting open, in one
    // column beside the steps (the canvas's rebuilt Install board).
    const side = isAcid() ? el('div', 'ac-install-side') : main;
    if (help) side.append(help);

    if (plan.serverExport) side.append(serverExportSection(plan.serverExport));
    else if (isAcid() && plan.method === 'core_patch') {
      const s = planSection('Host it on a server', 'a server hands players only its mod folder');
      s.append(el('p', 'plan-export-why', 'Core patches are local game files and cannot be hosted. '
        + 'Switch to the mod-folder option to export a server package.'));
      side.append(s);
    }
    if (side !== main && side.childElementCount) main.append(side);

    dressInstall(plan);
    // Acid's dressing does this; Field Unit's route cards and scope need it too.
    if (fu) paintInstallRoutes();

    const baseCannotInstall = plan.canInstall === false || !plan.writes.length;
    // The core patch's acknowledgement is enforced by the server API.
    // Field Unit arms the mod folder behind the same confirmation switch in
    // the UI alone; the server does not require it for mod folders.
    const ack = plan.acknowledgement || (isFieldUnit() && plan.method === 'mod_folder'
      ? 'Write this mod to Plutonium’s storage folder. Uninstall removes it without '
        + 'changing the original game files.'
      : null);
    const updateButtons = () => {
      const acknowledgementMissing = Boolean(ack) && !S.installAcknowledged;
      const blocked = baseCannotInstall || acknowledgementMissing;
      $('#btnInstallConfirm').disabled = blocked;
      $('#btnInstallLaunch').disabled = blocked || S.installGameRunning;
    };
    // Optional one-swoop bot calibration toggle (shown whenever a calibratable
    // Bot Warfare pack is installed for this game).
    if (botsAvailable() && S.botMod && S.botMod.canCalibrate) {
      const botLabel = el('label', 'install-bots-opt');
      const botInput = document.createElement('input');
      botInput.type = 'checkbox';
      botInput.checked = Boolean(S.installIncludeBots);
      botInput.addEventListener('change', () => {
        S.installIncludeBots = botInput.checked;
        try { localStorage.setItem('codlab.installBots', botInput.checked ? '1' : '0'); } catch (_) {}
      });
      const modeName = S.botMode === 'absolute' ? 'absolute' : 'relative';
      const leanName = botLean();
      botLabel.append(botInput, el('span', '',
        `Also calibrate bots — update ${MOD_LABEL} weapon config in one swoop (${modeName}, ${leanName}).`));
      main.append(botLabel);
    }

    // When no LAN player name is configured or auto-detected yet, offer a compact
    // inline box so "Write and launch" does not drop the user in as Unknown Soldier.
    if (!(S.config && S.config.effectiveName)) {
      const nameRow = el('label', 'install-name-opt');
      const nameLbl = el('span', 'install-name-lbl', 'LAN player name');
      const nameInput = document.createElement('input');
      nameInput.type = 'text';
      nameInput.id = 'installPlayerName';
      nameInput.maxLength = 32;
      nameInput.placeholder = 'Your Plutonium name (otherwise Unknown Soldier)';
      nameInput.value = S.installPlayerName || '';
      nameInput.addEventListener('input', () => {
        S.installPlayerName = nameInput.value.trim();
      });
      nameRow.append(nameLbl, nameInput);
      main.append(nameRow);
    }

    // The gate. Deliberately the last thing and deliberately not a `notice`
    // among other notices: it is the only element on the page the user has to
    // act on before anything can happen. Keep it visible even while blocked
    // (e.g. Protect game install is on) so the panel stays intact.
    if (ack) {
      const label = el('label', 'install-acknowledgement');
      const input = document.createElement('input');
      input.type = 'checkbox';
      input.addEventListener('change', () => {
        S.installAcknowledged = input.checked;
        updateButtons();
        fuInstallPaint();
      });
      label.append(input, el('span', '', ack));
      if (isFieldUnit()) {
        // The same checkbox behind a guarded switch; it rides inside the
        // guard, hidden, since this plan is built fresh for this look.
        const g = guardSwitch(input, ack, 'Arm before writing');
        g.append(input);
        main.append(g);
      } else {
        main.append(label);
      }
    }
    updateButtons();
    fuInstallPaint();
  }

  /** What it does, what is worth knowing, what to do afterwards: one
   *  collapsed section, because as three open ones they filled the dialog
   *  and pushed the files and the switch out of view. Whether it is open is
   *  remembered across re-plans, so switching route does not shut it. */
  function installHelp(plan, steps) {
    const parts = [];
    // Acid prints the steps on the sleeve itself (dressInstall), Field Unit
    // beside its scope (fuInstallPaper), and the notes with them.
    if (plan.buildSteps && plan.buildSteps.length && !isAcid() && !isFieldUnit()) {
      const s = planSection('What it does');
      const ol = el('ol', 'build-steps');
      for (const step of plan.buildSteps) ol.append(el('li', '', step));
      s.append(ol);
      parts.push(['what it does', s]);
    }
    if (plan.warnings.length && !isFieldUnit()) {
      const n = plan.warnings.length;
      const s = planSection('Worth knowing', isAcid() ? `${n} note${n === 1 ? '' : 's'}` : undefined);
      s.append(planNotes(plan.warnings, 'warn'));
      parts.push([`${n} note${n === 1 ? '' : 's'}`, s]);
    }
    if (steps.length) {
      const s = planSection('After it is installed');
      const list = el('div', 'plan-steps');
      for (const step of steps) {
        const row = el('div', 'plan-step');
        row.append(el('div', 'step-text', step.text));
        if (step.command) row.append(commandRow('/' + step.command));
        list.append(row);
      }
      s.append(list);
      parts.push(['after it is installed', s]);
    }
    if (!parts.length) return null;
    // Acid has the room beside the steps: the sections open, as they are.
    if (isAcid()) {
      const box = el('div', 'plan-help-open');
      box.append(...parts.map((p) => p[1]));
      return box;
    }
    const box = el('details', 'plan-help');
    box.open = Boolean(S.installHelpOpen);
    box.addEventListener('toggle', () => { S.installHelpOpen = box.open; });
    const sum = el('summary', 'plan-help-head');
    sum.append(el('span', '', 'Help & details'),
      el('span', 'plan-section-note', parts.map((p) => p[0]).join(' · ')));
    box.append(sum, ...parts.map((p) => p[1]));
    return box;
  }

  /* ── Acid: the Install sleeve ──────────────────────────────────
     Signal red, as the concept's Install board: the dialog takes the window,
     with the views across its top. On the left a Plutonium panel whose atom
     is printed in two inks as the install runs (AcidFx.Printer: the red
     plate is pulled into register by the reports and locks when the install
     lands; a fault throws the electrons off). On the right the plan's own
     build steps, struck through as the server reports its stages, and while
     it runs a receipt printing one line per report where the file list was.
     The state is the dialog's data-atom, which the install already keeps for
     Field Unit's scope ('running', 'done', 'failed'; none when idle). */
  const BADGE_TEXT = 'WEAPON LAB · PLUTONIUM · WEAPON LAB · PLUTONIUM · ';

  /** In the Lab's own window the installer covers the sticker bar, and the
   *  page behind a modal dialog takes no clicks: while it is open the
   *  window's buttons ride at the end of its nav (acidFrame puts them back
   *  when it closes). */
  function installFrameButtons() {
    const dlg = $('#dlgInstall'), nav = dlg.querySelector('.ac-install-nav'), btns = $('.app-frame-buttons');
    if (!dlg.open || !nav || !btns || document.documentElement.dataset.host !== 'window') return;
    nav.append(btns);
    nav.classList.add('has-frame');
    // The bar's own tab, above the dialog, would stand there empty.
    document.documentElement.classList.add('ac-installing');
  }

  function dressInstall(plan) {
    const dlg = $('#dlgInstall');
    if (dlg._printer) { dlg._printer.destroy(); dlg._printer = null; }
    dlg._stepStages = plan.buildStepStages || [];
    // The window's buttons first, if the last nav had them, or they go with it.
    acidFrame();
    dlg.querySelectorAll('.ac-atom, .ac-install-nav, .ac-badge, .ac-receipt').forEach((n) => n.remove());
    $$('#installPlan .ac-steps').forEach((n) => n.remove());
    $('#btnInstallConfirm').textContent = 'Write files';
    dlg._method = plan.method;
    if (!isAcid()) { delete dlg.dataset.here; return; }
    const s = S.session || {};
    // The views, across the top as everywhere else: leaving the installer is
    // one click, not a scroll to Cancel. Not while it writes.
    const nav = el('nav', 'ac-install-nav');
    nav.setAttribute('aria-label', 'Views');
    const leave = (view) => () => {
      if (dlg.getAttribute('aria-busy') === 'true') return;
      dlg.close();
      if (view) selectView(view);
    };
    nav.append(el('span', 'ac-install-brand', 'Weapon Lab'));
    for (const [view, label] of [['weapons', 'Weapons'], ['changes', 'Changes'], ['bots', 'Bots']]) {
      const b = el('button', 'ac-install-go', label);
      b.type = 'button';
      b.disabled = view === 'bots' && !botsAvailable();
      b.onclick = leave(view);
      nav.append(b);
    }
    const here = el('span', 'ac-install-here', 'Install');
    here.setAttribute('aria-current', 'page');
    nav.append(here, el('span', 'ac-install-credit', `${s.modId || ''} · v${s.baseVersion}`));
    // Its bare strip drags the Lab's own window, as the sticker bar does.
    if (document.documentElement.dataset.host === 'window') {
      for (const n of [nav, ...nav.querySelectorAll('.ac-install-brand, .ac-install-credit')]) n.classList.add('pywebview-drag-region');
    }
    dlg.prepend(nav);
    installFrameButtons();
    // A file is its name first: the folder in front of it gives way.
    for (const p of $$('#installPlan .plan-file-path')) {
      const full = p.textContent;
      const cut = Math.max(full.lastIndexOf('\\'), full.lastIndexOf('/')) + 1;
      p.title = full;
      p.replaceChildren(el('span', 'ac-path-dir', full.slice(0, cut)), el('span', 'ac-path-base', full.slice(cut)));
    }
    // What has happened to each file, this run's or in the game already.
    for (const row of $$('#installPlan .plan-file')) row.append(el('span', 'ac-fate'));
    // The badge by the headline: the series name round a trefoil, printed a
    // letter at a time as the install climbs.
    const badge = el('div', 'ac-badge');
    badge.setAttribute('aria-hidden', 'true');
    const disc = svgEl('svg', { viewBox: '-75 -75 150 150', class: 'ac-badge-disc' });
    let tre = '';
    for (let k = 0; k < 3; k++) {
      const a0 = (-120 + k * 120) * Math.PI / 180, a1 = (-60 + k * 120) * Math.PI / 180;
      const P = (r, a) => (r * Math.cos(a)).toFixed(2) + ' ' + (r * Math.sin(a)).toFixed(2);
      tre += `M${P(6, a0)}L${P(26, a0)}A26 26 0 0 1 ${P(26, a1)}L${P(6, a1)}A6 6 0 0 0 ${P(6, a0)}Z`;
    }
    disc.append(svgEl('circle', { r: 72, class: 'ac-badge-rim' }), svgEl('circle', { r: 30, class: 'ac-badge-core' }),
                svgEl('path', { d: tre + 'M-4 0a4 4 0 1 0 8 0a4 4 0 1 0 -8 0', class: 'ac-badge-tre' }));
    const letters = el('div', 'ac-badge-ring');
    const glyphs = BADGE_TEXT.split('').map((c, i) => {
      const sp = el('span', 'ac-badge-ch', c);
      sp.style.transform = `rotate(${(i / BADGE_TEXT.length * 360).toFixed(2)}deg) translateY(-62px)`;
      letters.append(sp);
      return sp;
    });
    badge.append(disc, letters);
    // In the lane at the right, with the receipt under it: both stay where
    // they are while the page scrolls, and cover nothing on it.
    dlg.append(badge);
    const panel = el('section', 'ac-atom');
    panel.setAttribute('aria-hidden', 'true');
    const tile = el('div', 'ac-atom-tile');
    tile.append(el('b', null, '94'), el('span', 'ac-atom-sym', 'Pu'), el('span', null, 'Plutonium'),
                el('span', 'ac-atom-mass', '[244]'));
    const series = el('div', 'ac-atom-series');
    const reg = el('span', 'ac-atom-reg');
    series.append(el('span', null, `[ Series ${String(s.baseVersion || 0).padStart(3, '0')} ]`),
                  el('span', null, `Weapon Lab → ${(S.game || '').toUpperCase()}`), el('b', 'ac-atom-state'), reg);
    const ink = el('canvas', 'ac-atom-ink');
    const writes = plan.writes || [];
    const base = (p) => String(p).split(/[\\/]/).pop();
    const target = writes.filter((f) => f.built).map((f) => base(f.path));
    const route = INSTALL_ROUTES[plan.method] || { title: plan.method || '' };
    const foot = el('div', 'ac-atom-foot');
    const left = el('span');
    left.append(el('span', null, 'Target // ' + (target.length ? target.join(' · ') : writes.length ? base(writes[0].path) : 'nothing')),
                el('span', null, route.title));
    const right = el('span', 'ac-atom-size');
    right.append(el('span', null, `${writes.length} file${writes.length === 1 ? '' : 's'}`),
                 el('span', null, `about ${((plan.totalBytes || 0) / 1024 / 1024).toFixed(2)} MB`));
    foot.append(left, el('span', 'ac-barcode'), right);
    panel.append(ink, tile, series, foot);
    dlg.querySelector('h2').after(panel);
    if (plan.buildSteps && plan.buildSteps.length) {
      const box = el('section', 'ac-steps');
      const head = el('div', 'ac-steps-head');
      head.append(el('span', null, 'What it does'), el('span', 'ac-steps-count',
        `${String(plan.buildSteps.length).padStart(2, '0')} steps`));
      const ol = el('ol');
      plan.buildSteps.forEach((step, i) => {
        const li = el('li');
        li.append(el('span', 'ac-step-n', String(i + 1).padStart(2, '0')), el('span', 'ac-step-box'), el('span', 'ac-step-text', step));
        ol.append(li);
      });
      // What the game holds this way already, when it is this very version:
      // a quieter stamp than a run's, shown while no run is on screen.
      const held = el('div', 'ac-here-stamp');
      held.setAttribute('aria-hidden', 'true');
      held.append(el('span', 'ac-here-word', 'Installed'), el('span', 'ac-here-sub'));
      box.append(head, ol, el('div', 'ac-steps-meter'), held);
      const after = $('#installPlan .plan-head');
      if (after) after.after(box); else $('#installPlan').prepend(box);
    }
    // The receipt: out of a slot under the badge, newest line at the slot,
    // torn off at the end. It hangs over the page and pushes nothing down.
    const receipt = el('section', 'ac-receipt');
    receipt.setAttribute('role', 'log');
    receipt.setAttribute('aria-label', 'Install receipt');
    const tape = el('div', 'ac-receipt-tape');
    const stamp = el('span', 'ac-receipt-stamp');
    stamp.hidden = true;
    // The stub is what stays in the slot once the tape is torn off.
    receipt.append(el('span', 'ac-receipt-slot'), el('span', 'ac-receipt-stub'), tape, stamp);
    dlg.append(receipt);
    if (window.AcidFx) {
      let shown = -1;
      // The badge turns with the run, from here rather than as a CSS
      // animation (see pace): once in thirty seconds idle, in eight while the
      // files go down, a whip of two turns when they land, still on a fault.
      // The step being written blinks.
      const spin = { ang: 0, last: 0, doneAt: 0, from: 0 };
      const turn = (p) => {
        const now = performance.now(), dt = spin.last ? Math.min(0.05, (now - spin.last) / 1000) : 0;
        spin.last = now;
        if (calmMotion()) return;
        if (p.phase === 'done' && !p.locked) {
          if (!spin.doneAt) { spin.doneAt = now; spin.from = spin.ang; }
          const u = Math.min(1, (now - spin.doneAt) / 1800);
          spin.ang = spin.from + 720 * (1 - Math.pow(1 - u, 3));
        } else {
          spin.doneAt = 0;
          if (p.phase !== 'failed') spin.ang += dt * (p.phase === 'running' ? 45 : 12);
        }
        letters.style.transform = `rotate(${(spin.ang % 360).toFixed(2)}deg)`;
        const box = dlg.querySelector('.ac-steps li.is-now .ac-step-box');
        if (box) box.classList.toggle('is-dim', Math.floor(now / 300) % 2 === 1);
      };
      dlg._printer = new window.AcidFx.Printer(ink, {
        band: 'PLUTONIUM 94 · WEAPON LAB / ' + (S.game || '').toUpperCase() + ' · ' + route.title.toUpperCase() + ' · ',
        receipt: { tape, stamp },
        header: ['Weapon Lab', 'Install receipt', `${s.modId || ''} v${s.baseVersion} → ${(S.game || '').toUpperCase()}`],
        onRing: (n, of, phase) => {
          const k = Math.round(n / of * glyphs.length);
          glyphs.forEach((g, i) => { g.className = 'ac-badge-ch' + (i < k ? ' is-in' : i === k && phase === 'running' ? ' is-next' : ''); });
        },
        onFrame: (p) => {
          turn(p);
          const e = Math.round(p.regError * 10);
          if (e === shown) return;
          shown = e;
          reg.textContent = p.phase === 'done' ? 'Reg locked · 0.0 px' : p.phase === 'failed' ? 'Reg lost' : `Reg error ${(e / 10).toFixed(1)} px`;
        },
      });
    }
    if (!dlg._acidPace) {
      dlg._acidPace = new MutationObserver(paceAtom);
      dlg._acidPace.observe(dlg, { attributes: true, attributeFilter: ['data-atom'] });
    }
    paintInstallRoutes();
    paceAtom();
  }

  /** Each route card says what the game holds its way -- one installation
   *  per game, whichever route and mod, and installing anything takes it out
   *  first -- and the dialog's data-here says whether the plan in view is
   *  exactly what is installed. A run's stamp belongs to its route; this is
   *  what a route shows with no run on screen. Acid, and Field Unit, whose
   *  card for the installed route carries a lamp and says what it holds. */
  function paintInstallRoutes() {
    const dlg = $('#dlgInstall');
    const fu = isFieldUnit() && Boolean(fuI);
    if (!isAcid() && !fu) { delete dlg.dataset.here; return; }
    const inst = installedNow(), s = S.session || {};
    const words = { core_patch: 'core patch', mod_folder: 'mod folder' };
    const d = inst && inst.installedAt ? new Date(inst.installedAt) : null;
    const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
    const two = (n) => String(n).padStart(2, '0');
    const when = d && !Number.isNaN(d.getTime())
      ? `${two(d.getDate())} ${MON[d.getMonth()]} ${two(d.getHours())}:${two(d.getMinutes())}` : '';
    const same = Boolean(inst) && inst.modId === s.modId;
    const exact = same && inst.version === s.baseVersion;
    const who = !inst ? '' : same ? `v${inst.version}` : `${inst.modName || inst.modId} v${inst.version}`;
    const here = exact && inst.method === dlg._method;
    if (fu) {
      for (const b of $$('#dlgInstall .plan-route-option')) {
        let plate = b.querySelector('.fu-route-plate');
        if (!inst || inst.method !== b.dataset.route) { if (plate) plate.remove(); continue; }
        if (!plate) { plate = el('span', 'fu-route-plate'); b.append(plate); }
        const label = inst.label ? ` "${inst.label}"` : '';
        const selected = b.dataset.route === dlg._method;
        plate.replaceChildren(el('span', 'fu-lamp ' + (exact ? 'is-ok' : 'is-warn')), el('b', null, 'In the game'),
          el('span', null, exact ? `v${inst.version}${label}${when ? ' · ' + when : ''}`
            : `${who}${label}${when ? ' · ' + when : ''}${selected ? ` · writing v${s.baseVersion} replaces it` : ''}`));
      }
      if (here) dlg.dataset.here = '1'; else delete dlg.dataset.here;
      $('#btnInstallConfirm').textContent = here ? 'Write again' : 'Write files';
      fuI.here = here ? { version: inst.version, when, written: inst.written || [] } : null;
      fuInstallPaint();
      return;
    }
    for (const b of $$('#dlgInstall .plan-route-option')) {
      const id = b.dataset.route;
      let plate = b.querySelector('.ac-route-plate');
      if (!plate) { plate = el('span', 'ac-route-plate'); b.append(plate); }
      const mine = Boolean(inst) && inst.method === id;
      let head, text;
      if (mine && exact) { head = `● Installed · v${inst.version}`; text = when; }
      else if (mine) { head = `● ${who} installed`; text = `${when} · writing v${s.baseVersion} replaces it`; }
      else if (inst) { head = '○ Not installed'; text = `The ${words[inst.method] || inst.method} holds ${who}; writing this takes it out first`; }
      else { head = '○ Not installed'; text = 'Nothing is installed in the game'; }
      plate.classList.toggle('is-in', mine);
      plate.replaceChildren(el('b', null, head), el('span', null, text));
    }
    if (here) dlg.dataset.here = '1'; else delete dlg.dataset.here;
    const sub = dlg.querySelector('.ac-here-sub');
    if (sub) sub.textContent = here ? `v${inst.version}${when ? ' · ' + when : ''}` : '';
    $('#btnInstallConfirm').textContent = here ? 'Write again' : 'Write files';
    if (!dlg.dataset.atom) paintInstallFates(null);
  }

  /** What has happened to each file: this run's fates as the installer
   *  reports them ({path: state}), or with no run, "in place" for the files
   *  the installation in view wrote. */
  function paintInstallFates(files) {
    const dlg = $('#dlgInstall'), inst = installedNow();
    const WORD = { kept: 'Kept ✓', wrote: 'Wrote', failed: 'Failed', back: 'Put back', removed: 'Removed', here: 'In place' };
    for (const row of $$('#installPlan .plan-file')) {
      const f = row.querySelector('.ac-fate');
      if (!f) continue;
      const st = files ? files[row.dataset.path] || ''
        : dlg.dataset.here && inst && (inst.written || []).includes(row.dataset.path) ? 'here' : '';
      f.textContent = WORD[st] || '';
      f.dataset.fate = st;
    }
  }

  /** The run's state reaches the printer: started, landed or stopped. With
   *  no run on screen, the print stands locked if the plan in view is what
   *  the game holds. */
  function paceAtom() {
    const dlg = $('#dlgInstall');
    const p = dlg._printer;
    const state = dlg.dataset.atom || 'idle';
    if (p) {
      if (state === 'running' && p.phase !== 'running') p.start();
      else if (state === 'done') p.finish('done');
      else if (state === 'failed') p.finish('failed', $('#installRunError').textContent || 'The install stopped.');
      else if (state === 'idle') {
        if (dlg.dataset.here) { if (!p.locked) p.lock(); }
        else if (p.phase !== 'idle') p.reset();
      }
    }
    if (state === 'done' || state === 'idle') installSteps(state === 'done' ? 1 : 0, state === 'done');
    // Installed here, the meter shows full (acid.css, data-here).
    if (state === 'idle') paintInstallFates(null);
  }

  /** One report from the server: the steps, the meter, the files and the
   *  receipt -- every report logged since the last poll, where the server
   *  logs them, else the latest message. */
  function acidInstallReport(status, total) {
    const dlg = $('#dlgInstall');
    if (dlg.dataset.atom !== 'running') return;
    const frac = (Number(status.done) || 0) / total;
    installSteps(frac, false, Number(status.done) || 0);
    if (dlg._printer) {
      if (Array.isArray(status.events)) {
        for (const e of status.events) dlg._printer.event(e);
        dlg._printer.report(frac, '');
      } else {
        dlg._printer.report(frac, status.message || '');
        dlg._printer.fileStates(status.files);
      }
    }
    paintInstallFates(status.files || {});
  }

  /** Strike the steps through as the run gets past them. */
  function installSteps(frac, done, stage) {
    const dlg = $('#dlgInstall');
    const items = $$('#installPlan .ac-steps li');
    const n = items.length;
    // The stage each step starts at, where the adapter says (buildStepStages);
    // else the steps share the stages evenly.
    const stages = dlg._stepStages || [];
    let at = done ? n : Math.min(n - 1, Math.floor(frac * n));
    if (!done && stages.length === n && typeof stage === 'number') {
      at = 0;
      stages.forEach((st, i) => { if (stage >= st) at = i; });
    }
    const running = dlg.dataset.atom === 'running';
    items.forEach((li, i) => {
      li.classList.toggle('is-done', i < at);
      li.classList.toggle('is-now', running && i === at);
    });
    dlg.style.setProperty('--ac-p', String(done ? 1 : Math.max(0, Math.min(1, frac))));
  }

  /* ── the running game ───────────────────────────────────────── */

  /** Everything that acts on a live game rather than on the project.
   *
   * Plutonium's client and its dedicated server both own a real Windows
   * console that *reads input*, so the two dvars an install used to leave the
   * user typing can just be delivered. See codlab/games/iw5/gameconsole.py.
   *
   * The isolation fields sit behind an explicit unlock because they are the
   * only thing keeping a local server off the network: binding to 127.0.0.1 is
   * what makes it unreachable, and a firewall rule is not a substitute —
   * loopback traffic never reaches the firewall at all.
   */
  const SERVER_DEFAULTS = {
    mapName: 'mp_dome', port: 27019, hostname: 'weaponlab-local',
    maxClients: 18, netIp: '127.0.0.1', upnp: false,
  };

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  /** Make the installed mod live in a running game.
   *
   * A mod cannot be selected until the game reaches the main menu, so a launch
   * has to be *followed* rather than assumed finished. The probe is a read
   * (`get fs_game`), which is safe to repeat; the switch itself is sent once,
   * and only when the game is not already on that mod.
   */
  async function applyInstalled({ waitMs = 0, onStatus } = {}) {
    const deadline = Date.now() + waitMs;
    for (;;) {
      const r = await post('/game/apply', { game: S.game || 'iw5' });
      if (r.ready || Date.now() >= deadline) return r;
      if (onStatus) onStatus(r.reason);
      await sleep(4000);
    }
  }

  /** Say what actually happened, including the parts that did not work. */
  function reportApply(r) {
    if (!r.ready || !r.applied) {
      toast(r.reason || 'The mod could not be selected.', 'bad');
      return r;
    }
    if (r.refused && r.refused.length) {
      // Not a failure of ours: MW3 marks two of the three proficiency dvars
      // cheat protected, and refuses them on a normal client.
      toast(`Mod loaded. ${r.refused.length} setting(s) refused as cheat `
        + `protected: ${r.refused.join(', ')}`, 'bad');
    } else {
      toast('Mod loaded and settings applied', 'good');
    }
    return r;
  }

  /** Which Plutonium processes are up.
   *
   * Never throws: every caller is picking a button label or a branch, and a
   * failed enumeration should not be able to block an install.
   */
  async function runningGames() {
    try {
      return (await api('/game/instances')).instances || [];
    } catch (e) {
      console.error(e);
      return [];
    }
  }

  // One flag per line. The whole point of a command preview is that it can be
  // read before it runs, and a 20-token single line cannot be.
  /** The launch command, as something that can be pasted into PowerShell.
   *
   * One flag per line, because a 20-token single line cannot be read before it
   * runs — which is the whole point of showing it. Two details make it actually
   * runnable rather than merely legible: the call operator, because PowerShell
   * parses a leading quoted string as an expression and not a command
   * (`Unexpected token 'iw5mp'`), and a trailing backtick to continue each
   * line.
   */
  function formatCommand(cwd, exe, args) {
    const groups = [];
    for (const a of args) {
      if (/^[-+]/.test(a) || !groups.length) groups.push(a);
      else groups[groups.length - 1] += ' ' + a;
    }
    const lines = ['cd "' + cwd + '"', '& "' + exe + '" `'];
    groups.forEach((g, i) => {
      lines.push('  ' + g + (i < groups.length - 1 ? ' `' : ''));
    });
    return lines.join('\n');
  }

  function formRow(labelText, control, hint) {
    const row = el('div', 'form-row');
    const lab = el('label', '', labelText);
    if (control.id) lab.htmlFor = control.id;
    row.append(lab, control);
    if (hint) row.append(el('div', 'muted form-hint', hint));
    return row;
  }

  function input(id, value, attrs) {
    const n = el('input');
    n.id = id;
    n.value = value === null || value === undefined ? '' : String(value);
    Object.assign(n, attrs || {});
    return n;
  }

  /** How the installed mod reaches the game, in the words that route needs.
   *
   * The two delivery routes are not two flavours of the same thing, and the
   * old panel described both as "the mod", which made one of its buttons an
   * offer to do something harmful:
   *
   * - `mod_folder` puts a mod.ff in Plutonium's storage and the game loads it
   *   when `fs_game` points at it. Selecting it is a real, separate step.
   * - `core_patch` replaces the game's own common_mp.ff and patch_mp.ff. The engine loads them
   *   at startup whatever anyone does, so there is nothing to select -- and
   *   pointing `fs_game` at a mod folder as well would stack a second copy of
   *   the same weapon assets on top of it. `installed_apply_commands` already
   *   refuses to emit the fs_game line for this method; this stops the panel
   *   offering a button whose only remaining effect would be confusion.
   */
  /** Filter Plutonium instances to those matching `gameId` ('iw5' | 't4').
   *  An empty/unidentified title is treated conservatively as a potential match
   *  so a starting game is not silently ignored, while an identified MW3 window
   *  never blocks World at War (and vice versa). */
  function runningForGame(instances, gameId) {
    const want = (gameId === 't4') ? 't4' : 'iw5';
    return (instances || []).filter((inst) => {
      const g = String((inst && inst.game) || '').toLowerCase();
      if (!g) return true;
      return want === 't4' ? g.startsWith('t4') : g.startsWith('iw5');
    });
  }

  function delivery(method, hasCommands, gameId) {
    if (gameId === 't4') {
      return {
        method: method || '',
        label: 'World at War mod folder',
        how: 'Loads directly at startup via +set fs_game; restart World at War after reinstalling.',
        applyTitle: '',
        applyWhat: '',
        launchLabel: 'Launch World at War (LAN)',
        launchNote: 'Starts World at War directly with the installed mod folder via +set fs_game.',
        separateLaunch: false,
      };
    }
    if (method === 'core_patch') {
      return {
        method,
        label: 'rebuilt core patch',
        how: 'MW3 loads it at startup; there is no separate mod to select.',
        // The apply step still exists, but it is not "load the mod" -- all that
        // is left in the command list is the proficiency settings.
        applyTitle: hasCommands ? 'Push the proficiency settings' : '',
        applyWhat: hasCommands
          ? 'The patch is already loaded. Send its weaponlab.cfg settings to the running game.'
          : '',
        launchLabel: 'Launch MW3',
        launchNote: 'The patch is part of the game now, so a plain launch loads it.',
        separateLaunch: false,
      };
    }
    return {
      method: method || '',
      label: 'Plutonium mod folder',
      how: 'Loads through fs_game at the main menu, then applies its settings.',
      applyTitle: 'Load the mod now',
      applyWhat: 'Loads the installed mod into a game you started yourself and confirms fs_game.',
      launchLabel: 'Launch and load the mod',
      launchNote: '',
      separateLaunch: true,
    };
  }

  /** Where the player name on the command line came from.
   *
   * Plutonium stores no name of its own in game configs -- the launcher passes
   * it as `+name` / `-name` on launch -- so Weapon Lab uses a name typed here,
   * learned from a running game's console, or persisted by Bot Warfare Reborn.
   */
  function nameHint(p) {
    if (p.nameSource === 'typed') {
      return 'Saved in Weapon Lab. Clear the box to use the detected name'
        + (p.launcherName ? ` (${p.launcherName}).` : '.');
    }
    if (p.nameSource === 'bwr') {
      return 'Auto-detected from Bot Warfare Reborn. Type here to use a different name.';
    }
    if (p.nameSource === 'launcher') {
      return 'Learned from your running game. Type here to use a different name.';
    }
    return 'No player name set yet — without one, LAN launches start as "Unknown Soldier". '
      + 'Type your Plutonium name here.';
  }

  async function renderGamePanel() {
    const host = $('#gameBody');
    host.innerHTML = '';

    // Single clean pane: Launch MW3 (LAN) + Running Game controls.
    const pane = el('div', 'dlg-pane');
    const body = el('div', 'dlg-body');
    body.append(pane);
    host.append(body);

    // -- what is installed, and how it gets into the game -----------------
    const stateBox = el('div', 'game-state');
    pane.append(stateBox);

    const activeGame = () => S.game || 'iw5';
    const gameLabel = () => (activeGame() === 't4' ? 'World at War' : 'MW3');

    // -- start the game ---------------------------------------------------
    const launchBox = el('div', 'game-section');
    launchBox.append(el('h3', '', `Launch ${gameLabel()} (LAN)`));
    launchBox.append(el('p', 'muted',
      activeGame() === 't4'
        ? 'Starts Plutonium World at War in LAN mode with your installed mod folder (+set fs_game) and +set modStats 0.'
        : 'Starts Plutonium MW3 in LAN mode. With Bot Warfare Reborn installed, Private Match START GAME launches the local bot server automatically.'));

    const fName = input('gameName', '');
    fName.placeholder = 'no name set';
    const nameRow = formRow('Name', fName, '');
    launchBox.append(nameRow);

    const fArgs = input('gameArgs', (S.config && S.config.launchArgs) || '');
    fArgs.placeholder = '+set g_console_log_count 20';
    launchBox.append(formRow('Extra arguments', fArgs,
      activeGame() === 't4'
        ? 'Added to every launch. You can use +set for engine dvars; World at War loads +set fs_game directly on launch.'
        : 'Added to every launch. You can use +set for engine dvars, but fs_game must '
          + 'be selected after MW3 reaches the main menu.'));

    const cmdWrap = el('details', 'game-cmd');
    cmdWrap.append(el('summary', '', 'The exact command that runs'));
    const launchPreview = el('pre', 'console-tail');
    cmdWrap.append(launchPreview);
    launchBox.append(cmdWrap);

    const modCmdWrap = el('details', 'game-cmd');
    modCmdWrap.append(el('summary', '', 'Sent to the console at the main menu'));
    const modCommands = el('pre', 'console-tail');
    modCmdWrap.append(modCommands);
    modCmdWrap.append(el('div', 'muted form-hint',
      'Weapon Lab sends each weaponlab.cfg setting separately. This avoids the '
      + 'mod-folder exec bug and shows any command the game refuses.'));
    launchBox.append(modCmdWrap);

    const launchActions = el('div', 'game-actions');
    const launchBtn = el('button', 'btn btn-accent', `Launch ${gameLabel()} (LAN)`);
    launchBtn.type = 'button';
    const modBtn = el('button', 'btn btn-accent', `Launch ${gameLabel()} (LAN) and load mod`);
    modBtn.type = 'button';
    launchActions.append(launchBtn, modBtn);
    launchBox.append(launchActions);
    const launchStatus = el('div', 'muted game-status-line');
    launchStatus.hidden = true;
    launchBox.append(launchStatus);
    pane.append(launchBox);

    // -- a game that is already up ----------------------------------------
    const runBox = el('div', 'game-section');
    const runHead = el('h3', '', 'Already running');
    const refreshBtn = el('button', 'btn btn-ghost btn-sm', 'refresh');
    refreshBtn.type = 'button';
    runHead.append(' ', refreshBtn);
    runBox.append(runHead);
    const runList = el('div', 'game-instances');
    runBox.append(runList);

    const applyWhat = el('p', 'muted');
    const applyBtn = el('button', 'btn btn-accent', 'Load the mod now');
    applyBtn.type = 'button';
    applyBtn.disabled = true;
    const applyOut = el('pre', 'console-tail');
    applyOut.hidden = true;
    const applyBox = el('div', 'game-subsection');
    const applyTitle = el('h4', '', 'Load the mod now');
    applyBox.append(applyTitle, applyWhat, applyBtn, applyOut);
    runBox.append(applyBox);
    const nothingToApply = el('p', 'muted game-nothing');
    nothingToApply.hidden = true;
    runBox.append(nothingToApply);
    pane.append(runBox);

    // -- state that the two halves share ----------------------------------
    let instances = [];
    let d = delivery('', false, activeGame());

    const drawInstances = () => {
      runList.innerHTML = '';
      if (!instances.length) {
        runList.append(el('div', 'muted',
          activeGame() === 't4'
            ? 'World at War is not running.'
            : 'MW3 is not running. Start the game to use its console.'));
        return;
      }
      for (const i of instances) {
        const row = el('div', 'game-instance');
        row.append(el('span', 'pill', i.kind));
        row.append(el('span', '', `${i.game || 'game'} · pid ${i.pid}`));
        if (i.name) row.append(el('span', 'muted', i.name));
        if (i.port) row.append(el('span', 'muted', `port ${i.port}`));
        if (i.netIp) row.append(el('span', 'muted', i.netIp));
        if (i.fsGame) row.append(el('span', 'muted', i.fsGame));
        runList.append(row);
      }
    };

    /** Redraw everything the install method and the running set decide. */
    const paintState = () => {
      const g = S.games.find((x) => x.id === S.game);
      const inst = g && g.installed;
      stateBox.innerHTML = '';
      stateBox.append(el('span', 'game-state-dot ' + (inst ? 'ok' : 'no')));
      const text = el('div', 'game-state-text');
      if (inst) {
        text.append(el('strong', '', installedName(inst)));
        text.append(el('span', 'muted', `${d.label} — ${d.how}`));
      } else {
        text.append(el('strong', '', 'Nothing installed yet'));
        text.append(el('span', 'muted',
          'Install the open mod first. Until then, these buttons start the stock game.'));
      }
      stateBox.append(text);

      // Launching with the mod only means something when there is one to load
      // *and* loading it is a separate act. A core patch is already in the game
      // before the first frame, so a second button would be the same button.
      modBtn.hidden = !d.separateLaunch;
      modBtn.textContent = d.launchLabel;
      modBtn.disabled = !inst;
      modBtn.title = inst ? '' : 'Nothing is installed, so there is no mod to select.';
      const curGameLabel = gameLabel();
      modCmdWrap.hidden = !d.separateLaunch || !inst;
      launchBtn.classList.toggle('btn-accent', !d.separateLaunch || !inst);
      launchBtn.textContent = `Launch ${curGameLabel} (LAN)`;

      // The same distinction on the running-game half. With a core patch the
      // only thing left to send is the proficiency settings, so it says that
      // instead of offering to load a mod that is already loaded.
      const canApply = Boolean(inst) && Boolean(d.applyTitle);
      applyBox.hidden = !canApply;
      if (canApply) {
        applyTitle.textContent = d.applyTitle;
        applyWhat.textContent = d.applyWhat;
        applyBtn.textContent = d.applyTitle;
      }
      const matchingInstances = runningForGame(instances, activeGame());
      applyBtn.disabled = !canApply || !matchingInstances.length;
      // A core patch that also changed no dvar-backed proficiency leaves
      // genuinely nothing to send to a running game. That is a good state, but
      // an empty space does not say so -- and "the button I expected is
      // missing" is indistinguishable from a broken panel.
      nothingToApply.hidden = !(inst && !canApply);
      if (inst && !canApply) {
        nothingToApply.textContent =
          activeGame() === 't4'
            ? 'World at War loads its mod at startup via +set fs_game — no console hot-apply needed. Restart World at War if it is already running.'
            : d.method === 'core_patch'
              ? 'Nothing to send. MW3 loads the patch at startup, and this install has no console settings.'
              : 'Nothing to send to a running game for this install.';
      }
      if (!d.separateLaunch && inst) {
        launchBox.querySelector('p.muted').textContent =
          activeGame() === 't4'
            ? d.launchNote
            : 'Starts MW3 without the Plutonium launcher. ' + d.launchNote;
      }
    };

    const refreshInstances = async () => {
      instances = (await api('/game/instances')).instances || [];
      drawInstances();
      paintState();
    };
    refreshBtn.onclick = guard(refreshInstances);

    const readLaunch = () => ({ game: activeGame(), name: fName.value.trim(), args: fArgs.value.trim() });
    // Only the *first* preview fills the name box. Doing it on every refresh
    // would fight the user for the caret while they typed.
    let nameSeeded = false;
    const refreshLaunchPreview = async () => {
      try {
        const p = await post('/game/client/preview',
          nameSeeded ? readLaunch() : { game: activeGame(), args: fArgs.value.trim() });
        if (!nameSeeded) {
          fName.value = (S.config && S.config.effectiveName) || p.launcherName || '';
          nameSeeded = true;
        }
        launchPreview.textContent = formatCommand(p.cwd, p.exe, p.args);
        const apply = p.applyCommands || [];
        modCommands.textContent = apply.join(String.fromCharCode(10));
        d = delivery(p.installedMethod, apply.length > 0, activeGame());
        const hint = nameRow.querySelector('.form-hint');
        if (hint) hint.textContent = nameHint(p);
        else nameRow.append(el('div', 'muted form-hint', nameHint(p)));
        paintState();
      } catch (e) {
        launchPreview.textContent = e.message;
      }
    };
    for (const f of [fName, fArgs]) {
      f.oninput = debounce(() => { refreshLaunchPreview(); }, 350);
    }

    /** Start the game. Exactly the command in the preview, and nothing else. */
    launchBtn.onclick = guard(async () => {
      launchBtn.disabled = true;
      try {
        const r = await post('/game/client', readLaunch());
        api('/games').then((info) => { if (info && info.config) S.config = info.config; }).catch(() => {});
        const g = S.games.find((x) => x.id === activeGame());
        const hasInst = Boolean(g && g.installed);
        const plutoNote = r.plutoniumPatch?.reapplied ? ' · re-applied AK-74u / Intervention patch' : '';
        toast((activeGame() === 't4'
          ? (hasInst
              ? `${gameLabel()} starting (pid ${r.pid}) with mod folder loaded`
              : `${gameLabel()} starting (pid ${r.pid}), stock with no mod installed`)
          : d.separateLaunch
            ? `${gameLabel()} starting (pid ${r.pid}), stock with no mod selected`
            : `${gameLabel()} starting (pid ${r.pid}) with the rebuilt patch`) + plutoNote, 'good');
        if (r.plutoniumPatch?.state === 'updated_upstream') {
          toast(r.plutoniumPatch.detail, 'bad');
        }
        setTimeout(() => {
          if ($('#dlgGame') && $('#dlgGame').open) refreshInstances().catch(() => {});
        }, 6000);
      } finally {
        launchBtn.disabled = false;
      }
    });

    /** The same launch, then the mod, once the game will accept it. */
    modBtn.onclick = guard(async () => {
      modBtn.disabled = true;
      launchStatus.hidden = false;
      launchStatus.textContent = `Starting ${gameLabel()}…`;
      try {
        const r = await post('/game/client', readLaunch());
        api('/games').then((info) => { if (info && info.config) S.config = info.config; }).catch(() => {});
        toast(`${gameLabel()} starting (pid ${r.pid})`, 'good');
        await refreshInstances();
        // The mod can only be selected once the game reaches the main menu, so
        // wait it out rather than reporting a success nobody verified.
        launchStatus.textContent = 'Waiting for the main menu…';
        const applied = await applyInstalled({
          waitMs: 180000,
          onStatus: () => { launchStatus.textContent = 'Waiting for the main menu…'; },
        });
        reportApply(applied);
        launchStatus.textContent = applied.applied
          ? `Mod loaded: ${applied.modFolder}`
          : (applied.reason || 'The mod was not selected.');
        await refreshInstances();
      } catch (e) {
        launchStatus.textContent = e.message;
        throw e;
      } finally {
        modBtn.disabled = false;
      }
    });

    applyBtn.onclick = guard(async () => {
      applyBtn.disabled = true;
      try {
        const r = reportApply(await applyInstalled());
        applyOut.hidden = false;
        applyOut.textContent = (r.tail || []).join('\n');
      } finally {
        applyBtn.disabled = false;
      }
    });

    await refreshLaunchPreview();
    await refreshInstances();
    dressGame(host);
  }

  /** Stop the dialog resizing when the tab changes.
   *
   * The two panes hold very different amounts, and a dialog that grows or
   * shrinks under the pointer reads as the window doing something rather than
   * the content changing. Measuring beats picking a number: a guessed height
   * either pads the short pane out with dead space or is still too short for
   * the long one, and both of those are the same bug in different directions.
   *
   * Called after the content has settled, because everything in here is filled
   * in by three awaited fetches -- measuring earlier measures an empty box.
   */
  function lockToTallestPane(body, panes, showTab, current) {
    let tallest = 0;
    for (const pane of Object.values(panes)) {
      const wasHidden = pane.hidden;
      pane.hidden = false;
      // getBoundingClientRect, not scrollHeight: heights here are fractional
      // and scrollHeight rounds, which left the taller pane one pixel above the
      // floor it had just set -- so the dialog still moved, by 1px, which is
      // exactly as visible as any other jump and harder to explain.
      tallest = Math.max(tallest, pane.getBoundingClientRect().height);
      pane.hidden = wasHidden;
    }
    if (!tallest) return;
    tallest = Math.ceil(tallest);
    // The CSS keeps the ceiling; this only stops it shrinking below the taller
    // pane, so a small window still scrolls instead of overflowing the screen.
    body.style.minHeight = Math.min(tallest, Math.round(window.innerHeight * 0.66)) + 'px';
    showTab(current);
  }

  /** What "start from the stock game values" will actually read.
   *
   * Worth saying out loud, because the honest answer changes: a core-patch
   * install replaces both MP zones, so the files sitting in the game folder
   * are this app's last output. Weapon Lab reads the hash-verified
   * backup instead -- without which a new mod would be founded on the previous
   * mod and call it stock. The mechanism is old; showing it is not.
   */
  function renderStockNote() {
    const note = $('#newModStockNote');
    const from = $('#newModFromStock');
    if (!note) return;
    const gameId = $('#newModGame').value || S.game;
    const g = S.games.find((x) => x.id === gameId);
    const src = g && g.stockSource;
    if (!from.checked || !src) { note.hidden = true; return; }
    note.hidden = false;
    note.className = 'stock-note' + (src.ok ? '' : ' is-bad');
    note.textContent = '';
    if (src.externalCorePatch && src.externalWarning) {
      note.append(el('span', 'stock-note-dot warn'));
      note.append(document.createTextNode(src.externalWarning));
      return;
    }
    if (!src.ok) {
      note.textContent = 'Stock values cannot be read: ' + src.detail;
      return;
    }
    if (src.externalWarning) {
      note.append(el('span', 'stock-note-dot warn'));
      note.append(document.createTextNode(src.externalWarning));
      return;
    }
    note.append(el('span', 'stock-note-dot ' + (src.fromBackup ? 'warn' : 'ok')));
    note.append(document.createTextNode(src.fromBackup
      ? 'A core patch is installed, so both MP zone files are Weapon Lab’s. '
        + 'Stock is read from the backups taken before that install, '
        + 'not from the patched game.'
      : 'Read from the game’s own files.'));
  }

  /* ── managing mods ──────────────────────────────────────────── */

  /** Everything you can do to a mod as a whole, in one place.
   *
   * None of this belongs in the top bar: renaming, importing and deleting are
   * answers to "which mods do I have", not to "what am I editing". They were
   * also the three things the app could do from a Python prompt and not from
   * its own UI, which is the gap this closes.
   */
  function formatBytesShort(n) {
    if (!Number.isFinite(n) || n < 0) return '';
    if (n >= 1024 * 1024) return (n / (1024 * 1024)).toFixed(2) + ' MB';
    if (n >= 1024) return (n / 1024).toFixed(1) + ' KB';
    return n + ' B';
  }

  function formatMtimeShort(epochSec) {
    if (!Number.isFinite(epochSec) || epochSec <= 0) return '';
    const d = new Date(epochSec * 1000);
    if (Number.isNaN(d.getTime())) return '';
    return d.toLocaleDateString();
  }

  /** Render built fastfiles found in Plutonium storage/<game>/mods/<name>/mod.ff
   *  with a 1-click Import button wired into the existing fastfile import flow. */
  function renderDetectedMods(container, dlg) {
    if (!container) return;
    const g = (S.games || []).find((x) => x.id === S.game);
    const list = (g && g.detectedMods) || [];
    container.replaceChildren();
    if (!list.length) {
      container.hidden = true;
      return;
    }
    container.hidden = false;
    const head = el('div', 'detected-mods-head');
    head.append(el('strong', '', 'Detected in Plutonium mods/'));
    head.append(el('span', 'muted', `${list.length} fastfile${list.length === 1 ? '' : 's'} found`));
    container.append(head);

    const rows = el('div', 'detected-mods-list');
    for (const m of list) {
      const row = el('div', 'detected-mod-row');
      const info = el('div', 'detected-mod-info');
      info.append(el('strong', '', m.name));
      const metaBits = [formatBytesShort(m.size), formatMtimeShort(m.mtime)].filter(Boolean);
      if (metaBits.length) info.append(el('span', 'detected-mod-meta', metaBits.join(' · ')));
      const pEl = el('code', 'path', m.path);
      pEl.title = m.path;
      info.append(pEl);
      row.append(info);

      const btn = el('button', 'btn btn-sm btn-primary', 'Import');
      btn.type = 'button';
      btn.title = 'Import this fastfile into this workspace as a new mod';
      btn.onclick = guard(async () => {
        if (!(await okToLeaveUnsaved('the imported mod'))) return;
        btn.disabled = true;
        btn.textContent = 'Importing…';
        try {
          const r = await post('/mods/import', {
            source: m.path,
            name: m.name,
            game: S.game,
          });
          if (dlg && dlg.open) dlg.close();
          toast(`Imported ${r.mod.name}. ${r.note}`, 'good');
          for (const p of r.problems || []) toast(p, 'bad');
          await refreshMods();
          await renderMods();
          await openMod(r.mod.id, { confirmed: true });
        } finally {
          btn.textContent = 'Import';
          btn.disabled = false;
        }
      });
      row.append(btn);
      rows.append(row);
    }
    container.append(rows);
  }

  async function renderMods() {
    const host = $('#modsList');
    host.innerHTML = '';
    $('#modsWhere').textContent =
      'Kept in ' + (S.config ? S.config.workspace : 'the workspace') + '\\mods';

    const info = await api('/games');
    S.games = info.games; S.config = info.config;
    renderDetectedMods($('#modsDetected'), $('#dlgMods'));

    const r = await api('/mods?game=' + encodeURIComponent(S.game));
    const mods = r.mods || [];
    if (!mods.length) {
      host.append(el('p', 'muted',
        'No mods yet. Create one from the stock game, or import an existing mod.'));
      return;
    }
    for (const m of mods) host.append(modRow(m));
  }

  function modRow(m) {
    const row = el('div', 'mod-row' + (m.isOpen ? ' is-open' : ''));
    // The mod's id on the row. The name lives in an input's *value property*,
    // which is neither text content nor an attribute, so without this there is
    // no way to address one row -- by hand in the console, or from a test.
    row.dataset.mod = m.id;

    const head = el('div', 'mod-row-head');
    const name = el('input', 'mod-name');
    name.value = m.name;
    name.setAttribute('aria-label', 'Mod name');
    head.append(name);
    const tags = el('span', 'mod-tags');
    if (m.isOpen) tags.append(el('span', 'pill pill-open', 'open'));
    if (m.installedVersion !== null && m.installedVersion !== undefined) {
      tags.append(el('span', 'pill pill-installed', `installed v${m.installedVersion}`));
    }
    head.append(tags);
    row.append(head);

    const meta = el('div', 'mod-meta');
    const n = (m.versions || []).length;
    const newest = n ? m.versions[n - 1] : null;
    meta.append(el('span', '', `${n} version${n === 1 ? '' : 's'}`));
    if (newest) meta.append(el('span', '', `newest v${newest.number} · ${newest.label}`));
    const folder = el('code', 'path', m.folder || '');
    folder.title = m.folder || '';
    meta.append(folder);
    row.append(meta);

    const acts = el('div', 'mod-actions');

    // Rename. Enabled only once the text differs, so the button never looks
    // like it did nothing.
    const save = el('button', 'btn btn-sm', 'Rename');
    save.type = 'button';
    save.disabled = true;
    name.oninput = () => { save.disabled = name.value.trim() === m.name || !name.value.trim(); };
    name.onkeydown = (e) => { if (e.key === 'Enter' && !save.disabled) { e.preventDefault(); save.click(); } };
    save.onclick = guard(async () => {
      save.disabled = true;
      await patch('/mods/' + encodeURIComponent(m.id), { name: name.value.trim() });
      toast('Renamed to ' + name.value.trim(), 'good');
      await renderMods();
      await refreshMods();
      // The top bar and the Bots view both print the open mod's name.
      if (m.isOpen) await refreshSession();
    });
    acts.append(save);

    const show = el('button', 'btn btn-ghost btn-sm', 'Show files');
    show.type = 'button';
    show.title = 'Open this mod’s folder. Zip it to send the mod to somebody.';
    show.onclick = guard(() => reveal(m.folder));
    acts.append(show);

    const open = el('button', 'btn btn-ghost btn-sm', 'Open');
    open.type = 'button';
    open.disabled = !!m.isOpen;
    open.onclick = guard(async () => {
      if (!(await openMod(m.id))) return;
      $('#dlgMods').close();
      toast('Opened ' + m.name, 'good');
    });
    acts.append(open);

    const drop = el('button', 'btn btn-ghost btn-sm btn-danger-ghost', 'Delete');
    drop.type = 'button';
    // The store refuses this outright, but a button that explains itself before
    // it is pressed beats an error after.
    if (m.installedVersion !== null && m.installedVersion !== undefined) {
      drop.disabled = true;
      drop.title = 'Uninstall this mod in Settings before deleting it from the workspace.';
    } else {
      drop.onclick = () => confirmDeleteMod(m);
    }
    acts.append(drop);

    row.append(acts);
    return row;
  }

  /** The delete confirmation: the mod's name, what goes, and a checkbox.
   *
   * Two steps because there is no undo and the thing being destroyed is a
   * history somebody built over weeks. The checkbox re-states what is lost
   * rather than saying "are you sure", which is a question nobody reads.
   */
  function confirmDeleteMod(m) {
    const dlg = $('#dlgDeleteMod');
    const body = $('#deleteModBody');
    const tick = $('#deleteModConfirm');
    const go = $('#btnDeleteModGo');
    const n = (m.versions || []).length;

    body.innerHTML = '';
    const p = el('p');
    p.append(document.createTextNode('Delete '));
    p.append(el('b', '', m.name));
    p.append(document.createTextNode(
      ` and all ${n} saved version${n === 1 ? '' : 's'}? This cannot be undone.`));
    body.append(p);
    if (m.folder) {
      const where = el('p', 'muted');
      where.append(document.createTextNode('This removes '));
      where.append(el('code', 'path', m.folder));
      body.append(where);
    }
    if (m.isOpen) {
      body.append(el('div', 'notice notice-warn',
        'This mod is open. Deleting it closes the session, and any unsaved '
        + 'edits go with it.'));
    }
    $('#deleteModConfirmLabel').textContent =
      `Yes, delete ${m.name} and its ${n} version${n === 1 ? '' : 's'}`;

    tick.checked = false;
    go.disabled = true;
    tick.onchange = () => { go.disabled = !tick.checked; };
    // Field Unit: the tick goes behind a guarded switch. The static label
    // keeps the checkbox (classic still uses it) and is only hidden.
    const label = tick.closest('label');
    dlg.querySelectorAll('.fu-guard').forEach((g) => g.remove());
    label.classList.toggle('is-guarded', isFieldUnit());
    if (isFieldUnit()) {
      label.after(guardSwitch(tick, $('#deleteModConfirmLabel').textContent, 'Arm before deleting'));
    }
    go.onclick = guard(async () => {
      go.disabled = true;
      const r = await del('/mods/' + encodeURIComponent(m.id));
      dlg.close();
      toast(`Deleted ${r.name}`, 'good');
      await renderMods();
      await refreshMods();
      await refreshSession();
    });
    dlg.showModal();
  }

  /* ── importing a mod from outside ───────────────────────────── */

  /** Bring in a mod somebody else made.
   *
   * Two steps on purpose: inspect first, import second. The inspection says
   * what the file turned out to be -- which mod, for which game, how many
   * versions, and what could not be read -- so a wrong file or a mod for a
   * game this release does not support is refused while it is still a sentence
   * on screen rather than half an entry in the workspace.
   *
   * Two ways in, and they meet at a path. A picked or dropped file is uploaded
   * and staged, because the browser hands over bytes and never says where they
   * came from. A typed folder path is already a path. Either way the server
   * then inspects and imports from a path, so there is one importer, not two.
   */
  function openImportDialog() {
    const dlg = $('#dlgImportMod');
    const src = $('#importSource');
    const file = $('#importFile');
    const drop = $('#importDrop');
    const found = $('#importFound');
    const nameField = $('#importNameField');
    const go = $('#btnImportGo');
    // The path the server will import from: a staged upload, or a typed
    // folder. Never both; whichever was chosen last wins.
    let source = '';
    let current = null;

    const reset = () => {
      source = '';
      current = null;
      found.hidden = true;
      found.replaceChildren();
      nameField.hidden = true;
      $('#importName').value = '';
      go.disabled = true;
    };

    $('#importHint').textContent =
      'Only for an unzipped mod folder. Zipping it and choosing the .zip above '
      + 'does the same thing.';
    src.value = '';
    file.value = '';
    drop.classList.remove('is-over');
    const picked = drop.querySelector('.import-picked');
    if (picked) picked.remove();
    reset();

    let inspectSeq = 0;
    const inspect = async (label) => {
      const seq = ++inspectSeq;
      found.hidden = false;
      found.replaceChildren(el('div', 'muted', 'Reading ' + label + '…'));
      go.disabled = true;
      nameField.hidden = true;
      try {
        const r = await post('/mods/import/inspect', { source });
        if (seq !== inspectSeq) return;
        current = r;
        found.replaceChildren();
        found.append(el('div', 'import-kind',
          r.kind === 'fastfile' ? 'Built fastfile' : 'Weapon Lab mod'));
        found.append(el('div', 'import-name', r.name || '(unnamed)'));
        found.append(el('p', 'muted', r.detail || ''));
        for (const p of r.problems || []) {
          found.append(el('div', 'notice notice-warn', p));
        }
        if (r.kind === 'fastfile') {
          found.append(el('div', 'notice notice-info',
            'A fastfile has no edit history. Weapon Lab compares its weapons with '
            + 'the stock game and imports the differences it can identify. Attachment '
            + 'changes are skipped because the file does not say which weapon made them.'));
        }
        go.disabled = !r.importable;
        nameField.hidden = !r.importable;
        if (r.importable) $('#importName').value = r.name || '';
      } catch (e) {
        if (seq !== inspectSeq) return;
        current = null;
        found.replaceChildren(el('div', 'notice notice-warn', e.message));
      }
    };

    /** Upload a picked or dropped file, then inspect where it landed. */
    const takeFile = guard(async (f) => {
      if (!f) return;
      reset();
      src.value = '';
      let tag = drop.querySelector('.import-picked');
      if (!tag) {
        tag = el('span', 'import-picked');
        drop.insertBefore(tag, drop.querySelector('.form-hint'));
      }
      tag.textContent = f.name;
      found.hidden = false;
      found.replaceChildren(el('div', 'muted',
        `Loading ${f.name} (${(f.size / 1024 / 1024).toFixed(1)} MB)…`));
      const form = new FormData();
      form.append('file', f, f.name);
      // Not through api(): that sets a JSON content type, and a multipart body
      // needs the browser to write its own, boundary included.
      const res = await fetch('/api/mods/import/upload', { method: 'POST', body: form });
      let body;
      try { body = await res.json(); } catch (e) { body = { error: res.statusText }; }
      if (!res.ok || body.error || body.detail) {
        found.replaceChildren(el('div', 'notice notice-warn',
          body.error || body.detail || ('Upload failed: HTTP ' + res.status)));
        return;
      }
      source = body.path;
      await inspect(f.name);
    });

    $('#btnImportPick').onclick = () => file.click();
    file.onchange = () => takeFile(file.files && file.files[0]);

    // Drag and drop onto the box. dragover has to be cancelled or the browser
    // treats the drop as "open this file", which navigates away from the app.
    drop.ondragover = (e) => { e.preventDefault(); drop.classList.add('is-over'); };
    drop.ondragleave = () => drop.classList.remove('is-over');
    drop.ondrop = (e) => {
      e.preventDefault();
      drop.classList.remove('is-over');
      const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
      if (!f) return;
      if (!/\.(zip|ff|json)$/i.test(f.name)) {
        reset();
        found.hidden = false;
        found.replaceChildren(el('div', 'notice notice-warn',
          `${f.name} is not something Weapon Lab can import. Use a .zip, a .json `
          + 'or a mod.ff. A folder has to be zipped, or typed in below.'));
        return;
      }
      takeFile(f);
    };

    // The typed folder path, for the one case a picker cannot reach.
    src.oninput = debounce(() => {
      const path = src.value.trim();
      reset();
      const tag = drop.querySelector('.import-picked');
      if (tag) tag.remove();
      if (!path) return;
      source = path;
      inspect(path);
    }, 400);

    go.onclick = guard(async () => {
      if (!current || !source) return;
      // The import opens what it made, so ask first: a no after it would leave
      // a copy in the list that nobody asked to keep.
      if (!(await okToLeaveUnsaved('the imported mod'))) return;
      go.disabled = true;
      go.textContent = 'Importing…';
      try {
        const r = await post('/mods/import', {
          source, name: $('#importName').value.trim() || null,
        });
        dlg.close();
        toast(`Imported ${r.mod.name}. ${r.note}`, 'good');
        for (const p of r.problems || []) toast(p, 'bad');
        await refreshMods();
        await renderMods();
        // Open it: the reason to import a mod is to look at it.
        await openMod(r.mod.id, { confirmed: true });
      } finally {
        go.textContent = 'Import';
        go.disabled = false;
      }
    });
    dlg.showModal();
    renderDetectedMods($('#importDetected'), dlg);
    api('/games').then((info) => {
      S.games = info.games; S.config = info.config;
      if (dlg.open) renderDetectedMods($('#importDetected'), dlg);
    }).catch(() => {});
    $('#btnImportPick').focus();
  }

  /* ── Acid: Settings and Game, as the canvas's dialogs board ────────
     ("Settings and Game dialogs, at 2560 x 1440"). A paper sheet under a
     night band: a kicker and a side, the title in Anton, a note on the
     right; the matter in numbered sections under 2 px rules, paths on
     underlines, yes/no as NO | YES switches, the look as swatch cards, the
     installed patch in a night block beside the hazard button. The two
     builders make what they always made; these rearrange it in this look,
     and what they add hides itself in another (acid.css), so a look changed
     with the dialog open leaves nothing stray. */
  const LOOK_CHIPS = {
    classic: ['#0E1116', '#151A21', '#F0A04B', '#DFE6EF'],
    fieldunit: ['#DADBD6', '#2B2D2A', '#9FE22E', '#121312'],
    acid: ['#0B0B0C', '#C6FF2E', '#FF3B1F', '#ECEAE3'],
  };

  /** The night band across a dialog's top, replacing the last one. */
  function acidBand(dlg, tag, side, title, note, code) {
    dlg.querySelectorAll(':scope > .ac-band').forEach((n) => n.remove());
    if (!isAcid()) return null;
    // Print only: the dialog's own heading still names it (hidden here).
    const band = el('header', 'ac-band');
    const k = el('div', 'ac-band-kicker');
    k.append(el('span', 'ac-band-tag', tag), el('span', 'ac-band-side', side));
    const n = el('div', 'ac-band-note');
    note.forEach((line, i) => { if (i) n.append(el('br')); n.append(typeof line === 'string' ? document.createTextNode(line) : line); });
    const t = el('span', 'ac-band-title', title);
    band.append(k, t, el('span', 'ac-band-gap'), n);
    if (code) band.append(el('span', 'ac-band-code'));
    for (const x of band.children) x.setAttribute('aria-hidden', 'true');
    const closeBtn = el('button', 'ac-band-close', '×');
    closeBtn.type = 'button';
    closeBtn.setAttribute('aria-label', 'Close');
    closeBtn.title = 'Close (Esc)';
    closeBtn.onclick = () => dlg.close();
    band.append(closeBtn);
    dlg.prepend(band);
    return band;
  }

  /** A numbered section head: "[02]", its title, a note at the right. */
  function acidSec(n, title, note) {
    const h = el('div', 'ac-sec');
    h.append(el('span', 'ac-sec-n', '[' + String(n).padStart(2, '0') + ']'), el('span', 'ac-sec-title', title));
    if (note) h.append(el('span', 'ac-sec-note', note));
    return h;
  }

  function dressSettings(host) {
    const dlg = $('#dlgSettings');
    const esc = el('span');
    esc.append(el('b', null, 'Esc'), document.createTextNode(' to close'));
    if (!acidBand(dlg, '[ Set ]', 'Side C', 'Settings', ['Weapon Lab · v' + ((S.session || {}).baseVersion || '-'), esc], true)) return;
    let n = 0;
    for (const box of Array.from(host.children)) {
      const h3 = box.firstElementChild;
      if (!h3 || h3.tagName !== 'H3') continue;
      // A game: its title stays (the other looks show it), numbered around it.
      const head = acidSec(++n, '', 'Where the Lab reads and writes');
      head.classList.add('ac-sec-game');
      head.querySelector('.ac-sec-title').replaceWith(h3);
      box.prepend(head);
      const inst = box.querySelector('.settings-installed');
      if (inst) {
        inst.before(acidSec(++n, 'In the game now'));
        // "● INSTALLED · as a rebuilt core patch", the name, the version lit.
        const what = inst.querySelector('.settings-installed-what');
        const how = what && what.querySelector('span.muted');
        if (how && !what.querySelector('.ac-inst-kick')) {
          const kick = el('span', 'ac-inst-kick');
          kick.append(el('span', 'ac-inst-dot'), el('span', 'ac-inst-on', 'Installed'), el('span', null, how.textContent.replace(/^installed /, '· ')));
          how.replaceWith(kick);
          const name = what.querySelector('strong');
          const m = name && /^(.*?)\s+(v\d+.*)$/.exec(name.textContent);
          if (m) name.replaceChildren(el('span', 'ac-inst-name', m[1]), el('span', 'ac-inst-ver', m[2]));
        }
        const un = inst.querySelector('.btn-danger');
        if (un && !un.querySelector('.ac-un-1')) {
          un.setAttribute('aria-label', un.textContent);
          un.replaceChildren(el('span', 'ac-un-1', 'Uninstall'), el('span', 'ac-un-2', 'Put the originals back'));
        }
      }
    }
    const prot = host.querySelector(':scope > label.check');
    if (prot) prot.before(acidSec(++n, 'How the Lab behaves'));
    const ws = host.querySelector('.settings-workspace');
    if (ws) ws.before(acidSec(++n, 'Workspace', 'Mods, backups, cache'));
    // The look: a card of swatches for each, the select kept as what they set.
    const sel = host.querySelector('#themeSelect');
    if (sel && !host.querySelector('.ac-looks')) {
      const cards = el('div', 'ac-looks');
      cards.setAttribute('role', 'radiogroup');
      cards.setAttribute('aria-label', 'Look');
      const paint = () => {
        for (const b of cards.children) {
          const on = b.dataset.look === sel.value;
          b.setAttribute('aria-checked', String(on));
          b.querySelector('.ac-look-on').textContent = on ? 'On' : '';
        }
      };
      for (const o of Array.from(sel.options)) {
        const b = el('button', 'ac-look');
        b.type = 'button';
        b.dataset.look = o.value;
        b.setAttribute('role', 'radio');
        const chips = el('span', 'ac-look-chips');
        for (const c of LOOK_CHIPS[o.value] || []) { const k = el('span'); k.style.background = c; chips.append(k); }
        const line = el('span', 'ac-look-line');
        line.append(el('span', null, o.textContent), el('span', 'ac-look-on'));
        b.append(chips, line);
        b.onclick = () => {
          if (sel.value === o.value) return;
          sel.value = o.value;
          sel.dispatchEvent(new Event('change', { bubbles: true }));
          paint();
        };
        cards.append(b);
      }
      paint();
      sel.after(cards);
    }
  }

  function dressGame(host) {
    const g = (S.games || []).find((x) => x.id === S.game);
    const band = acidBand($('#dlgGame'), '[ Run ]', 'Side D', 'Game', [g ? g.display : 'Modern Warfare 3', 'on Plutonium'], false);
    if (!band) return;
    // The two tabs are the band's second line.
    const tabs = host.querySelector('.dlg-tabs');
    if (tabs) band.append(tabs);
  }

  async function renderSettings() {
    const host = $('#settingsBody');
    host.innerHTML = '';
    const info = await api('/games');
    S.games = info.games; S.config = info.config;

    for (const g of S.games) {
      const box = el('div');
      box.append(el('h3', '', g.display));
      box.firstChild.style.cssText = 'margin:14px 0 6px;font-size:13px';
      for (const [key, label] of [['install', 'Game folder'], ['storage', 'Plutonium storage']]) {
        const row = el('div', 'settings-row');
        row.append(el('span', 'muted', label));
        const i = el('input'); i.type = 'text'; i.value = g.paths[key] || '';
        i.placeholder = 'not set';
        const b = el('button', 'btn btn-sm', 'Save');
        b.onclick = guard(async () => {
          await post('/settings/paths', { game: g.id, [key]: i.value });
          toast('Saved path', 'good');
          await renderSettings();
          reportChecks();
        });
        row.append(i, b);
        box.append(row);
      }
      const list = el('div', 'check-list');
      for (const c of g.checks) {
        const item = el('div', 'check-item');
        item.append(el('span', 'check-dot ' + (c.ok ? 'ok' : 'no')));
        item.append(el('span', '', c.label));
        item.append(el('span', 'faint', c.detail));
        list.append(item);
      }
      box.append(list);
      if (g.installed) {
        const inst = g.installed;
        const strip = el('div', 'settings-installed');
        const what = el('div', 'settings-installed-what');
        what.append(el('strong', '', installedName(inst)));
        what.append(el('span', 'muted', inst.method === 'core_patch'
          ? 'installed as a rebuilt core patch'
          : 'installed as a Plutonium mod folder'));
        if (!inst.modName) {
          // The mod was deleted from the workspace while still installed. The
          // files are still in the game, so the offer to remove them stays.
          what.append(el('span', 'muted',
            'this mod is no longer in the workspace; the installed files remain'));
        }
        strip.append(what);
        // Where the originals went. A user restoring by hand -- because this
        // app is gone, or because they want to be sure -- needs the folder, and
        // being told only after an uninstall has already worked is no use.
        if (inst.backupDir) {
          const bk = el('div', 'settings-backup');
          bk.append(el('span', 'muted', 'Originals kept in'));
          bk.append(el('code', 'path', inst.backupDir));
          const show = el('button', 'btn btn-ghost btn-sm', 'Show');
          show.type = 'button';
          show.onclick = guard(() => reveal(inst.backupDir));
          bk.append(show);
          strip.append(bk);
        }
        const pp = inst.plutoniumPatch;
        if (pp && pp.state && pp.state !== 'ok') {
          const warn = el('div', 'settings-backup');
          warn.append(el('span', 'check-dot warn'));
          warn.append(el('span', '', pp.detail || 'plutonium_common_mp.ff needs attention.'));
          if (pp.state === 'reverted') {
            const reapply = el('button', 'btn btn-primary btn-sm', 'Re-apply AK-74u / Intervention patch');
            reapply.type = 'button';
            reapply.onclick = guard(async () => {
              const res = await post('/install/reapply-plutonium', { game: g.id });
              toast(res.plutoniumPatch?.detail || 'Re-applied plutonium_common_mp.ff', 'good');
              await renderSettings();
              reportChecks();
            });
            warn.append(reapply);
          }
          strip.append(warn);
        }
        const un = el('button', 'btn btn-danger btn-sm',
          `Uninstall ${inst.modName || inst.modId} from ${g.display}`);
        un.onclick = guard(async () => {
          await post('/uninstall', { game: g.id });
          toast('Uninstalled. Original files restored', 'good');
          await renderSettings();
          reportChecks();
        });
        strip.append(un);
        box.append(strip);
      } else if (g.externalInstall) {
        const ext = g.externalInstall;
        const strip = el('div', 'settings-external' + ((ext.corePatch || ext.possibleCorePatch) ? ' is-warn' : ''));
        const what = el('div', 'settings-installed-what');
        const label = ext.modName || ext.modId
          ? `${ext.modName || ext.modId}${ext.version !== null && ext.version !== undefined ? ' v' + ext.version : ''}${ext.label ? ' · ' + ext.label : ''}`
          : (ext.corePatch ? 'External core patch' : 'Legacy Weapon Lab files');
        what.append(el('strong', '', 'External install detected: ' + label));
        what.append(el('span', 'muted',
          ext.method === 'core_patch'
            ? 'installed as a rebuilt core patch from another workspace'
            : ext.method === 'mod_folder'
              ? 'installed as a Plutonium mod folder from another workspace'
              : 'legacy Weapon Lab markers found in Plutonium storage'));
        strip.append(what);
        if (ext.workspace) {
          const ws = el('div', 'settings-backup');
          ws.append(el('span', 'muted', 'Installed from workspace'));
          ws.append(el('code', 'path', ext.workspace));
          strip.append(ws);
        }
        if (ext.backupDir) {
          const bk = el('div', 'settings-backup');
          bk.append(el('span', 'muted', 'Originals backed up in'));
          bk.append(el('code', 'path', ext.backupDir));
          strip.append(bk);
        }
        if (ext.corePatch) {
          strip.append(el('p', 'muted',
            'common_mp.ff and patch_mp.ff are modified by that install. Restore the retail backups or uninstall from that workspace before importing stock.'));
        }
        box.append(strip);
      }
      // Where "the stock game values" come from for this game right now. It is
      // the answer to a question a user cannot check themselves, and it changes
      // the moment a core patch is installed.
      if (g.stockSource) {
        const s = el('div', 'settings-stock');
        const dotState = !g.stockSource.ok ? 'no' : g.stockSource.externalWarning ? 'warn' : 'ok';
        s.append(el('span', 'check-dot ' + dotState));
        s.append(el('span', '', g.stockSource.externalWarning
          ? g.stockSource.detail
          : 'Stock values ' + g.stockSource.detail));
        box.append(s);
      }
      host.append(box);
    }

    const prot = el('label', 'check');
    const pi = el('input'); pi.type = 'checkbox'; pi.checked = !!S.config.protectInstall;
    pi.onchange = guard(async () => {
      await post('/settings', { protectInstall: pi.checked });
      toast(pi.checked ? 'Steam folder protected' : 'Steam folder writes allowed');
    });
    prot.append(pi, document.createTextNode('Never write into the Steam game folder'));
    prot.style.marginTop = '16px';
    host.append(prot);

    // The look. Not about any game, but Settings is where settings live.
    const look = el('div', 'settings-look');
    const lookLabel = el('label', '', 'Look');
    lookLabel.htmlFor = 'themeSelect';
    const lookSel = el('select');
    lookSel.id = 'themeSelect';
    const themeChoices = window.OrdnanceFx
      ? [['fieldunit', 'Field Unit'], ['acid', 'Acid'], ['ordnance', 'Ordnance Desk']]
      : [['fieldunit', 'Field Unit'], ['acid', 'Acid']];
    for (const [value, label] of themeChoices) {
      lookSel.append(new Option(label, value));
    }
    lookSel.value = THEMES.includes(S.config.theme) ? S.config.theme : 'fieldunit';
    // Field Unit only, so it is only offered there; hidden rather than absent,
    // and the setting survives a trip through Acid.
    const crt = el('label', 'settings-crt');
    const crtSel = el('select');
    crtSel.id = 'crtSelect';
    for (const [value, label] of [['off', 'CRT off'], ['scopes', 'CRT: scopes only'], ['screen', 'CRT: whole screen']]) {
      crtSel.append(new Option(label, value));
    }
    const cur = S.config.crt === true ? 'screen' : S.config.crt;
    crtSel.value = cur === 'scopes' || cur === 'screen' ? cur : 'off';
    crt.append(crtSel);
    crt.title = 'Scopes only: the charts bend like a tube\u2019s glass. Whole screen: '
      + 'scanlines, a vignette and rounded corners over the window too. Either '
      + 'costs a filter pass on every animated chart frame.';
    crt.hidden = lookSel.value !== 'fieldunit';
    crtSel.onchange = guard(async () => {
      applyCrt(crtSel.value);
      S.config = await post('/settings', { crt: crtSel.value });
    });
    lookSel.onchange = guard(async () => {
      const next = lookSel.value;
      S.config = await post('/settings', { theme: next });
      applyTheme(next);
      await renderSettings();
    });
    look.append(lookLabel, lookSel, crt);
    host.append(look);

    // Where a session starts. The switch beside the tabs changes the view for
    // the moment and never writes this; changing it here does both.
    const fields = el('label', 'check settings-fields');
    const fi = el('input'); fi.type = 'checkbox'; fi.checked = !!S.config.allFields;
    fi.onchange = guard(async () => {
      S.config = await post('/settings', { allFields: fi.checked });
      setAllFields(fi.checked);
    });
    fields.append(fi, document.createTextNode('Show every stat field by default'));
    fields.style.cssText = 'margin:16px 0 4px';
    host.append(fields);
    host.append(el('p', 'settings-note',
      'When this is off, the editor hides values shared by at least 85% of similar '
      + 'stock weapons, plus Akimbo fields that the weapon cannot use. Edited fields '
      + 'always stay visible. Use All fields beside the Stats tab to show everything for this session.'));

    // The stance link's default, the same way: the Spread drawer's switch is
    // for the session, and changing it here does both.
    const stances = el('label', 'check settings-stances');
    const si = el('input'); si.type = 'checkbox'; si.checked = !!S.config.matchStances;
    si.onchange = guard(async () => {
      S.config = await post('/settings', { matchStances: si.checked });
      setMatchStances(si.checked);
    });
    stances.append(si, document.createTextNode('Match hip spread across stances by default'));
    stances.style.cssText = 'margin:16px 0 4px';
    host.append(stances);
    host.append(el('p', 'settings-note',
      'When this is on, standing, crouched and prone hip spread stay equal. When it is off, '
      + 'each stance keeps its own scaling. The Match stances switch changes this for the current session.'));

    const wsRow = el('div', 'settings-workspace');
    wsRow.append(el('span', 'faint', 'Workspace'));
    wsRow.append(el('code', 'path', S.config.workspace));
    const wsShow = el('button', 'btn btn-ghost btn-sm', 'Show');
    wsShow.type = 'button';
    wsShow.onclick = guard(() => reveal(S.config.workspace));
    wsRow.append(wsShow);
    host.append(wsRow);

    // Updates section (check-only auto-check toggle + manual check + installed version).
    const updInfo = await refreshUpdateStatus();
    if (updInfo) {
      const updBox = el('div', 'settings-updates');
      const updCheck = el('label', 'check');
      const ui = el('input');
      ui.type = 'checkbox';
      ui.checked = !!updInfo.autoCheck;
      ui.onchange = guard(async () => {
        const st = await post('/update/settings', { auto_check: ui.checked });
        paintUpdatePill(st);
        toast(ui.checked ? 'Automatic update checks enabled' : 'Automatic update checks turned off');
      });
      updCheck.append(ui, document.createTextNode('Automatically check for updates on startup'));
      updBox.append(updCheck);

      const updRow = el('div', 'settings-updates-row');
      updRow.append(el('span', 'muted', 'Installed: CoD Weapon Lab v' + (updInfo.installedVersion || '?') + ' (' + (updInfo.installMode || 'source') + ')'));
      const btnChk = el('button', 'btn btn-sm', 'Check for Updates');
      btnChk.type = 'button';
      const statusSpan = el('span', 'muted');
      if (updInfo.available && updInfo.latestVersion) {
        statusSpan.textContent = 'Update v' + updInfo.latestVersion + ' available';
      } else if (updInfo.state === 'up_to_date') {
        statusSpan.textContent = 'Up to date';
      } else if (updInfo.error) {
        statusSpan.textContent = updInfo.error;
      }
      btnChk.onclick = guard(async () => {
        btnChk.disabled = true;
        statusSpan.textContent = 'Checking GitHub Releases…';
        try {
          const st = await post('/update/check', {});
          paintUpdatePill(st);
          if (st && st.available) {
            statusSpan.textContent = 'Update v' + st.latestVersion + ' available';
            $('#dlgSettings').close();
            openUpdateDialog(st);
          } else if (st && st.error) {
            statusSpan.textContent = st.error;
          } else {
            statusSpan.textContent = 'You are on the latest version (v' + ((st && st.installedVersion) || updInfo.installedVersion) + ').';
          }
        } finally {
          btnChk.disabled = false;
        }
      });
      updRow.append(btnChk, statusSpan);
      updBox.append(updRow);
      host.append(updBox);
    }

    dressSettings(host);
  }

  document.addEventListener('DOMContentLoaded', () => {
    boot().catch((e) => { banner(e.message, true); console.error(e); });
  });
})();
