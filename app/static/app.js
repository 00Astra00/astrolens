/* ==========================================================================
   星镜 AstroLens — front end (plain ES2020, no build step)
   Views: 星图 / 解码 / 作品 / 今晚 / 天象 / 工具 / 日志 / 设置
   ========================================================================== */
'use strict';

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));

const S = {
  me: null, state: {}, file: null, current: null, authMode: 'login',
  equip: [], equipById: {}, defaults: null, plan: null, weather: null,
  events: null, solar: null, sats: null, loaded: {},
  jobWatch: 0,
  workspace: null, presets: [], savedPlans: [], activeCapture: null, editPlan: null,
  obsDraft: null, observations: [], libraryPage: 1, libraryRequest: 0,
  recommendationRequest: 0,
  framingPreview: null, framingPlans: [], frameRequest: 0, frameDirty: true,
  compareIds: [], compareRequest: 0,
};

const FILTER_SETS = {
  '1 · 亮度 L': ['L'],
  '3 · RGB': ['R', 'G', 'B'],
  '4 · LRGB': ['L', 'R', 'G', 'B'],
  '7 · LRGB+SHO': ['L', 'R', 'G', 'B', 'S', 'H', 'O'],
};

/* ------------------------------------------------------------------ utils */
function toast(msg, ms = 3600) {
  const t = $('#toast');
  t.textContent = msg;
  t.classList.add('on');
  clearTimeout(t._t);
  t._t = setTimeout(() => t.classList.remove('on'), ms);
}
function esc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, c =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}
async function api(path, opts = {}) {
  const r = await fetch(path, { credentials: 'same-origin', ...opts });
  let j = null;
  try { j = await r.json(); } catch (e) { /* non-JSON error body */ }
  if (!r.ok) {
    const msg = (j && (j.detail || j.message)) || ('HTTP ' + r.status);
    const error = new Error(typeof msg === 'string' ? msg : JSON.stringify(msg));
    error.status = r.status;
    throw error;
  }
  return j;
}
const sleep = ms => new Promise(r => setTimeout(r, ms));
function debounce(fn, ms) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; }

function fmtSize(deg) {
  if (!deg) return '—';
  const a = deg * 3600;
  if (a < 60) return a.toFixed(1) + '″';
  if (deg < 1) return (deg * 60).toFixed(1) + '′';
  return deg.toFixed(2) + '°';
}
function fmtLy(ly) {
  if (!ly) return null;
  if (ly < 1e4) return Math.round(ly).toLocaleString() + ' 光年';
  if (ly < 1e8) return (ly / 1e4).toFixed(1) + ' 万光年';
  return (ly / 1e8).toFixed(2) + ' 亿光年';
}
function fmtStamp(ts) {
  const d = new Date(ts * 1000), p = n => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ` +
         `${p(d.getHours())}:${p(d.getMinutes())}`;
}
function hms(deg) {
  if (deg == null) return '—';
  const h = (((deg % 360) + 360) % 360) / 15;
  const hh = Math.floor(h), mm = Math.floor((h - hh) * 60), ss = Math.round((((h - hh) * 60) - mm) * 60);
  return `${String(hh).padStart(2, '0')}h${String(mm).padStart(2, '0')}m${String(ss).padStart(2, '0')}s`;
}
function dms(deg) {
  if (deg == null) return '—';
  const s = deg < 0 ? '−' : '+', d = Math.abs(deg);
  const dd = Math.floor(d), mm = Math.floor((d - dd) * 60), ss = Math.round((((d - dd) * 60) - mm) * 60);
  return `${s}${String(dd).padStart(2, '0')}°${String(mm).padStart(2, '0')}′${String(ss).padStart(2, '0')}″`;
}
const coordText = (ra, dec) => `RA ${hms(ra)}  Dec ${dms(dec)}`;
const num = (v, n = 1, unit = '') => (v == null || v === '' ? '—' : Number(v).toFixed(n) + unit);
const scoreBadge = s => `<span class="badge ${s >= 75 ? 'good' : s >= 50 ? 'warn' : 'bad'}">${s}</span>`;
const isoClock = iso => {
  const d = new Date(iso);
  return isNaN(d) ? iso : d.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false });
};
const isoDate = iso => {
  const d = new Date(iso);
  return isNaN(d) ? iso : d.toLocaleDateString('zh-CN', { month: '2-digit', day: '2-digit' });
};
/* metric(label, valueHtml, cls, smallHtml) — cls: '' | hot | cool */
function metric(lbl, v, cls = '', small = '') {
  return `<div class="metric ${cls}"><div class="lbl">${esc(lbl)}</div>` +
         `<div class="v">${v}${small ? `<small>${small}</small>` : ''}</div></div>`;
}
function panel(title, lbl, body, extra = '') {
  return `<div class="panel"><div class="ph"><span class="lbl">${esc(lbl)}</span>` +
         `<h3>${esc(title)}</h3>${extra}</div><div class="pb">${body}</div></div>`;
}

/* ==================================================================== boot */
async function boot() {
  try {
    S.state = await api('/api/state');
  } catch (e) {
    toast('无法连接后端：' + e.message);
    return;
  }
  $('#maxmb').textContent = 200;
  if (localStorage.getItem('al_night') === '1') document.body.classList.add('night');
  $('#btnNight').classList.toggle('on', document.body.classList.contains('night'));
  wire();
  if (S.state.needs_setup) {
    S.authMode = 'setup';
    $('#authTitle').textContent = '首次启动 · 创建管理员账号';
    $('#authSetupHint').style.display = '';
    $('#aInviteWrap').style.display = 'none';
    $('#btnSwitch').style.display = 'none';
    $('#authModal').classList.add('on');
  } else if (!S.state.user) {
    openAuth('login');
  } else {
    S.me = S.state.user;
    onLoggedIn();
  }
}

function openAuth(mode) {
  S.authMode = mode;
  $('#authModal').classList.add('on');
  $('#authMsg').textContent = '';
  if (mode === 'login') {
    $('#authTitle').textContent = '登录星镜';
    $('#aInviteWrap').style.display = 'none';
    $('#btnSwitch').style.display = '';
    $('#btnSwitch').textContent = S.state.open_registration ? '没有账号？去注册' : '使用邀请码注册';
    $('#btnSwitch').style.display = S.state.open_registration || true ? '' : 'none';
  } else {
    $('#authTitle').textContent = '注册新账号';
    $('#aInviteWrap').style.display = S.state.open_registration ? 'none' : '';
    $('#btnSwitch').style.display = '';
    $('#btnSwitch').textContent = '已有账号？去登录';
  }
}

async function doAuth() {
  const u = $('#aUser').value.trim(), p = $('#aPass').value, inv = $('#aInvite').value.trim();
  if (!u || !p) { $('#authMsg').textContent = '请填写用户名和密码'; return; }
  const url = S.authMode === 'setup' ? '/api/setup'
    : S.authMode === 'register' ? '/api/register' : '/api/login';
  $('#btnAuth').disabled = true;
  try {
    await api(url, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username: u, password: p, invite: inv, display_name: u }),
    });
    S.authMode = 'login';
    $('#authModal').classList.remove('on');
    $('#authSetupHint').style.display = 'none';
    S.state = await api('/api/state');
    S.me = S.state.user;
    onLoggedIn();
    toast('欢迎，' + (S.me.display_name || S.me.username));
  } catch (e) {
    $('#authMsg').textContent = e.message;
  } finally {
    $('#btnAuth').disabled = false;
  }
}

async function onLoggedIn() {
  restoreSite();
  try {
    S.workspace = await api('/api/workspace');
    const site = S.workspace.sites.find(s => s.id === S.workspace.selection.site_id);
    if (site) applySiteProfile(site);
  } catch (e) { toast('个人档案暂不可用：' + e.message); }
  const b = $('#btnLogout2');
  b.style.display = '';
  b.title = `退出登录（${S.me.display_name || S.me.username}）`;
  b.onclick = async () => {
    await api('/api/logout', { method: 'POST' });
    location.reload();
  };
  $('#topSite').textContent = S.state.site_name_obs || S.state.site_name || '—';
  $('#topCoords').textContent = siteCoords();
  if (!S.state.catalog_ready) {
    const w = $('#catalogWarn');
    w.style.display = '';
    w.innerHTML = '⚠️ 未找到星表数据。请先在项目目录运行 ' +
      '<code>python scripts/fetch_catalogs.py</code>，否则无法解算与标注。';
  }
  initChart();
  await loadEquipment();
  renderProfiles();
  updateCaptureSummary();
  loadSettings();
  loadLibrary();
  loadHeader();
  resumeJob();
}

function restoreSite() {
  if (S.me.is_admin) return;
  try {
    const key = 'al_site:' + S.me.id;
    const scoped = localStorage.getItem(key);
    const site = JSON.parse(scoped || localStorage.getItem('al_site') || 'null');
    if (!site || typeof site.site_lat !== 'number' || typeof site.site_lon !== 'number' ||
        !isFinite(site.site_lat) || !isFinite(site.site_lon) ||
        Math.abs(site.site_lat) > 90 || Math.abs(site.site_lon) > 180) return;
    Object.assign(S.state, {
      site_lat: site.site_lat, site_lon: site.site_lon,
      site_name_obs: String(site.site_name_obs || ''),
      site_bortle: Number.isInteger(site.site_bortle) && site.site_bortle >= 1 && site.site_bortle <= 9
        ? site.site_bortle : S.state.site_bortle,
    });
    if (!scoped) {
      localStorage.setItem(key, JSON.stringify(site));
      localStorage.removeItem('al_site');
    }
  } catch (e) { /* unavailable storage or an invalid saved location */ }
}

const siteCoords = () => {
  const la = Number(S.state.site_lat), lo = Number(S.state.site_lon);
  if (!isFinite(la) || !isFinite(lo)) return '';
  return `${Math.abs(la).toFixed(2)}°${la >= 0 ? 'N' : 'S'}  ${Math.abs(lo).toFixed(2)}°${lo >= 0 ? 'E' : 'W'}`;
};

/* ================================================================== wiring */
function wire() {
  /* Views are bound by the [data-v] attribute, not by their container: the
     settings button lives in `.rail .foot`, outside <nav id="rail">, so a
     '#rail button' selector silently left it dead. */
  $$('[data-v]').forEach(b => { b.onclick = () => showView(b.dataset.v); });

  $('#btnAuth').onclick = doAuth;
  $('#aPass').onkeydown = e => { if (e.key === 'Enter') doAuth(); };
  $('#aUser').onkeydown = e => { if (e.key === 'Enter') $('#aPass').focus(); };
  $('#btnSwitch').onclick = () => openAuth(S.authMode === 'login' ? 'register' : 'login');

  $('#btnNight').onclick = toggleNight;

  /* --- decode --- */
  const drop = $('#drop'), file = $('#file');
  drop.onclick = () => file.click();
  drop.ondragover = e => { e.preventDefault(); drop.classList.add('hot'); };
  drop.ondragleave = () => drop.classList.remove('hot');
  drop.ondrop = e => {
    e.preventDefault(); drop.classList.remove('hot');
    if (e.dataTransfer.files.length) { file.files = e.dataTransfer.files; pickFile(); }
  };
  file.onchange = pickFile;
  $('#btnGo').onclick = doUpload;
  $('#fTarget').oninput = debounce(suggestTarget, 260);
  $('#fTarget').addEventListener('input', clearCapturePlan);
  $('#fRa').addEventListener('input', clearCapturePlan);
  $('#fDec').addEventListener('input', clearCapturePlan);
  $('#btnClearPlan').onclick = clearCapturePlan;
  $('#capturePanel').onchange = selectCapturePanel;

  /* --- log book --- */
  $('#btnAddObs').onclick = () => openObservation();
  $('#btnCancelObs').onclick = () => $('#obsModal').classList.remove('on');
  $('#btnSaveObs').onclick = saveObs;

  /* --- tonight --- */
  $('#btnPlan').onclick = () => loadTonight(true);
  $('#pEquip').onchange = () => useEquipment($('#pEquip').value);
  $('#pSite').onchange = () => useSite($('#pSite').value);
  ['pLat', 'pLon', 'pBortle', 'pExpo', 'pCount', 'pFilters', 'pSlew'].forEach(id => {
    $('#' + id).addEventListener('input', () => {
      if (S.activeCapture) {
        S.activeCapture = null;
        S.equipById = Object.fromEntries(S.equip.map(e => [e.id, e]));
        const rig = S.equipById[$('#pEquip').value];
        if (rig && $('#fFov').value === S.autoFov) {
          S.autoFov = String(rig.fov_w_deg); $('#fFov').value = S.autoFov;
        }
        if (S.loaded.chart) SkyMap.setEquip(rig || null);
      }
      updateCaptureSummary();
    });
  });
  $('#btnAddPlan').onclick = () => openPlanModal($('#savedTarget').value);
  $('#savedStatus').onchange = loadSavedPlans;
  $('#btnSavePlan').onclick = saveTargetPlan;
  $('#btnCancelPlan').onclick = () => $('#planModal').classList.remove('on');
  $('#pmTarget').oninput = debounce(suggestPlanTarget, 260);
  $('#btnLibFilter').onclick = () => { S.libraryPage = 1; loadLibrary(); };
  $('#btnLibReset').onclick = () => {
    ['libSearch', 'libStatus', 'libInstrument', 'libFrom', 'libTo'].forEach(id => { $('#' + id).value = ''; });
    S.libraryPage = 1; loadLibrary();
  };
  $('#libPrev').onclick = () => { S.libraryPage = Math.max(1, S.libraryPage - 1); loadLibrary(); };
  $('#libNext').onclick = () => { S.libraryPage++; loadLibrary(); };
  $('#btnCompare').onclick = comparePhotos;
  $('#btnCompareClear').onclick = () => {
    S.compareIds = []; ++S.compareRequest; $('#compareArea').innerHTML = ''; updateCompareSelection();
  };
  $('#libSearch').onkeydown = e => { if (e.key === 'Enter') { S.libraryPage = 1; loadLibrary(); } };

  /* --- tools --- */
  $('#fovEquip').onchange = applyFovEquip;
  ['#fovFocal', '#fovW', '#fovH', '#fovPixel', '#fovTarget'].forEach(sel => {
    $(sel).oninput = debounce(calcFov, 320);
  });
  $('#btnLint').onclick = () => runLint($('#lintText').value, '#lintOut');

  /* --- settings --- */
  $('#btnSaveSite').onclick = saveSite;
  $('#sProfile').onchange = editSiteProfile;
  $('#btnUseSite').onclick = () => useSite($('#sProfile').value);
  $('#eProfile').onchange = editEquipmentProfile;
  $('#ePreset').onchange = () => {
    $('#eProfile').value = '';
    fillEquipmentForm(S.presets.find(e => e.id === $('#ePreset').value));
  };
  $('#btnSaveEquip').onclick = saveEquipmentProfile;
  $('#btnUseEquip').onclick = () => {
    if (!$('#eProfile').value) { toast('先选择一个已保存的设备档案'); return; }
    useEquipment($('#eProfile').value);
  };
  $('#btnFraming').onclick = () => {
    $('#layerBox').classList.remove('collapsed'); $('#framingControls').open = true;
    $('#skyInfo').classList.remove('on');
  };
  $('#framingControls').ontoggle = () => { if ($('#framingControls').open) loadFramingPlans(); };
  $('#btnFrameCenter').onclick = () => {
    $('#frmRa').value = SkyMap.state.ra.toFixed(6); $('#frmDec').value = SkyMap.state.dec.toFixed(6);
    S.frameDirty = true; ++S.frameRequest;
  };
  ['frmRa','frmDec','frmAngle','frmRows','frmCols','frmOverlap'].forEach(id => {
    $('#'+id).oninput = () => { S.frameDirty = true; ++S.frameRequest; $('#frmStatus').textContent = '参数已修改，预览后可保存。'; };
  });
  $('#btnFramePreview').onclick = () => previewFraming();
  $('#btnFrameSave').onclick = saveFraming;
  $('#btnFrameClear').onclick = () => { ++S.frameRequest; S.framingPreview = null; S.frameDirty = true; SkyMap.setFraming(null); $('#frmStatus').textContent = '已清除预览，已保存的计划仍可恢复。'; };
  $('#frmPlan').onchange = () => chooseFramingPlan();
  $('#surveySource').onchange = applySurveySource;
  $('#surveyOffline').onchange = applySurveySource;
  $('#btnSurveyRetry').onclick = applySurveySource;
  $('#btnSaveAdmin').onclick = saveAdmin;
  $('#btnPwd').onclick = changePwd;
  $('#sPlaceSearch').oninput = debounce(() => searchPlace($('#sPlaceSearch').value), 300);
  $('#sSiteName').oninput = e => { e.target.dataset.auto = ''; };
  $('#sPlaceSearch').onkeydown = e => {
    if (e.key === 'Enter') {
      const first = $('#placeSuggest').querySelector('div[data-i]');
      if (first) first.click(); else searchPlace(e.target.value);
    } else if (e.key === 'Escape') hidePlaceSuggest();
  };
  $('#btnLocate').onclick = useBrowserLocation;
  document.addEventListener('click', e => {
    if (!e.target.closest('#sPlaceSearch') && !e.target.closest('#placeSuggest')) hidePlaceSuggest();
  });

  document.addEventListener('keydown', e => {
    if (e.key === 'Escape') { $$('.modal.on').forEach(m => m.classList.remove('on')); hideSuggest(); }
  });
}

function toggleNight() {
  const on = !document.body.classList.contains('night');
  document.body.classList.toggle('night', on);
  localStorage.setItem('al_night', on ? '1' : '0');
  $('#btnNight').classList.toggle('on', on);
  toast(on ? '红灯模式：保护暗适应' : '已退出红灯模式');
}

const TITLES = { chart: '星图', decode: '照片解码', library: '作品库', tonight: '今晚拍什么',
                 events: '天象日历', tools: '观测工具', log: '观测日志', settings: '设置' };
function showView(v) {
  $$('[data-v]').forEach(b => b.classList.toggle('on', b.dataset.v === v));
  $$('.view').forEach(s => s.classList.toggle('on', s.id === 'v-' + v));
  document.title = `星镜 AstroLens · ${TITLES[v] || ''}`;
  if (v === 'chart') SkyMap.resize();
  if (v === 'library') loadLibrary();
  if (v === 'log') loadObs();
  if (v === 'tonight') { prepTonight(); }
  if (v === 'events') loadEvents();
  if (v === 'tools') loadTools();
  if (v === 'settings') loadSettings();
}

/* =================================================================== 星图 */
function initChart() {
  if (S.loaded.chart) return;
  S.loaded.chart = true;

  SkyMap.init({ els: { canvas: $('#skycanvas'), readout: $('#mapReadout') } });
  SkyMap.onTick = () => renderClock(true);
  SkyMap.onData = d => {
    if (d.solar && d.solar.bodies) S.solar = d.solar.bodies;
  };
  SkyMap.onPick = onPickSky;
  SkyMap.onSurvey = message => { $('#surveyStatus').textContent = message; };

  const map = { lines: 'L_lines', cnames: 'L_cnames', starnames: 'L_starnames',
                dso: 'L_dso', dsonames: 'L_dsonames', mw: 'L_mw', planets: 'L_planets',
                grid: 'L_grid', horizon: 'L_horizon', frame: 'L_frame' };
  Object.entries(map).forEach(([layer, id]) => {
    const el = $('#' + id);
    el.checked = !!SkyMap.state.layers[layer];
    el.onchange = () => SkyMap.setLayer(layer, el.checked);
  });

  $('#L_mag').oninput = e => {
    const v = parseFloat(e.target.value);
    $('#L_magv').textContent = v.toFixed(1);
    SkyMap.setMag(v);
  };
  $('#L_equip').onchange = () => {
    const rig = S.equipById[$('#L_equip').value];
    SkyMap.setEquip(rig || null);
    const on = !!rig;
    $('#L_frame').checked = on;
    SkyMap.setLayer('frame', on);
    $('#frmPlan').value = ''; S.frameDirty = true; S.framingPreview = null; ++S.frameRequest;
    SkyMap.setFraming(null);
  };

  $('#layerToggle').onclick = () => $('#layerBox').classList.toggle('collapsed');

  $('#tEq').onclick = () => setFrame('eq');
  $('#tAlt').onclick = () => setFrame('alt');
  $$('.timectl [data-t]').forEach(b => {
    b.onclick = () => {
      const dt = parseFloat(b.dataset.t);
      SkyMap.setTime(SkyMap.state.time + dt, false);
      markTime(b);
    };
  });
  $('#tNow').onclick = () => { SkyMap.setTime(Date.now() / 1000, false); markTime($('#tNow')); };
  $('#tLive').onclick = () => {
    const live = !SkyMap.state.live;
    SkyMap.setTime(Date.now() / 1000, live);
    markTime(live ? $('#tLive') : $('#tNow'));
  };

  $('#mapZoomIn').onclick = () => SkyMap.setFov(SkyMap.state.fov / 1.6);
  $('#mapZoomOut').onclick = () => SkyMap.setFov(SkyMap.state.fov * 1.6);
  $('#mapReset').onclick = () => {
    SkyMap.setFov(60);
    SkyMap.goTo(83.82, -5.39, 60);
    toast('已回到猎户座天区（60°）');
  };
  $('#mapNow').onclick = goToBestSky;
  $('#mapFull').onclick = () => {
    const w = $('.mapwrap');
    if (document.fullscreenElement) document.exitFullscreen();
    else if (w.requestFullscreen) w.requestFullscreen().then(() => setTimeout(SkyMap.resize, 120)).catch(() => {});
  };

  $('#siClose').onclick = () => { $('#skyInfo').classList.remove('on'); SkyMap.state.selected = null; SkyMap.schedule(); };

  const inp = $('#skySearch');
  inp.oninput = debounce(() => searchSky(inp.value), 240);
  inp.onkeydown = e => {
    if (e.key === 'Enter') {
      const first = $('#skySuggest').querySelector('div');
      if (first) first.click();
    } else if (e.key === 'Escape') hideSuggest();
  };
  document.addEventListener('click', e => {
    if (!e.target.closest('.map-top')) hideSuggest();
  });
  renderClock(true);
  loadEquipment();
}

function markTime(btn) {
  $$('.timectl button').forEach(b => b.classList.remove('on'));
  btn.classList.add('on');
}

function setFrame(m) {
  SkyMap.setMode(m);
  $('#tEq').classList.toggle('on', m === 'eq');
  $('#tAlt').classList.toggle('on', m === 'alt');
  toast(m === 'eq' ? '赤道坐标视角（东在左）' : '地平坐标视角（方位角向右增加）');
}

/* point the chart at whatever is actually worth looking at right now */
function goToBestSky() {
  const bodies = (S.solar || SkyMap.data.solar || []);
  const up = bodies.filter(b => b.key !== 'sun' && b.alt > 20)
    .sort((a, b) => b.alt - a.alt);
  SkyMap.setMode('alt');
  $('#tEq').classList.remove('on');
  $('#tAlt').classList.add('on');
  if (up.length) {
    const b = up[0];
    SkyMap.gotoAzAlt(b.az, b.alt, 40);
    toast(`已对准 ${b.name}（高度 ${b.alt.toFixed(0)}°）`);
  } else {
    const lat = Number(S.state.site_lat) || 39.9;
    SkyMap.gotoAzAlt(lat >= 0 ? 180 : 0, 45, 70);
    toast(lat >= 0 ? '此刻没有行星高挂，已对准南方 45°' : '已对准北方 45°');
  }
}

function onPickSky(info) {
  const box = $('#skyInfo'), body = $('#siBody');
  let name = '天球坐标点', facts = '', acts = '';
  const at = `RA ${hms(info.ra)} · ${dms(info.dec)}`;
  if (info.kind === 'dso') {
    name = info.zh && info.zh !== info.label ? `${info.zh}` : (info.label || info.name);
    const rows = [
      ['编号', info.label || info.name, 1],
      ['类型', info.type_zh || info.type || '—', 1],
      ['星等', info.mag == null ? '—' : Number(info.mag).toFixed(2), 1],
      ['视大小', fmtSize(info.majax), 1],
      ['赤经赤纬', at, 1],
    ];
    facts = kv(rows);
    acts = `<button class="btn sm" data-center="${info.ra},${info.dec},${Math.max(0.5, (info.majax || 0) * 4)}">星图居中</button>`;
    acts += `<button class="btn sm" data-favorite="${esc(info.name || info.label)}">收藏</button>`;
  } else if (info.kind === 'planet') {
    name = info.name;
    facts = kv([
      ['星等', info.mag == null ? '—' : Number(info.mag).toFixed(2), 1],
      ['高度 / 方位', `${num(info.alt, 1, '°')} / ${num(info.az, 1, '°')}`, 1],
      ['日心距', info.dist_au ? num(info.dist_au, 3, ' AU') : '—', 1],
      ['相位', info.phase || '—', 1],
      ['赤经赤纬', at, 1],
    ]);
    acts = `<button class="btn sm" data-center="${info.ra},${info.dec},12">星图居中</button>`;
  } else if (info.kind === 'star') {
    name = info.zh || info.name || '恒星';
    facts = kv([
      ['名称', info.name || '—', 1],
      ['星等', info.mag == null ? '—' : Number(info.mag).toFixed(2), 1],
      ['赤经赤纬', at, 1],
    ]);
    acts = `<button class="btn sm" data-center="${info.ra},${info.dec},6">星图居中</button>`;
  } else {
    facts = kv([['赤经赤纬', at, 1]]);
    acts = `<button class="btn sm" data-center="${info.ra},${info.dec},0">星图居中</button>`;
  }
  $('#siName').textContent = name;
  body.innerHTML = facts + `<div class="row" style="margin-top:10px">${acts}</div>`;
  const favorite = body.querySelector('[data-favorite]');
  if (favorite) favorite.onclick = () => openPlanModal(favorite.dataset.favorite, null, true);
  const b = body.querySelector('[data-center]');
  if (b) {
    b.onclick = () => {
      const [ra, dec, fov] = b.dataset.center.split(',').map(Number);
      SkyMap.goTo(ra, dec, fov > 0 ? Math.max(0.3, Math.min(90, fov)) : SkyMap.state.fov);
    };
  }
  box.classList.add('on');
}

function kv(rows) {
  return `<div class="kv">${rows.map(([k, v]) => `<div>${esc(k)}</div><div>${esc(v)}</div>`).join('')}</div>`;
}

function renderClock(quiet) {
  const d = new Date(SkyMap.state.time * 1000);
  const p = n => String(n).padStart(2, '0');
  const txt = `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
  let el = $('#chipClock');
  if (!el) {
    el = document.createElement('span');
    el.id = 'chipClock';
    el.className = 'chip';
    $('#topChips').appendChild(el);
  }
  const live = SkyMap.state.live;
  el.className = 'chip ' + (live ? 'cool' : 'hot');
  el.innerHTML = `<span class="k">${live ? '实时' : '模拟'}</span>` +
                 `<span class="num">${p(d.getMonth() + 1)}-${p(d.getDate())} ${txt}</span>`;
  if (!quiet) return;
}

