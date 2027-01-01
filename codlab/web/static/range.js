/* Interactive 3D Firing Range for Weapon Lab.
 *
 * Uses the exact 5 ms iw5mp.exe view-kick and gun-kick integrators, real
 * spread bloom, MW3 damage falloff, real extracted first-person 3D weapon
 * viewmodels (GunSight3D), and the extracted MW3 soldier figure.
 *
 * Controls:
 *   Click viewport  lock mouse for true FPS aim & recoil pull-down (Esc unlocks)
 *   Left click      fire (hold for full-auto, click for semi/burst)
 *   Right click     aim down sights (exact adsTransInTime / adsTransOutTime)
 *   R               reload (exact reloadTime / reloadEmptyTime)
 *   C / Z / Space   crouch / prone / stand (Ctrl also toggles prone)
 *   [ / ]           move spray wall closer / farther (5m–40m)
 */
(function (global) {
  'use strict';

  const SUBSTEP_S = 0.005;
  const RETURN_DAMPING = 0.06;
  const KICK_CLAMP_DEG = 10.0;
  const GUN_SETTLE_ANGLE = 0.25;
  const GUN_SETTLE_SPEED = 1.0;
  const BURST_COOLDOWN = 0.2;
  const UNITS_PER_M = 39.3700787;
  const DEG = Math.PI / 180;
  const STANCE_VIEW_HEIGHT = { stand: 60.0, crouch: 40.0, prone: 11.0 }; // exact iw5mp.exe 0x438950
  const WALL_ANG = -27 * DEG;
  const WALL_DIST_MIN = 5;
  const WALL_DIST_MAX = 40;

  function num(s, k, def) {
    const v = s && s[k];
    const n = Number(v);
    return isFinite(n) ? n : def;
  }
  function flag(s, k) {
    const v = s && s[k];
    return v === true || v === 1 || String(v || '').trim().toLowerCase() === 'true' || String(v || '').trim() === '1';
  }
  function burstSize(fireType) {
    const t = String(fireType || '').trim().toLowerCase();
    if (t.endsWith('-round burst')) {
      const n = parseInt(t.split('-', 1)[0], 10);
      return isFinite(n) && n > 1 ? n : 0;
    }
    return 0;
  }
  function isSemiAuto(fireType) {
    const t = String(fireType || '').trim().toLowerCase();
    return t === 'single shot' || t === 'semi-auto' || t === 'semi auto';
  }
  function themeColors() {
    const st = getComputedStyle(document.documentElement);
    const val = (k, fb) => st.getPropertyValue(k).trim() || fb;
    return {
      // Use --chart-inset (always opaque dark) rather than --chart-plot, which
      // is intentionally transparent in Acid theme and would leave frame trails.
      plot: val('--chart-inset', val('--bg-inset', '#080b0f')),
      line: val('--chart-line', val('--line', '#232c37')),
      lineSoft: val('--chart-line-soft', val('--line-soft', '#161c24')),
      text: val('--chart-text', val('--text', '#dfe6ef')),
      dim: val('--chart-dim', val('--text-dim', '#8d9aab')),
      faint: val('--chart-faint', val('--text-faint', '#5d6878')),
      accent: val('--chart-accent', val('--accent', '#f0a04b')),
      mono: '11px ' + val('--mono', 'monospace'),
      monoLg: '700 18px ' + val('--mono', 'monospace'),
      glow: parseFloat(val('--chart-glow', '0')) || 0,
      hot: parseFloat(val('--chart-hot', '0')) || 0,
    };
  }

  /* ── procedural WebAudio FX (no external files) ─────────────── */

  class RangeAudio {
    constructor() {
      this.ctx = null;
      this.noiseBuf = null;
      this.muted = false;
    }
    _ensure() {
      if (this.muted) return null;
      if (!this.ctx) {
        const AC = global.AudioContext || global.webkitAudioContext;
        if (!AC) return null;
        this.ctx = new AC();
        const len = Math.floor(this.ctx.sampleRate * 0.25);
        const buf = this.ctx.createBuffer(1, len, this.ctx.sampleRate);
        const d = buf.getChannelData(0);
        for (let i = 0; i < len; i++) d[i] = Math.random() * 2 - 1;
        this.noiseBuf = buf;
      }
      if (this.ctx.state === 'suspended') this.ctx.resume().catch(() => {});
      return this.ctx;
    }
    shot(silenced) {
      const ctx = this._ensure();
      if (!ctx || !this.noiseBuf) return;
      const t = ctx.currentTime;
      const src = ctx.createBufferSource();
      src.buffer = this.noiseBuf;
      const bp = ctx.createBiquadFilter();
      bp.type = silenced ? 'bandpass' : 'lowpass';
      bp.frequency.setValueAtTime(silenced ? 1600 : 2800, t);
      bp.frequency.exponentialRampToValueAtTime(silenced ? 420 : 280, t + (silenced ? 0.055 : 0.11));
      const g = ctx.createGain();
      g.gain.setValueAtTime(silenced ? 0.11 : 0.24, t);
      g.gain.exponentialRampToValueAtTime(0.001, t + (silenced ? 0.06 : 0.13));
      src.connect(bp); bp.connect(g); g.connect(ctx.destination);
      src.start(t); src.stop(t + 0.15);

      const osc = ctx.createOscillator();
      osc.type = 'triangle';
      osc.frequency.setValueAtTime(silenced ? 180 : 155, t);
      osc.frequency.exponentialRampToValueAtTime(42, t + 0.065);
      const og = ctx.createGain();
      og.gain.setValueAtTime(silenced ? 0.08 : 0.20, t);
      og.gain.exponentialRampToValueAtTime(0.001, t + 0.07);
      osc.connect(og); og.connect(ctx.destination);
      osc.start(t); osc.stop(t + 0.08);
    }
    hit(head, kill) {
      const ctx = this._ensure();
      if (!ctx) return;
      const t = ctx.currentTime;
      const osc = ctx.createOscillator();
      osc.type = 'sine';
      osc.frequency.setValueAtTime(head ? 2450 : 1750, t);
      osc.frequency.exponentialRampToValueAtTime(head ? 1200 : 950, t + 0.035);
      const g = ctx.createGain();
      g.gain.setValueAtTime(kill ? 0.22 : 0.15, t);
      g.gain.exponentialRampToValueAtTime(0.001, t + (kill ? 0.065 : 0.04));
      osc.connect(g); g.connect(ctx.destination);
      osc.start(t); osc.stop(t + 0.07);
      if (kill) {
        const k2 = ctx.createOscillator();
        k2.type = 'triangle';
        k2.frequency.setValueAtTime(620, t + 0.015);
        k2.frequency.exponentialRampToValueAtTime(980, t + 0.09);
        const g2 = ctx.createGain();
        g2.gain.setValueAtTime(0.11, t + 0.015);
        g2.gain.exponentialRampToValueAtTime(0.001, t + 0.11);
        k2.connect(g2); g2.connect(ctx.destination);
        k2.start(t + 0.015); k2.stop(t + 0.12);
      }
    }
    click() {
      const ctx = this._ensure();
      if (!ctx) return;
      const t = ctx.currentTime;
      const osc = ctx.createOscillator();
      osc.type = 'square';
      osc.frequency.setValueAtTime(900, t);
      osc.frequency.exponentialRampToValueAtTime(220, t + 0.02);
      const g = ctx.createGain();
      g.gain.setValueAtTime(0.07, t);
      g.gain.exponentialRampToValueAtTime(0.001, t + 0.025);
      osc.connect(g); g.connect(ctx.destination);
      osc.start(t); osc.stop(t + 0.03);
    }
  }

  /* ── Interactive 3D Firing Range ────────────────────────────── */

  class ShootingRange {
    constructor(canvas, opts) {
      this.canvas = canvas;
      this.opts = opts || {};
      this.audio = new RangeAudio();
      this.active = false;
      this.raf = 0;
      this.lastNow = 0;

      // Weapon state
      this.weaponLabel = '';
      this.weaponName = '';
      this.silenced = false;
      this.stats = null;
      this.model3d = null;
      this.figureFn = null;

      // Player camera & input (defaults match stock MW3; overridden by config_mp.cfg)
      this.locked = false;
      this.yaw = 0;        // degrees right of bay centre
      this.pitch = 0;      // degrees above eye horizon
      this.cgFov = 65;     // MW3 cg_fov (4:3 horizontal)
      this.cgFovScale = 1.0;
      this.gameSens = 5.0; // MW3 sensitivity dvar
      this.mYaw = 0.022;   // MW3 m_yaw (deg per raw mouse count)
      this.mPitch = 0.022; // MW3 m_pitch
      this.lmb = false;
      this.rmb = false;
      this.adsToggle = false;
      this.triggerUsed = false;
      this.swayX = 0;      // rotational yaw lag (deg, 0x439ea0)
      this.swayY = 0;      // rotational pitch lag (deg, 0x439ea0)
      this.swayOffX = 0;   // translational horizontal off-center shift (in, 0x43a830)
      this.swayOffY = 0;   // translational vertical off-center shift (in, 0x43a830)
      this.prevCamYaw = 0;
      this.prevCamPitch = 0;
      this.bobT = 0;

      // Player stance (exact iw5mp.exe 0x438950 / 0x439350 / 0x4397d0)
      this.stance = 'stand';
      this.viewHeightU = STANCE_VIEW_HEIGHT.stand;
      this.idleStanceScale = 1.0;
      this.weapIdleTimeMs = 0;
      this.adsHoldTime = 0;
      this.curIdleAmt = 0;
      this.idleSwayX = 0;
      this.idleSwayY = 0;
      this.stanceOfs = [0, 0, 0]; // [F, R, U] CoD inches
      this.onStanceChange = this.opts.onStanceChange || null;
      this.onWallDistChange = this.opts.onWallDistChange || null;
      this._ctrlAlone = false;

      // Exact 5 ms engine recoil & weapon timers
      this.adsFrac = 0;
      this.viewAngles = [0, 0, 0]; // engine pitch (+down), yaw (+left), roll
      this.viewSpeed = [0, 0, 0];
      this.gunAngles = [0, 0];     // engine pitch (+down), yaw (+left)
      this.gunSpeed = [0, 0];
      this.spreadScale = 0;
      this.ammo = 30;
      this.unlimitedAmmo = false;
      this.magShotIdx = 0;
      this.fireTimer = 0;
      this.burstRem = 0;
      this.reloadRem = 0;
      this.reloadTotal = 0;
      this.lastShotAge = 9;

      // Range bay targets & stats
      this.strafe = false;
      this.strafeT = 0;
      this.hitmarker = { age: 9, head: false, kill: false };
      this.popups = [];
      this.wallHits = [];
      // Spray wall angled -27 deg left, perpendicular to player (movable 5m..40m).
      this.wall = this._makeWall(12.0);
      this.totalFired = 0;
      this.totalHits = 0;
      this.totalHead = 0;
      this.kills = 0;
      this.lastKill = null;
      this.targets = [];
      this._initTargets();

      this._frame = this._frame.bind(this);
      this._wireEvents();
    }

    _makeWall(distM) {
      const d = Math.max(WALL_DIST_MIN, Math.min(WALL_DIST_MAX, Math.round(Number(distM) || 12)));
      return {
        dist: d,
        cx: Math.sin(WALL_ANG) * d,
        cy: 1.50,
        cz: Math.cos(WALL_ANG) * d,
        nx: -Math.sin(WALL_ANG), nz: -Math.cos(WALL_ANG), // unit normal toward player
        ux: Math.cos(WALL_ANG),  uz: -Math.sin(WALL_ANG), // unit right tangent along wall
        halfW: 1.65,
        halfH: 1.40,
      };
    }

    setWallDistance(distM) {
      const prev = this.wall ? this.wall.dist : 12;
      this.wall = this._makeWall(distM);
      if (this.wall.dist !== prev && typeof this.onWallDistChange === 'function') {
        this.onWallDistChange(this.wall.dist);
      }
      if (!this.raf && this.active) this._kick();
      return this.wall.dist;
    }

    setStance(stance) {
      const next = (stance === 'crouch' || stance === 'prone') ? stance : 'stand';
      if (next === 'prone' && this.stats && this.stats.blocksProne) {
        this.audio.click();
        return this.stance;
      }
      if (next !== this.stance) {
        this.stance = next;
        if (typeof this.onStanceChange === 'function') this.onStanceChange(this.stance);
      }
      if (!this.raf && this.active) this._kick();
      return this.stance;
    }

    toggleCrouch() {
      return this.setStance(this.stance === 'crouch' ? 'stand' : 'crouch');
    }

    toggleProne() {
      return this.setStance(this.stance === 'prone' ? 'stand' : 'prone');
    }

    _eyeY() {
      return this.viewHeightU / UNITS_PER_M;
    }

    /** Exact iw5mp.exe 0x438950 stance-interpolated hipfire spread bounds [min, max]. */
    _stanceSpreadBounds() {
      const s = this.stats;
      const vh = this.viewHeightU;
      if (vh <= 40.0) {
        const t = Math.max(0, Math.min(1, (vh - 11.0) / 29.0));
        return [
          s.hipSpreadProneMin + (s.hipSpreadDuckedMin - s.hipSpreadProneMin) * t,
          s.hipSpreadProneMax + (s.hipSpreadDuckedMax - s.hipSpreadProneMax) * t,
        ];
      }
      const t = Math.max(0, Math.min(1, (vh - 40.0) / 20.0));
      return [
        s.hipSpreadDuckedMin + (s.hipSpreadStandMin - s.hipSpreadDuckedMin) * t,
        s.hipSpreadDuckedMax + (s.hipSpreadStandMax - s.hipSpreadDuckedMax) * t,
      ];
    }

    _stanceDecayScale() {
      const s = this.stats;
      const vh = this.viewHeightU;
      if (vh <= 40.0) {
        const t = Math.max(0, Math.min(1, (vh - 11.0) / 29.0));
        return s.hipSpreadProneDecay + (s.hipSpreadDuckedDecay - s.hipSpreadProneDecay) * t;
      }
      const t = Math.max(0, Math.min(1, (vh - 40.0) / 20.0));
      return s.hipSpreadDuckedDecay + (1.0 - s.hipSpreadDuckedDecay) * t;
    }

    _initTargets() {
      this.targets = [
        { id: 0, label: '10m', baseX: -2.7, x: -2.7, z: 10, hp: 100, maxHp: 100,
          deadRem: 0, hitAge: 9, firstHitT: 0, shotsHit: 0, decals: [], moves: false },
        { id: 1, label: '20m', baseX: 0.0,  x: 0.0,  z: 20, hp: 100, maxHp: 100,
          deadRem: 0, hitAge: 9, firstHitT: 0, shotsHit: 0, decals: [], moves: true },
        { id: 2, label: '35m', baseX: 4.1,  x: 4.1,  z: 35, hp: 100, maxHp: 100,
          deadRem: 0, hitAge: 9, firstHitT: 0, shotsHit: 0, decals: [], moves: false },
      ];
      this.wallHits = [];
      this.popups = [];
    }

    clearWall() {
      this.wallHits = [];
      if (!this.raf && this.active) this._kick();
    }

    resetRange() {
      this._initTargets();
      this.totalFired = 0;
      this.totalHits = 0;
      this.totalHead = 0;
      this.kills = 0;
      this.lastKill = null;
      this.yaw = 0;
      this.pitch = 0;
      this._resetRecoilState();
      if (this.stats) {
        this.ammo = this.stats.clipSize;
        this.magShotIdx = 0;
        this.reloadRem = 0;
      }
      if (!this.raf && this.active) this._kick();
    }

    _resetRecoilState() {
      this.viewAngles = [0, 0, 0];
      this.viewSpeed = [0, 0, 0];
      this.gunAngles = [0, 0];
      this.gunSpeed = [0, 0];
      this.swayX = 0;
      this.swayY = 0;
      this.swayOffX = 0;
      this.swayOffY = 0;
      this.prevCamYaw = this.yaw;
      this.prevCamPitch = this.pitch;
      this.spreadScale = 0;
      this.burstRem = 0;
      this.fireTimer = 0;
      this.lastShotAge = 9;
    }

    /** Load composed weapon stats, 3D viewmodel, and soldier figure. */
    setWeapon(spec) {
      if (!spec || !spec.stats) return;
      const s = spec.stats;
      const sameGun = this.weaponName === spec.weapon;
      this.weaponName = spec.weapon || '';
      this.weaponLabel = spec.label || spec.weapon || 'Weapon';
      this.silenced = !!spec.silenced;
      this.model3d = spec.model3d || null;
      this.figureFn = spec.figure || null;

      const clip = Math.max(1, Math.min(200, Math.round(num(s, 'clipSize', 30) || 30)));
      const ft = Math.max(0.025, num(s, 'fireTime', 0.085));
      const bolt = flag(s, 'boltAction');
      const rech = bolt ? Math.max(0, num(s, 'rechamberTime', 0)) : 0;
      const hipStandMin = Math.max(0, num(s, 'hipSpreadStandMin', 2.0));
      const hipStandMax = Math.max(hipStandMin, num(s, 'hipSpreadStandMax', num(s, 'hipSpreadMax', 6.0)));
      const hipDuckedMin = Math.max(0, num(s, 'hipSpreadDuckedMin', hipStandMin));
      const hipDuckedMax = Math.max(hipDuckedMin, num(s, 'hipSpreadDuckedMax', hipStandMax));
      const hipProneMin = Math.max(0, num(s, 'hipSpreadProneMin', hipDuckedMin));
      const hipProneMax = Math.max(hipProneMin, num(s, 'hipSpreadProneMax', hipDuckedMax));
      const dmg = Math.max(1, num(s, 'damage', 35));
      const minDmg = Math.max(1, num(s, 'minDamage', dmg));
      const maxRange = Math.max(1, num(s, 'maxDamageRange', 1000));
      const minRange = Math.max(maxRange, num(s, 'minDamageRange', maxRange + 500));

      this.stats = {
        category: String(spec.category || '').toLowerCase(),
        clipSize: clip,
        fireTime: ft,
        cycleTime: ft + rech,
        boltAction: bolt,
        blocksProne: flag(s, 'blocksProne'),
        burstCount: burstSize(s.fireType),
        semiAuto: isSemiAuto(s.fireType) || bolt,
        pellets: Math.max(1, Math.round(num(s, 'shotCount', 1) || 1)),
        reloadTime: Math.max(0.4, num(s, 'reloadTime', 2.0)),
        reloadEmptyTime: Math.max(0.4, num(s, 'reloadEmptyTime', num(s, 'reloadTime', 2.2))),
        adsTransIn: Math.max(0.05, num(s, 'adsTransInTime', 0.25)),
        adsTransOut: Math.max(0.05, num(s, 'adsTransOutTime', 0.22)),
        adsZoomFov: Math.max(15, Math.min(65, num(s, 'adsZoomFov', 50) || 50)),
        // View kick
        hipPitch: [num(s, 'hipViewKickPitchMin', 0), num(s, 'hipViewKickPitchMax', 0)],
        hipYaw: [num(s, 'hipViewKickYawMin', 0), num(s, 'hipViewKickYawMax', 0)],
        adsPitch: [num(s, 'adsViewKickPitchMin', 0), num(s, 'adsViewKickPitchMax', 0)],
        adsYaw: [num(s, 'adsViewKickYawMin', 0), num(s, 'adsViewKickYawMax', 0)],
        hipCenter: num(s, 'hipViewKickCenterSpeed', 1500) || 1500,
        adsCenter: num(s, 'adsViewKickCenterSpeed', 1500) || 1500,
        // Gun kick
        hipGunPitch: [num(s, 'hipGunKickPitchMin', 0), num(s, 'hipGunKickPitchMax', 0)],
        hipGunYaw: [num(s, 'hipGunKickYawMin', 0), num(s, 'hipGunKickYawMax', 0)],
        adsGunPitch: [num(s, 'adsGunKickPitchMin', 0), num(s, 'adsGunKickPitchMax', 0)],
        adsGunYaw: [num(s, 'adsGunKickYawMin', 0), num(s, 'adsGunKickYawMax', 0)],
        hipGunAccel: num(s, 'hipGunKickAccel', 650),
        hipGunSpeedMax: num(s, 'hipGunKickSpeedMax', 2000),
        hipGunSpeedDecay: num(s, 'hipGunKickSpeedDecay', 32),
        hipGunStaticDecay: num(s, 'hipGunKickStaticDecay', 40),
        adsGunAccel: num(s, 'adsGunKickAccel', 650),
        adsGunSpeedMax: num(s, 'adsGunKickSpeedMax', 2000),
        adsGunSpeedDecay: num(s, 'adsGunKickSpeedDecay', 32),
        adsGunStaticDecay: num(s, 'adsGunKickStaticDecay', 40),
        gunMaxPitch: Math.abs(num(s, 'gunMaxPitch', 10)),
        gunMaxYaw: Math.abs(num(s, 'gunMaxYaw', 10)),
        hipRedBullets: Math.max(0, Math.round(num(s, 'hipGunKickReducedKickBullets', 0))),
        hipRedPct: num(s, 'hipGunKickReducedKickPercent', 100),
        adsRedBullets: Math.max(0, Math.round(num(s, 'adsGunKickReducedKickBullets', 0))),
        adsRedPct: num(s, 'adsGunKickReducedKickPercent', 100),
        // Spread (standing / crouched / prone)
        hipSpreadStandMin: hipStandMin,
        hipSpreadStandMax: hipStandMax,
        hipSpreadDuckedMin: hipDuckedMin,
        hipSpreadDuckedMax: hipDuckedMax,
        hipSpreadProneMin: hipProneMin,
        hipSpreadProneMax: hipProneMax,
        hipSpreadDuckedDecay: Math.max(0.05, num(s, 'hipSpreadDuckedDecay', 1.0)),
        hipSpreadProneDecay: Math.max(0.05, num(s, 'hipSpreadProneDecay', 1.0)),
        adsSpread: Math.max(0, num(s, 'adsSpread', 0)),
        spreadFireAdd: Math.max(0, num(s, 'hipSpreadFireAdd', 0.2)),
        spreadDecay: Math.max(0, num(s, 'hipSpreadDecayRate', 4.0)),
        // Idle breathing sway & stance factors (0x4391b0 / 0x439350)
        hipIdleAmount: Math.max(0, num(s, 'hipIdleAmount', 15.0)),
        hipIdleSpeed: Math.max(0.1, num(s, 'hipIdleSpeed', 5.0)),
        adsIdleAmount: Math.max(0, num(s, 'adsIdleAmount', 35.0)),
        adsIdleSpeed: Math.max(0.1, num(s, 'adsIdleSpeed', 1.25)),
        adsIdleLerpStartTime: Math.max(0, num(s, 'adsIdleLerpStartTime', 0.35)),
        adsIdleLerpTime: Math.max(0, num(s, 'adsIdleLerpTime', 6.0)),
        idleCrouchFactor: Math.max(0, num(s, 'idleCrouchFactor', 1.0)),
        idleProneFactor: Math.max(0, num(s, 'idleProneFactor', 0.4)),
        // Hipfire stance viewmodel offsets (0x4397d0)
        duckedOfs: [num(s, 'duckedOfsF', 0), num(s, 'duckedOfsR', 0.8), num(s, 'duckedOfsU', 0)],
        proneOfs: [num(s, 'proneOfsF', -2.0), num(s, 'proneOfsR', 1.5), num(s, 'proneOfsU', 0)],
        posMoveRate: Math.max(1.0, num(s, 'posMoveRate', 6.0)),
        posProneMoveRate: Math.max(1.0, num(s, 'posProneMoveRate', 25.0)),
        // Damage & MW3 body-zone / limb multipliers
        damage: dmg,
        minDamage: minDmg,
        maxDamageRange: maxRange,
        minDamageRange: minRange,
        locHead: num(s, 'locHead', 1.4),
        locNeck: num(s, 'locNeck', 1.0),
        locTorsoUpper: num(s, 'locTorsoUpper', 1.0),
        locTorsoLower: num(s, 'locTorsoLower', 1.0),
        locArmUpper: 0.5 * (num(s, 'locLeftArmUpper', 1.0) + num(s, 'locRightArmUpper', 1.0)),
        locArmLower: 0.5 * (num(s, 'locLeftArmLower', 1.0) + num(s, 'locRightArmLower', 1.0)),
        locLegUpper: 0.5 * (num(s, 'locLeftLegUpper', 1.0) + num(s, 'locRightLegUpper', 1.0)),
        locLegLower: 0.5 * (num(s, 'locLeftLegLower', 1.0) + num(s, 'locRightLegLower', 1.0)),
        // Weapon movement sway (0x439ea0 / 0x43a830)
        swayMaxAngle: num(s, 'swayMaxAngle', 20.0),
        swayLerpSpeed: num(s, 'swayLerpSpeed', 4.0),
        swayPitchScale: num(s, 'swayPitchScale', -1.0),
        swayYawScale: num(s, 'swayYawScale', -1.0),
        swayHorizScale: num(s, 'swayHorizScale', 0.3),
        swayVertScale: num(s, 'swayVertScale', 0.1),
        adsSwayMaxAngle: num(s, 'adsSwayMaxAngle', 1.25),
        adsSwayLerpSpeed: num(s, 'adsSwayLerpSpeed', 6.0),
        adsSwayPitchScale: num(s, 'adsSwayPitchScale', 0.1),
        adsSwayYawScale: num(s, 'adsSwayYawScale', 0.1),
        adsSwayHorizScale: num(s, 'adsSwayHorizScale', 0.14),
        adsSwayVertScale: num(s, 'adsSwayVertScale', 0.25),
      };
      if (this.stats.blocksProne && this.stance === 'prone') {
        this.stance = 'crouch';
        if (typeof this.onStanceChange === 'function') this.onStanceChange(this.stance);
      }
      if (!sameGun) {
        this.ammo = clip;
        this.magShotIdx = 0;
        this.reloadRem = 0;
        this._resetRecoilState();
      } else if (this.ammo > clip) {
        this.ammo = clip;
      }
      if (this.active) this._kick();
    }

    /** Apply MW3 / CoD player settings loaded from players/config_mp.cfg. */
    setGameSettings(cfg) {
      if (!cfg) return;
      if (isFinite(Number(cfg.cg_fov))) this.cgFov = Math.max(45, Math.min(120, Number(cfg.cg_fov)));
      if (isFinite(Number(cfg.cg_fovScale))) this.cgFovScale = Math.max(0.5, Math.min(2.0, Number(cfg.cg_fovScale)));
      if (isFinite(Number(cfg.sensitivity))) this.gameSens = Math.max(0.1, Math.min(30, Number(cfg.sensitivity)));
      if (isFinite(Number(cfg.m_yaw))) this.mYaw = Math.max(0.005, Math.min(0.1, Number(cfg.m_yaw)));
      if (isFinite(Number(cfg.m_pitch))) this.mPitch = Math.max(0.005, Math.min(0.1, Number(cfg.m_pitch)));
      if (this.active) this._kick();
    }

    /** Exact MW3 Hor+ vertical FOV from a 4:3 horizontal FOV. */
    _codVFov(hFov43) {
      const clamped = Math.max(25, Math.min(130, hFov43));
      return 2 * Math.atan(Math.tan(clamped * 0.5 * DEG) * 0.75) / DEG;
    }

    _fovPair() {
      const s = this.stats;
      const scale = this.cgFovScale || 1.0;
      const hip43 = this.cgFov * scale;
      const baseAds = s && s.adsZoomFov > 0 ? Math.min(this.cgFov, s.adsZoomFov) : Math.min(this.cgFov, 50);
      const ads43 = baseAds * scale;
      return { hip43, ads43 };
    }

    setModel(model3d, figureFn) {
      if (model3d !== undefined) this.model3d = model3d;
      if (figureFn !== undefined) this.figureFn = figureFn;
      if (this.active) this._kick();
    }

    start() {
      this.active = true;
      this.lastNow = performance.now();
      this._kick();
    }

    stop() {
      this.active = false;
      this.lmb = false;
      this.rmb = false;
      if (this.raf) cancelAnimationFrame(this.raf);
      this.raf = 0;
      if (document.pointerLockElement === this.canvas) {
        document.exitPointerLock && document.exitPointerLock();
      }
    }

    _kick() {
      if (!this.active || this.raf) return;
      this.raf = requestAnimationFrame(this._frame);
    }

    _wireEvents() {
      const c = this.canvas;
      c.addEventListener('contextmenu', (e) => e.preventDefault());
      c.addEventListener('mousedown', (e) => {
        if (!this.active) return;
        e.preventDefault();
        // Blur any focused toolbar slider/button so range hotkeys (X, C, Z, R, Space)
        // are never swallowed by a previously-dragged <input type="range">.
        if (document.activeElement && document.activeElement !== c && typeof document.activeElement.blur === 'function') {
          document.activeElement.blur();
        }
        if (e.button === 0) {
          if (!this.locked && c.requestPointerLock) {
            try {
              // Request raw HID mouse counts (matching MW3 raw input) with fallback.
              const req = c.requestPointerLock({ unadjustedMovement: true });
              if (req && typeof req.catch === 'function') {
                req.catch(() => { try { c.requestPointerLock(); } catch (_) {} });
              }
            } catch (err) {
              try { c.requestPointerLock(); } catch (_) {}
            }
          }
          this.lmb = true;
          this.triggerUsed = false;
        } else if (e.button === 2) {
          this.rmb = true;
        }
      });
      global.addEventListener('mouseup', (e) => {
        if (e.button === 0) { this.lmb = false; this.triggerUsed = false; }
        else if (e.button === 2) { this.rmb = false; }
      });
      global.addEventListener('mousemove', (e) => {
        if (!this.active) return;
        if (this.locked) {
          // Exact iw5mp.exe 0x472de0 + 0x489ba0 + 0x489c40 mouse math:
          // zoomSens = (tanHalfFovY * 2.118673) / cg_fovScale;
          // deg = rawCount * sensitivity * m_yaw * zoomSens.
          const { hip43, ads43 } = this._fovPair();
          const adsT = this.adsFrac * this.adsFrac * (3 - 2 * this.adsFrac);
          const curV = this._codVFov(hip43 + (ads43 - hip43) * adsT);
          const tanHalfFovY = Math.tan(curV * 0.5 * DEG);
          const zoomSens = (tanHalfFovY * 2.118673) / (this.cgFovScale || 1.0);
          const dx = e.movementX || 0;
          const dy = e.movementY || 0;
          const yawStep = this.gameSens * this.mYaw * zoomSens;
          const pitchStep = this.gameSens * this.mPitch * zoomSens;
          this.yaw = Math.max(-42, Math.min(42, this.yaw + dx * yawStep));
          this.pitch = Math.max(-28, Math.min(32, this.pitch - dy * pitchStep));
        }
      });
      document.addEventListener('pointerlockchange', () => {
        this.locked = document.pointerLockElement === c;
        if (this.locked) {
          if (document.activeElement && document.activeElement !== c && typeof document.activeElement.blur === 'function') {
            document.activeElement.blur();
          }
        } else {
          this.lmb = false;
          this.rmb = false;
        }
      });
      global.addEventListener('keydown', (e) => {
        if (!this.active) return;
        if (!this.locked && e.target) {
          const tag = e.target.tagName;
          const tp = String(e.target.type || '').toLowerCase();
          if (tag === 'TEXTAREA' || tag === 'SELECT'
              || (tag === 'INPUT' && tp !== 'range' && tp !== 'checkbox' && tp !== 'radio' && tp !== 'button')) {
            return;
          }
        }
        if (e.key === 'Control') {
          if (!e.repeat) this._ctrlAlone = true;
          return;
        }
        this._ctrlAlone = false;
        if (e.ctrlKey || e.altKey || e.metaKey) return;
        const k = e.key.toLowerCase();
        const code = e.code || '';
        const step = e.shiftKey ? 5 : 1;
        if (k === 'r' || code === 'KeyR') { e.preventDefault(); this.startReload(); }
        else if (k === 'q' || code === 'KeyQ') { this.adsToggle = !this.adsToggle; }
        else if (k === 'c' || code === 'KeyC') { e.preventDefault(); this.toggleCrouch(); }
        else if (k === 'z' || code === 'KeyZ') { e.preventDefault(); this.toggleProne(); }
        else if (e.key === ' ' || code === 'Space') {
          if (this.stance !== 'stand') { e.preventDefault(); this.setStance('stand'); }
        }
        else if (k === '[' || k === '-') { e.preventDefault(); this.setWallDistance(this.wall.dist - step); }
        else if (k === ']' || k === '=') { e.preventDefault(); this.setWallDistance(this.wall.dist + step); }
        else if (k === 'x' || code === 'KeyX') { e.preventDefault(); this.clearWall(); }
        else if (e.key === 'Backspace') { e.preventDefault(); this.resetRange(); }
      });
      global.addEventListener('keyup', (e) => {
        if (!this.active) return;
        if (e.key === 'Control' && this._ctrlAlone) {
          this._ctrlAlone = false;
          this.toggleProne();
        }
      });
    }

    setUnlimitedAmmo(on) {
      this.unlimitedAmmo = !!on;
      if (this.unlimitedAmmo) {
        this.reloadRem = 0;
        if (this.stats) this.ammo = this.stats.clipSize;
      }
      if (!this.raf && this.active) this._kick();
    }

    startReload() {
      const s = this.stats;
      if (!s) return;
      if (this.unlimitedAmmo) { this.magShotIdx = 0; return; }
      if (this.reloadRem > 0 || this.ammo >= s.clipSize) return;
      this.reloadTotal = this.ammo <= 0 ? s.reloadEmptyTime : s.reloadTime;
      this.reloadRem = this.reloadTotal;
      this.burstRem = 0;
      this.audio.click();
    }

    /* ── exact 5 ms MW3 physics step ───────────────────────────── */

    _advanceViewKick(dt) {
      const s = this.stats;
      const center = this.adsFrac > 0.5 ? s.adsCenter : s.hipCenter;
      for (let axis = 0; axis < 3; axis++) {
        let a = this.viewAngles[axis];
        let v = this.viewSpeed[axis];
        if (a === 0 && v === 0) continue;
        if (a !== 0) {
          v += (a > 0 ? -1 : 1) * center * dt;
          this.viewSpeed[axis] = v;
        }
        let d = v * dt;
        if (a * d < 0) d *= RETURN_DAMPING;
        const na = a + d;
        if (na * a < 0) {
          this.viewAngles[axis] = 0;
          this.viewSpeed[axis] = 0;
        } else {
          this.viewAngles[axis] = na;
          if (na === 0) this.viewSpeed[axis] = 0;
          else if (Math.abs(na) > KICK_CLAMP_DEG) {
            this.viewAngles[axis] = Math.sign(na) * KICK_CLAMP_DEG;
            this.viewSpeed[axis] = 0;
          }
        }
      }
    }

    _advanceGunKickAxis(axis, dt, maxA, accel, sMax, sDec, stDec) {
      let a = this.gunAngles[axis];
      let v = this.gunSpeed[axis];
      if (Math.abs(a) < GUN_SETTLE_ANGLE && Math.abs(v) < GUN_SETTLE_SPEED) {
        this.gunAngles[axis] = 0;
        this.gunSpeed[axis] = 0;
        return;
      }
      a += dt * v;
      if (a > maxA) { a = maxA; if (v > 0) v = 0; }
      else if (a < -maxA) { a = -maxA; if (v < 0) v = 0; }
      if (a > 0) v -= accel * dt;
      else if (a < 0) v += accel * dt;
      v -= sDec * v * dt;
      if (v > 0) v = Math.max(0, v - stDec * dt);
      else v = Math.min(0, v + stDec * dt);
      if (v > sMax) v = sMax;
      else if (v < -sMax) v = -sMax;
      this.gunAngles[axis] = a;
      this.gunSpeed[axis] = v;
    }

    _stepPhysics(dtTotal) {
      const s = this.stats;
      if (!s) return;

      // Smooth ADS transition (exact adsTransInTime / adsTransOutTime)
      const wantAds = (this.rmb || this.adsToggle) && this.reloadRem <= 0;
      if (wantAds) this.adsFrac = Math.min(1, this.adsFrac + dtTotal / s.adsTransIn);
      else this.adsFrac = Math.max(0, this.adsFrac - dtTotal / s.adsTransOut);

      // Reload timer
      if (this.reloadRem > 0) {
        this.reloadRem = Math.max(0, this.reloadRem - dtTotal);
        if (this.reloadRem === 0) {
          this.ammo = s.clipSize;
          this.magShotIdx = 0;
          this.audio.click();
        }
      }

      // Visual timers & stance transitions (0x438950 / 0x439350 / 0x4397d0)
      this.bobT += dtTotal;
      this.lastShotAge += dtTotal;
      this.hitmarker.age += dtTotal;

      const tgtVh = STANCE_VIEW_HEIGHT[this.stance] || 60.0;
      if (this.viewHeightU !== tgtVh) {
        const rateU = (this.stance === 'prone' || this.viewHeightU < 40.0) ? 80.0 : 95.0;
        const step = rateU * dtTotal;
        if (Math.abs(tgtVh - this.viewHeightU) <= step) this.viewHeightU = tgtVh;
        else this.viewHeightU += Math.sign(tgtVh - this.viewHeightU) * step;
      }
      const tgtOfs = this.stance === 'prone' ? s.proneOfs : (this.stance === 'crouch' ? s.duckedOfs : [0, 0, 0]);
      const ofsRate = this.stance === 'prone' ? s.posProneMoveRate : s.posMoveRate;
      const ofsK = 1 - Math.exp(-Math.max(4, ofsRate) * dtTotal);
      for (let i = 0; i < 3; i++) {
        this.stanceOfs[i] += (tgtOfs[i] - this.stanceOfs[i]) * ofsK;
      }
      const tgtIdleScale = this.stance === 'prone' ? s.idleProneFactor
        : (this.stance === 'crouch' ? s.idleCrouchFactor : 1.0);
      if (this.idleStanceScale !== tgtIdleScale) {
        const step = 0.5 * dtTotal; // exact iw5mp.exe 0x439350 ramp rate
        if (Math.abs(tgtIdleScale - this.idleStanceScale) <= step) this.idleStanceScale = tgtIdleScale;
        else this.idleStanceScale += Math.sign(tgtIdleScale - this.idleStanceScale) * step;
      }
      // Exact iw5mp.exe 0x42c0b0 + 0x42c1d0 + 0x4391b0 + 0x439350 idle sway:
      // weapIdleTimeMs advances by dt_ms * idleSpeed; pitch uses 0.001 rad/ms,
      // yaw uses 0.0007 rad/ms; ADS idle ramps over adsIdleLerpStartTime..+adsIdleLerpTime.
      const idleSpeed = s.hipIdleSpeed + (s.adsIdleSpeed - s.hipIdleSpeed) * this.adsFrac;
      this.weapIdleTimeMs += dtTotal * 1000.0 * idleSpeed;
      if (this.adsFrac >= 0.999) this.adsHoldTime += dtTotal;
      else this.adsHoldTime = 0;
      let tgtIdleAmt = 0;
      if (this.adsFrac >= 0.999) {
        const lerp = s.adsIdleLerpTime > 0
          ? Math.max(0, Math.min(1, (this.adsHoldTime - s.adsIdleLerpStartTime) / s.adsIdleLerpTime))
          : 1.0;
        tgtIdleAmt = lerp * s.adsIdleAmount;
      } else if (this.adsFrac <= 0.001) {
        tgtIdleAmt = s.hipIdleAmount;
      }
      this.curIdleAmt += (tgtIdleAmt - this.curIdleAmt) * Math.min(1, dtTotal * 16);
      const idleDeg = this.curIdleAmt * this.idleStanceScale * 0.01;
      this.idleSwayY = Math.sin(this.weapIdleTimeMs * 0.0010) * idleDeg;
      this.idleSwayX = Math.sin(this.weapIdleTimeMs * 0.0007) * idleDeg;

      // Update strafing target & respawns
      if (this.strafe) this.strafeT += dtTotal;
      for (const tg of this.targets) {
        tg.hitAge += dtTotal;
        if (tg.deadRem > 0) {
          tg.deadRem = Math.max(0, tg.deadRem - dtTotal);
          if (tg.deadRem === 0) {
            tg.hp = tg.maxHp;
            tg.firstHitT = 0;
            tg.shotsHit = 0;
            tg.decals = [];
          }
        }
        if (tg.moves && this.strafe && tg.deadRem <= 0) {
          tg.x = tg.baseX + Math.sin(this.strafeT * 1.45) * 2.1;
        } else if (!this.strafe) {
          tg.x += (tg.baseX - tg.x) * Math.min(1, dtTotal * 6);
        }
      }
      for (let i = this.popups.length - 1; i >= 0; i--) {
        this.popups[i].age += dtTotal;
        if (this.popups[i].age > 1.15) this.popups.splice(i, 1);
      }

      // Fire trigger / burst queue
      this.fireTimer = Math.max(0, this.fireTimer - dtTotal);
      if (this.reloadRem <= 0 && this.fireTimer <= 0) {
        let shouldFire = false;
        if (this.burstRem > 0) {
          shouldFire = true;
        } else if (this.lmb) {
          if (s.burstCount > 1) {
            if (!this.triggerUsed) { this.burstRem = s.burstCount; this.triggerUsed = true; shouldFire = true; }
          } else if (s.semiAuto) {
            if (!this.triggerUsed) { this.triggerUsed = true; shouldFire = true; }
          } else {
            shouldFire = true;
          }
        }
        if (shouldFire) {
          if (this.ammo > 0) {
            this._fireRound();
          } else {
            this.audio.click();
            this.startReload();
          }
        }
      }

      // Fixed 5 ms substep integration for view kick & gun kick
      const f = this.adsFrac;
      const gAccel = s.hipGunAccel + (s.adsGunAccel - s.hipGunAccel) * f;
      const gSMax = s.hipGunSpeedMax + (s.adsGunSpeedMax - s.hipGunSpeedMax) * f;
      const gSDec = s.hipGunSpeedDecay + (s.adsGunSpeedDecay - s.hipGunSpeedDecay) * f;
      const gStDec = s.hipGunStaticDecay + (s.adsGunStaticDecay - s.hipGunStaticDecay) * f;

      let rem = dtTotal;
      while (rem > 1e-6) {
        const dt = rem <= SUBSTEP_S ? rem : SUBSTEP_S;
        rem -= dt;
        this._advanceViewKick(dt);
        this._advanceGunKickAxis(0, dt, s.gunMaxPitch, gAccel, gSMax, gSDec, gStDec);
        this._advanceGunKickAxis(1, dt, s.gunMaxYaw, gAccel, gSMax, gSDec, gStDec);
      }

      // Hipfire spread decay (scaled by stance decay factor: 1.0 / ducked / prone)
      this.spreadScale = Math.max(0, this.spreadScale - s.spreadDecay * this._stanceDecayScale() * dtTotal);

      // Exact iw5mp.exe BG_CalculateWeaponMovement_Sway (0x439ea0 + 0x43a830):
      // Measures frame-to-frame camera angle delta (mouse turn + view kick!) and
      // drives both angular lag and off-center horizontal/vertical weapon shift.
      const camYawNow = this.yaw - this.viewAngles[1];
      const camPitchNow = this.pitch - this.viewAngles[0];
      const dYawRaw = camYawNow - this.prevCamYaw;
      const dPitchRaw = camPitchNow - this.prevCamPitch;
      this.prevCamYaw = camYawNow;
      this.prevCamPitch = camPitchNow;

      const lerpF = (a, b) => a + (b - a) * f;
      const maxAng = lerpF(s.swayMaxAngle, s.adsSwayMaxAngle);
      const lerpSpd = lerpF(s.swayLerpSpeed, s.adsSwayLerpSpeed);
      const pScale = lerpF(s.swayPitchScale, s.adsSwayPitchScale);
      const yScale = lerpF(s.swayYawScale, s.adsSwayYawScale);
      const hScale = lerpF(s.swayHorizScale, s.adsSwayHorizScale);
      const vScale = lerpF(s.swayVertScale, s.adsSwayVertScale);

      // Normalize to 60 fps as in 0x439ea0 (1 / (dt * 60)), using exact 0x43a770
      // AngleDelta(0, sway) and 0x43a830 lag signs so angular lag and translational
      // shift pull together in ADS without cancelling adsFireAnim upward whip.
      const inv60 = 1 / Math.max(0.05, dtTotal * 60);
      const cPitch = Math.max(-maxAng, Math.min(maxAng, dPitchRaw * inv60));
      const cYaw = Math.max(-maxAng, Math.min(maxAng, dYawRaw * inv60));
      const tgtAngY = -pScale * cPitch;
      const tgtAngX = -yScale * cYaw;
      const tgtOffX = -hScale * cYaw * (0.55 + 0.55 * f);
      const tgtOffY = -vScale * cPitch * (0.55 + 0.55 * f);
      const kAtk = 1 - Math.exp(-26 * dtTotal);
      const kRel = 1 - Math.exp(-Math.max(2, lerpSpd) * dtTotal);
      const stepSway = (cur, tgt) => cur + (tgt - cur) * (Math.abs(tgt) > Math.abs(cur) ? kAtk : kRel);
      this.swayY = stepSway(this.swayY, tgtAngY);
      this.swayX = stepSway(this.swayX, tgtAngX);
      this.swayOffX = stepSway(this.swayOffX, tgtOffX);
      this.swayOffY = stepSway(this.swayOffY, tgtOffY);
    }

    _currentConeDeg(forCrosshair = false) {
      const s = this.stats;
      const [lo, hi] = this._stanceSpreadBounds();
      const hip = lo + (hi - lo) * this.spreadScale;
      if (forCrosshair) return hip;
      // Exact iw5mp.exe 0x530920: ads cone blends adsSpread -> hi by spreadScale.
      const ads = s.adsSpread + (hi - s.adsSpread) * this.spreadScale;
      return hip + (ads - hip) * this.adsFrac;
    }

    _fireRound() {
      const s = this.stats;
      const fullyAds = this.adsFrac >= 0.999;

      // Shot leaves BEFORE this shot's own kick advances time (exact engine order!)
      // Exact iw5mp.exe 0x47bc80: in ADS, bullet follows gunAngles + swayAngles + idleAngles.
      const aimYaw = this.yaw - this.viewAngles[1]
        + (this.adsFrac > 0.01 ? (-this.gunAngles[1] + this.swayX + this.idleSwayX) * this.adsFrac : 0);
      const aimPitch = this.pitch - this.viewAngles[0]
        + (this.adsFrac > 0.01 ? (-this.gunAngles[0] + this.swayY + this.idleSwayY) * this.adsFrac : 0);
      const cone = this._currentConeDeg(false);

      this.totalFired++;
      const isSpread = s.pellets > 1;
      const maxTraceM = isSpread && s.minDamageRange > 0 ? (s.minDamageRange / UNITS_PER_M) : 208.0;
      const coneTan = Math.tan(Math.max(0, cone) * DEG);
      const randPellets = isSpread ? (s.pellets - 1) : 1;
      const hitsByTarget = new Map();
      const recordHit = (res) => {
        if (!res || !res.hit || !res.tg) return;
        let rec = hitsByTarget.get(res.tg);
        if (!rec) {
          rec = { tg: res.tg, totalDmg: 0, count: 0, anyHead: false, anyCrit: false,
            lastLabel: res.label, lastMult: res.mult, hx: res.hx, hy: res.hy, hz: res.hz };
          hitsByTarget.set(res.tg, rec);
        }
        rec.totalDmg += res.dmg;
        rec.count++;
        if (res.region === 'head') rec.anyHead = true;
        if (res.region === 'head' || res.mult > 1.05) rec.anyCrit = true;
        rec.lastLabel = res.label;
        rec.lastMult = res.mult;
        rec.hx = res.hx; rec.hy = res.hy; rec.hz = res.hz;
      };

      // Exact iw5mp.exe Bullet_RandomDir (0x4f5190): r = rand() * tan(cone) (NOT sqrt(rand())),
      // so pellets crowd the centre of the cone just like in MW3.
      for (let p = 0; p < randPellets; p++) {
        const reach = coneTan > 0 ? Math.random() * coneTan : 0;
        const r = reach > 0 ? (Math.atan(reach) / DEG) : 0;
        const a = Math.random() * Math.PI * 2;
        const res = this._traceShot(aimYaw + Math.cos(a) * r, aimPitch + Math.sin(a) * r, maxTraceM, true);
        recordHit(res);
      }

      // Exact iw5mp.exe 0x4f6b80 + 0x4f6890: for spread weapons, the final pellet is
      // a guaranteed cone hit on any target inside the spread cone within minDamageRange.
      if (isSpread) {
        const coneHit = this._traceConePellet(aimYaw, aimPitch, cone, maxTraceM);
        if (coneHit) {
          recordHit(coneHit);
        } else {
          // No soldier in cone: trace normally onto the spray wall so all pellets paint.
          const reach = coneTan > 0 ? Math.random() * coneTan : 0;
          const r = reach > 0 ? (Math.atan(reach) / DEG) : 0;
          const a = Math.random() * Math.PI * 2;
          recordHit(this._traceShot(aimYaw + Math.cos(a) * r, aimPitch + Math.sin(a) * r, maxTraceM, true));
        }
      }

      let anyHit = false, anyHead = false, anyKill = false;
      const nowMs = performance.now();
      for (const rec of hitsByTarget.values()) {
        const tg = rec.tg;
        anyHit = true;
        if (rec.anyHead) anyHead = true;
        if (!tg.firstHitT) tg.firstHitT = nowMs;
        tg.shotsHit++;
        tg.hp = Math.max(0, tg.hp - rec.totalDmg);
        tg.hitAge = 0;
        const kill = tg.hp <= 0;
        if (kill) {
          anyKill = true;
          const ttkMs = Math.round(nowMs - tg.firstHitT);
          tg.deadRem = 0.85;
          this.kills++;
          this.lastKill = { dist: tg.z, ttkMs, shots: tg.shotsHit, head: rec.anyHead };
          const pelNote = isSpread ? ` (${rec.count}/${s.pellets})` : '';
          this.popups.push({ wx: tg.x, wy: 1.92, wz: tg.z, age: 0, kill: true,
            text: `KILL · ${ttkMs}ms · ${tg.shotsHit} shot${tg.shotsHit === 1 ? '' : 's'}${pelNote}` });
        } else if (isSpread) {
          this.popups.push({ wx: tg.x, wy: rec.hy + 0.12, wz: tg.z, age: 0, head: rec.anyCrit,
            text: `-${rec.totalDmg} (${rec.count}/${s.pellets})` });
        } else {
          const showTag = rec.anyCrit || Math.abs(rec.lastMult - 1.0) > 0.005
            || rec.lastLabel === 'ARM' || rec.lastLabel === 'LEG';
          this.popups.push({ wx: rec.hx, wy: rec.hy + 0.08, wz: rec.hz, age: 0, head: rec.anyCrit,
            text: `${showTag ? rec.lastLabel + ' ' : ''}-${rec.totalDmg}` });
        }
      }
      if (anyHit) {
        this.totalHits++;
        if (anyHead) this.totalHead++;
        this.hitmarker = { age: 0, head: anyHead, kill: anyKill };
        this.audio.hit(anyHead, anyKill);
      }
      this.audio.shot(this.silenced);

      // Apply exact BG_WeaponFireRecoil impulse (+ stock MW3 _weapons.gsc LMG/Sniper stance recoil scale)
      const redB = fullyAds ? s.adsRedBullets : s.hipRedBullets;
      const redP = fullyAds ? s.adsRedPct : s.hipRedPct;
      let stanceRecoilScale = 1.0;
      if (s.category === 'lmg' || s.category === 'mg') {
        stanceRecoilScale = this.stance === 'prone' ? 0.60 : (this.stance === 'crouch' ? 0.90 : 1.0);
      } else if (s.category === 'sniper') {
        stanceRecoilScale = this.stance === 'prone' ? 0.40 : (this.stance === 'crouch' ? 0.70 : 1.0);
      }
      const scale = (this.magShotIdx < redB ? redP * 0.01 : 1.0) * stanceRecoilScale;

      const vpRange = fullyAds ? s.adsPitch : s.hipPitch;
      const vyRange = fullyAds ? s.adsYaw : s.hipYaw;
      const vp = vpRange[0] + Math.random() * (vpRange[1] - vpRange[0]);
      const vy = vyRange[0] + Math.random() * (vyRange[1] - vyRange[0]);
      // View kick ASSIGNS velocity
      this.viewSpeed[0] = -vp * scale;
      this.viewSpeed[1] = vy * scale;
      this.viewSpeed[2] = -0.5 * vy * scale;

      const gpRange = this.adsFrac > 0 ? s.adsGunPitch : s.hipGunPitch;
      const gyRange = this.adsFrac > 0 ? s.adsGunYaw : s.hipGunYaw;
      const gp = gpRange[0] + Math.random() * (gpRange[1] - gpRange[0]);
      const gy = gyRange[0] + Math.random() * (gyRange[1] - gyRange[0]);
      // Gun kick ADDS velocity (keeping raw sign)
      this.gunSpeed[0] += gp * scale;
      this.gunSpeed[1] += gy * scale;

      // Spread add (only when not fully aimed)
      if (!fullyAds) this.spreadScale = Math.min(1, this.spreadScale + s.spreadFireAdd);

      if (!this.unlimitedAmmo) this.ammo--;
      this.magShotIdx++;
      this.lastShotAge = 0;

      if (this.burstRem > 0) {
        this.burstRem--;
        this.fireTimer = this.burstRem === 0 ? (s.cycleTime + BURST_COOLDOWN) : s.cycleTime;
      } else {
        this.fireTimer = s.cycleTime;
      }
      if (!this.unlimitedAmmo && this.ammo <= 0) {
        this.burstRem = 0;
        this.startReload();
      }
    }

    _damageAt(distM, mult) {
      const s = this.stats;
      const du = distM * UNITS_PER_M;
      let base;
      if (du <= s.maxDamageRange || s.minDamageRange <= s.maxDamageRange) base = s.damage;
      else if (du >= s.minDamageRange) base = s.minDamage;
      else {
        const f = (du - s.maxDamageRange) / (s.minDamageRange - s.maxDamageRange);
        base = s.damage + (s.minDamage - s.damage) * f;
      }
      return Math.max(1, Math.round(base * mult));
    }

    _hitZone(ax, hy) {
      const st = this.stats;
      if (hy >= 1.48 && hy <= 1.77 && ax <= 0.14) return { region: 'head', label: 'HEAD', mult: st.locHead };
      if (hy >= 1.40 && hy < 1.48 && ax <= 0.12) return { region: 'neck', label: 'NECK', mult: st.locNeck };
      if (hy >= 1.08 && hy < 1.40 && ax <= 0.22) return { region: 'torsoUpper', label: 'CHEST', mult: st.locTorsoUpper };
      if (hy >= 0.78 && hy < 1.08 && ax <= 0.20) return { region: 'torsoLower', label: 'STOMACH', mult: st.locTorsoLower };
      if (hy >= 1.12 && hy < 1.40 && ax > 0.22 && ax <= 0.38) return { region: 'armUpper', label: 'ARM', mult: st.locArmUpper };
      if (hy >= 0.80 && hy < 1.12 && ax > 0.20 && ax <= 0.41) return { region: 'armLower', label: 'ARM', mult: st.locArmLower };
      if (hy >= 0.42 && hy < 0.78 && ax <= 0.21) return { region: 'legUpper', label: 'LEG', mult: st.locLegUpper };
      if (hy >= 0.0 && hy < 0.42 && ax <= 0.20) return { region: 'legLower', label: 'LEG', mult: st.locLegLower };
      return null;
    }

    /** Exact iw5mp.exe 0x4f6890 guaranteed cone pellet for spread weapons. */
    _traceConePellet(aimYawDeg, aimPitchDeg, coneDeg, maxTraceM) {
      const eyeY = this._eyeY();
      const ry = aimYawDeg * DEG, rp = aimPitchDeg * DEG;
      const ax = Math.sin(ry) * Math.cos(rp);
      const ay = Math.sin(rp);
      const az = Math.cos(ry) * Math.cos(rp);
      const ordered = this.targets.slice().sort((a, b) => Math.hypot(a.x, a.z) - Math.hypot(b.x, b.z));
      for (const tg of ordered) {
        if (tg.deadRem > 0) continue;
        const dist = Math.hypot(tg.x, tg.z);
        if (dist > maxTraceM) continue;
        // Closest point on the soldier's torso/body to the aim ray
        const fx = tg.x / dist, fz = tg.z / dist;
        const denom = ax * fx + az * fz;
        if (denom <= 0.05) continue;
        const t = dist / denom;
        const hx = ax * t, hy = eyeY + ay * t, hz = az * t;
        const tx = fz, tz = -fx;
        const u = (hx - tg.x) * tx + (hz - tg.z) * tz;
        // Clamp closest point on soldier silhouette (|u| <= 0.28, y in [0.15..1.65])
        const cu = Math.max(-0.28, Math.min(0.28, u));
        const cy = Math.max(0.15, Math.min(1.65, hy));
        const px = tg.x + cu * tx, py = cy - eyeY, pz = tg.z + cu * tz;
        const plen = Math.hypot(px, py, pz) || 1;
        const cosAng = Math.max(-1, Math.min(1, (ax * px + ay * py + az * pz) / plen));
        const angDeg = Math.acos(cosAng) / DEG;
        if (angDeg > coneDeg) continue;
        const zone = this._hitZone(Math.abs(cu), cy) || { region: 'torsoUpper', label: 'CHEST', mult: this.stats.locTorsoUpper };
        const dmg = this._damageAt(dist, zone.mult);
        tg.decals.push({ u: cu, hy: cy });
        if (tg.decals.length > 35) tg.decals.shift();
        return { hit: true, tg, dmg, region: zone.region, label: zone.label, mult: zone.mult,
          hx: px, hy: cy, hz: pz, head: zone.region === 'head', kill: false };
      }
      return null;
    }

    _traceShot(shotYawDeg, shotPitchDeg, maxTraceM = 208.0, deferApply = false) {
      // Ray from eye (0, eyeY, 0) along (sin(y)*cos(p), sin(p), cos(y)*cos(p))
      const ry = shotYawDeg * DEG;
      const rp = shotPitchDeg * DEG;
      const dx = Math.sin(ry) * Math.cos(rp);
      const dy = Math.sin(rp);
      const dz = Math.cos(ry) * Math.cos(rp);
      if (dz <= 0.05) return { hit: false };
      const eyeY = this._eyeY();

      // Check perpendicular spray wall plane first to compute its hit distance tw
      const W = this.wall;
      let wallHit = null;
      const wDenom = dx * W.nx + dz * W.nz;
      if (wDenom < -0.05) {
        const tw = (W.cx * W.nx + W.cz * W.nz) / wDenom;
        if (tw > 0.25 && tw <= maxTraceM) {
          const wx = dx * tw;
          const wy = eyeY + dy * tw;
          const wz = dz * tw;
          const u = (wx - W.cx) * W.ux + (wz - W.cz) * W.uz;
          const v = wy - W.cy;
          if (Math.abs(u) <= W.halfW && Math.abs(v) <= W.halfH) {
            wallHit = { tw, u, v };
          }
        }
      }

      // Check soldiers nearest-first; stop if the spray wall is in front of a soldier
      const ordered = this.targets.slice().sort((a, b) => Math.hypot(a.x, a.z) - Math.hypot(b.x, b.z));
      for (const tg of ordered) {
        if (tg.deadRem > 0) continue;
        const dist = Math.hypot(tg.x, tg.z);
        if (dist > maxTraceM) continue;
        const fx = tg.x / dist, fz = tg.z / dist;
        const denom = dx * fx + dz * fz;
        if (denom <= 0.05) continue;
        const t = dist / denom;
        if (t > maxTraceM) continue;
        if (wallHit && wallHit.tw < t) break;
        const hx = dx * t;
        const hy = eyeY + dy * t;
        const hz = dz * t;
        const tx = fz, tz = -fx; // horizontal right tangent of camera-facing billboard
        const u = (hx - tg.x) * tx + (hz - tg.z) * tz;
        const zone = this._hitZone(Math.abs(u), hy);
        if (!zone) continue;

        const dmg = this._damageAt(dist, zone.mult);
        tg.decals.push({ u, hy });
        if (tg.decals.length > 35) tg.decals.shift();
        if (deferApply) {
          return { hit: true, tg, dmg, region: zone.region, label: zone.label, mult: zone.mult,
            hx, hy, hz, head: zone.region === 'head', kill: false };
        }

        const nowMs = performance.now();
        if (!tg.firstHitT) tg.firstHitT = nowMs;
        tg.shotsHit++;
        tg.hp = Math.max(0, tg.hp - dmg);
        tg.hitAge = 0;
        const isCrit = zone.region === 'head' || zone.mult > 1.05;
        const kill = tg.hp <= 0;
        if (kill) {
          const ttkMs = Math.round(nowMs - tg.firstHitT);
          tg.deadRem = 0.85;
          this.kills++;
          this.lastKill = { dist: tg.z, ttkMs, shots: tg.shotsHit, head: zone.region === 'head' };
          this.popups.push({ wx: tg.x, wy: 1.92, wz: tg.z, age: 0, kill: true,
            text: `KILL · ${ttkMs}ms · ${tg.shotsHit} shot${tg.shotsHit === 1 ? '' : 's'}` });
        } else {
          const tag = (isCrit || Math.abs(zone.mult - 1.0) > 0.005 || zone.label === 'ARM' || zone.label === 'LEG')
            ? `${zone.label} ` : '';
          this.popups.push({ wx: hx, wy: hy + 0.08, wz: hz, age: 0, head: isCrit,
            text: `${tag}-${dmg}` });
        }
        return { hit: true, head: zone.region === 'head', kill };
      }

      if (wallHit) {
        this.wallHits.push({ u: wallHit.u, v: wallHit.v });
        if (this.wallHits.length > 200) this.wallHits.shift();
      }
      return { hit: false };
    }

    /* ── 3D perspective camera projection & rendering ─────────── */

    _makeCamera(w, h) {
      const adsT = this.adsFrac * this.adsFrac * (3 - 2 * this.adsFrac);
      const { hip43, ads43 } = this._fovPair();
      const hFov43 = hip43 + (ads43 - hip43) * adsT;
      const vFov = this._codVFov(hFov43);
      const focal = (h * 0.5) / Math.tan((vFov * 0.5) * DEG);

      const camYaw = (this.yaw - this.viewAngles[1]) * DEG;
      const camPitch = (this.pitch - this.viewAngles[0]) * DEG;
      const camRoll = -this.viewAngles[2] * DEG;
      const cy = Math.cos(camYaw), sy = Math.sin(camYaw);
      const cp = Math.cos(camPitch), sp = Math.sin(camPitch);
      const cr = Math.cos(camRoll), sr = Math.sin(camRoll);
      const eyeY = this._eyeY();

      const project = (wx, wy, wz) => {
        const rx = wx;
        const ry = wy - eyeY;
        const rz = wz;
        // Rotate by -camYaw around Y
        const x1 = rx * cy - rz * sy;
        const z1 = rx * sy + rz * cy;
        // Rotate by -camPitch around X
        const y2 = ry * cp - z1 * sp;
        const z2 = ry * sp + z1 * cp;
        if (z2 < 0.25) return null;
        // Rotate by camRoll around Z
        const x3 = x1 * cr - y2 * sr;
        const y3 = x1 * sr + y2 * cr;
        return {
          x: w * 0.5 + (x3 / z2) * focal,
          y: h * 0.5 - (y3 / z2) * focal,
          z: z2,
          scale: focal / z2,
        };
      };
      return { project, focal, vFov, adsT };
    }

    _frame(now) {
      this.raf = 0;
      if (!this.active || !this.canvas.isConnected) return;
      if (document.hidden) { this.lastNow = now; this._kick(); return; }
      const dt = Math.min(0.05, Math.max(0.001, (now - (this.lastNow || now)) / 1000));
      this.lastNow = now;
      this._stepPhysics(dt);
      this._paint();
      this._kick();
    }

    _paint() {
      const c = this.canvas;
      const dpr = Math.min(2, global.devicePixelRatio || 1);
      const w = c.clientWidth || 720;
      const h = c.clientHeight || 480;
      const bw = Math.round(w * dpr), bh = Math.round(h * dpr);
      if (c.width !== bw || c.height !== bh) { c.width = bw; c.height = bh; }
      const ctx = c.getContext('2d');
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

      const t = themeColors();
      const cam = this._makeCamera(w, h);
      const P = cam.project;

      // 1. Clear previous frame & paint opaque range bay backdrop
      ctx.clearRect(0, 0, w, h);
      ctx.fillStyle = t.plot;
      ctx.fillRect(0, 0, w, h);

      // 2. 3D perspective shooting bay wireframe (floor grid, walls, yardage markers, wall rail)
      const line3d = (x1, y1, z1, x2, y2, z2) => {
        const a = P(x1, y1, z1), b = P(x2, y2, z2);
        if (!a || !b) return;
        ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y);
      };
      ctx.save();
      ctx.strokeStyle = t.lineSoft;
      ctx.lineWidth = 1;
      ctx.beginPath();
      for (let x = -18; x <= 10; x += 2) line3d(x, 0, 2, x, 0, 42);
      for (let z = 4; z <= 42; z += 2) line3d(-18, 0, z, 10, 0, z);
      // Side walls & backstop
      line3d(-18, 0, 42, -18, 4.2, 42);
      line3d(10, 0, 42, 10, 4.2, 42);
      line3d(-18, 4.2, 42, 10, 4.2, 42);
      line3d(-18, 4.2, 2, -18, 4.2, 42);
      line3d(10, 4.2, 2, 10, 4.2, 42);
      ctx.stroke();

      // Floor rail showing spray-wall track (5m..40m along -27 deg)
      ctx.strokeStyle = t.line;
      ctx.beginPath();
      for (const z of [10, 20, 35]) line3d(-10, 0, z, 10, 0, z);
      line3d(Math.sin(WALL_ANG) * WALL_DIST_MIN, 0.01, Math.cos(WALL_ANG) * WALL_DIST_MIN,
             Math.sin(WALL_ANG) * WALL_DIST_MAX, 0.01, Math.cos(WALL_ANG) * WALL_DIST_MAX);
      ctx.stroke();
      ctx.font = t.mono;
      ctx.fillStyle = t.faint;
      ctx.textAlign = 'center';
      ctx.textBaseline = 'top';
      for (const z of [10, 20, 35]) {
        const m = P(0, 0.02, z);
        if (m) ctx.fillText(z + 'm', m.x, m.y + 3);
      }
      ctx.restore();

      // 3 & 4. Draw spray wall and 3D soldier targets in proper back-to-front depth order
      const W = this.wall;
      const drawWall = () => {
        ctx.save();
        const wallPt = (u, v) => P(W.cx + u * W.ux, W.cy + v, W.cz + u * W.uz);
        const tl = wallPt(-W.halfW, W.halfH), tr = wallPt(W.halfW, W.halfH);
        const br = wallPt(W.halfW, -W.halfH), bl = wallPt(-W.halfW, -W.halfH);
        if (tl && tr && br && bl) {
          ctx.fillStyle = t.lineSoft;
          ctx.globalAlpha = 0.65;
          ctx.beginPath();
          ctx.moveTo(tl.x, tl.y); ctx.lineTo(tr.x, tr.y); ctx.lineTo(br.x, br.y); ctx.lineTo(bl.x, bl.y);
          ctx.closePath(); ctx.fill();
          ctx.globalAlpha = 0.9;
          ctx.strokeStyle = t.dim;
          ctx.lineWidth = 1.2;
          ctx.stroke();
          // Support legs to floor
          const legL0 = P(W.cx - W.halfW * 0.75 * W.ux, 0, W.cz - W.halfW * 0.75 * W.uz);
          const legL1 = wallPt(-W.halfW * 0.75, -W.halfH);
          const legR0 = P(W.cx + W.halfW * 0.75 * W.ux, 0, W.cz + W.halfW * 0.75 * W.uz);
          const legR1 = wallPt(W.halfW * 0.75, -W.halfH);
          ctx.beginPath();
          if (legL0 && legL1) { ctx.moveTo(legL0.x, legL0.y); ctx.lineTo(legL1.x, legL1.y); }
          if (legR0 && legR1) { ctx.moveTo(legR0.x, legR0.y); ctx.lineTo(legR1.x, legR1.y); }
          ctx.stroke();
          // True 3D projected bullseye rings & crosshairs on the wall plane
          ctx.strokeStyle = t.faint;
          ctx.lineWidth = 1;
          for (const r of [0.22, 0.52, 0.88]) {
            ctx.beginPath();
            let started = false;
            for (let i = 0; i <= 36; i++) {
              const a = (i / 36) * Math.PI * 2;
              const q = wallPt(Math.cos(a) * r, Math.sin(a) * r);
              if (!q) { started = false; continue; }
              if (!started) { ctx.moveTo(q.x, q.y); started = true; } else ctx.lineTo(q.x, q.y);
            }
            ctx.stroke();
          }
          const hL = wallPt(-0.95, 0), hR = wallPt(0.95, 0);
          const vB = wallPt(0, -0.95), vT = wallPt(0, 0.95);
          ctx.beginPath();
          if (hL && hR) { ctx.moveTo(hL.x, hL.y); ctx.lineTo(hR.x, hR.y); }
          if (vB && vT) { ctx.moveTo(vB.x, vB.y); ctx.lineTo(vT.x, vT.y); }
          ctx.stroke();
          const topMid = wallPt(0, W.halfH);
          if (topMid) {
            ctx.font = t.mono;
            ctx.fillStyle = t.dim;
            ctx.textAlign = 'center'; ctx.textBaseline = 'bottom';
            ctx.fillText(`SPRAY WALL · ${W.dist}m (X clear · [ ] move)`, topMid.x, topMid.y - 4);
          }
          ctx.globalAlpha = 1;
          for (const hpt of this.wallHits) {
            const hp = wallPt(hpt.u, hpt.v);
            if (!hp) continue;
            ctx.fillStyle = t.accent;
            ctx.beginPath(); ctx.arc(hp.x, hp.y, Math.max(1.8, 0.024 * hp.scale), 0, Math.PI * 2); ctx.fill();
          }
        }
        ctx.restore();
      };

      const drawTarget = (tg) => {
        const feet = P(tg.x, 0, tg.z);
        const top = P(tg.x, 1.75, tg.z);
        if (!feet || !top) return;
        const sh = Math.max(10, feet.y - top.y);
        const deadFade = tg.deadRem > 0 ? Math.max(0.12, (tg.deadRem / 0.85) * 0.35) : 1;

        ctx.save();
        ctx.globalAlpha = deadFade;
        const fig = this.figureFn ? this.figureFn(sh, t) : null;
        if (fig && fig.canvas) {
          ctx.drawImage(fig.canvas, feet.x - fig.w * 0.5, top.y, fig.w, sh);
        } else {
          const bw2 = sh * 0.27;
          ctx.fillStyle = t.dim; ctx.globalAlpha = deadFade * 0.18;
          ctx.fillRect(feet.x - bw2 * 0.5, top.y + sh * 0.18, bw2, sh * 0.82);
          ctx.beginPath(); ctx.arc(feet.x, top.y + sh * 0.09, sh * 0.075, 0, Math.PI * 2); ctx.fill();
          ctx.globalAlpha = deadFade * 0.65;
          ctx.strokeStyle = t.dim; ctx.lineWidth = 1.2;
          ctx.strokeRect(feet.x - bw2 * 0.5, top.y + sh * 0.18, bw2, sh * 0.82);
          ctx.beginPath(); ctx.arc(feet.x, top.y + sh * 0.09, sh * 0.075, 0, Math.PI * 2); ctx.stroke();
        }
        // Hit flash tint
        if (tg.hitAge < 0.09 && tg.deadRem <= 0) {
          ctx.globalAlpha = (1 - tg.hitAge / 0.09) * 0.28;
          ctx.fillStyle = t.accent;
          ctx.fillRect(feet.x - sh * 0.16, top.y, sh * 0.32, sh);
        }
        // Bullet decals on this soldier (camera-facing billboard plane)
        ctx.globalAlpha = deadFade * 0.9;
        ctx.fillStyle = t.accent;
        const tdist = Math.hypot(tg.x, tg.z) || 1;
        const btx = tg.z / tdist, btz = -tg.x / tdist;
        for (const d of tg.decals) {
          const uOff = d.u !== undefined ? d.u : (d.rx || 0);
          const dp = P(tg.x + uOff * btx, d.hy, tg.z + uOff * btz);
          if (!dp) continue;
          ctx.beginPath(); ctx.arc(dp.x, dp.y, Math.max(1.6, 0.022 * dp.scale), 0, Math.PI * 2); ctx.fill();
        }

        // HP bar + range label above target
        ctx.globalAlpha = 1;
        const barW = Math.max(32, Math.min(72, sh * 0.36));
        const bx = feet.x - barW * 0.5;
        const by = top.y - 12;
        ctx.fillStyle = t.lineSoft;
        ctx.fillRect(bx, by, barW, 4);
        ctx.fillStyle = tg.hp > 35 ? t.accent : '#e2585f';
        ctx.fillRect(bx, by, barW * (tg.hp / tg.maxHp), 4);
        ctx.font = t.mono;
        ctx.fillStyle = t.dim;
        ctx.textAlign = 'center'; ctx.textBaseline = 'bottom';
        ctx.fillText(tg.label + (tg.deadRem > 0 ? ' · DOWN' : ''), feet.x, by - 3);
        ctx.restore();
      };

      const items = this.targets.map((tg) => ({ dist: Math.hypot(tg.x, tg.z), draw: () => drawTarget(tg) }));
      items.push({ dist: W.dist, draw: drawWall });
      items.sort((a, b) => b.dist - a.dist);
      for (const it of items) it.draw();

      // 5. Floating damage / kill popups
      ctx.save();
      ctx.font = t.mono;
      ctx.textAlign = 'center'; ctx.textBaseline = 'bottom';
      for (const pop of this.popups) {
        const pp = P(pop.wx, pop.wy + pop.age * 0.35, pop.wz);
        if (!pp) continue;
        ctx.globalAlpha = Math.max(0, 1 - pop.age / 1.15);
        ctx.fillStyle = pop.kill ? t.accent : pop.head ? '#ff5c5c' : t.text;
        ctx.fillText(pop.text, pp.x, pp.y);
      }
      ctx.restore();

      // 6. Muzzle flash bloom
      const impulse = this.lastShotAge < 0.09 ? Math.exp(-this.lastShotAge / 0.022) : 0;
      const cx = w * 0.5, cy = h * 0.5;
      if (this.lastShotAge < 0.04) {
        const fa = (1 - this.lastShotAge / 0.04) * (this.silenced ? 0.14 : 0.32);
        const fx = cx + (1 - cam.adsT) * w * 0.14;
        const fy = cy + (1 - cam.adsT) * h * 0.12;
        const rad = 28 + 38 * fa;
        const grad = ctx.createRadialGradient(fx, fy, 1, fx, fy, rad);
        grad.addColorStop(0, t.accent);
        grad.addColorStop(1, 'transparent');
        ctx.save();
        ctx.globalAlpha = fa;
        ctx.fillStyle = grad;
        ctx.beginPath(); ctx.arc(fx, fy, rad, 0, Math.PI * 2); ctx.fill();
        ctx.restore();
      }

      // 7. Real 3D first-person weapon model (GunSight3D)
      const g3d = (this.model3d && this.model3d.mesh && global.GunSight3D)
        ? global.GunSight3D.shared() : null;
      const gunRight = -this.gunAngles[1];
      const gunUp = -this.gunAngles[0];
      const idleBobX = this.idleSwayX;
      const idleBobY = this.idleSwayY;
      // Hipfire stance viewmodel offset fades to 0 by 50% ADS (exact 0x43a830)
      const hipOfsFade = Math.max(0, 1 - 2 * this.adsFrac);
      const reloadFrac = this.reloadRem > 0 && this.reloadTotal > 0
        ? (1 - this.reloadRem / this.reloadTotal) : 0;
      const sniperOverlay = !!(
        this.adsFrac >= 0.85 && this.model3d && this.model3d.adsOverlayShader && this.reloadRem <= 0
      );
      if (g3d && !sniperOverlay) {
        const { hip43, ads43 } = this._fovPair();
        // Scale barrel whip with the gun's actual recoil energy (hard-kicking
        // rifles like AK-47 jump harder than low-kick SMGs/ACR).
        const s = this.stats;
        const kickEnergy = s
          ? (Math.max(Math.abs(s.adsPitch[0]), Math.abs(s.adsPitch[1]))
             + Math.max(Math.abs(s.adsGunPitch[0]), Math.abs(s.adsGunPitch[1]))) / 75
          : 1.0;
        const barrelKickDeg = Math.max(1.2, Math.min(4.8, 1.8 * kickEnergy));
        const fireAnim = this.adsFrac > 0.5
          ? (this.model3d.adsFireAnim || this.model3d.hipFireAnim || null)
          : (this.model3d.hipFireAnim || this.model3d.adsFireAnim || null);
        const cv3d = g3d.render(this.model3d, {
          w, h, dpr,
          adsFrac: this.adsFrac,
          hipFov43: hip43,
          adsFov43: ads43,
          gunUp, gunRight,
          swayX: this.swayX + idleBobX,
          swayY: this.swayY + idleBobY,
          swayOffX: this.swayOffX,
          swayOffY: this.swayOffY,
          stanceOffF: this.stanceOfs[0] * hipOfsFade,
          stanceOffR: this.stanceOfs[1] * hipOfsFade,
          stanceOffU: this.stanceOfs[2] * hipOfsFade,
          fireAnim,
          shotAge: this.lastShotAge,
          barrelKickDeg,
          reloadFrac,
          impulse,
          color: t.accent, bg: t.plot, hot: t.hot, centerFrac: 0.5,
        });
        if (cv3d) ctx.drawImage(cv3d, 0, 0, w, h);
      }

      // 8. Reticle: sniper scope overlay, 3D optic reticle (red dot / aperture / telescopic), or hipfire crosshair
      const ppd = (h * 0.5) / (cam.vFov * 0.5);
      if (sniperOverlay) {
        const alpha = Math.min(1, (this.adsFrac - 0.85) / 0.12);
        const sx = cx + (gunRight + this.swayX + idleBobX) * ppd;
        const sy = cy - (gunUp + this.swayY + idleBobY) * ppd;
        const scopeR = Math.min(w, h) * 0.43;
        ctx.save();
        ctx.globalAlpha = alpha;
        // Darkened periphery outside the circular scope aperture.
        ctx.fillStyle = '#050607';
        ctx.beginPath();
        ctx.rect(0, 0, w, h);
        ctx.arc(sx, sy, scopeR, 0, Math.PI * 2, true);
        ctx.fill('evenodd');
        // Scope rim ring & classic WWII post crosshair.
        ctx.strokeStyle = t.dim;
        ctx.lineWidth = 2.2;
        ctx.beginPath();
        ctx.arc(sx, sy, scopeR, 0, Math.PI * 2);
        ctx.stroke();
        ctx.beginPath();
        ctx.arc(sx, sy, scopeR, 0, Math.PI * 2);
        ctx.clip();
        ctx.strokeStyle = t.text;
        ctx.lineWidth = 1;
        ctx.globalAlpha = alpha * 0.85;
        ctx.beginPath();
        ctx.moveTo(sx - scopeR, sy); ctx.lineTo(sx + scopeR, sy);
        ctx.moveTo(sx, sy - scopeR); ctx.lineTo(sx, sy + scopeR);
        ctx.stroke();
        ctx.strokeStyle = t.accent;
        ctx.lineWidth = 2.6;
        const postGap = scopeR * 0.18;
        ctx.beginPath();
        ctx.moveTo(sx - scopeR, sy); ctx.lineTo(sx - postGap, sy);
        ctx.moveTo(sx + postGap, sy); ctx.lineTo(sx + scopeR, sy);
        ctx.moveTo(sx, sy + postGap); ctx.lineTo(sx, sy + scopeR);
        ctx.stroke();
        ctx.restore();
      } else if (this.adsFrac > 0.75 && this.model3d && this.model3d.hasOptic && this.reloadRem <= 0) {
        const ret = g3d && g3d.lastReticle;
        const kind = (ret && ret.kind) || this.model3d.opticKind || 'reddot';
        const sx = ret ? ret.x : (cx + (gunRight + this.swayX + idleBobX) * ppd);
        const sy = ret ? ret.y : (cy - (gunUp + this.swayY + idleBobY) * ppd);
        const alpha = (this.adsFrac - 0.75) / 0.25;
        const lr = ret ? ret.lensR : 28;
        ctx.save();
        if (ret) {
          ctx.beginPath();
          ctx.arc(ret.lensX, ret.lensY, lr, 0, Math.PI * 2);
          ctx.clip();
        }
        if (kind === 'aperture') {
          // WaW Aperture Sight: crisp fine crosshair + tiny center aiming dot.
          ctx.strokeStyle = t.accent;
          ctx.globalAlpha = alpha * 0.65;
          ctx.lineWidth = 1.1;
          const arm = Math.max(12, lr * 0.85);
          const gap = 3.5;
          ctx.beginPath();
          ctx.moveTo(sx - arm, sy); ctx.lineTo(sx - gap, sy);
          ctx.moveTo(sx + gap, sy); ctx.lineTo(sx + arm, sy);
          ctx.moveTo(sx, sy - arm); ctx.lineTo(sx, sy - gap);
          ctx.moveTo(sx, sy + gap); ctx.lineTo(sx, sy + arm);
          ctx.stroke();
          ctx.fillStyle = t.accent;
          ctx.globalAlpha = alpha * 0.95;
          ctx.beginPath(); ctx.arc(sx, sy, 1.8, 0, Math.PI * 2); ctx.fill();
        } else if (kind === 'telescopic') {
          // WaW Telescopic Sight: fine crosshair + thick German three-post stadia.
          const arm = Math.max(16, lr * 1.1);
          const postGap = Math.max(6, lr * 0.26);
          ctx.strokeStyle = t.text;
          ctx.globalAlpha = alpha * 0.6;
          ctx.lineWidth = 1;
          ctx.beginPath();
          ctx.moveTo(sx - arm, sy); ctx.lineTo(sx + arm, sy);
          ctx.moveTo(sx, sy - arm); ctx.lineTo(sx, sy + arm);
          ctx.stroke();
          ctx.strokeStyle = t.accent;
          ctx.globalAlpha = alpha * 0.9;
          ctx.lineWidth = 2.2;
          ctx.beginPath();
          ctx.moveTo(sx - arm, sy); ctx.lineTo(sx - postGap, sy);
          ctx.moveTo(sx + postGap, sy); ctx.lineTo(sx + arm, sy);
          ctx.moveTo(sx, sy + postGap); ctx.lineTo(sx, sy + arm);
          ctx.stroke();
        } else {
          // IW5 reflex / red dot.
          ctx.fillStyle = t.accent;
          ctx.globalAlpha = alpha * 0.28;
          ctx.beginPath(); ctx.arc(sx, sy, 6.5, 0, Math.PI * 2); ctx.fill();
          ctx.globalAlpha = alpha;
          ctx.beginPath(); ctx.arc(sx, sy, 2.5, 0, Math.PI * 2); ctx.fill();
        }
        ctx.restore();
      }
      if (this.adsFrac < 0.85 && this.reloadRem <= 0) {
        const alpha = Math.max(0, 1 - this.adsFrac / 0.85);
        const cone = this.stats ? this._currentConeDeg(true) : 2.0;
        const gap = Math.max(6, cone * ppd);
        const len = 13;
        ctx.save();
        ctx.strokeStyle = t.accent;
        ctx.globalAlpha = alpha * 0.9;
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.moveTo(cx, cy - gap); ctx.lineTo(cx, cy - gap - len);
        ctx.moveTo(cx, cy + gap); ctx.lineTo(cx, cy + gap + len);
        ctx.moveTo(cx - gap, cy); ctx.lineTo(cx - gap - len, cy);
        ctx.moveTo(cx + gap, cy); ctx.lineTo(cx + gap + len, cy);
        ctx.stroke();
        ctx.restore();
      }

      // 9. Classic CoD X hitmarker
      if (this.hitmarker.age < 0.14) {
        const a = 1 - this.hitmarker.age / 0.14;
        const r0 = 6, r1 = this.hitmarker.kill ? 15 : 12;
        ctx.save();
        ctx.strokeStyle = this.hitmarker.kill || this.hitmarker.head ? '#ff4a4a' : t.text;
        ctx.globalAlpha = a;
        ctx.lineWidth = this.hitmarker.kill ? 2.4 : 1.8;
        ctx.beginPath();
        ctx.moveTo(cx - r1, cy - r1); ctx.lineTo(cx - r0, cy - r0);
        ctx.moveTo(cx + r1, cy - r1); ctx.lineTo(cx + r0, cy - r0);
        ctx.moveTo(cx - r1, cy + r1); ctx.lineTo(cx - r0, cy + r0);
        ctx.moveTo(cx + r1, cy + r1); ctx.lineTo(cx + r0, cy + r0);
        ctx.stroke();
        ctx.restore();
      }

      // 10. Reload progress bar
      if (this.reloadRem > 0 && this.reloadTotal > 0) {
        const rw = 120, rx = cx - rw * 0.5, ry = cy + 44;
        ctx.save();
        ctx.fillStyle = t.lineSoft;
        ctx.fillRect(rx, ry, rw, 5);
        ctx.fillStyle = t.accent;
        ctx.fillRect(rx, ry, rw * reloadFrac, 5);
        ctx.font = t.mono; ctx.fillStyle = t.text;
        ctx.textAlign = 'center'; ctx.textBaseline = 'bottom';
        ctx.fillText(`RELOADING · ${this.reloadRem.toFixed(1)}s`, cx, ry - 4);
        ctx.restore();
      }

      // 11. Range HUD (weapon + ammo + live metrics + controls hint)
      ctx.save();
      const px = 18, py = 14;
      ctx.font = t.mono;
      ctx.textAlign = 'left'; ctx.textBaseline = 'top';
      ctx.fillStyle = t.text;
      ctx.fillText(this.weaponLabel, px, py);
      if (this.stats) {
        const rpm = Math.round(60 / this.stats.cycleTime);
        const stanceLbl = this.stance.toUpperCase();
        const hipDeg = this._currentConeDeg(true).toFixed(1);
        ctx.fillStyle = t.dim;
        ctx.fillText(
          `${rpm} rpm · ADS ${Math.round(this.stats.adsTransIn * 1000)}ms · ${stanceLbl} · hip ${hipDeg}° · wall ${this.wall.dist}m`,
          px, py + 15
        );
      }

      // Top-right accuracy & last kill TTK
      ctx.textAlign = 'right';
      const acc = this.totalFired > 0 ? Math.round((this.totalHits / this.totalFired) * 100) : 0;
      ctx.fillStyle = t.dim;
      ctx.fillText(`KILLS ${this.kills} · ACC ${acc}%`, w - px, py);
      if (this.lastKill) {
        ctx.fillStyle = t.accent;
        ctx.fillText(`LAST ${this.lastKill.dist}m · ${this.lastKill.ttkMs}ms (${this.lastKill.shots} shots)`, w - px, py + 15);
      }

      // Bottom-right ammo counter
      ctx.textBaseline = 'bottom';
      ctx.font = t.monoLg;
      const clip = this.stats ? this.stats.clipSize : 30;
      if (this.unlimitedAmmo) {
        ctx.fillStyle = t.accent;
        ctx.fillText(`∞ / ${clip}`, w - px, h - py);
      } else {
        ctx.fillStyle = this.ammo <= Math.ceil(clip * 0.25) ? '#ff5c5c' : t.text;
        ctx.fillText(`${this.ammo} / ${clip}`, w - px, h - py);
      }

      // Bottom-left prompt / live kick telemetry
      ctx.textAlign = 'left';
      ctx.font = t.mono;
      if (!this.locked) {
        ctx.fillStyle = t.accent;
        ctx.fillText('CLICK TO LOCK · LMB FIRE · RMB ADS · C CROUCH · Z/CTRL PRONE · [ ] WALL · R RELOAD', px, h - py);
      } else {
        const fmt = (v) => (v >= 0 ? '+' : '') + v.toFixed(2) + '°';
        ctx.fillStyle = t.dim;
        ctx.fillText(`ESC UNLOCK · ${this.stance.toUpperCase()} · wall ${this.wall.dist}m · real ${fmt(-this.viewAngles[0])}↑  vis ${fmt(gunUp)}↑`, px, h - py);
      }
      ctx.restore();
    }
  }

  global.ShootingRange = ShootingRange;
})(window);
