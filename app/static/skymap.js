/* ==========================================================================
   星镜 AstroLens — interactive sky chart  (canvas 2D, no dependencies)

   Projection: stereographic. Two reference frames:
     eq  — centre is (RA, Dec); east is drawn to the LEFT, as on a real chart
     alt — centre is (azimuth, altitude); azimuth increases to the right

   The client owns pan / zoom / time so interaction never waits on the network.
   The server only supplies *objects* (stars, DSOs, solar-system bodies); the
   constellation figures, Chinese constellation names and the Milky Way come
   from /api/sky/static once and are culled client-side.
   ========================================================================== */
'use strict';

const SkyMap = (() => {
  const D2R = Math.PI / 180, R2D = 180 / Math.PI;
  const TAU = Math.PI * 2;

  /* spectral class index 0..6 -> colour (O B A F G K M) */
  const SPECTRAL = ['#9db4ff', '#aec4ff', '#d3dcff', '#f4f6ff',
                    '#fff3e2', '#ffd7a8', '#ffab74'];

  const DSO_STYLE = {
    galaxy: { c: '#8fb8ff', s: 'ellipse' },
    glob:   { c: '#ffd479', s: 'circle' },
    open:   { c: '#ffe9a8', s: 'dashed' },
    pn:     { c: '#7ff0d4', s: 'circle' },
    neb:    { c: '#ff9ec4', s: 'square' },
    dark:   { c: '#b6a6ff', s: 'square' },
    other:  { c: '#c9d4e6', s: 'dot' },
  };

  /* waning phases: the lit limb faces the other way */
  const WANING = /下弦|残月|亏/;

  const el = {};
  let ctx = null, W = 0, H = 0, dpr = 1, raf = 0, needDraw = false;

  const st = {
    mode: 'eq',
    ra: 83.82, dec: -5.39,        // equatorial centre (kept valid in both modes)
    az: 180, alt: 40,             // horizontal centre
    fov: 60,                      // vertical field of view in degrees
    mag: 6.5,
    lat: 39.9042, lon: 116.4074,
    time: Date.now() / 1000,
    live: true,
    layers: {
      lines: true, cnames: true, starnames: true, dso: true, dsonames: true,
      mw: true, planets: true, grid: false, horizon: true, frame: false,
    },
    equip: null,
    framing: null,
    survey: 'none', surveyOffline: false,
    selected: null,
  };

  const data = { stars: null, dsos: [], solar: [], labelMap: null };
  const staticSky = { figures: [], names: [], mw: [], ready: false };

  let fetchKey = { ra: -999, dec: -999, fov: 0, mag: 0 };
  let inFlight = false, pending = false;
  let drag = null, pinch = null, downPt = null;
  let surveyImage = null, surveyMeta = null, surveyWanted = '', surveyTimer = null, surveyBusy = false;
  let surveyNotice = '';

  /* =========================================================== trigonometry */
  const jdOf = dtSec => dtSec / 86400 + 2440587.5;

  /* IAU-1976 precession of the equinoxes. Catalogue positions are J2000
     (ICRS ~ FK5 J2000) while the horizon frame is mean-of-date; skipping this
     would tilt the alt/az view by ~0.37 deg in 2026 — invisible on a wide
     chart, but wrong for "is it up yet", for the altitude readout, and for
     matching the astropy-computed positions the API returns. */
  let _precKey = null, _prec = null;
  function precessionAngles(jdTo) {
    const key = Math.round(jdTo * 4) / 4;            // cached per 6 hours
    if (_precKey === key) return _prec;
    const t = (key - 2451545.0) / 36525.0, t2 = t * t, t3 = t2 * t;
    _prec = {
      zeta: (2306.2181 * t + 0.30188 * t2 + 0.017998 * t3) / 3600,
      z: (2306.2181 * t + 1.09468 * t2 + 0.018203 * t3) / 3600,
      theta: (2004.3109 * t - 0.42665 * t2 - 0.041833 * t3) / 3600,
    };
    _precKey = key;
    return _prec;
  }

  /* back=false: J2000 -> mean of date;  back=true: the reverse rotation */
  function precess(raDeg, decDeg, jdTo, back) {
    const p = precessionAngles(jdTo), s = back ? -1 : 1;
    const zeta = p.zeta * s * D2R, z = p.z * s, th = p.theta * s * D2R;
    const a = raDeg * D2R, d = decDeg * D2R;
    const cd = Math.cos(d), sd = Math.sin(d), ca = Math.cos(a + zeta);
    const A = cd * Math.sin(a + zeta);
    const B = Math.cos(th) * cd * ca - Math.sin(th) * sd;
    const C = Math.sin(th) * cd * ca + Math.cos(th) * sd;
    return {
      ra: (Math.atan2(A, B) * R2D + z + 360) % 360,
      dec: Math.asin(Math.max(-1, Math.min(1, C))) * R2D,
    };
  }

  function lst(dtSec, lonDeg) {
    const jd = jdOf(dtSec);
    const T = (jd - 2451545.0) / 36525.0;
    const gmst = 280.46061837 + 360.98564736629 * (jd - 2451545.0)
               + 0.000387933 * T * T;
    return ((gmst + lonDeg) % 360 + 360) % 360;
  }

  function altazOf(raDeg, decDeg, dtSec, lat, lon) {
    const q = precess(raDeg, decDeg, jdOf(dtSec), false);
    const H = (((lst(dtSec, lon) - q.ra) % 360) + 540) % 360 - 180;
    const h = H * D2R, d = q.dec * D2R, p = lat * D2R;
    const sinAlt = Math.sin(d) * Math.sin(p) + Math.cos(d) * Math.cos(p) * Math.cos(h);
    const alt = Math.asin(Math.max(-1, Math.min(1, sinAlt))) * R2D;
    // azimuth measured from north, increasing eastward; the atan2 already puts
    // H = 0 (on the meridian) due south, so no extra 180 deg here
    let az = Math.atan2(-Math.sin(h) * Math.cos(d),
      Math.sin(d) * Math.cos(p) - Math.cos(d) * Math.sin(p) * Math.cos(h)) * R2D;
    az = ((az % 360) + 360) % 360;
    return { alt, az };
  }

  /* returns J2000 RA/Dec, the frame everything else in the app speaks */
  function radecOfAltAz(altDeg, azDeg, dtSec, lat, lon) {
    const alt = altDeg * D2R, az = azDeg * D2R, p = lat * D2R;
    const dec = Math.asin(Math.max(-1, Math.min(1,
      Math.sin(alt) * Math.sin(p) + Math.cos(alt) * Math.cos(p) * Math.cos(az)))) * R2D;
    const H = Math.atan2(-Math.cos(alt) * Math.sin(az),
      Math.sin(alt) * Math.cos(p) - Math.cos(alt) * Math.sin(p) * Math.cos(az)) * R2D;
    const raDate = ((lst(dtSec, lon) - H) % 360 + 360) % 360;
    return precess(raDate, dec, jdOf(dtSec), true);
  }

  /* stereographic projection around (a0, b0); returns tangent-plane [x, y] */
  let _cosc = 1;
  function project(a0, b0, a, b) {
    const d0 = b0 * D2R, d = b * D2R, dl = (a - a0) * D2R;
    const cosc = Math.sin(d) * Math.sin(d0) + Math.cos(d) * Math.cos(d0) * Math.cos(dl);
    _cosc = cosc;
    if (cosc <= -0.985) return null;
    const k = 2 / (1 + cosc);
    return [k * Math.cos(d) * Math.sin(dl),
            k * (Math.cos(d0) * Math.sin(d) - Math.sin(d0) * Math.cos(d) * Math.cos(dl))];
  }

  const parity = () => (st.mode === 'eq' ? -1 : 1);   // eq charts: east to the left
  const centre = () => (st.mode === 'eq' ? [st.ra, st.dec] : [st.az, st.alt]);
  const scale = () => (Math.min(W, H) / 2) / (2 * Math.tan(st.fov * D2R / 4));

  /* tangent-plane coords -> screen */
  function t2s(p) {
    const s = scale();
    return [W / 2 + parity() * p[0] * s, H / 2 - p[1] * s];
  }

  /* (axisA, axisB) in the current frame -> screen, no visibility test */
  function screenAB(a, b) {
    const [a0, b0] = centre();
    const p = project(a0, b0, a, b);
    return p ? t2s(p) : null;
  }

  /* RA/Dec -> screen. Adds `.alt` (may be null) for horizon-aware drawing. */
  function screenOf(ra, dec) {
    if (st.mode === 'eq') {
      const p = screenAB(ra, dec);
      if (!p) return null;
      p.alt = null;
      return p;
    }
    const aa = altazOf(ra, dec, st.time, st.lat, st.lon);
    const p = screenAB(aa.az, aa.alt);
    if (!p) return null;
    p.alt = aa.alt;
    p.az = aa.az;
    return p;
  }

  /* screen -> RA/Dec (used by "click to read the sky") */
  function screenToSky(sx, sy) {
    const [a0, b0] = centre();
    const s = scale(), par = parity();
    const x = (sx - W / 2) / s / par, y = (H / 2 - sy) / s;
    const r = Math.hypot(x, y);
    if (r < 1e-9) {
      return st.mode === 'eq' ? { ra: a0, dec: b0 }
        : radecOfAltAz(b0, a0, st.time, st.lat, st.lon);
    }
    const c = 2 * Math.atan(r / 2), sinc = Math.sin(c), cosc = Math.cos(c);
    const d0 = b0 * D2R;
    const b = Math.asin(cosc * Math.sin(d0) + (y * sinc * Math.cos(d0)) / r) * R2D;
    const a = a0 + Math.atan2(x * sinc,
      r * Math.cos(d0) * cosc - y * Math.sin(d0) * sinc) * R2D;
    const aWrap = ((a % 360) + 360) % 360;
    if (st.mode === 'eq') return { ra: aWrap, dec: b };
    return radecOfAltAz(b, aWrap, st.time, st.lat, st.lon);
  }

  /* ============================================================== painting */
  function clear() {
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.fillStyle = '#02040a';
    ctx.fillRect(0, 0, W, H);
  }

  function drawMilkyWay() {
    if (!st.layers.mw || !staticSky.mw.length) return;
    const [a0, b0] = centre();
    const span = Math.min(92, st.fov * 0.85);
    ctx.save();
    ctx.fillStyle = 'rgba(158,186,238,.055)';
    ctx.strokeStyle = 'rgba(158,186,238,.07)';
    ctx.lineWidth = 0.6;
    let drawn = 0;
    for (const poly of staticSky.mw) {
      // cheap bounding-box reject before touching any point
      if (poly.bb) {
        if (poly.bb.d1 > b0 + span || poly.bb.d0 < b0 - span) continue;
        if (!raWithin(poly.bb.r0, poly.bb.r1, a0, span)) continue;
      }
      const pts = poly.pts;
      ctx.beginPath();
      let started = false, bad = false;
      for (let i = 0; i < pts.length; i += 2) {
        const p = project(a0, b0, pts[i], pts[i + 1]);
        if (!p) { bad = true; started = false; continue; }
        const q = t2s(p);
        if (!started) { ctx.moveTo(q[0], q[1]); started = true; }
        else ctx.lineTo(q[0], q[1]);
      }
      if (bad) { ctx.stroke(); continue; }
      ctx.closePath();
      ctx.fill();
      ctx.stroke();
      drawn++;
    }
    ctx.restore();
    return drawn;
  }

  function raWithin(r0, r1, a0, span) {
    if (r1 - r0 >= 360) return true;
    const lo = ((r0 - span) % 360 + 360) % 360, hi = ((r1 + span) % 360 + 360) % 360;
    if (lo <= hi) return a0 >= lo && a0 <= hi;
    return a0 >= lo || a0 <= hi;
  }

  function drawGrid() {
    if (!st.layers.grid) return;
    const step = st.fov > 90 ? 30 : st.fov > 40 ? 15 : st.fov > 15 ? 5
               : st.fov > 5 ? 2 : 0.5;
    const bStep = st.fov > 90 ? 30 : st.fov > 40 ? 15 : st.fov > 15 ? 5 : 1;
    ctx.save();
    ctx.strokeStyle = 'rgba(114,185,255,.12)';
    ctx.lineWidth = 0.6;
    ctx.beginPath();
    // constant b (dec or alt)
    for (let b = Math.ceil(-90 / bStep) * bStep; b <= 90; b += bStep) {
      let started = false;
      for (let a = 0; a <= 360; a += 3) {
        const p = screenAB(a, b);
        if (!p) { started = false; continue; }
        if (!started) { ctx.moveTo(p[0], p[1]); started = true; }
        else ctx.lineTo(p[0], p[1]);
      }
    }
    // constant a (ra or az)
    for (let a = 0; a < 360; a += step) {
      let started = false;
      for (let b = -90; b <= 90; b += 3) {
        const p = screenAB(a, b);
        if (!p) { started = false; continue; }
        if (!started) { ctx.moveTo(p[0], p[1]); started = true; }
        else ctx.lineTo(p[0], p[1]);
      }
    }
    ctx.stroke();
    ctx.restore();
  }

  /* the alt=0 great circle, sampled in the current frame */
  function horizonSamples() {
    const out = [];
    for (let az = 0; az <= 360; az += 3) {
      let a, b;
      if (st.mode === 'alt') { a = az; b = 0; }
      else { const eq = radecOfAltAz(0, az, st.time, st.lat, st.lon); a = eq.ra; b = eq.dec; }
      const p = screenAB(a, b);
      out.push({ az, p });
    }
    return out;
  }

  function drawHorizon() {
    if (!st.layers.horizon) return;
    const samples = horizonSamples();

    /* Shade the half of the sky that is under the horizon. In the projection
       the horizon is a circle, so fit one through three samples and fill it
       with the even-odd rule against the canvas rectangle. */
    const fit = circleFrom(samples.map(s => s.p).filter(Boolean));
    if (fit && fit.r < 40 * scale()) {
      ctx.save();
      ctx.beginPath();
      if (st.alt >= 0 && st.mode === 'alt') {
        ctx.rect(0, 0, W, H);
        ctx.arc(fit.x, fit.y, fit.r, 0, TAU);
        ctx.fillStyle = 'rgba(4,6,12,.55)';
        ctx.fill('evenodd');
      } else if (st.mode === 'alt') {
        ctx.arc(fit.x, fit.y, fit.r, 0, TAU);
        ctx.fillStyle = 'rgba(4,6,12,.55)';
        ctx.fill();
      }
      ctx.restore();
    }

    ctx.save();
    ctx.strokeStyle = 'rgba(255,201,120,.34)';
    ctx.lineWidth = 1.2;
    ctx.beginPath();
    let started = false;
    for (const s of samples) {
      if (!s.p) { started = false; continue; }
      if (!started) { ctx.moveTo(s.p[0], s.p[1]); started = true; }
      else ctx.lineTo(s.p[0], s.p[1]);
    }
    ctx.stroke();

    ctx.font = '600 11px ui-monospace,SFMono-Regular,monospace';
    ctx.fillStyle = 'rgba(255,201,120,.78)';
    ctx.textAlign = 'center';
    for (const [az, lbl] of [[0, 'N'], [90, 'E'], [180, 'S'], [270, 'W']]) {
      let a, b;
      if (st.mode === 'alt') { a = az; b = 0; }
      else { const eq = radecOfAltAz(0, az, st.time, st.lat, st.lon); a = eq.ra; b = eq.dec; }
      const p = screenAB(a, b);
      if (!p) continue;
      if (p[0] < -20 || p[0] > W + 20 || p[1] < -20 || p[1] > H + 20) continue;
      ctx.fillStyle = 'rgba(4,6,12,.72)';
      ctx.fillRect(p[0] - 9, p[1] - 15, 18, 14);
      ctx.fillStyle = 'rgba(255,201,120,.85)';
      ctx.fillText(lbl, p[0], p[1] - 4);
    }
    ctx.restore();
  }

  function circleFrom(pts) {
    if (pts.length < 3) return null;
    // pick three well-separated points
    const a = pts[0], b = pts[Math.floor(pts.length / 3)], c = pts[Math.floor(pts.length * 2 / 3)];
    const d = 2 * (a[0] * (b[1] - c[1]) + b[0] * (c[1] - a[1]) + c[0] * (a[1] - b[1]));
    if (Math.abs(d) < 1e-6) return null;
    const a2 = a[0] * a[0] + a[1] * a[1], b2 = b[0] * b[0] + b[1] * b[1],
          c2 = c[0] * c[0] + c[1] * c[1];
    const x = (a2 * (b[1] - c[1]) + b2 * (c[1] - a[1]) + c2 * (a[1] - b[1])) / d;
    const y = (a2 * (c[0] - b[0]) + b2 * (a[0] - c[0]) + c2 * (b[0] - a[0])) / d;
    return { x, y, r: Math.hypot(a[0] - x, a[1] - y) };
  }

  function drawConstellations() {
    if (!staticSky.figures.length) return;
    const [a0, b0] = centre();
    const span = Math.min(95, st.fov * 0.85);
    let drawn = 0;
    if (st.layers.lines) {
      ctx.save();
      ctx.strokeStyle = 'rgba(114,185,255,.36)';
      ctx.lineWidth = 0.9;
      ctx.beginPath();
      for (const fig of staticSky.figures) {
        if (fig.bb && (fig.bb.d1 < b0 - span || fig.bb.d0 > b0 + span)) continue;
        if (fig.bb && !raWithin(fig.bb.r0, fig.bb.r1, a0, span)) continue;
        drawn++;
        for (const seg of fig.paths) {
          let started = false;
          for (const pt of seg) {
            const p = screenOf(pt[0], pt[1]);
            if (!p) { started = false; continue; }
            if (!started) { ctx.moveTo(p[0], p[1]); started = true; }
            else ctx.lineTo(p[0], p[1]);
          }
        }
      }
      ctx.stroke();
      ctx.restore();
    }
    if (st.layers.cnames && st.fov < 110) {
      ctx.save();
      ctx.font = '12px "Noto Sans SC","Microsoft YaHei",system-ui,sans-serif';
      ctx.textAlign = 'center';
      for (const c of staticSky.names) {
        const p = screenOf(c.ra, c.dec);
        if (!p || p[0] < -40 || p[0] > W + 40 || p[1] < -20 || p[1] > H + 20) continue;
        if (p.alt !== null && p.alt < -3) continue;
        const txt = c.zh || c.name || '';
        if (!txt) continue;
        const w = ctx.measureText(txt).width;
        ctx.fillStyle = 'rgba(3,6,12,.66)';
        ctx.fillRect(p[0] - w / 2 - 4, p[1] - 10, w + 8, 14);
        ctx.fillStyle = 'rgba(114,185,255,.74)';
        ctx.fillText(txt, p[0], p[1] + 1);
      }
      ctx.restore();
    }
    return drawn;
  }

  function starRadius(mag, zoom) {
    let r = Math.max(0.55, (7.6 - mag) * 0.52) * zoom;
    return Math.min(r, 8);
  }

  function drawStars() {
    const s = data.stars;
    if (!s || !s.n) return;
    const zoom = Math.max(0.6, Math.min(3.4, 60 / st.fov));
    const hideBelow = st.layers.horizon;
    const shown = [];
    ctx.save();
    for (let i = 0; i < s.n; i++) {
      const p = screenOf(s.ra[i], s.dec[i]);
      if (!p) continue;
      if (p[0] < -20 || p[0] > W + 20 || p[1] < -20 || p[1] > H + 20) continue;
      const below = p.alt !== null && p.alt < 0;
      if (below && hideBelow) continue;
      const mag = s.mag[i];
      const r = starRadius(mag, zoom);
      const col = SPECTRAL[s.cls[i]] || SPECTRAL[3];
      if (below) ctx.globalAlpha = 0.34;
      if (mag < 2.2) {
        ctx.globalAlpha = (below ? 0.12 : 0.3);
        ctx.fillStyle = col;
        ctx.beginPath(); ctx.arc(p[0], p[1], r * 2.7, 0, TAU); ctx.fill();
        ctx.globalAlpha = below ? 0.34 : 1;
      }
      ctx.fillStyle = col;
      ctx.beginPath(); ctx.arc(p[0], p[1], r, 0, TAU); ctx.fill();
      ctx.globalAlpha = 1;
      shown.push([i, p, mag]);
    }
    ctx.restore();

    if (st.layers.starnames && st.fov < 80 && shown.length) {
      const lm = data.labelMap;
      // brightest first so the important names win the collision fight
      shown.sort((a, b) => a[2] - b[2]);
      const placed = [];
      const cut = 1.6 + Math.max(0, Math.log2(60 / Math.max(1, st.fov))) * 1.1;
      ctx.save();
      ctx.font = '10.5px "Noto Sans SC","Microsoft YaHei",system-ui,sans-serif';
      for (const [i, p, mag] of shown) {
        if (mag > cut + 2.4) continue;
        const li = lm ? lm.get(i) : undefined;
        if (li === undefined) continue;
        const zh = (s.label_zh[li] || '').trim();
        const en = (s.label[li] || '').replace(/\s+/g, ' ').trim();
        let txt = zh ? (st.fov < 30 && en ? `${zh} ${en}` : zh) : en;
        if (!txt) continue;
        if (placed.some(q => Math.abs(q[0] - p[0]) < 56 && Math.abs(q[1] - p[1]) < 13)) continue;
        placed.push([p[0], p[1]]);
        const w = ctx.measureText(txt).width;
        ctx.fillStyle = 'rgba(3,6,12,.68)';
        ctx.fillRect(p[0] + 7, p[1] - 8, w + 5, 13);
        ctx.fillStyle = 'rgba(230,238,252,.92)';
        ctx.fillText(txt, p[0] + 9, p[1] + 2);
      }
      ctx.restore();
    }
  }

  function dsoLabel(d) {
    const zh = (d.zh || '').trim();
    const lab = (d.label || d.name || '').trim();
    if (zh && zh !== lab && zh !== d.name) return `${lab} ${zh}`;
    return lab;
  }

  function drawDsos() {
    if (!st.layers.dso || !data.dsos.length) return;
    const pxPerDeg = Math.min(W, H) / st.fov;
    const shown = [];
    ctx.save();
    for (const d of data.dsos) {
      if (d.mag != null && d.mag > st.mag + 1.5) continue;
      const p = screenOf(d.ra, d.dec);
      if (!p || p[0] < -30 || p[0] > W + 30 || p[1] < -30 || p[1] > H + 30) continue;
      const below = p.alt !== null && p.alt < 0;
      if (below && st.layers.horizon) continue;
      const style = DSO_STYLE[d.symbol] || DSO_STYLE.other;
      const major = Math.max(4.5, Math.min(((d.majax || 0) * pxPerDeg) / 2, 70));
      ctx.globalAlpha = (below ? 0.3 : 1) * (d.prominence > 60 ? 0.95 : 0.6);
      ctx.strokeStyle = style.c;
      ctx.lineWidth = d.prominence > 60 ? 1.5 : 1.05;
      ctx.beginPath();
      if (style.s === 'circle') ctx.arc(p[0], p[1], major, 0, TAU);
      else if (style.s === 'square') ctx.rect(p[0] - major, p[1] - major, major * 2, major * 2);
      else if (style.s === 'dashed') { ctx.setLineDash([2.5, 2.5]); ctx.arc(p[0], p[1], major, 0, TAU); ctx.setLineDash([]); }
      else if (style.s === 'ellipse') {
        const pa = (d.pa || 0) * D2R;
        ctx.ellipse(p[0], p[1], major, Math.max(2.5, major * 0.62), pa, 0, TAU);
      } else { ctx.arc(p[0], p[1], 2, 0, TAU); }
      ctx.stroke();
      ctx.globalAlpha = 1;
      shown.push([p, d]);
    }
    ctx.restore();

    if (st.layers.dsonames && shown.length) {
      const placed = [];
      ctx.save();
      ctx.font = '10.5px ui-monospace,SFMono-Regular,monospace';
      for (const [p, d] of shown) {
        if (d.prominence < 45 && st.fov > 30) continue;
        if (placed.some(q => Math.abs(q[0] - p[0]) < 62 && Math.abs(q[1] - p[1]) < 12)) continue;
        placed.push([p[0], p[1]]);
        const txt = dsoLabel(d);
        const w = ctx.measureText(txt).width;
        ctx.fillStyle = 'rgba(3,6,12,.7)';
        ctx.fillRect(p[0] + 8, p[1] + 3, w + 5, 13);
        ctx.fillStyle = 'rgba(214,226,244,.85)';
        ctx.fillText(txt, p[0] + 10, p[1] + 13);
      }
      ctx.restore();
    }
  }

  function drawSolar() {
    if (!st.layers.planets || !data.solar.length) return;
    ctx.save();
    ctx.textAlign = 'left';
    for (const b of data.solar) {
      const p = screenOf(b.ra, b.dec);
      if (!p || p[0] < -60 || p[0] > W + 60 || p[1] < -60 || p[1] > H + 60) continue;
      const below = p.alt !== null && p.alt < 0;
      const R = b.key === 'sun' ? 11 : b.key === 'moon' ? 9 : 5.5;
      const col = b.color || '#fff';
      ctx.globalAlpha = below ? 0.4 : 1;
      if (b.key === 'sun') {
        ctx.globalAlpha = below ? 0.1 : 0.22;
        ctx.fillStyle = col;
        ctx.beginPath(); ctx.arc(p[0], p[1], R * 2.6, 0, TAU); ctx.fill();
        ctx.globalAlpha = below ? 0.4 : 1;
        ctx.beginPath(); ctx.arc(p[0], p[1], R, 0, TAU); ctx.fill();
      } else if (b.key === 'moon') {
        // dim disc, then the lit part as (limb arc + terminator ellipse)
        ctx.fillStyle = 'rgba(206,220,244,.16)';
        ctx.beginPath(); ctx.arc(p[0], p[1], R, 0, TAU); ctx.fill();
        const f = b.illum == null ? 0.5 : Math.max(0, Math.min(1, b.illum));
        const waxing = !WANING.test(b.phase || '');
        const R2 = R * (waxing ? 1 : -1);
        ctx.save();
        ctx.translate(p[0], p[1]);
        ctx.scale(R2 / R, 1);
        const w = Math.abs(1 - 2 * f) * R;
        ctx.beginPath();
        ctx.arc(0, 0, R, -Math.PI / 2, Math.PI / 2, false);
        ctx.ellipse(0, 0, w, R, 0, Math.PI / 2, -Math.PI / 2, f < 0.5);
        ctx.closePath();
        ctx.fillStyle = col;
        ctx.fill();
        ctx.restore();
      } else {
        ctx.fillStyle = col;
        ctx.beginPath(); ctx.arc(p[0], p[1], R, 0, TAU); ctx.fill();
        ctx.strokeStyle = 'rgba(0,0,0,.45)';
        ctx.lineWidth = 0.8;
        ctx.stroke();
      }
      ctx.globalAlpha = below ? 0.5 : 0.95;
      ctx.font = '11px "Noto Sans SC","Microsoft YaHei",system-ui,sans-serif';
      ctx.fillStyle = col;
      ctx.fillText(b.name + (below ? ' ↓' : ''), p[0] + R + 4, p[1] + 4);
      ctx.globalAlpha = 1;
    }
    ctx.restore();
  }

  function drawFrame() {
    if (!st.layers.frame) return;
    if (st.framing) {
      ctx.save();
      ctx.strokeStyle = 'rgba(95,214,164,.95)'; ctx.fillStyle = '#a4f3d3';
      ctx.lineWidth = 1.4; ctx.font = '11px ui-monospace,monospace';
      for (const panel of st.framing.panels) {
        const points = panel.boundary.map(p => screenOf(p[0],p[1]));
        if (points.some(p => !p)) continue;
        ctx.beginPath(); ctx.moveTo(points[0][0],points[0][1]);
        for (const p of points.slice(1)) ctx.lineTo(p[0],p[1]);
        ctx.closePath(); ctx.stroke();
        const c = screenOf(panel.ra,panel.dec);
        if (c) ctx.fillText('#'+panel.index+' · '+panel.rotation_deg.toFixed(1)+'°',c[0]+4,c[1]-5);
      }
      ctx.restore();
      return;
    }
    if (!st.equip) return;
    const fw = st.equip.fov_w_deg, fh = st.equip.fov_h_deg;
    const [a0, b0] = centre();
    const corners = [];
    for (const [da, db] of [[-fw / 2, -fh / 2], [fw / 2, -fh / 2],
                            [fw / 2, fh / 2], [-fw / 2, fh / 2]]) {
      let a, b;
      if (st.mode === 'eq') {
        a = a0 + da / Math.max(0.15, Math.cos(b0 * D2R));
        b = b0 + db;
      } else {
        a = a0 + da;
        b = b0 + db;
      }
      corners.push(screenAB(a, b));
    }
    if (corners.some(c => !c)) return;
    ctx.save();
    ctx.strokeStyle = 'rgba(95,214,164,.8)';
    ctx.lineWidth = 1.3;
    ctx.setLineDash([5, 4]);
    ctx.beginPath();
    ctx.moveTo(corners[0][0], corners[0][1]);
    for (let i = 1; i < 4; i++) ctx.lineTo(corners[i][0], corners[i][1]);
    ctx.closePath();
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.font = '10.5px ui-monospace,SFMono-Regular,monospace';
    ctx.fillStyle = 'rgba(95,214,164,.92)';
    const cap = `${(st.equip.label || '').trim()} ${fw.toFixed(2)}°×${fh.toFixed(2)}°`;
    ctx.fillText(cap, corners[0][0] + 4, corners[0][1] - 6);
    ctx.restore();
  }

  function drawSelected() {
    const sel = st.selected;
    if (!sel) return;
    const p = screenOf(sel.ra, sel.dec);
    if (!p) return;
    ctx.save();
    ctx.strokeStyle = '#ffc978';
    ctx.lineWidth = 1.4;
    ctx.beginPath(); ctx.arc(p[0], p[1], 15, 0, TAU); ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(p[0] - 22, p[1]); ctx.lineTo(p[0] - 9, p[1]);
    ctx.moveTo(p[0] + 9, p[1]); ctx.lineTo(p[0] + 22, p[1]);
    ctx.moveTo(p[0], p[1] - 22); ctx.lineTo(p[0], p[1] - 9);
    ctx.moveTo(p[0], p[1] + 9); ctx.lineTo(p[0], p[1] + 22);
    ctx.stroke();
    ctx.restore();
  }

  function fmtRA(deg) {
    const h = (((deg % 360) + 360) % 360) / 15;
    const hh = Math.floor(h), mm = Math.floor((h - hh) * 60);
    return `${String(hh).padStart(2, '0')}h${String(mm).padStart(2, '0')}m`;
  }
  function fmtDec(deg) {
    const d = Math.abs(deg), dd = Math.floor(d), mm = Math.floor((d - dd) * 60);
    return `${deg < 0 ? '−' : '+'}${String(dd).padStart(2, '0')}°${String(mm).padStart(2, '0')}′`;
  }

  function drawReadout() {
    if (!el.readout) return;
    const [a0, b0] = centre();
    const mag = `星等≤${st.mag.toFixed(1)}`;
    const fov = `视场 ${st.fov < 1 ? st.fov.toFixed(2) : st.fov.toFixed(1)}°`;
    // narrow canvases (phones hold the chart) get the short form so the
    // readout never runs under the layer box
    const narrow = W < 720;
    const n = (!narrow && data.stars && data.stars.n) ? ` · ${data.stars.n} 星` : '';
    el.readout.textContent = st.mode === 'eq'
      ? `赤经 ${fmtRA(a0)}  赤纬 ${fmtDec(b0)}   ${fov}   ${mag}${n}`
      : `方位 ${a0.toFixed(1)}°  高度 ${b0.toFixed(1)}°   ${fov}   ${mag}${n}`;
  }

  function render() {
    if (!ctx) return;
    clear();
    drawSurvey();
    drawMilkyWay();
    drawGrid();
    if (st.mode === 'eq') drawHorizon();
    drawConstellations();
    drawDsos();
    drawStars();
    drawSolar();
    if (st.mode === 'alt') drawHorizon();
    drawFrame();
    drawSelected();
    drawReadout();
  }

  function schedule() {
    queueSurvey();
    if (needDraw) return;
    needDraw = true;
    raf = requestAnimationFrame(() => { needDraw = false; render(); });
  }

  function surveyView() {
    if (st.survey === 'none' || st.mode !== 'eq' || !W || !H) return null;
    const fov = 4*Math.atan(Math.max(W,H)/(4*scale()))*R2D;
    if (fov > 30 || fov < 0.05) return null;
    const view = {survey:st.survey,ra:((st.ra%360)+360)%360,dec:st.dec,fov,cache_only:st.surveyOffline};
    view.key = [view.survey,view.ra.toFixed(6),view.dec.toFixed(6),view.fov.toFixed(6),view.cache_only].join(',');
    return view;
  }

  function noticeSurvey(message) {
    if (message === surveyNotice) return;
    surveyNotice = message;
    if (SkyMap.onSurvey) SkyMap.onSurvey(message);
  }

  function queueSurvey() {
    if (st.survey === 'none') return;
    const view = surveyView();
    if (!view) {
      noticeSurvey(st.mode === 'alt' ? '地平视角使用本地星图' : '请放大视图，底图支持最大 30° 的覆盖区域');
      return;
    }
    if (view.key === surveyWanted || surveyBusy || surveyTimer) return;
    surveyTimer = setTimeout(() => { surveyTimer = null; loadSurvey(); },700);
  }

  async function loadSurvey() {
    const view = surveyView();
    if (!view || surveyBusy || view.key === surveyWanted) return;
    surveyBusy = true; surveyWanted = view.key;
    noticeSurvey('正在读取巡天底图，本地星图仍可操作…');
    try {
      const url = `/api/surveys/cutout?survey=${encodeURIComponent(view.survey)}&ra=${view.ra.toFixed(6)}` +
        `&dec=${view.dec.toFixed(6)}&fov=${view.fov.toFixed(6)}&cache_only=${view.cache_only}`;
      const response = await fetch(url,{credentials:'same-origin'});
      const meta = await response.json();
      if (!surveyView() || surveyView().key !== view.key) return;
      if (!response.ok || !meta.ok) throw new Error(meta.message || meta.detail || '底图不可用，已保留本地星图');
      const img = await new Promise((resolve,reject) => {
        const image = new Image();
        image.onload = () => resolve(image);
        image.onerror = () => reject(new Error('底图读取失败，已保留本地星图'));
        image.src = meta.url;
      });
      if (!surveyView() || surveyView().key !== view.key) return;
      surveyImage = img; surveyMeta = meta;
      noticeSurvey((meta.cached ? '本地缓存 · ' : '已获取并缓存 · ')+meta.credit);
      schedule();
    } catch (e) {
      if (surveyView() && surveyView().key === view.key) noticeSurvey(e.message);
    } finally {
      surveyBusy = false;
      queueSurvey();
    }
  }

  function surveyPlacement(meta) {
    const side = 4*Math.tan(meta.fov*D2R/4)*scale();
    return [(W-side)/2,(H-side)/2,side,side];
  }

  function drawSurvey() {
    const view = surveyView();
    if (!view || !surveyImage || !surveyMeta || surveyMeta.survey !== st.survey ||
        angDiff(surveyMeta.ra,st.ra) > 0.000001 || Math.abs(surveyMeta.dec-st.dec) > 0.000001 ||
        surveyMeta.fov+0.000001 < view.fov) return;
    ctx.save(); ctx.globalAlpha = .8;
    ctx.drawImage(surveyImage,...surveyPlacement(surveyMeta));
    ctx.restore();
  }

  /* ============================================================ data fetch */
  function maybeFetch(force) {
    const [a0, b0] = centre();
    const moved = Math.abs(b0 - fetchKey.dec) > st.fov * 0.22 ||
                  angDiff(a0, fetchKey.ra) > st.fov * 0.22;
    const zoomed = !(st.fov > fetchKey.fov / 1.6 && st.fov < fetchKey.fov * 1.6);
    const magChanged = Math.abs(st.mag - fetchKey.mag) > 0.24;
    if (!force && !moved && !zoomed && !magChanged) return;
    if (inFlight) { pending = true; return; }
    fetchKey = { ra: a0, dec: b0, fov: st.fov, mag: st.mag };
    inFlight = true;
    const url = `/api/sky/chart?ra=${a0.toFixed(3)}&dec=${b0.toFixed(3)}` +
                `&fov=${st.fov.toFixed(2)}&mag=${st.mag.toFixed(2)}` +
                `&lat=${st.lat}&lon=${st.lon}&t=${st.time.toFixed(0)}`;
    fetch(url, { credentials: 'same-origin' })
      .then(r => r.json())
      .then(d => {
        data.stars = d.stars || null;
        data.dsos = d.dsos || [];
        data.labelMap = new Map();
        if (d.stars && d.stars.label_i) {
          for (let i = 0; i < d.stars.label_i.length; i++) data.labelMap.set(d.stars.label_i[i], i);
        }
        if (d.solar && d.solar.bodies && d.solar.bodies.length) data.solar = d.solar.bodies;
        inFlight = false;
        schedule();
        if (SkyMap.onData) SkyMap.onData(d);
        if (pending) { pending = false; maybeFetch(true); }
      })
      .catch(() => { inFlight = false; pending = false; });
  }

  function angDiff(a, b) {
    const d = Math.abs(((a - b) % 360 + 540) % 360 - 180);
    return d;
  }

  function loadStatic() {
    return fetch('/api/sky/static', { credentials: 'same-origin' })
      .then(r => r.json())
      .then(d => {
        staticSky.figures = (d.figures || []).map(f => ({ ...f, bb: bboxOfSegs(f.paths) }));
        staticSky.names = d.names || [];
        staticSky.mw = (d.milkyway || []).map(polyOf);
        staticSky.ready = true;
        schedule();
        return d;
      })
      .catch(() => null);
  }

  /* Milky Way polygons arrive as [[ra, dec], ...]; flatten to a typed array
     and pre-compute a bounding box so whole polygons can be rejected fast. */
  function polyOf(pts) {
    let r0 = 360, r1 = 0, d0 = 90, d1 = -90;
    const flat = new Float64Array(pts.length * 2);
    for (let i = 0; i < pts.length; i++) {
      const ra = pts[i][0], dec = pts[i][1];
      flat[i * 2] = ra; flat[i * 2 + 1] = dec;
      if (ra < r0) r0 = ra;
      if (ra > r1) r1 = ra;
      if (dec < d0) d0 = dec;
      if (dec > d1) d1 = dec;
    }
    return { pts: flat, bb: { r0, r1, d0, d1 } };
  }

  function bboxOfSegs(paths) {
    let r0 = 360, r1 = 0, d0 = 90, d1 = -90;
    for (const seg of paths) for (const pt of seg) {
      if (pt[0] < r0) r0 = pt[0];
      if (pt[0] > r1) r1 = pt[0];
      if (pt[1] < d0) d0 = pt[1];
      if (pt[1] > d1) d1 = pt[1];
    }
    return { r0, r1, d0, d1 };
  }

  /* =========================================================== interaction */
  function setCentre(a, b) {
    if (st.mode === 'eq') {
      st.ra = ((a % 360) + 360) % 360;
      st.dec = Math.max(-89.6, Math.min(89.6, b));
    } else {
      const alt = Math.max(-88, Math.min(88, b));
      const az = ((a % 360) + 360) % 360;
      const eq = radecOfAltAz(alt, az, st.time, st.lat, st.lon);
      st.ra = eq.ra; st.dec = eq.dec;
      st.alt = alt; st.az = az;
    }
  }

  function panBy(dxPx, dyPx) {
    const s = scale(), par = parity();
    const dthx = 2 * Math.atan((dxPx / s) / 2) * R2D;
    const dthy = 2 * Math.atan((dyPx / s) / 2) * R2D;
    const [a0, b0] = centre();
    setCentre(a0 - par * dthx, b0 + dthy);
    st.live = false;
    maybeFetch();
    schedule();
  }

  function bind() {
    const c = el.canvas;

    c.addEventListener('pointerdown', e => {
      if (e.button !== undefined && e.button !== 0 && e.pointerType === 'mouse') return;
      if (c.setPointerCapture) { try { c.setPointerCapture(e.pointerId); } catch (_) { /* ignore */ } }
      c.classList.add('drag');
      drag = { x: e.clientX, y: e.clientY };
      downPt = [e.clientX, e.clientY];
    });

    c.addEventListener('pointermove', e => {
      if (!drag) return;
      const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
      if (!dx && !dy) return;
      drag.x = e.clientX; drag.y = e.clientY;
      panBy(dx, dy);
    });

    const endDrag = e => {
      if (drag) {
        drag = null;
        c.classList.remove('drag');
        if (e && e.pointerId !== undefined && c.releasePointerCapture &&
            c.hasPointerCapture && c.hasPointerCapture(e.pointerId)) {
          try { c.releasePointerCapture(e.pointerId); } catch (_) { /* ignore */ }
        }
      }
    };
    c.addEventListener('pointerup', endDrag);
    c.addEventListener('pointercancel', endDrag);
    c.addEventListener('pointerleave', endDrag);

    c.addEventListener('wheel', e => {
      e.preventDefault();
      const dy = e.deltaMode === 1 ? e.deltaY * 16 : e.deltaY;
      setFov(st.fov * Math.exp(Math.max(-0.6, Math.min(0.6, dy * 0.0012))));
    }, { passive: false });

    c.addEventListener('pointerup', e => {
      if (!downPt) return;
      const moved = Math.hypot(e.clientX - downPt[0], e.clientY - downPt[1]);
      downPt = null;
      if (moved > 5) return;
      pick(e);
    });

    c.addEventListener('touchmove', e => {
      if (e.touches.length !== 2) return;
      e.preventDefault();
      const d = Math.hypot(e.touches[0].clientX - e.touches[1].clientX,
                           e.touches[0].clientY - e.touches[1].clientY);
      if (pinch && d > 0) setFov(st.fov * (pinch / d));
      pinch = d;
    }, { passive: false });
    c.addEventListener('touchend', () => { pinch = null; }, { passive: true });

    c.addEventListener('dblclick', e => {
      const rect = c.getBoundingClientRect();
      const sky = screenToSky(e.clientX - rect.left, e.clientY - rect.top);
      goTo(sky.ra, sky.dec, st.fov / 1.9);
    });
  }

  function setFov(f) {
    const f2 = Math.max(0.2, Math.min(150, f));
    if (Math.abs(f2 - st.fov) < 1e-4) return;
    st.fov = f2;
    maybeFetch();
    schedule();
  }

  function pick(e) {
    const rect = el.canvas.getBoundingClientRect();
    const mx = e.clientX - rect.left, my = e.clientY - rect.top;
    let best = null, bestD = 22;
    const consider = (ra, dec, obj, kind) => {
      const p = screenOf(ra, dec);
      if (!p) return;
      const d = Math.hypot(p[0] - mx, p[1] - my);
      if (d < bestD) { bestD = d; best = { ...obj, ra, dec, kind }; }
    };
    for (const b of data.solar) consider(b.ra, b.dec, b, 'planet');
    for (const d of data.dsos) consider(d.ra, d.dec, d, 'dso');
    const s = data.stars;
    if (s) {
      const lm = data.labelMap;
      for (let i = 0; i < s.n; i++) {
        if (s.mag[i] > Math.min(10, st.mag + 2)) continue;
        const li = lm ? lm.get(i) : undefined;
        consider(s.ra[i], s.dec[i], {
          name: li !== undefined ? (s.label[li] || '').replace(/\s+/g, ' ').trim() : '',
          zh: li !== undefined ? (s.label_zh[li] || '').trim() : '',
          mag: s.mag[i],
        }, 'star');
      }
    }
    if (!best) {
      const sky = screenToSky(mx, my);
      best = { kind: 'point', ra: sky.ra, dec: sky.dec };
    }
    st.selected = best;
    schedule();
    if (SkyMap.onPick) SkyMap.onPick(best);
  }

  /* ============================================================== controls */
  function setMode(m) {
    if (m !== 'eq' && m !== 'alt') return;
    if (m === st.mode) return;
    st.mode = m;
    if (m === 'alt') {
      const aa = altazOf(st.ra, st.dec, st.time, st.lat, st.lon);
      st.alt = aa.alt; st.az = aa.az;
    }
    fetchKey = { ra: -999, dec: -999, fov: 0, mag: 0 };
    maybeFetch(true);
    schedule();
  }

  function goTo(ra, dec, fov) {
    st.ra = ((ra % 360) + 360) % 360;
    st.dec = Math.max(-90, Math.min(90, dec));
    if (st.mode === 'alt') {
      const aa = altazOf(st.ra, st.dec, st.time, st.lat, st.lon);
      st.alt = aa.alt; st.az = aa.az;
    }
    if (fov) st.fov = Math.max(0.2, Math.min(150, fov));
    st.selected = null;
    st.live = false;
    fetchKey = { ra: -999, dec: -999, fov: 0, mag: 0 };
    maybeFetch(true);
    schedule();
  }

  function gotoAzAlt(az, alt, fov) {
    const eq = radecOfAltAz(alt, az, st.time, st.lat, st.lon);
    st.ra = eq.ra; st.dec = eq.dec;
    st.alt = alt; st.az = ((az % 360) + 360) % 360;
    if (fov) st.fov = Math.max(0.2, Math.min(150, fov));
    st.live = false;
    fetchKey = { ra: -999, dec: -999, fov: 0, mag: 0 };
    maybeFetch(true);
    schedule();
  }

  function setTime(ts, live) {
    st.time = ts;
    if (live !== undefined) st.live = live;
    if (st.mode === 'alt') {
      const aa = altazOf(st.ra, st.dec, st.time, st.lat, st.lon);
      st.alt = aa.alt; st.az = aa.az;
    }
    fetchKey = { ra: -999, dec: -999, fov: 0, mag: 0 };
    maybeFetch(true);
    schedule();
  }

  function setSite(lat, lon) {
    st.lat = lat; st.lon = lon;
    if (st.mode === 'alt') {
      const aa = altazOf(st.ra, st.dec, st.time, st.lat, st.lon);
      st.alt = aa.alt; st.az = aa.az;
    }
    schedule();
  }

  function setLayer(name, on) {
    if (!(name in st.layers)) return;
    st.layers[name] = !!on;
    schedule();
  }

  function setMag(m) { st.mag = m; maybeFetch(); schedule(); }
  function setEquip(e) { st.equip = e; schedule(); }

  function setFraming(frame) {
    st.framing = frame;
    if (frame) st.layers.frame = true;
    schedule();
  }

  function setSurvey(name, offline = false) {
    st.survey = name; st.surveyOffline = !!offline; surveyWanted = '';
    surveyImage = null; surveyMeta = null;
    noticeSurvey(name === 'none' ? '本地星图' : '');
    schedule();
  }

  function resize() {
    const host = el.canvas.parentElement;
    if (!host) return;
    const r = host.getBoundingClientRect();
    const w = Math.max(320, Math.round(r.width));
    const h = Math.max(260, Math.round(r.height));
    if (w === W && h === H && ctx) return;
    dpr = Math.min(window.devicePixelRatio || 1, 2);
    W = w; H = h;
    el.canvas.width = Math.round(W * dpr);
    el.canvas.height = Math.round(H * dpr);
    el.canvas.style.width = W + 'px';
    el.canvas.style.height = H + 'px';
    ctx = el.canvas.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    schedule();
  }

  function init(opts) {
    Object.assign(el, opts.els);
    resize();
    bind();
    if (window.ResizeObserver && el.canvas.parentElement) {
      new ResizeObserver(resize).observe(el.canvas.parentElement);
    } else {
      window.addEventListener('resize', resize);
    }
    loadStatic();
    maybeFetch(true);
    // a 1 Hz tick keeps "follow the sky" honest without burning frames
    setInterval(() => {
      if (!st.live) return;
      st.time = Date.now() / 1000;
      if (st.mode === 'alt') {
        const aa = altazOf(st.ra, st.dec, st.time, st.lat, st.lon);
        st.alt = aa.alt; st.az = aa.az;
      }
      if (SkyMap.onTick) SkyMap.onTick(st.time);
      schedule();
    }, 1000);
  }

  function redrawAll() {
    fetchKey = { ra: -999, dec: -999, fov: 0, mag: 0 };
    maybeFetch(true);
    schedule();
  }

  return {
    init, resize, schedule, redrawAll,
    setMode, goTo, gotoAzAlt, setTime, setSite, setFov, setLayer, setMag, setEquip,
    setFraming, setSurvey,
    onSurvey: null,
    panBy, screenToSky,
    get state() { return st; },
    get data() { return data; },
    get staticSky() { return staticSky; },
    get size() { return { W, H }; },

    /* Exposed so scripts/check_frontend.py can regression-test the projection
       and the alt/az transforms headlessly — there is no browser on the build
       machine, and this maths is exactly what must not silently break. */
    __probe: {
      project, t2s, screenOf, screenToSky, altazOf, radecOfAltAz, centre, scale,
      surveyView, surveyPlacement, loadSurvey,
      get wh() { return [W, H]; },
    },
  };
})();