function hideSuggest() { $('#skySuggest').style.display = 'none'; }

async function searchSky(q) {
  const box = $('#skySuggest');
  q = (q || '').trim();
  if (q.length < 1) { hideSuggest(); return; }
  let items = [], err = null;
  try {
    const r = await api(`/api/sky/search?q=${encodeURIComponent(q)}&limit=9` +
                        `&lat=${S.state.site_lat}&lon=${S.state.site_lon}`);
    items = r.items || [];
  } catch (e) { err = e.message; }
  if (err) { box.innerHTML = `<div class="muted">搜索失败：${esc(err)}</div>`; box.style.display = ''; return; }
  box.innerHTML = items.length
    ? items.map((it, i) => {
      const ty = it.kind === 'planet' ? '太阳系' : (it.type || (it.kind === 'star' ? '恒星' : '深空'));
      const nm = it.zh && it.zh !== it.label ? `${it.label} · ${it.zh}` : (it.label || it.name);
      return `<div data-i="${i}"><span>${esc(nm)}</span><span class="ty">${esc(ty)}</span></div>`;
    }).join('')
    : '<div class="muted">没有找到匹配的天体</div>';
  box.style.display = '';
  $$('div[data-i]', box).forEach(d => {
    d.onclick = () => { pickSearch(items[+d.dataset.i]); hideSuggest(); $('#skySearch').blur(); };
  });
}

function pickSearch(it) {
  if (it.kind === 'planet') {
    const b = (S.solar || SkyMap.data.solar || []).find(x => x.key === it.key);
    if (b) { SkyMap.goTo(b.ra, b.dec, 25); toast(`${it.name} 高度 ${b.alt.toFixed(1)}°`); return; }
    toast('行星位置还没算好，稍等一下');
    return;
  }
  const maj = it.majax || 0;
  const fov = maj > 0.4 ? Math.min(60, Math.max(2.5, maj * 3.2)) : 8;
  SkyMap.goTo(it.ra, it.dec, fov);
  toast(`已定位到 ${it.label || it.name}`);
}

/* ================================================================ 解码 */
function pickFile() {
  const f = $('#file').files[0];
  if (!f) return;
  S.file = f;
  $('#fileInfo').textContent = `${f.name} · ${(f.size / 1048576).toFixed(2)} MB`;
  $('#btnGo').disabled = false;
}

async function suggestTarget() {
  const q = $('#fTarget').value.trim(), box = $('#targetSuggest');
  if (q.length < 1) { box.textContent = ''; return; }
  try {
    const r = await api('/api/objects?q=' + encodeURIComponent(q) + '&limit=6');
    if (!r.items.length) { box.textContent = '未找到匹配天体'; return; }
    box.innerHTML = r.items.map(i =>
      `<a href="#" data-n="${esc(i.name)}" data-ra="${i.ra}" data-dec="${i.dec}">` +
      `${esc(i.label)}${i.zh ? ' ' + esc(i.zh) : ''} <span class="muted">${esc(i.type || '')}</span></a>`
    ).join(' · ');
    $$('a', box).forEach(a => {
      a.onclick = ev => {
        ev.preventDefault();
        $('#fTarget').value = a.dataset.n;
        $('#fRa').value = (+a.dataset.ra).toFixed(4);
        $('#fDec').value = (+a.dataset.dec).toFixed(4);
        box.textContent = `已填入 ${a.dataset.n} 的坐标`;
      };
    });
  } catch (e) { /* keep quiet: hints are optional */ }
}

const STEPS = [
  [8, '读取图像与元数据'],
  [26, '检测星点'],
  [52, '板解算（星图匹配）'],
  [72, '匹配星表并生成标注图'],
  [88, '成像质量诊断'],
  [97, '生成解读文本'],
  [100, '完成'],
];
async function doUpload() {
  if (!S.file) return;
  if (S.activeCapture && S.activeCapture.framing && S.activeCapture.framing.panels.length > 1 && !$('#capturePanel').value) {
    toast('先选择本次拍摄的马赛克面板'); return;
  }
  const fd = new FormData();
  fd.append('file', S.file);
  fd.append('target', $('#fTarget').value.trim());
  fd.append('ra', $('#fRa').value.trim());
  fd.append('dec', $('#fDec').value.trim());
  fd.append('fov', $('#fFov').value.trim());
  fd.append('fov_mode', $('#fFov').value.trim() ? 'width' : 'auto');
  fd.append('autostart', '1');
  fd.append('context', JSON.stringify(capturePayload()));

  $('#btnGo').disabled = true;
  $('#progressPanel').style.display = '';
  $('#resultArea').innerHTML = '';
  $('#pTitle').textContent = '正在上传…';
  $('#pBar').style.width = '3%';
  $('#pSteps').innerHTML = '';
  const t0 = Date.now();
  $('#btnRetryJob').style.display = 'none';
  $('#pElapsed').textContent = '';
  try {
    const up = await api('/api/upload', { method: 'POST', body: fd });
    toast('已上传，正在处理…');
    await watchJob(up.image_id, up.job_id, t0);
  } catch (e) {
    toast('上传失败：' + e.message);
    $('#pTitle').textContent = '上传失败';
    $('#pSteps').innerHTML = `<div class="badge bad">${esc(e.message)}</div>`;
  } finally {
    $('#btnGo').disabled = false;
  }
}

function rememberJob(job) {
  try {
    const key = 'al_job:' + S.me.id;
    if (job) localStorage.setItem(key, JSON.stringify(job));
    else localStorage.removeItem(key);
  } catch (e) { /* server-side task recovery remains available */ }
}

async function resumeJob() {
  let saved = null;
  try { saved = JSON.parse(localStorage.getItem('al_job:' + S.me.id) || 'null'); } catch (e) { /* optional */ }
  try {
    if (!saved || !Number.isInteger(saved.image_id) || !Number.isInteger(saved.job_id)) {
      const jobs = await api('/api/jobs');
      const job = (jobs.items || [])[0];
      saved = job ? { image_id: job.image_id, job_id: job.id } : null;
    }
    if (saved && S.jobWatch === 0) {
      showView('decode');
      await watchJob(saved.image_id, saved.job_id);
    }
  } catch (e) { toast('恢复任务失败：' + e.message); }
}

function jobError(imageId, message) {
  $('#progressPanel').style.display = '';
  $('#pTitle').textContent = '处理未完成';
  $('#pSteps').innerHTML = `<div class="badge bad" style="height:auto;padding:6px 9px">${esc(message)}</div>`;
  const retry = $('#btnRetryJob');
  retry.style.display = '';
  retry.onclick = () => retryJob(imageId);
}

async function retryJob(imageId) {
  $('#btnRetryJob').disabled = true;
  try {
    const job = await api('/api/process/' + imageId, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}',
    });
    await watchJob(imageId, job.job_id);
  } catch (e) { jobError(imageId, e.message); }
  finally { $('#btnRetryJob').disabled = false; }
}

async function watchJob(imageId, jobId, t0 = Date.now()) {
  const token = ++S.jobWatch;
  rememberJob({ image_id: imageId, job_id: jobId });
  S.current = null;
  $('#btnGo').disabled = true;
  $('#resultArea').innerHTML = '';
  $('#progressPanel').style.display = '';
  $('#btnRetryJob').style.display = 'none';
  try { await pollJob(imageId, jobId, t0, token); }
  catch (e) {
    if (token === S.jobWatch) { rememberJob(null); jobError(imageId, e.message); }
  } finally {
    if (token === S.jobWatch) $('#btnGo').disabled = false;
  }
}

async function pollJob(imageId, jobId, t0, token) {
  $('#pTitle').textContent = '正在处理…';
  const stepsBox = $('#pSteps');
  stepsBox.innerHTML = STEPS.map((s, i) => `<div data-i="${i}">${i + 1}. ${s[1]}</div>`).join('');
  const markStep = i => {
    $$('#pSteps div').forEach((d, k) => { d.className = k < i ? 'done' : (k === i ? 'on' : ''); });
    $('#pBar').style.width = STEPS[Math.min(i, STEPS.length - 1)][0] + '%';
  };
  for (let n = 0; n < 900; n++) {
    if (token !== S.jobWatch) return;
    let st;
    try { st = await api('/api/job/' + imageId + '?job_id=' + jobId); }
    catch (e) {
      if (token !== S.jobWatch) return;
      if ([401, 403, 404].includes(e.status)) throw e;
      $('#pTitle').textContent = '连接中断，正在重连…';
      await sleep(1500);
      continue;
    }
    if (token !== S.jobWatch) return;
    $('#pElapsed').textContent = Math.max(0, (Date.now() - (st.created_at ? st.created_at * 1000 : t0)) / 1000).toFixed(1) + ' s';
    const stage = Math.max(0, Math.min(STEPS.length - 2, Number(st.stage) || 0));
    $('#pTitle').textContent = st.state === 'queued' ? '正在排队…' : STEPS[stage][1] + '…';
    markStep(stage);
    if (st.state === 'queued') {
      $$('#pSteps div').forEach(d => { d.className = ''; });
      $('#pBar').style.width = '3%';
    }
    if (st.state === 'done') {
      if (!st.has_result) {
        rememberJob(null);
        jobError(imageId, '该任务的结果已更新，请到作品库打开最新结果。');
        return;
      }
      markStep(STEPS.length - 1);
      await showResult(imageId, jobId, token);
      if (token !== S.jobWatch) return;
      rememberJob(null);
      return;
    }
    if (st.state === 'error') {
      rememberJob(null);
      jobError(imageId, st.error || '未知错误');
      return;
    }
    await sleep(900);
  }
  $('#pTitle').textContent = '处理超时，请稍后在作品库查看结果';
}

async function showResult(imageId, jobId = null, token = null) {
  const d = await api('/api/result/' + imageId + (jobId == null ? '' : '?job_id=' + jobId));
  if (token != null && token !== S.jobWatch) return;
  if (!d.ready) { jobError(imageId, '还没有可用结果，可重新处理这张照片。'); return; }
  S.current = { ...d, image_id: imageId };
  $('#progressPanel').style.display = 'none';
  renderResult(d, imageId);
}

function renderResult(d, imageId) {
  const solve = d.wcs || {};
  const center = solve.center || {};
  const fov = d.fov || [0, 0];
  const ok = !!d.ok;

  const head = `<div class="panel"><div class="pb">
      <div class="row">
        <span class="badge ${ok ? 'good' : 'bad'}">${ok ? '解算成功' : '解算未完成'}</span>
        ${d.method ? `<span class="badge inst">${esc(d.method)}</span>` : ''}
        ${d.rms_arcsec ? `<span class="badge">RMS ${Number(d.rms_arcsec).toFixed(2)}″ · ${d.n_matched} 颗星</span>` : ''}
        <span class="spacer"></span>
        <span class="small muted num">耗时 ${d.elapsed_s}s</span>
      </div>
      ${ok ? `<div class="kv" style="margin-top:12px">
        <div>视场中心</div><div class="num">${coordText(center.ra, center.dec)}</div>
        <div>视场范围</div><div class="num">${fmtSize(fov[0])} × ${fmtSize(fov[1])}</div>
        <div>比例尺</div><div class="num">${solve.scale_arcsec ? Number(solve.scale_arcsec).toFixed(3) + '″/px' : '—'}</div>
        <div>旋转角</div><div class="num">${solve.rotation_deg != null ? Number(solve.rotation_deg).toFixed(2) + '°' : '—'}</div>
      </div>` : `<p class="small muted" style="margin:12px 0 0">${esc(d.message || '')}</p>`}
    </div></div>`;

  const viewer = `<div class="grid g2" style="margin-top:14px">
      <div class="panel"><div class="pb">
        <div class="viewer">
          <div class="tabs" id="vtabs">
            <button data-s="annotated" class="on">标注图</button>
            <button data-s="original">原图</button>
          </div>
          <img id="vimg" src="${d.annotated_url || d.original_url}" alt="解码结果">
        </div>
        <div class="row" style="margin-top:12px">
          <a class="btn ghost" href="${d.annotated_url || d.original_url}" download>下载标注图</a>
          <a class="btn ghost" href="${d.original_url}" download>下载原图</a>
          <span class="spacer"></span>
          <button class="btn" id="btnReprocess">重新处理</button>
          <button class="btn" id="btnDraftObs">生成观测日志</button>
          <button class="btn danger" id="btnDel">删除</button>
        </div>
      </div></div>
      <div>${explainPanel(d)}${reportPanel(d)}</div>
    </div>`;

  const objs = d.objects || [];
  const nDso = objs.filter(o => o.kind === 'dso').length;
  const nStar = objs.filter(o => o.kind === 'star').length;
  const objPanel = objs.length ? panel(
    `画面中的天体（${nDso} 个深空天体 · ${nStar} 颗亮星）`, 'Objects',
    `<div class="cards">${objs.slice(0, 42).map(objCard).join('')}</div>`) : '';

  const previous = d.previous_result
    ? '<div class="hint" style="margin-bottom:12px">最近一次处理未完成，下面保留的是上一次结果。可点击「重新处理」重试。</div>' : '';
  const notes = panel('作品备注', 'Notes', `<textarea id="imageNotes" rows="3" maxlength="4000">${esc((d.image || {}).notes || '')}</textarea>
    <div class="row" style="margin-top:8px"><button class="btn sm" id="btnSaveImageNotes">保存备注</button></div>
    <p class="small muted">${esc(contextText((d.image || {}).context || {}))}</p>`);
  $('#resultArea').innerHTML = previous + head + viewer + notes +
    panel('诊断证据','Measurements',renderEvidence((d.stats || {}).evidence,d.thumb_url || '/media/thumb/'+imageId)) + objPanel;
  $('#btnReprocess').onclick = () => retryJob(imageId);
  $('#btnDraftObs').onclick = async () => {
    try { openObservation(await api('/api/observations/draft/' + imageId)); }
    catch (e) { toast('生成日志草稿失败：' + e.message); }
  };
  $('#btnSaveImageNotes').onclick = async () => {
    try {
      await api('/api/image/' + imageId + '/notes', { ...jsonPost({ notes: $('#imageNotes').value }), method: 'PUT' });
      toast('作品备注已保存');
    } catch (e) { toast('保存失败：' + e.message); }
  };

  const vimg = $('#vimg');
  vimg.onclick = () => vimg.classList.toggle('zoom');
  $$('#vtabs button').forEach(b => {
    b.onclick = () => {
      $$('#vtabs button').forEach(x => x.classList.remove('on'));
      b.classList.add('on');
      vimg.src = b.dataset.s === 'annotated' ? (d.annotated_url || d.original_url) : d.original_url;
      vimg.classList.remove('zoom');
    };
  });
  $('#btnDel').onclick = async () => {
    if (!confirm('确定删除这张照片及其解码结果？')) return;
    await api('/api/image/' + imageId, { method: 'DELETE' });
    toast('已删除');
    $('#resultArea').innerHTML = '';
    $('#progressPanel').style.display = 'none';
    S.current = null;
    loadLibrary();
  };
}

function objCard(o) {
  const isStar = o.kind === 'star';
  const facts = [];
  if (o.mag != null) facts.push(`星等 ${Number(o.mag).toFixed(2)}`);
  if (o.type_zh) facts.push(o.type_zh);
  if (o.majax_deg) facts.push(`视大小 ${fmtSize(o.majax_deg)}`);
  const ly = fmtLy(o.ly);
  if (ly) facts.push(ly);
  if (o.spect) facts.push('光谱型 ' + o.spect);
  const title = o.name_zh || o.label || o.name || '未知天体';
  return `<div class="obj">
    <h4><span>${esc(title)}</span>
      ${o.name_zh && o.label ? `<span class="badge">${esc(o.label)}</span>` : ''}
      ${o.messier ? `<span class="badge warn">M${esc(o.messier)}</span>` : ''}
      <span class="badge ${isStar ? 'plain' : 'inst'}">${esc(isStar ? '恒星' : (o.type_zh || '天体'))}</span>
    </h4>
    <div class="facts">${facts.map(esc).join(' · ')}</div>
    ${(o.text || o.blurb) ? `<div class="blurb">${esc(o.text || o.blurb)}</div>` : ''}
    <div class="facts" style="margin-top:7px">${coordText(o.ra, o.dec)}</div>
  </div>`;
}

function explainPanel(d) {
  const e = d.explanation;
  if (!e) return '';
  return `<div class="panel"><div class="ph"><span class="lbl">What you captured</span>
      <h3>这张照片拍到了什么</h3></div><div class="pb">
      <p style="margin:0;font-size:13.6px;color:var(--text-2)">${esc(e.headline || '')}</p>
      ${e.llm ? `<div class="hr"></div>
        <div class="row"><span class="badge inst">AI 解读</span>
          <span class="small muted">以下文字由 AI 依据上方星表数据生成</span></div>
        <div style="margin-top:10px;white-space:pre-wrap;font-size:13.2px;color:var(--muted)">${esc(e.llm)}</div>` : ''}
    </div></div>`;
}

function reportPanel(d) {
  const r = d.report;
  if (!r || !r.findings) return '';
  const m = r.metrics || {};
  const rows = [
    ['检出恒星', m.n_stars],
    ['星点 FWHM', m.fwhm_px ? m.fwhm_px.toFixed(2) + ' px' +
      (m.fwhm_arcsec ? ` (${m.fwhm_arcsec.toFixed(1)}″)` : '') : null],
    ['星点椭圆度', m.elongation ? m.elongation.toFixed(3) : null],
    ['圆星点比例', m.round_ratio != null ? (m.round_ratio * 100).toFixed(0) + '%' : null],
    ['边缘/中心 FWHM', m.field_asymmetry ? m.field_asymmetry.toFixed(2) : null],
    ['背景梯度', m.gradient_range != null ? (m.gradient_range * 100).toFixed(0) + '%' : null],
    ['暗角', m.vignetting != null ? (m.vignetting * 100).toFixed(0) + '%' : null],
    ['拖线数', m.trails],
    ['过曝星数', m.saturated],
    ['坏点', m.hot_pixels],
  ].filter(x => x[1] !== null && x[1] !== undefined && x[1] !== '');
  const sevBadge = { good: 'good', info: 'inst', warn: 'warn', bad: 'bad' };
  return `<div class="panel" style="margin-top:14px">
    <div class="ph"><span class="lbl">Diagnosis</span><h3>成像质量诊断</h3>
      <span class="right score"><span class="v">${r.score}</span>
        <span class="u">/100 ${esc(r.grade || '')}</span></span></div>
    <div class="pb">
      <details><summary class="small muted">测量数据</summary>
        <div class="kv" style="margin-top:10px">
          ${rows.map(([k, v]) => `<div>${esc(k)}</div><div class="num">${esc(v)}</div>`).join('')}</div>
      </details>
      <div style="margin-top:14px">
        ${(r.findings || []).map(f => `<div class="find ${esc(f.severity)}">
          <b>${esc(f.title)}</b>
          <span class="badge ${sevBadge[f.severity] || 'plain'}">${esc(f.severity_label || '')}</span>
          <p>${esc(f.detail || '')}</p>
          ${f.advice ? `<div class="adv">${esc(f.advice)}</div>` : ''}
        </div>`).join('')}
      </div>
    </div></div>`;
}

/* ================================================================ 作品库 */
/* "3 小时前" reads faster than a timestamp when you are scanning; the exact
   time is kept in the title attribute so nothing is lost. */
function fmtAgo(ts) {
  if (!ts) return '';
  const d = (Date.now() / 1000) - ts;
  if (d < 60) return '刚刚';
  if (d < 3600) return Math.floor(d / 60) + ' 分钟前';
  if (d < 86400) return Math.floor(d / 3600) + ' 小时前';
  if (d < 86400 * 30) return Math.floor(d / 86400) + ' 天前';
  return fmtStamp(ts).slice(0, 10);
}

/* EXIF date strings come in several shapes; show the date and time part only */
function fmtShot(s) {
  const m = String(s || '').match(/(\d{4})[-:.\/](\d{2})[-:.\/](\d{2})[T ]?(\d{2})?:?(\d{2})?/);
  if (!m) return String(s || '');
  return `${m[1]}-${m[2]}-${m[3]}${m[4] ? ' ' + m[4] + ':' + (m[5] || '00') : ''}`;
}

async function loadLibrary() {
  if (!S.me) return;
  const token = ++S.libraryRequest;
  const params = { q: $('#libSearch').value, status: $('#libStatus').value, instrument: $('#libInstrument').value,
    date_from: $('#libFrom').value, date_to: $('#libTo').value, page: S.libraryPage, page_size: 24 };
  let r;
  try { r = await api('/api/gallery?' + Object.entries(params).map(([k, v]) => k + '=' + encodeURIComponent(v)).join('&')); }
  catch (e) { if (token === S.libraryRequest) toast('作品读取失败：' + e.message); return; }
  if (token !== S.libraryRequest) return;
  const box = $('#libCards');
  const imgs = r.images || [];
  const total = r.total == null ? imgs.length : r.total, pages = Math.max(1, Math.ceil(total / 24));
  if (S.libraryPage > pages) { S.libraryPage = pages; return loadLibrary(); }
  $('#libTotal').textContent = `${total} 张作品 · 第 ${S.libraryPage} / ${pages} 页`;
  $('#libPrev').disabled = S.libraryPage <= 1; $('#libNext').disabled = S.libraryPage >= pages;
  $('#libEmpty').style.display = imgs.length ? 'none' : '';
  box.innerHTML = imgs.map(i => {
    const t = (i.targets || [])[0];
    const extra = (i.targets || []).length - 1;
    const job = i.job;
    const state = job && job.state === 'queued' ? '<span class="badge plain">排队中</span>'
      : job && job.state === 'running' ? '<span class="badge plain">处理中</span>'
      : job && job.state === 'error' ? '<span class="badge bad">处理未完成 · 可重试</span>'
      : i.ok === true ? '<span class="badge good">已解算</span>'
      : i.ok === false ? '<span class="badge bad">未解算</span>'
        : '<span class="badge plain">处理中</span>';
    const score = (i.score != null)
      ? `<span class="badge ${i.score >= 80 ? 'good' : i.score >= 60 ? 'warn' : 'bad'}">${i.score} 分</span>`
      : '';
    return `<div class="card" data-id="${i.id}">
      <button class="del" data-del="${i.id}" title="删除这张照片及其解码结果"
        aria-label="删除">×</button>
      <div class="im">${i.thumb ? `<img src="${i.thumb}" loading="lazy" alt="">`
        : '<span class="muted small">无预览</span>'}</div>
      <div class="meta">
        <b>${esc((t && (t.zh || t.label)) || i.basename)}${extra > 0 ? ` +${extra}` : ''}</b>
        <small title="上传时间 ${esc(fmtStamp(i.uploaded_at))}">
          上传 ${esc(fmtAgo(i.uploaded_at))} · ${esc(fmtStamp(i.uploaded_at))}</small>
        ${i.shot_at ? `<small class="dim" title="照片 EXIF 里的拍摄时间">拍摄 ${esc(fmtShot(i.shot_at))}${
          i.exposure ? ` · ${esc(i.exposure)}s` : ''}</small>` : ''}
        <small class="dim">${i.width}×${i.height} · ${esc(i.format || '')}${
          i.matched ? ` · ${i.matched} 星` : ''}</small>
        <div class="row" style="gap:5px;margin-top:6px">${state}${score}</div>
        ${(i.context || {}).equipment ? `<small class="dim">${esc(i.context.equipment.label)}</small>` : ''}
        ${i.notes ? `<small class="muted">${esc(i.notes.slice(0, 80))}</small>` : ''}
      </div>
      <label class="compare-select"><input type="checkbox" data-compare="${i.id}" ${S.compareIds.includes(i.id) ? 'checked' : ''}> 加入对比</label>
    </div>`;
  }).join('');

  $$('.card', box).forEach(c => {
    c.onclick = async () => {
      showView('decode');
      const token = ++S.jobWatch;
      $('#btnGo').disabled = false;
      $('#progressPanel').style.display = 'none';
      const imageId = +c.dataset.id;
      const job = await api('/api/job/' + imageId);
      if (token !== S.jobWatch) return;
      if (job.state === 'queued' || job.state === 'running') await watchJob(imageId, job.id);
      else if (job.state === 'error' && !(imgs.find(i => i.id === imageId) || {}).method) {
        $('#resultArea').innerHTML = '';
        jobError(imageId, job.error || '处理失败，请重试。');
      } else await showResult(imageId, null, token);
      window.scrollTo({ top: 0, behavior: 'smooth' });
    };
  });
  $$('[data-compare]',box).forEach(input => {
    input.closest('label').onclick = e => e.stopPropagation();
    input.onchange = () => {
      const id = +input.dataset.compare;
      if (input.checked && !S.compareIds.includes(id)) {
        if (S.compareIds.length >= 2) { input.checked = false; toast('每次请选择两张照片'); return; }
        S.compareIds.push(id);
      } else if (!input.checked) S.compareIds = S.compareIds.filter(i => i !== id);
      ++S.compareRequest; $('#compareArea').innerHTML = '';
      updateCompareSelection();
    };
  });
  updateCompareSelection();
  $$('[data-del]', box).forEach(b => {
    b.onclick = async ev => {
      ev.stopPropagation();                 // do not open the result behind it
      const id = +b.dataset.del;
      const card = b.closest('.card');
      const name = card ? (card.querySelector('.meta b') || {}).textContent || '' : '';
      if (!confirm(`删除「${name.trim()}」这张照片及其解码结果？\n\n原图、标注图与缩略图都会一起删掉，无法恢复。`)) return;
      b.disabled = true;
      try {
        await api('/api/image/' + id, { method: 'DELETE' });
        S.compareIds = S.compareIds.filter(i => i !== id);
        ++S.compareRequest; $('#compareArea').innerHTML = '';
        if (S.current && S.current.image_id === id) S.current = null;
        toast('已删除');
        loadLibrary();
      } catch (e) {
        b.disabled = false;
        toast('删除失败：' + e.message);
      }
    };
  });
}

/* ================================================================ 观测日志 */
async function loadObs() {
  const r = await api('/api/observations');
  S.observations = r.items || [];
  const box = $('#obsList');
  if (!r.items.length) {
    box.innerHTML = '<p class="muted small" style="margin:0">还没有观测记录。点右上角「新增记录」记一次出摊。</p>';
    return;
  }
  box.innerHTML = `<div class="scroll"><table>
    <thead><tr><th>日期</th><th>目标</th><th>地点</th><th>器材</th><th>备注</th><th></th></tr></thead>
    <tbody>${r.items.map(o => `<tr>
      <td class="n">${esc(o.observed_at)}</td>
      <td>${esc(o.title || o.object_label || o.object_name || '—')}</td>
      <td class="dim">${esc(o.location || '—')}</td>
      <td class="dim">${esc(o.instrument || '—')}</td>
      <td class="dim">${esc((o.notes || '').slice(0, 70))}</td>
      <td><div class="row"><button class="btn sm" data-edit-obs="${o.id}">编辑</button>
      ${o.image_id ? `<button class="btn sm" data-obs-image="${o.image_id}">关联作品</button>` : ''}
      <button class="btn danger sm" data-del="${o.id}">删除</button></div></td>
    </tr>`).join('')}</tbody></table></div>`;
  $$('[data-edit-obs]', box).forEach(b => { b.onclick = () => openObservation(S.observations.find(o => o.id === +b.dataset.editObs)); });
  $$('[data-obs-image]', box).forEach(b => { b.onclick = async () => {
    const imageId = +b.dataset.obsImage;
    showView('decode');
    const token = ++S.jobWatch;
    $('#btnGo').disabled = false; $('#resultArea').innerHTML = ''; $('#progressPanel').style.display = 'none';
    try {
      const job = await api('/api/job/' + imageId);
      if (token !== S.jobWatch) return;
      if (job.state === 'queued' || job.state === 'running') await watchJob(imageId, job.id);
      else await showResult(imageId, null, token);
    } catch (e) { toast('作品打开失败：' + e.message); }
  }; });
  $$('[data-del]', box).forEach(b => {
    b.onclick = async () => {
      if (!confirm('删除这条观测记录？')) return;
      await api('/api/observations/' + b.dataset.del, { method: 'DELETE' });
      loadObs();
    };
  });
}

async function saveObs() {
  const draft = S.obsDraft || {};
  const payload = {
    title: $('#oTitle').value.trim(),
    object_label: $('#oObj').value.trim(),
    object_name: $('#oObj').value.trim() === draft.object_label ? draft.object_name : $('#oObj').value.trim(),
    observed_at: $('#oDate').value,
    location: $('#oLoc').value.trim(),
    instrument: $('#oInst').value.trim(),
    notes: $('#oNotes').value.trim(),
    image_id: draft.image_id || null, plan_id: draft.plan_id || null,
    rating: Number($('#oRating').value || 0), complete_plan: $('#oCompletePlan').checked,
  };
  try {
    await api('/api/observations' + (draft.id ? '/' + draft.id : ''), {
      method: draft.id ? 'PUT' : 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    $('#obsModal').classList.remove('on');
    toast('已保存');
    loadObs();
    if (draft.plan_id) loadSavedPlans();
  } catch (e) { toast('保存失败：' + e.message); }
}

/* ============================================================== StarWhisper */
/* The night-plan model comes from the StarWhisper skill pack. When a checkout
   is present the official script computes the numbers; otherwise the built-in
   port does, and the UI always says which one it was. Never claim one is the
   other: the whole point of the engine label is to keep that honest. */
function swBadge(engine, note) {
  const official = engine === 'starwhisper';
  return `<span class="badge ${official ? 'good' : 'plain'}" title="${esc(note || '')}">` +
         `${official ? 'StarWhisper 官方脚本' : '内置实现'}</span>` +
         (note ? ` <span class="small dim">${esc(note)}</span>` : '');
}

function renderSwStatus(status) {
  const box = $('#swStatus');
  if (!box) return;
  if (!status) { box.innerHTML = '<span class="muted">○ 状态未知</span>'; return; }
  if (status.available) {
    box.innerHTML = `<span style="color:var(--good)">✅ 已接入官方脚本</span>` +
      ` <code>starwhisper-night-plan</code>` +
      ` <span class="muted">· ${esc(status.license || '')} · ` +
      `${(status.size_bytes / 1024).toFixed(1)} KB</span>` +
      `<div class="small dim" style="margin-top:4px">${esc(status.root || '')}</div>`;
  } else {
    box.innerHTML = `<span class="muted">○ 未找到，正在使用内置实现</span>` +
      (status.hint ? `<div class="small dim" style="margin-top:4px">${esc(status.hint)}</div>` : '');
  }
}

/* ================================================================ 今晚 */
async function prepTonight() {
  const p = (k, v) => { const el = $(k); if (el.value === '' && v != null) el.value = v; };
  p('#pLat', S.state.site_lat); p('#pLon', S.state.site_lon); p('#pBortle', S.state.site_bortle);
  await loadEquipment();
  loadSavedPlans();
  if (!S.loaded.tonight) { S.loaded.tonight = true; loadTonight(true); }
}

const planParams = () => `lat=${$('#pLat').value}&lon=${$('#pLon').value}&bortle=${$('#pBortle').value}&equipment_id=${encodeURIComponent($('#pEquip').value)}&with_weather=true` +
  (S.activeCapture ? '&plan_id=' + S.activeCapture.plan_id : '');

async function loadTonight(force) {
  const request = ++S.recommendationRequest;
  $('#planArea').innerHTML = '<div class="panel"><div class="pb"><span class="spin"></span> 正在计算今晚的目标…</div></div>';
  let p;
  try {
    p = await api('/api/plan?' + planParams());
    if (request !== S.recommendationRequest) return;
    S.plan = p;
  } catch (e) {
    if (request !== S.recommendationRequest) return;
    $('#planArea').innerHTML = panel('今晚拍什么', 'Tonight',
      `<span class="badge bad">${esc(e.message)}</span>`);
    return;
  }
  const night = p.night || {}, moon = p.moon || {}, dw = p.dark_window || {};
  const hours = windowHours(dw.start, dw.end);
  const metrics = `<div class="metrics" style="margin-bottom:14px">
    ${metric('月面照亮', `${moon.illum}%`, moon.illum > 60 ? 'hot' : '', moon.phase || '')}
    ${metric('暗夜窗口', `<span style="font-size:15px">${esc(dw.start)}–${esc(dw.end)}</span>`, '',
      dw.moonless ? '无月' : (night.note || ''))}
    ${metric('可用时长', hours.toFixed(1), '', 'h')}
    ${metric('候选目标', p.targets ? p.targets.length : 0, 'cool', `/ ${p.total_candidates || 0}`)}
  </div>`;

  const rows = (p.targets || []).map(t => `<tr>
    <td><b>${esc(t.label)}</b> <span class="dim">${esc(t.zh || '')}</span></td>
    <td class="dim">${esc(t.type_zh || '')}</td>
    <td class="n">${t.max_alt}°</td>
    <td class="n">${esc(t.best_at ? t.best_at.slice(5, 16).replace('T', ' ') : t.best_time)}</td>
    <td class="n">${t.window ? t.window[0] + '–' + t.window[1] : '—'}</td>
    <td class="n">${t.moon_sep}°</td>
    <td class="n">${num(t.mag, 1)}</td>
    <td>${t.already_shot ? '<span class="badge good">已拍过</span>' : '<span class="badge plain">未拍</span>'}</td>
    <td><details><summary class="small">推荐理由</summary><div class="small muted">${(t.reasons || []).map(esc).join('<br>')}</div></details></td>
    <td><div class="row"><button class="btn sm" data-goto="${t.ra},${t.dec},${Math.max(1.5, (t.size_deg || 0.5) * 3.5)}">星图</button>
      <button class="btn sm" data-save-target="${esc(t.name)}">保存计划</button></div></td>
  </tr>`).join('');

  const table = `<div class="panel">
    <div class="ph"><span class="lbl">Targets</span><h3>今晚目标清单</h3>
      <span class="right small muted">${esc(p.weather_note || '')}</span></div>
    <div class="pb" style="padding:0">
      <div class="scroll"><table>
        <thead><tr><th>目标</th><th>类型</th><th>最高高度</th><th>最佳时刻</th><th>可见窗口</th>
          <th>与月距离</th><th>星等</th><th>状态</th><th>建议</th><th></th></tr></thead>
        <tbody>${rows || '<tr><td colspan="10" class="dim">今晚没有合适的候选目标</td></tr>'}</tbody>
      </table></div>
    </div></div>`;

  $('#planArea').innerHTML = metrics + table + `<div id="planBudget" style="margin-top:14px"></div>`;
  $$('#planArea [data-save-target]').forEach(b => { b.onclick = () => openPlanModal(b.dataset.saveTarget); });
  loadWeather(p.weather);

  $$('#planArea [data-goto]').forEach(b => {
    b.onclick = () => {
      const [ra, dec, fov] = b.dataset.goto.split(',').map(Number);
      showView('chart');
      SkyMap.goTo(ra, dec, Math.min(60, Math.max(1, fov)));
      toast('已定位到目标，可结合「设备取景框」判断构图');
    };
  });
  renderBudgetInto('#planBudget', hours, p.targets ? p.targets.length : 0);
  loadMessier();
}

function windowHours(a, b) {
  if (!a || !b) return 0;
  const [h1, m1] = a.split(':').map(Number), [h2, m2] = b.split(':').map(Number);
  let d = (h2 * 60 + m2) - (h1 * 60 + m1);
  if (d < 0) d += 1440;
  return d / 60;
}

async function loadMessier() {
  try {
    const m = await api('/api/messier');
    const pct = Math.round(m.captured / m.total * 100);
    $('#messierArea').innerHTML = panel('梅西耶天体进度', 'Messier 109',
      `<div class="row"><span class="muted">已拍到 ${m.captured} / ${m.total}（${pct}%）</span>
        <span class="spacer"></span><span class="small dim">爱好者最经典的一张清单</span></div>
      <div class="bar" style="margin:12px 0 16px"><i style="width:${pct}%"></i></div>
      <div style="display:flex;flex-wrap:wrap;gap:5px">
        ${m.items.map(i => `<span class="badge ${i.done ? 'good' : 'plain'}" title="${esc(i.zh || i.name)}">M${i.m}</span>`).join('')}
      </div>`);
  } catch (e) {
    $('#messierArea').innerHTML = '';
  }
}

async function loadWeather(data = null) {
  const box = $('#weatherArea');
  box.innerHTML = '<div class="panel"><div class="pb"><span class="spin"></span> 正在取天气…</div></div>';
  let w;
  try {
    w = data || await api(`/api/weather?lat=${$('#pLat').value || S.state.site_lat}&lon=${$('#pLon').value || S.state.site_lon}&hours=48`);
    S.weather = w;
  } catch (e) {
    box.innerHTML = panel('天气与透明度', 'Open-Meteo',
      `<span class="badge bad">${esc(e.message)}</span>`);
    return;
  }
  if (!w.ok) {
    box.innerHTML = panel('天气与观测条件', 'Open-Meteo', `<span class="badge bad">${esc(w.error || '天气暂不可用')}</span>`);
    return;
  }
  const summary = w.night || {};
  const night = summary.hours || [];
  const avg = summary.avg_score;
  const best = night.find(h => h.time === summary.best_hour);
  const clouds = night.filter(h => h.cloud != null);
  const cloud = clouds.length ? clouds.reduce((s, h) => s + h.cloud, 0) / clouds.length : null;

  const rows = night.map(h => `<tr>
      <td class="n">${esc((h.time || '').slice(5).replace('T', ' '))}</td>
      <td class="n">${num(h.cloud, 0, '%')}</td>
      <td class="n">${num(h.humidity, 0, '%')}</td>
      <td class="n">${num(h.temp, 1, '°')}</td>
      <td class="n">${num(h.wind, 1, ' km/h')}</td>
      <td>${h.score == null ? '—' : scoreBadge(h.score)} <span class="dim">${esc(h.label || '')}</span></td>
      <td class="dim small">${esc((h.notes || []).slice(0, 2).join('、'))}</td>
    </tr>`).join('');

  box.innerHTML = panel('天气与观测条件', `Open-Meteo · ${w.timezone || ''}`,
    `<p class="small muted">${esc(summary.date || '')} 夜间 · ${esc(summary.note || '')} · 仅显示尚未结束的时段</p>
    <div class="metrics" style="margin-bottom:14px">
      ${metric('夜间平均天况', avg == null ? '—' : avg, avg >= 75 ? 'cool' : (avg < 50 ? 'hot' : ''))}
      ${metric('平均云量', cloud == null ? '—' : cloud.toFixed(0), '', '%')}
      ${metric('最佳时段', best ? `<span style="font-size:14px">${esc((best.time || '').slice(11))}</span>` : '—',
        'cool', best ? `评分 ${best.score}` : '')}
      ${metric('地点', `<span style="font-size:12px">${num(w.lat, 2)}, ${num(w.lon, 2)}</span>`)}
    </div>
    <div class="scroll" style="max-height:340px"><table>
      <thead><tr><th>时刻</th><th>云量</th><th>湿度</th><th>气温</th><th>风速</th><th>天况</th><th>说明</th></tr></thead>
      <tbody>${rows || '<tr><td colspan="7" class="dim">暂无数据</td></tr>'}</tbody>
    </table></div>
    <p class="small dim" style="margin:12px 0 0">数据来源 ${esc(w.source || 'Open-Meteo')}，
      评分综合云量、湿度、风速与能见度，仅供参考。</p>`,
    `<span class="right small dim">缓存 ${w.cached ? '命中' : '未命中'}</span>`);
}

/* ================================================================ 天象 */
async function loadEvents() {
  const box = $('#eventsArea'), sbox = $('#planetsArea'), tbox = $('#satArea');
  box.innerHTML = '<div class="panel"><div class="pb"><span class="spin"></span> 正在推算天象…</div></div>';
  sbox.innerHTML = ''; tbox.innerHTML = '';
  const lat = S.state.site_lat, lon = S.state.site_lon;

  api(`/api/events?lat=${lat}&lon=${lon}`).then(e => {
    S.events = e;
    const items = e.items || [];
    box.innerHTML = panel('未来天象', 'Almanac',
      `<div class="scroll"><table>
        <thead><tr><th>日期</th><th>还有</th><th>天象</th><th>说明</th></tr></thead>
        <tbody>${items.map(i => `<tr>
          <td class="n">${esc(i.date)}</td>
          <td class="n">${i.days_away != null ? i.days_away.toFixed(1) + ' 天' : '—'}</td>
          <td><b>${esc(i.title)}</b> <span class="dim small">${esc(i.title_en || '')}</span></td>
          <td class="dim">${esc(i.detail || '')}</td>
        </tr>`).join('') || '<tr><td colspan="4" class="dim">暂无</td></tr>'}</tbody>
      </table></div>
      <p class="small dim" style="margin:12px 0 0">流星雨给出极大时刻与理论 ZHR；行星事件为冲日与大距。</p>`,
      `<span class="right small dim">生成于 ${esc((e.generated || '').slice(0, 16).replace('T', ' '))} UTC</span>`);
  }).catch(err => {
    box.innerHTML = panel('未来天象', 'Almanac', `<span class="badge bad">${esc(err.message)}</span>`);
  });

  api(`/api/sky/solar?lat=${lat}&lon=${lon}`).then(d => {
    S.solar = d.bodies || [];
    const bodies = (d.bodies || []).filter(b => b.key !== 'sun');
    sbox.innerHTML = panel('日月行星位置与升落', 'Solar system',
      `<div class="scroll"><table>
        <thead><tr><th>天体</th><th>高度</th><th>方位</th><th>星等</th><th>相位</th>
          <th>升起</th><th>中天</th><th>落下</th><th></th></tr></thead>
        <tbody>${bodies.map(b => {
          const ev = b.events || {};
          const alt = Number(b.alt);
          return `<tr>
            <td><b style="color:${esc(b.color || '#fff')}">${esc(b.name)}</b></td>
            <td class="n">${num(b.alt, 1, '°')} ${alt < 0 ? '<span class="badge plain">地平下</span>' : ''}</td>
            <td class="n">${num(b.az, 1, '°')}</td>
            <td class="n">${num(b.mag, 2)}</td>
            <td class="dim">${esc(b.phase || '—')}</td>
            <td class="n">${esc(ev.rise || '—')}</td>
            <td class="n">${esc(ev.transit || '—')}</td>
            <td class="n">${esc(ev.set || '—')}</td>
            <td><button class="btn sm" data-go="${b.ra},${b.dec}">星图</button></td>
          </tr>`;
        }).join('') || '<tr><td colspan="9" class="dim">暂无</td></tr>'}</tbody>
      </table></div>
      <p class="small dim" style="margin:12px 0 0">行星位置用 astropy 内置星历实时计算；升落时间为本地时间。</p>`);
    $$('#planetsArea [data-go]').forEach(b => {
      b.onclick = () => {
        const [ra, dec] = b.dataset.go.split(',').map(Number);
        showView('chart');
        SkyMap.goTo(ra, dec, 15);
      };
    });
  }).catch(err => {
    sbox.innerHTML = panel('日月行星位置与升落', 'Solar system',
      `<span class="badge bad">${esc(err.message)}</span>`);
  });

  api(`/api/satellites?lat=${lat}&lon=${lon}&hours=72`).then(d => {
    S.sats = d;
    const hl = d.highlights || [];
    tbox.innerHTML = panel('人造卫星可见过境', 'Satellites',
      `<div class="metrics" style="margin-bottom:14px">
        ${metric('在轨目标', d.satellites || 0, 'cool')}
        ${metric('未来 72h 过境', d.total_count || 0)}
        ${metric('其中可见', d.visible_count || 0, 'hot')}
        ${metric('精选', hl.length)}
      </div>
      <div class="scroll" style="max-height:360px"><table>
        <thead><tr><th>卫星</th><th>NORAD</th><th>时刻（本地）</th><th>高度</th><th>时长</th>
          <th>亮度评价</th></tr></thead>
        <tbody>${hl.map(p => `<tr>
          <td><b>${esc(p.name)}</b></td>
          <td class="n">${esc(p.norad)}</td>
          <td class="n">${esc(isoDate(p.start))} ${esc(isoClock(p.peak))}</td>
          <td class="n">${num(p.max_alt, 0, '°')}</td>
          <td class="n">${Math.round((p.duration_s || 0) / 60)} 分</td>
          <td><span class="badge ${p.quality === '极佳' ? 'good' : p.quality === '良好' ? 'inst' : 'plain'}">${esc(p.quality || '')}</span></td>
        </tr>`).join('') || '<tr><td colspan="6" class="dim">暂无过境数据</td></tr>'}</tbody>
      </table></div>
      <p class="small dim" style="margin:12px 0 0">${esc(d.note || '')}</p>`);
  }).catch(err => {
    tbox.innerHTML = panel('人造卫星可见过境', 'Satellites',
      `<span class="badge bad">${esc(err.message)}</span>`);
  });
}

/* ================================================================ 工具 */
function loadEquipment() {
  if (S.equipmentPromise) return S.equipmentPromise;
  if (S.loaded.equip) return Promise.resolve(S.equip);
  S.loaded.equip = true;
  S.equipmentPromise = api('/api/nightplan/equipment').then(r => {
    S.presets = r.items || [];
    S.equip = [...S.presets, ...(S.workspace ? S.workspace.equipment : [])];
    S.defaults = r.default_config || null;
    S.sw = r.engine || null;
    renderSwStatus(S.sw);
    S.equipById = {};
    S.equip.forEach(e => { S.equipById[e.id] = e; });
    const opts = S.equip.map(e =>
      `<option value="${esc(e.id)}">${esc(e.label)}</option>`).join('');
    [$('#pEquip'), $('#fovEquip'), $('#L_equip')].forEach((sel, i) => {
      if (!sel) return;
      sel.innerHTML = (i === 2 ? '<option value="">不使用</option>' : '') + opts;
    });
    if (S.equip.length) {
      const selected = S.workspace ? S.workspace.selection.equipment_id : null;
      $('#pEquip').value = $('#fovEquip').value = String(S.equipById[selected] ? selected : S.equip[0].id);
    }
    if (S.defaults) {
      const ex = S.defaults.exposure || {};
      if (ex.count) $('#pCount').value = ex.count;
      if (ex.time) $('#pExpo').value = ex.time;
    }
    applyFovEquip();
    renderEquipTable();
    applyActiveEquipment(S.equipById[$('#pEquip').value]);
    renderProfiles();
    return S.equip;
  }).catch(() => {
    S.loaded.equip = false;
    return [];
  }).finally(() => { S.equipmentPromise = null; });
  return S.equipmentPromise;
}

function loadTools() {
  const p = loadEquipment();
  p.then(() => { calcFov(); loadBudgetTools(); });
  if (!$('#lintText').value) {
    $('#lintText').value = 'M42, 83.82, -5.39\nM31, 10.68, 41.27';
  }
}

function applyFovEquip() {
  const e = S.equipById[$('#fovEquip').value];
  if (!e) return;
  $('#fovFocal').value = e.focal;
  $('#fovW').value = e.sensor[0];
  $('#fovH').value = e.sensor[1];
  $('#fovPixel').value = e.pixel;
  calcFov();
}

async function calcFov() {
  const box = $('#fovOut');
  if (!box) return;
  const q = new URLSearchParams({
    equipment: $('#fovEquip').value || '',
    target: $('#fovTarget').value.trim(),
    lat: S.state.site_lat, lon: S.state.site_lon,
    focal: $('#fovFocal').value || 0,
    sensor_w: $('#fovW').value || 0,
    sensor_h: $('#fovH').value || 0,
    pixel: $('#fovPixel').value || 0,
  });
  let d;
  try { d = await api('/api/tools/fov?' + q.toString()); } catch (e) {
    box.innerHTML = `<span class="badge bad">${esc(e.message)}</span>`;
    return;
  }
  const e = d.equipment || {};
  let html = '';
  if (e.fov_w_deg) {
    html += `<div class="metrics" style="margin:14px 0 0">
      ${metric('视场', `<span style="font-size:15px">${e.fov_w_deg.toFixed(2)}°×${e.fov_h_deg.toFixed(2)}°</span>`)}
      ${metric('视场角分', `${e.fov_w_arcmin.toFixed(0)}′×${e.fov_h_arcmin.toFixed(0)}′`)}
      ${metric('像素比例', e.pixel_scale.toFixed(2), 'cool', '″/px')}
      ${metric('等效焦距', e.focal, '', 'mm')}
    </div>`;
  }
  if (d.fit) {
    const f = d.fit;
    const cls = /超出/.test(f.verdict) ? 'bad' : /太小/.test(f.verdict) ? 'warn'
      : /偏小/.test(f.verdict) ? 'warn' : 'good';
    html += `<div class="find ${cls}" style="margin-top:14px">
      <b>${esc((d.target.zh || d.target.label))}</b>
      <span class="badge ${cls === 'good' ? 'good' : cls === 'bad' ? 'bad' : 'warn'}">${esc(f.verdict)}</span>
      <p>目标视大小 ${f.object_deg.toFixed(2)}°，视场宽度 ${f.fov_w_deg.toFixed(2)}°，
        约占画面宽度 <b>${(f.fill * 100).toFixed(0)}%</b>。</p>
      <div class="adv">构图参考：目标占画幅 25%–80% 时最容易出好片。</div>
    </div>`;
  } else if ($('#fovTarget').value.trim()) {
    html += `<p class="small muted" style="margin:12px 0 0">没找到「${esc($('#fovTarget').value.trim())}」这个目标，试试 M42、NGC 7000 或中文名。</p>`;
  }
  box.innerHTML = html;
}

/* The budget panel can appear twice (今晚 and 工具), so every control is scoped
   to its own container instead of using global ids. */
function renderBudgetInto(sel, hours, capacityHint) {
  const box = $(sel);
  if (!box) return;
  box.innerHTML = panel('曝光预算', 'StarWhisper model',
    `<div class="row" style="margin-bottom:12px">
      <div class="field" style="margin:0;width:150px"><label class="f">滤镜组合</label>
        <select data-k="filters">${Object.keys(FILTER_SETS).map(k => `<option>${esc(k)}</option>`).join('')}</select></div>
      <div class="field" style="margin:0;width:110px"><label class="f">单帧秒数</label>
        <input data-k="expo" type="number" value="${esc($('#pExpo').value || 30)}"></div>
      <div class="field" style="margin:0;width:110px"><label class="f">帧数/滤镜</label>
        <input data-k="count" type="number" value="${esc($('#pCount').value || 20)}"></div>
      <div class="field" style="margin:0;width:110px"><label class="f">转向开销 s</label>
        <input data-k="slew" type="number" value="${esc($('#pSlew').value || 60)}"></div>
      <div class="field" style="margin:0;width:110px"><label class="f">时间窗 h</label>
        <input data-k="hours" type="number" step="0.1" value="${hours ? hours.toFixed(1) : 6}"></div>
      <button class="btn sm" data-k="go" style="margin-top:16px">重算</button>
    </div>
    <div data-k="out"><span class="small muted">正在计算…</span></div>
    ${capacityHint ? `<p class="small dim" style="margin:12px 0 0">今晚候选目标 ${capacityHint} 个，可与上面容量对照。</p>` : ''}
    <p class="small dim" style="margin:10px 0 0">单目标耗时 = 滤镜数 ×（张数 × 曝光 + （张数−1）× 间隔）+ 转向开销；
      一夜容量 = 时间窗 ÷ 单目标耗时。这是<b>几何上界</b>，未计入方位角、月亮规避、天气与转向路径。</p>`,
    `<span class="right" data-k="engine"></span>`);
  const q = k => box.querySelector(`[data-k="${k}"]`);
  const filters = filterNames($('#pFilters').value);
  const key = Object.keys(FILTER_SETS).find(k => JSON.stringify(FILTER_SETS[k]) === JSON.stringify(filters));
  if (key) q('filters').value = key;
  else {
    FILTER_SETS['当前参数'] = filters;
    q('filters').insertAdjacentHTML('beforeend', '<option>当前参数</option>');
    q('filters').value = '当前参数';
  }
  q('go').onclick = () => runBudget(box);
  ['expo', 'count', 'slew', 'hours'].forEach(k => {
    q(k).oninput = debounce(() => runBudget(box), 380);
  });
  q('filters').onchange = () => runBudget(box);
  runBudget(box);
}

function loadBudgetTools() {
  renderBudgetInto('#budgetOut', windowHours('20:00', '04:00'), 0);
}

async function runBudget(box) {
  if (!box) return;
  const q = k => box.querySelector(`[data-k="${k}"]`);
  const out = q('out');
  if (!out) return;
  const cfg = {
    time_windows: { night: parseFloat(q('hours').value) || 6 },
    filters: FILTER_SETS[q('filters').value] || ['L'],
    exposure: {
      count: parseFloat(q('count').value) || 20,
      time: parseFloat(q('expo').value) || 30,
      wait: 0,
    },
  };
  try {
    const r = await api('/api/nightplan/budget', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ config: cfg, slew_seconds: parseFloat(q('slew').value) || 60 }),
    });
    const b = r.budget || {};
    const eng = box.querySelector('[data-k="engine"]');
    if (eng) eng.innerHTML = swBadge(r.engine, r.engine_note);
    out.innerHTML = `<div class="metrics">
        ${metric('单目标耗时', b.minutes_per_target, 'hot', '分')}
        ${metric('一晚容量', b.targets_that_fit, 'cool', '个目标')}
        ${metric('每滤镜积分', (b.integration_minutes || 0).toFixed(0), '', '分')}
        ${metric('滤镜数', (b.filters || []).length)}
      </div>
      <p class="small dim" style="margin:10px 0 0">按官方脚本的口径，这是<b>几何容量上界</b>，
        不是排班结果；${esc(b.note || '')}</p>
      ${(r.problems || []).length
        ? (r.problems || []).map(p => `<div class="find ${p.level === 'error' ? 'bad' : 'warn'}" style="margin-top:12px">
            <b>${esc(p.level === 'error' ? '配置错误' : '提醒')}</b>
            <p>${esc(p.message || p.field || '')}${p.field ? ` <span class="dim">(${esc(p.field)})</span>` : ''}</p></div>`).join('')
        : '<p class="small dim" style="margin:10px 0 0">配置通过 StarWhisper 的 check-config。</p>'}`;
  } catch (e) {
    out.innerHTML = `<span class="badge bad">${esc(e.message)}</span>`;
  }
}

function renderEquipTable() {
  const t = $('#equipTable');
  if (!t) return;
  t.innerHTML = `<thead><tr><th>器材</th><th>口径/焦距</th><th>像元</th><th>视场</th>
      <th>像素比例</th><th>说明</th></tr></thead>
    <tbody>${S.equip.map(e => `<tr>
      <td><b>${esc(e.label)}</b></td>
      <td class="n">${e.aperture}/${e.focal} mm</td>
      <td class="n">${e.pixel} μm</td>
      <td class="n">${e.fov_w_deg.toFixed(2)}°×${e.fov_h_deg.toFixed(2)}°</td>
      <td class="n">${e.pixel_scale.toFixed(2)}″/px</td>
      <td class="dim small">${esc(e.note || '')}</td>
    </tr>`).join('')}</tbody>`;
  $$('#equipTable tbody tr').forEach((tr, i) => {
    tr.style.cursor = 'pointer';
    tr.title = '点击填入视场计算器／设备取景框';
    tr.onclick = () => {
      $('#fovEquip').value = S.equip[i].id;
      applyFovEquip();
      $('#L_equip').value = S.equip[i].id;
      $('#L_equip').onchange();
      toast(`已选用 ${S.equip[i].label}（视场 ${S.equip[i].fov_w_deg.toFixed(2)}°）`);
    };
  });
}

async function runLint(text, outSel) {
  const out = $(outSel);
  const rows = String(text || '').split('\n').map(l => l.trim()).filter(Boolean).map(l => {
    const p = l.split(/[,，\t]+/).map(x => x.trim());
    return { name: p[0] || '', ra: parseFloat(p[1]), dec: parseFloat(p[2]) };
  });
  if (!rows.length) { out.innerHTML = '<span class="small muted">先填几行目标吧</span>'; return; }
  try {
    const r = await api('/api/nightplan/lint', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ targets: rows, slew_seconds: 60 }),
    });
    out.innerHTML = `
      <div class="row small muted" style="margin-bottom:9px">
        ${swBadge(r.engine, r.engine_note || '')}</div>
      <div class="metrics" style="margin-bottom:12px">
        ${metric('总行数', r.rows)}
        ${metric('有效', r.valid, 'cool')}
        ${metric('错误', (r.errors || []).length, (r.errors || []).length ? 'hot' : '')}
        ${metric('容量', r.capacity, '', '个')}
      </div>
      ${(r.errors || []).map(e => `<div class="find bad">
        <b>${e.row ? '第 ' + e.row + ' 行' : ''}${e.target ? ' · ' + esc(e.target) : ''}</b>
        <p>${esc(e.message)}</p></div>`).join('')}
      ${(r.warnings || []).map(e => `<div class="find warn">
        <b>${e.row ? '第 ' + e.row + ' 行' : ''}${e.target ? ' · ' + esc(e.target) : ''}</b>
        <p>${esc(e.message)}</p></div>`).join('')}
      <p class="small" style="margin:10px 0 0">${esc(r.verdict || '')}</p>`;
  } catch (e) {
    out.innerHTML = `<span class="badge bad">${esc(e.message)}</span>`;
  }
}

/* ================================================================ 设置 */
function setSecret(kind, isSet, hint) {
  const box = $(kind === 'anet' ? '#anetStatus' : '#llmStatus');
  const input = $(kind === 'anet' ? '#sAnet' : '#sLlmKey');
  if (!box) return;
  if (isSet) {
    box.innerHTML = `<span class="ok" style="color:var(--good)">✅ 已保存</span>` +
      (hint ? ` <code>${esc(hint)}</code>` : '') +
      ` <span class="muted">· 留空保存不会覆盖它</span>` +
      ` <button class="btn ghost sm" data-clear="${kind}">清除</button>`;
    input.placeholder = '如需更换，在此输入新的 Key';
  } else {
    box.innerHTML = `<span class="muted">○ 尚未配置</span>`;
    input.placeholder = '在此粘贴 Key';
  }
  const btn = box.querySelector('[data-clear]');
  if (btn) {
    btn.onclick = () => {
      if (!confirm('确定清除已保存的 Key？')) return;
      clearSecret(kind);
    };
  }
}

async function clearSecret(kind) {
  const key = kind === 'anet' ? 'astrometry_api_key' : 'llm_api_key';
  try {
    await api('/api/settings', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ [key]: '', [key + '_clear']: true }),
    });
    toast('已清除');
    loadSettings();
  } catch (e) { toast('清除失败：' + e.message); }
}

async function loadSettings() {
  if (!S.me) return;
  $('#sUser').value = S.me.username + (S.me.is_admin ? '（管理员）' : '');
  let s;
  try { s = await api('/api/settings'); } catch (e) { return; }
  if (!S.sw) {
    try { S.sw = await api('/api/starwhisper/status'); renderSwStatus(S.sw); } catch (e) { /* 可选 */ }
  } else {
    renderSwStatus(S.sw);
  }
  $('#sLat').value = S.state.site_lat; $('#sLon').value = S.state.site_lon;
  $('#sSiteName').value = S.state.site_name_obs || '';
  $('#sSiteName').dataset.auto = '';
  $('#sBortle').value = S.state.site_bortle;
  if (!S.loaded.popular) {                    // one cheap call for the quick-pick row
    S.loaded.popular = true;
    api('/api/geo/search?q=').then(r => renderPopular(r.popular || [])).catch(() => {});
  }

  const about = () => `
    <div>用户数</div><div class="num">${S.state.users} / ${S.state.max_users}</div>
    <div>星表</div><div>${S.state.catalog_ready ? '已就绪' : '缺失'}</div>
    <div>本地解算</div><div>可用（三角不变量匹配）</div>
    <div>astrometry.net</div><div>${s.astrometry_api_key_set ? '已配置' : '未配置'}</div>
    <div>AI 解读</div><div>${s.llm_enabled ? '已启用' : '未启用'}</div>
    <div>夜计划引擎</div><div>${S.sw && S.sw.available ? 'StarWhisper 官方脚本' : '内置实现'}</div>
    <div>站点</div><div>${esc(S.state.site_name_obs || s.site_name || '—')}</div>`;

  if (S.me.is_admin) {
    $('#nonAdminHint').style.display = 'none';
    $('#adminFields').style.display = '';
    $('#sSite').value = s.site_name || '';
    setSecret('anet', s.astrometry_api_key_set, s.astrometry_api_key_hint);
    $('#sAnetUrl').value = s.astrometry_api_url || '';
    $('#sLlmOn').checked = !!s.llm_enabled;
    $('#sLlmUrl').value = s.llm_base_url || '';
    setSecret('llm', s.llm_api_key_set, s.llm_api_key_hint);
    $('#sLlmModel').value = s.llm_model || '';
    $('#sSwRoot').value = s.starwhisper_root || '';
    $('#sOpenReg').checked = !!s.allow_open_registration;
    $('#sInvite').value = s.invite_code || '';
    $('#sMaxUsers').value = s.max_users;
    $('#aboutKv').innerHTML = about();
  } else {
    $('#nonAdminHint').style.display = '';
    $('#adminFields').style.display = 'none';
    $('#aboutKv').innerHTML = about();
  }
}

/* ======================================================== 观测地点选择 */
/* The site is a *setting*: it never changes on its own, and it should not —
   the app cannot know that you drove to a dark-sky site tonight. What it can
   do is make picking a place one click instead of looking up coordinates. */

function hidePlaceSuggest() {
  const b = $('#placeSuggest');
  if (b) b.style.display = 'none';
}

let placeTimer = 0;
async function searchPlace(q) {
  const box = $('#placeSuggest');
  q = (q || '').trim();
  if (q.length < 1) { hidePlaceSuggest(); return; }
  let r;
  try { r = await api('/api/geo/search?q=' + encodeURIComponent(q) + '&limit=8'); }
  catch (e) {
    box.innerHTML = `<div class="muted">地名服务连不上：${esc(e.message)}</div>`;
    box.style.display = '';
    return;
  }
  if (!r.ok) {
    box.innerHTML = `<div class="muted">${esc(r.error || '地名服务不可用')}</div>`;
    box.style.display = '';
    return;
  }
  if (!r.items.length) {
    box.innerHTML = `<div class="muted">没找到「${esc(q)}」。试试中文全名（如 广州市）或拼音（Lijiang）</div>`;
    box.style.display = '';
    return;
  }
  box.innerHTML = r.items.map((it, i) => `<div data-i="${i}">
      <span>${esc(it.name)}${it.admin1 ? ' · ' + esc(it.admin1) : ''}</span>
      <span class="ty">${esc(it.lat.toFixed(2))}, ${esc(it.lon.toFixed(2))}</span>
    </div>`).join('');
  box.style.display = '';
  $$('div[data-i]', box).forEach(d => {
    d.onclick = () => applyPlace(r.items[+d.dataset.i]);
  });
  if (r.popular) renderPopular(r.popular);
}

function renderPopular(list) {
  const box = $('#placePopular');
  if (!box || box.dataset.done === '1') return;
  box.dataset.done = '1';
  box.innerHTML = `<span class="small dim">常用：</span>` + list.slice(0, 10).map(c =>
    `<button class="btn sm" data-city="${esc(c)}">${esc(c)}</button>`).join('');
  $$('[data-city]', box).forEach(b => {
    b.onclick = () => { $('#sPlaceSearch').value = b.dataset.city; searchPlace(b.dataset.city); };
  });
}

function applyPlace(it) {
  hidePlaceSuggest();
  $('#sPlaceSearch').value = it.label || it.name;
  $('#sLat').value = it.lat;
  $('#sLon').value = it.lon;
  if (!$('#sSiteName').value.trim() || $('#sSiteName').dataset.auto === '1') {
    $('#sSiteName').value = it.name;
    $('#sSiteName').dataset.auto = '1';
  }
  const tz = it.timezone ? `，时区 ${it.timezone}` : '';
  $('#placeHint').innerHTML =
    `已填入 <b>${esc(it.label)}</b>（${it.lat}°, ${it.lon}°${esc(tz)}）。` +
    `经纬度是当地行政中心的坐标，实际观测点可以再手动微调。`;
  toast('已填入 ' + (it.label || it.name) + '，记得点「保存站点」');
}

function useBrowserLocation() {
  const hint = $('#placeHint');
  if (!navigator.geolocation) {
    hint.innerHTML = '这个浏览器不支持定位，改用手动输入或搜索城市。';
    return;
  }
  // Browsers only expose geolocation in a secure context: http://127.0.0.1
  // counts, but http://192.168.x.x does not — which is exactly how a phone
  // reaches this app over the LAN, so say so rather than failing silently.
  const secure = window.isSecureContext ||
                 location.hostname === 'localhost' || location.hostname === '127.0.0.1';
  if (!secure) {
    hint.innerHTML = '浏览器定位只在 https 或 localhost 下可用。' +
      '你现在是用 <code>' + esc(location.hostname) + '</code> 访问的，' +
      '请改用上面的城市搜索，或手动填写经纬度。';
    return;
  }
  hint.textContent = '正在向浏览器申请定位权限…';
  navigator.geolocation.getCurrentPosition(
    pos => {
      const la = Math.round(pos.coords.latitude * 1e4) / 1e4;
      const lo = Math.round(pos.coords.longitude * 1e4) / 1e4;
      $('#sLat').value = la;
      $('#sLon').value = lo;
      if (!$('#sSiteName').value.trim() || $('#sSiteName').dataset.auto === '1') {
        // the geocoder is forward-only, so we do not invent a name for a
        // coordinate — we label it and let the user rename it
        $('#sSiteName').value = '我的位置';
        $('#sSiteName').dataset.auto = '1';
      }
      const acc = pos.coords.accuracy ? `（精度约 ${Math.round(pos.coords.accuracy)} m）` : '';
      hint.innerHTML = `已定位到 ${la}°, ${lo}°${acc}。` +
        `想让它显示成地名，就在上面搜一下城市；记得点「保存站点」。`;
    },
    err => {
      const why = { 1: '你拒绝了定位权限', 2: '浏览器拿不到位置', 3: '定位超时' }[err.code] || err.message;
      hint.innerHTML = `${esc(why)}。请用上面的城市搜索，或手动填写经纬度。`;
    },
    { enableHighAccuracy: false, timeout: 12000, maximumAge: 600000 }
  );
}

async function saveSite() {
  if (S.workspace) return saveSiteProfile();
  const body = {
    site_lat: parseFloat($('#sLat').value), site_lon: parseFloat($('#sLon').value),
    site_name_obs: $('#sSiteName').value, site_bortle: parseInt($('#sBortle').value, 10),
  };
  if (!isFinite(body.site_lat) || !isFinite(body.site_lon) || Math.abs(body.site_lat) > 90 || Math.abs(body.site_lon) > 180) {
    toast('纬度须在 −90 到 90，经度须在 −180 到 180 之间'); return;
  }
  try {
    if (S.me.is_admin) {
      await api('/api/settings', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
    } else {
      localStorage.setItem('al_site:' + S.me.id, JSON.stringify(body));
    }
    Object.assign(S.state, body);
    $('#topSite').textContent = S.state.site_name_obs || S.state.site_name || '—';
    $('#topCoords').textContent = siteCoords();
    if (S.loaded.chart) {
      SkyMap.setSite(body.site_lat, body.site_lon);
      SkyMap.redrawAll();
    }
    S.loaded.tonight = false; S.loaded.weather = false;
    $('#pLat').value = body.site_lat; $('#pLon').value = body.site_lon; $('#pBortle').value = body.site_bortle;
    loadHeader();
    toast('站点已保存，星图与今晚计划都会跟着更新');
  } catch (e) { toast('保存失败：' + e.message); }
}

async function saveAdmin() {
  const anet = $('#sAnet').value.trim(), llmKey = $('#sLlmKey').value.trim();
  const body = {
    site_name: $('#sSite').value,
    astrometry_api_url: $('#sAnetUrl').value,
    llm_enabled: $('#sLlmOn').checked,
    llm_base_url: $('#sLlmUrl').value,
    llm_model: $('#sLlmModel').value,
    starwhisper_root: $('#sSwRoot').value.trim(),
    allow_open_registration: $('#sOpenReg').checked,
    invite_code: $('#sInvite').value,
    max_users: parseInt($('#sMaxUsers').value, 10),
  };
  const changed = [];
  if (anet) { body.astrometry_api_key = anet; changed.push('astrometry.net Key'); }
  if (llmKey) { body.llm_api_key = llmKey; changed.push('AI 接口 Key'); }
  try {
    const r = await api('/api/settings', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    const s = (r.settings) || {};
    $('#sAnet').value = '';
    $('#sLlmKey').value = '';
    setSecret('anet', s.astrometry_api_key_set, s.astrometry_api_key_hint);
    setSecret('llm', s.llm_api_key_set, s.llm_api_key_hint);
    const bits = [];
    if (changed.length) bits.push('已更新 ' + changed.join('、'));
    bits.push('astrometry.net ' + (s.astrometry_api_key_set ? '已配置' : '未配置'));
    if (s.llm_enabled) bits.push('AI 解读已启用');
    toast('设置已保存 · ' + bits.join(' · '), 5600);
    // the StarWhisper path may have just changed: re-detect before redrawing
    try { S.sw = await api('/api/starwhisper/status'); renderSwStatus(S.sw); } catch (e) { /* 可选 */ }
    if (S.loaded.tonight) { S.loaded.tonight = false; }
    loadSettings();
  } catch (e) { toast('保存失败：' + e.message); }
}

async function changePwd() {
  try {
    await api('/api/password', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ old: $('#sOld').value, new: $('#sNew').value }),
    });
    toast('密码已修改，请重新登录');
    setTimeout(() => location.reload(), 1300);
  } catch (e) { toast(e.message); }
}

/* ============================================================== top chips */
async function loadHeader() {
  const chips = $('#topChips');
  try {
    const p = await api('/api/plan?' + `lat=${S.state.site_lat}&lon=${S.state.site_lon}&bortle=${S.state.site_bortle}`);
    S.plan = S.plan || p;
    const moon = p.moon || {}, dw = p.dark_window || {};
    chips.innerHTML =
      `<span class="chip"><span class="k">月相</span>${esc(moon.phase || '')} ${moon.illum}%</span>` +
      `<span class="chip"><span class="k">暗夜</span>${esc(dw.start)}–${esc(dw.end)}</span>`;
  } catch (e) { chips.innerHTML = ''; }
  try {
    const w = await api(`/api/weather?lat=${S.state.site_lat}&lon=${S.state.site_lon}&hours=24`);
    const avg = w.night ? w.night.avg_score : null;
    if (avg != null) {
      const label = avg >= 85 ? '极佳' : avg >= 70 ? '不错' : avg >= 50 ? '一般' : avg >= 30 ? '较差' : '不适合';
      chips.insertAdjacentHTML('beforeend',
        `<span class="chip ${avg >= 75 ? 'cool' : avg < 50 ? 'hot' : ''}">` +
        `<span class="k">今夜天况</span>${avg} ${label}</span>`);
    }
  } catch (e) { /* weather is optional */ }
  renderClock(false);
}

/* ================================================== personal observing workspace */
const localDate = () => {
  const d = new Date(), p = n => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
};
const filterNames = value => String(value || 'L').split(/[,，]/).map(s => s.trim()).filter(Boolean);
const jsonPost = body => ({ method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

function applySiteProfile(site) {
  ++S.recommendationRequest;
  Object.assign(S.state, { site_lat: site.lat, site_lon: site.lon, site_bortle: site.bortle, site_name_obs: site.name });
  $('#pLat').value = site.lat; $('#pLon').value = site.lon; $('#pBortle').value = site.bortle;
  $('#sLat').value = site.lat; $('#sLon').value = site.lon; $('#sBortle').value = site.bortle; $('#sSiteName').value = site.name;
  $('#topSite').textContent = site.name; $('#topCoords').textContent = siteCoords();
  if (S.loaded.chart) { SkyMap.setSite(site.lat, site.lon); SkyMap.redrawAll(); }
  S.loaded.tonight = false; S.loaded.weather = false;
}

function renderProfiles() {
  if (!S.workspace) return;
  const sites = S.workspace.sites.map(s => `<option value="${s.id}">${esc(s.name)}</option>`).join('');
  $('#sProfile').innerHTML = '<option value="">新地点</option>' + sites;
  $('#pSite').innerHTML = '<option value="">当前地点</option>' + sites;
  $('#sProfile').value = $('#pSite').value = S.workspace.selection.site_id || '';
  $('#eProfile').innerHTML = '<option value="">新设备</option>' + S.workspace.equipment.map(e =>
    `<option value="${e.id}">${esc(e.label)}</option>`).join('');
  $('#eProfile').value = S.workspace.equipment.some(e => String(e.id) === String(S.workspace.selection.equipment_id))
    ? S.workspace.selection.equipment_id : '';
  $('#ePreset').innerHTML = '<option value="">选择预设</option>' + S.presets.map(e =>
    `<option value="${esc(e.id)}">${esc(e.label)}</option>`).join('');
  editEquipmentProfile();
}

function editSiteProfile() {
  const site = (S.workspace ? S.workspace.sites : []).find(s => String(s.id) === $('#sProfile').value);
  if (site) {
    $('#sLat').value = site.lat; $('#sLon').value = site.lon; $('#sBortle').value = site.bortle; $('#sSiteName').value = site.name;
  } else $('#sSiteName').value = '';
}

async function useSite(id) {
  if (!S.workspace) return;
  try {
    S.workspace.selection = await api('/api/workspace/selection', jsonPost({ site_id: id ? Number(id) : null }));
    S.activeCapture = null;
    const site = S.workspace.sites.find(s => s.id === Number(id));
    if (site) applySiteProfile(site);
    renderProfiles(); updateCaptureSummary(); loadHeader();
    toast(site ? '已使用地点：' + site.name : '已使用当前地点');
  } catch (e) { toast('切换地点失败：' + e.message); }
}

function fillEquipmentForm(e) {
  e = e || { label: '', sensor: [5.6, 3.2], focal: 250, aperture: 50, pixel: 2.9 };
  $('#eName').value = e.label || '';
  $('#eFocal').value = e.focal; $('#eAperture').value = e.aperture; $('#ePixel').value = e.pixel;
  $('#eWidth').value = e.sensor[0]; $('#eHeight').value = e.sensor[1];
  $('#eExposure').value = e.exposure || 30; $('#eCount').value = e.count || 20;
  $('#eFilters').value = (e.filters || ['L']).join(',');
}

function editEquipmentProfile() {
  fillEquipmentForm((S.workspace ? S.workspace.equipment : []).find(e => String(e.id) === $('#eProfile').value));
}

function applyActiveEquipment(e) {
  if (!e) return;
  ++S.recommendationRequest;
  S.equipById[e.id] = e;
  $('#pEquip').value = $('#fovEquip').value = $('#L_equip').value = String(e.id);
  $('#pExpo').value = e.exposure || 30; $('#pCount').value = e.count || 20;
  $('#pFilters').value = (e.filters || ['L']).join(',');
  if (!$('#fFov').value || $('#fFov').value === S.autoFov) {
    S.autoFov = String(e.fov_w_deg); $('#fFov').value = S.autoFov;
  }
  if (S.loaded.chart) {
    SkyMap.setEquip(e); SkyMap.setLayer('frame', true); $('#L_frame').checked = true;
  }
  applyFovEquip();
  S.loaded.tonight = false;
  updateCaptureSummary();
}

async function useEquipment(id) {
  const e = S.equip.find(r => String(r.id) === String(id));
  if (!e) return;
  try {
    if (S.workspace) S.workspace.selection = await api('/api/workspace/selection', jsonPost({ equipment_id: id }));
    S.activeCapture = null;
    S.equipById = Object.fromEntries(S.equip.map(r => [r.id, r]));
    applyActiveEquipment(e);
    renderProfiles();
    toast('已使用设备：' + e.label);
  } catch (err) { toast('切换设备失败：' + err.message); }
}

async function saveEquipmentProfile() {
  const body = { name: $('#eName').value, focal: $('#eFocal').value, aperture: $('#eAperture').value,
    pixel: $('#ePixel').value, sensor_w: $('#eWidth').value, sensor_h: $('#eHeight').value,
    exposure: $('#eExposure').value, count: $('#eCount').value, filters: filterNames($('#eFilters').value) };
  try {
    const id = $('#eProfile').value;
    const saved = await api('/api/profiles/' + 'equipment' + (id ? '/' + id : ''), {
      ...jsonPost(body), method: id ? 'PUT' : 'POST',
    });
    S.workspace = await api('/api/workspace');
    S.loaded.equip = false;
    await loadEquipment();
    await useEquipment(String(saved.id));
  } catch (e) { toast('保存设备失败：' + e.message); }
}

async function saveSiteProfile() {
  const body = { name: $('#sSiteName').value, lat: $('#sLat').value, lon: $('#sLon').value, bortle: $('#sBortle').value };
  try {
    const id = $('#sProfile').value;
    const saved = await api('/api/profiles/' + 'site' + (id ? '/' + id : ''), {
      ...jsonPost(body), method: id ? 'PUT' : 'POST',
    });
    S.workspace = await api('/api/workspace');
    await useSite(String(saved.id));
  } catch (e) { toast('保存地点失败：' + e.message); }
}

function capturePayload() {
  if (S.activeCapture) {
    const selected = $('#capturePanel').value;
    return { plan_id: S.activeCapture.plan_id, ...(selected ? {panel_index:Number(selected)} : {}) };
  }
  const lat = $('#pLat').value === '' ? S.state.site_lat : Number($('#pLat').value);
  const lon = $('#pLon').value === '' ? S.state.site_lon : Number($('#pLon').value);
  const sameSite = Number(lat) === Number(S.state.site_lat) && Number(lon) === Number(S.state.site_lon);
  return {
    site: { name: sameSite ? (S.state.site_name_obs || '当前观测点') : '临时观测点', lat, lon,
      bortle: Number($('#pBortle').value || S.state.site_bortle) },
    equipment_id: $('#pEquip').value || null,
    exposure: { time: Number($('#pExpo').value || 30), count: Number($('#pCount').value || 20),
      filters: filterNames($('#pFilters').value), slew_seconds: Number($('#pSlew').value || 0) },
  };
}

function contextText(ctx) {
  const exp = ctx.exposure || {};
  return [(ctx.site || {}).name || '未指定地点', (ctx.equipment || {}).label || '未指定设备',
    exp.time ? `${exp.time}s × ${exp.count} 帧/滤镜 · ${(exp.filters || ['L']).join('/')}` : '',
    ctx.minutes_per_target ? `预计 ${ctx.minutes_per_target} 分钟${ctx.framing && ctx.framing.panels.length > 1 ? '/面板' : ''}（几何预算）` : '',
    ctx.framing && ctx.framing.panels.length > 1 ? `${ctx.framing.rows}×${ctx.framing.cols} 面板 · 总预算 ${ctx.mosaic_minutes || (ctx.minutes_per_target*ctx.framing.panels.length).toFixed(1)} 分钟` : '',
    ctx.panel ? `本次面板 #${ctx.panel.index}` : ''].filter(Boolean).join(' · ');
}

function updateCaptureSummary() {
  const ctx = S.activeCapture || { site: capturePayload().site, equipment: S.equipById[$('#pEquip').value], exposure: capturePayload().exposure };
  $('#captureSummary').textContent = (S.activeCapture ? '使用保存时的计划参数：' : '本次拍摄：') + contextText(ctx);
  $('#btnClearPlan').style.display = S.activeCapture ? '' : 'none';
  $('#capturePanelWrap').style.display = S.activeCapture && S.activeCapture.framing && S.activeCapture.framing.panels.length > 1 ? '' : 'none';
}

function clearCapturePlan() {
  if (!S.activeCapture) return;
  if (S.activeCapture.framing) { $('#fRa').value = ''; $('#fDec').value = ''; }
  S.activeCapture = null;
  $('#capturePanel').value = '';
  if (S.loaded.chart) SkyMap.setFraming(null);
  S.equipById = Object.fromEntries(S.equip.map(e => [e.id, e]));
  const chosen = S.workspace ? S.workspace.selection : {};
  const site = S.workspace ? S.workspace.sites.find(s => s.id === chosen.site_id) : null;
  if (site) applySiteProfile(site);
  applyActiveEquipment(S.equipById[chosen.equipment_id] || S.equip[0]);
  updateCaptureSummary();
}

function openPlanModal(target = '', existing = null, favorite = false) {
  S.editPlan = existing;
  $('#pmTitle').textContent = existing ? '编辑拍摄计划' : '保存拍摄计划';
  $('#pmTarget').value = existing ? existing.target_name : target;
  $('#pmTarget').readOnly = !!existing;
  $('#pmDate').value = existing ? existing.planned_for : favorite ? '' : (S.plan ? S.plan.date : localDate());
  $('#pmStatus').value = existing ? existing.status : 'todo';
  $('#pmNotes').value = existing ? existing.notes : '';
  $('#pmSuggest').innerHTML = '';
  const ctx = existing ? existing.context : S.activeCapture || {
    site: capturePayload().site, equipment: S.equipById[$('#pEquip').value], exposure: capturePayload().exposure,
  };
  $('#pmContext').textContent = contextText(ctx) + '。保存后保留当时参数，修改档案不会改变此计划。';
  $('#planModal').classList.add('on');
}

async function suggestPlanTarget() {
  if (S.editPlan) return;
  const query = $('#pmTarget').value.trim();
  if (!query) { $('#pmSuggest').innerHTML = ''; return; }
  try {
    const result = await api('/api/objects?q=' + encodeURIComponent(query));
    if ($('#pmTarget').value.trim() !== query) return;
    $('#pmSuggest').innerHTML = (result.items || []).slice(0, 5).map(o =>
      `<button class="btn sm" data-target="${esc(o.name)}">${esc(o.label)} ${esc(o.zh || '')}</button>`).join(' ');
    $$('[data-target]', $('#pmSuggest')).forEach(b => { b.onclick = () => {
      $('#pmTarget').value = b.dataset.target; $('#pmSuggest').innerHTML = '';
    }; });
  } catch (e) { $('#pmSuggest').textContent = '目标搜索失败：' + e.message; }
}

async function saveTargetPlan() {
  $('#btnSavePlan').disabled = true;
  try {
    const body = { target: $('#pmTarget').value.trim(), planned_for: $('#pmDate').value,
      status: $('#pmStatus').value, notes: $('#pmNotes').value, context: capturePayload() };
    const saved = await api('/api/plans' + (S.editPlan ? '/' + S.editPlan.id : ''), {
      ...jsonPost(body), method: S.editPlan ? 'PUT' : 'POST',
    });
    $('#planModal').classList.remove('on');
    await loadSavedPlans();
    toast(saved.created === false ? '该目标已在这一天的计划中' : '计划已保存');
  } catch (e) { toast('保存计划失败：' + e.message); }
  finally { $('#btnSavePlan').disabled = false; }
}

async function loadSavedPlans() {
  try {
    const r = await api('/api/plans?status=' + encodeURIComponent($('#savedStatus').value));
    S.savedPlans = r.items || [];
    $('#savedPlans').innerHTML = S.savedPlans.length ? `<div class="scroll"><table><thead><tr><th>目标 / 日期</th><th>状态</th><th>保存的拍摄参数</th><th></th></tr></thead><tbody>` +
      S.savedPlans.map(p => `<tr><td><b>${esc(p.target_label)}</b><div class="small dim">${esc(p.planned_for || '收藏 · 未安排日期')}</div></td>
      <td><span class="badge ${p.status === 'done' ? 'good' : 'plain'}">${{todo:'待拍',active:'进行中',done:'已完成'}[p.status]}</span></td>
      <td class="small muted">${esc(contextText(p.context))}${p.notes ? `<div>${esc(p.notes.slice(0, 80))}</div>` : ''}</td>
      <td><div class="row"><button class="btn sm" data-use-plan="${p.id}">使用计划</button><button class="btn sm ghost" data-edit-plan="${p.id}">编辑</button>
        <button class="btn sm" data-frame-plan="${p.id}">构图</button>${p.context.framing ? `<a class="btn sm" href="/api/plans/${p.id}/panels" download>面板 CSV</a>` : ''}</div></td></tr>`).join('') + '</tbody></table></div>'
      : '<p class="muted small">暂无计划。可从推荐目标、星图收藏，或输入目标编号添加。</p>';
    $$('[data-edit-plan]', $('#savedPlans')).forEach(b => { b.onclick = () => openPlanModal('', S.savedPlans.find(p => p.id === +b.dataset.editPlan)); });
    $$('[data-use-plan]', $('#savedPlans')).forEach(b => { b.onclick = () => useSavedPlan(+b.dataset.usePlan); });
    $$('[data-frame-plan]', $('#savedPlans')).forEach(b => { b.onclick = () => editPlanFraming(+b.dataset.framePlan); });
  } catch (e) { $('#savedPlans').textContent = '读取计划失败：' + e.message; }
}

async function useSavedPlan(id) {
  try {
    const p = await api('/api/plans/' + id, { ...jsonPost({ status: 'active' }), method: 'PUT' });
    if (p.context.site) applySiteProfile(p.context.site);
    if (p.context.equipment) applyActiveEquipment(p.context.equipment);
    const exp = p.context.exposure;
    $('#pExpo').value = exp.time; $('#pCount').value = exp.count;
    $('#pFilters').value = exp.filters.join(','); $('#pSlew').value = exp.slew_seconds;
    S.activeCapture = { ...p.context, plan_id: p.id };
    $('#fTarget').value = p.target_name; $('#fRa').value = ''; $('#fDec').value = '';
    const frame = p.context.framing;
    $('#capturePanel').innerHTML = (frame && frame.panels.length > 1 ? '<option value="">选择本次拍摄面板</option>' : '') +
      (frame ? frame.panels.map(panel => `<option value="${panel.index}">#${panel.index} · RA ${panel.ra.toFixed(5)}° / Dec ${panel.dec.toFixed(5)}° · PA ${panel.rotation_deg.toFixed(2)}°</option>`).join('') : '');
    if (frame) {
      await loadFramingPlans(); $('#frmPlan').value = String(p.id);
      showSavedFraming(frame); selectCapturePanel();
    } else { $('#frmPlan').value = ''; SkyMap.setFraming(null); SkyMap.goTo(p.ra, p.dec, Math.max(1, (p.size_deg || 0.5) * 3)); }
    updateCaptureSummary();
    showView('decode');
    toast('已载入计划参数，上传照片后可生成关联日志');
  } catch (e) { toast('载入计划失败：' + e.message); }
}

function openObservation(draft = {}) {
  S.obsDraft = { ...draft };
  $('#oModalTitle').textContent = draft.id ? '编辑观测记录' : '新增观测记录';
  $('#oTitle').value = draft.title || ''; $('#oObj').value = draft.object_label || draft.object_name || '';
  $('#oDate').value = draft.observed_at || localDate(); $('#oLoc').value = draft.location || '';
  $('#oInst').value = draft.instrument || ''; $('#oNotes').value = draft.notes || ''; $('#oRating').value = draft.rating || 0;
  $('#oLinked').textContent = draft.image_id ? `关联作品 #${draft.image_id}${draft.plan_id ? ' · 拍摄计划 #' + draft.plan_id : ''}` : '独立记录，未关联作品';
  $('#oCompleteWrap').style.display = draft.plan_id ? '' : 'none'; $('#oCompletePlan').checked = false;
  $('#obsModal').classList.add('on');
}

/* ==================================================== framing and surveys */
function applySurveySource() {
  SkyMap.setSurvey($('#surveySource').value,$('#surveyOffline').checked);
}

function framingFields() {
  const read = id => $('#'+id).value === '' ? null : Number($('#'+id).value);
  const overlap = read('frmOverlap');
  return {ra:read('frmRa'),dec:read('frmDec'),rotation_deg:read('frmAngle'),rows:read('frmRows'),cols:read('frmCols'),
    overlap:overlap == null ? null : overlap/100,survey:$('#surveySource').value};
}

function showSavedFraming(frame) {
  S.framingPreview = frame; S.frameDirty = false;
  $('#frmRa').value = frame.ra.toFixed(6); $('#frmDec').value = frame.dec.toFixed(6);
  $('#frmAngle').value = frame.rotation_deg; $('#frmRows').value = frame.rows; $('#frmCols').value = frame.cols;
  $('#frmOverlap').value = Math.round(frame.overlap*10000)/100;
  $('#surveySource').value = frame.survey;
  setFrame('eq'); SkyMap.setFraming(frame); $('#L_frame').checked = true;
  SkyMap.goTo(frame.ra,frame.dec,frame.view_fov);
  applySurveySource();
  $('#frmStatus').textContent = `${frame.rows}×${frame.cols} 面板 · 每幅 ${frame.width_deg.toFixed(3)}°×${frame.height_deg.toFixed(3)}° · 位置角 ${frame.rotation_deg.toFixed(2)}°。` + frame.note;
}

async function loadFramingPlans() {
  if (S.framingPromise) return S.framingPromise;
  S.framingPromise = api('/api/plans').then(r => {
    const selected = $('#frmPlan').value;
    S.framingPlans = r.items || [];
    $('#frmPlan').innerHTML = '<option value="">选择计划以保存</option>' + S.framingPlans.map(p =>
      `<option value="${p.id}">${esc(p.target_label)} · ${esc(p.planned_for || '收藏')}</option>`).join('');
    $('#frmPlan').value = S.framingPlans.some(p => String(p.id) === selected) ? selected : '';
    return S.framingPlans;
  }).catch(e => { $('#frmStatus').textContent = '计划读取失败：'+e.message; return []; })
    .finally(() => { S.framingPromise = null; });
  return S.framingPromise;
}

async function chooseFramingPlan() {
  ++S.frameRequest; S.frameDirty = true;
  const p = S.framingPlans.find(p => String(p.id) === $('#frmPlan').value);
  $('#frmExport').style.display = p && p.context.framing ? '' : 'none';
  if (!p) { $('#frmStatus').textContent = '未选择计划，预览使用星图取景框中的设备。'; return; }
  if (p.context.framing) showSavedFraming(p.context.framing);
  else {
    $('#frmRa').value = p.ra.toFixed(6); $('#frmDec').value = p.dec.toFixed(6);
    $('#frmAngle').value = 0; $('#frmRows').value = 1; $('#frmCols').value = 1;
    await previewFraming();
  }
  $('#frmExport').href = '/api/plans/'+p.id+'/panels';
}

async function editPlanFraming(id) {
  showView('chart'); $('#layerBox').classList.remove('collapsed'); $('#framingControls').open = true;
  $('#skyInfo').classList.remove('on');
  await loadFramingPlans(); $('#frmPlan').value = String(id); await chooseFramingPlan();
}

async function previewFraming() {
  const token = ++S.frameRequest;
  const context = $('#frmPlan').value ? {plan_id:Number($('#frmPlan').value)} :
    {equipment_id:$('#L_equip').value || $('#pEquip').value || null};
  $('#frmStatus').textContent = '正在计算球面构图…';
  try {
    const frame = await api('/api/framing/preview',jsonPost({context,framing:framingFields()}));
    if (token !== S.frameRequest) return null;
    showSavedFraming(frame);
    return frame;
  } catch (e) { if (token === S.frameRequest) $('#frmStatus').textContent = '构图未更新：'+e.message; return null; }
}

async function saveFraming() {
  if (!$('#frmPlan').value) { toast('先选择要保存构图的拍摄计划'); return; }
  $('#btnFrameSave').disabled = true;
  try {
    const frame = S.frameDirty || !S.framingPreview ? await previewFraming() : S.framingPreview;
    if (!frame) return;
    const id = Number($('#frmPlan').value);
    const token = S.frameRequest;
    const saved = await api('/api/plans/'+id,{...jsonPost({framing:{...frame,view_fov:SkyMap.state.fov,survey:$('#surveySource').value}}),method:'PUT'});
    S.framingPlans = S.framingPlans.map(p => p.id === id ? saved : p);
    if (token === S.frameRequest && Number($('#frmPlan').value) === id) {
      showSavedFraming(saved.context.framing);
      $('#frmExport').href = '/api/plans/'+id+'/panels'; $('#frmExport').style.display = '';
    }
    if (S.activeCapture && S.activeCapture.plan_id === id) {
      S.activeCapture = null; $('#capturePanelWrap').style.display = 'none'; updateCaptureSummary();
      $('#fRa').value = ''; $('#fDec').value = '';
      toast('构图已保存。重新「使用计划」后再上传，以选择正确面板。');
    } else toast('构图已保存，可从计划恢复或导出面板坐标');
    await loadSavedPlans();
  } catch (e) { toast('保存构图失败：'+e.message); }
  finally { $('#btnFrameSave').disabled = false; }
}

function selectCapturePanel() {
  if (!S.activeCapture || !S.activeCapture.framing) return;
  const frame = S.activeCapture.framing;
  const panel = frame.panels.find(p => p.index === Number($('#capturePanel').value));
  if (panel) {
    S.activeCapture.panel = panel;
    $('#fRa').value = panel.ra.toFixed(6); $('#fDec').value = panel.dec.toFixed(6);
    S.autoFov = String(frame.width_deg); $('#fFov').value = S.autoFov;
  } else { delete S.activeCapture.panel; $('#fRa').value = ''; $('#fDec').value = ''; }
  updateCaptureSummary();
}

/* ================================================= diagnostic evidence and comparison */
function renderEvidence(e, imageUrl) {
  if (!e || !e.version) return `<div class="evidence-image"><img src="${esc(imageUrl)}" alt="作品预览" loading="lazy"></div>
    <p class="small muted">旧结果尚未保存采样证据。重新处理照片后可查看；已有测量值仍可用于对照。</p>`;
  const r = e.width/130;
  const points = e.samples.map(p => {
    const color = p.saturated ? '#72b9ff' : p.fwhm_px < 2.6 ? '#5fd6a4' : p.fwhm_px < 4.5 ? '#ffc978' : '#ff8080';
    const angle = p.pa_deg*Math.PI/180, dx = Math.sin(angle)*r*1.8, dy = -Math.cos(angle)*r*1.8;
    return `<g stroke="${color}" fill="none" stroke-width="${r/4}"><title>FWHM ${p.fwhm_px.toFixed(2)} px · 椭圆度 ${p.elongation.toFixed(2)} · 方向 ${p.pa_deg.toFixed(1)}°${p.saturated ? ' · 饱和' : ''}</title>
      <circle cx="${p.x}" cy="${p.y}" r="${r}"/><path d="M${p.x-dx} ${p.y-dy}L${p.x+dx} ${p.y+dy}"/></g>`;
  }).join('');
  const cells = e.cells.map(c => `<div class="evidence-cell"><b>${c.n} 星</b><br>FWHM ${num(c.fwhm_px,2)} px<br>椭圆度 ${num(c.elongation,2)}<br>背景 ${num(c.background,3)}</div>`).join('');
  const counts = e.histogram.counts, edges = e.histogram.edges, maxCount = Math.max(1,...counts);
  const hist = counts.length ? `<svg class="evidence-hist" viewBox="0 0 360 130" role="img" aria-label="FWHM 像素分布">
    ${counts.map((n,i) => `<rect x="${20+i*320/counts.length}" y="${100-n/maxCount*85}" width="${320/counts.length-2}" height="${n/maxCount*85}" fill="#72b9ff"><title>${edges[i].toFixed(2)}–${edges[i+1].toFixed(2)} px：${n} 星</title></rect>`).join('')}
    <text x="20" y="119" fill="#b3c2d4" font-size="11">${edges[0].toFixed(2)} px</text><text x="280" y="119" fill="#b3c2d4" font-size="11">${edges[edges.length-1].toFixed(2)} px</text></svg>` : '<p class="small muted">没有足够的星点测量分布。</p>';
  return `<div class="evidence-image"><img src="${esc(imageUrl)}" alt="星点采样位置" loading="lazy">
    <svg viewBox="0 0 ${e.width} ${e.height}" role="img" aria-label="星点位置与方向">${points}</svg></div>
    <p class="small muted">标注 ${e.samples.length} / ${e.measured_stars} 个星点；每个区域最多取 16 个亮点。绿 &lt;2.6 px，黄 2.6–4.5 px，红 ≥4.5 px，蓝为饱和点；标记长度只表示方向。</p>
    <details><summary>九宫格测量与背景采样</summary><div class="evidence-cells">${cells}</div></details>
    <details><summary>全部星点 FWHM 分布</summary>${hist}</details>
    <p class="small muted">${esc(e.note)}${e.detection_scale < 1 ? ` 检测图缩至原边长的 ${(e.detection_scale*100).toFixed(1)}%，测量值已还原到原图像素。` : ''}
      ${e.measured_stars < 20 ? '星点少于 20，测量与解算结果需复核。' : ''}</p>`;
}

function updateCompareSelection() {
  $('#btnCompare').disabled = S.compareIds.length !== 2;
  $('#compareCount').textContent = `已选 ${S.compareIds.length} / 2 张照片`;
  $$('[data-compare]').forEach(input => { input.checked = S.compareIds.includes(+input.dataset.compare); });
}

async function comparePhotos() {
  if (S.compareIds.length !== 2) return;
  const token = ++S.compareRequest;
  $('#compareArea').innerHTML = '<p class="muted">正在读取两张照片的测量数据…</p>';
  try {
    const response = await api('/api/compare?left='+S.compareIds[0]+'&right='+S.compareIds[1]);
    if (token !== S.compareRequest) return;
    const [a,b] = response.items;
    const columns = [['检出星点','n_stars',''],['FWHM','fwhm_px',' px'],['FWHM 角秒','fwhm_arcsec','″'],
      ['椭圆度','elongation',''],['圆星比例','round_ratio',''],['边缘/中心 FWHM','field_asymmetry',''],['背景梯度','gradient_range',''],['拖线数量','trails','']];
    const rows = columns.map(([label,key,unit]) => `<tr><td>${label}</td><td class="n">${num((a.report.metrics || {})[key],2,unit)}</td><td class="n">${num((b.report.metrics || {})[key],2,unit)}</td></tr>`).join('');
    $('#compareArea').innerHTML = panel('照片对比','Compare',
      `<p class="hint">${response.comparison.comparable ? '记录设备、像素采样和检测分辨率一致。' : '拍摄或测量条件不完全一致，请逐项查看，暂不作优劣判定。'}<br>${response.comparison.notes.map(esc).join('<br>')}</p>
      <div class="scroll"><table><thead><tr><th>测量项</th><th>${esc(a.basename)}</th><th>${esc(b.basename)}</th></tr></thead><tbody>${rows}</tbody></table></div>
      <div class="compare-panes">${response.items.map(i => `<div><h3>${esc(i.basename)}</h3><p class="small muted">${esc(contextText(i.context))}${i.previous_result ? ' · 最近处理失败，展示上次结果' : ''}</p>${renderEvidence(i.evidence,i.thumb_url)}</div>`).join('')}</div>
      <p class="small muted">预览图会单独拉伸，亮度与归一化背景不能直接用于判断曝光改善。这里并列测量与采样证据，不根据总分自动判定最佳照片。</p>`);
    $('#compareArea').scrollIntoView({behavior:'smooth',block:'start'});
  } catch (e) { if (token === S.compareRequest) $('#compareArea').textContent = '无法比较：'+e.message; }
}

document.addEventListener('DOMContentLoaded', boot);
