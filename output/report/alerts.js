const ALERT_LOG = [];
const ALERT_SNAP = [];
const ALERT_SEEN = new Map();
const ALERT_CFG = {
  port5: 0.80, port1: 0.45, portDay: 2.50,
  stock5: 2.00, stock1: 1.20, stockDay: 5.00
};
let soundOn = true;
let audioCtx = null;

function alertTime() {
  return new Date().toLocaleTimeString('zh-CN', {hour12: false});
}

function beep(level) {
  if (!soundOn) return;
  try {
    audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
    if (audioCtx.state === 'suspended') audioCtx.resume();
    const o = audioCtx.createOscillator();
    const g = audioCtx.createGain();
    o.type = 'sine';
    o.frequency.value = level === 'danger' ? 880 : 660;
    g.gain.value = 0.08;
    o.connect(g); g.connect(audioCtx.destination);
    o.start(); o.stop(audioCtx.currentTime + 0.16);
  } catch (e) {}
}

function addAlert(level, label, message) {
  const key = label + '|' + message;
  const now = Date.now();
  if (ALERT_SEEN.has(key) && now - ALERT_SEEN.get(key) < 5 * 60 * 1000) return;
  ALERT_SEEN.set(key, now);
  ALERT_LOG.unshift({time: alertTime(), level, label, message});
  if (ALERT_LOG.length > 30) ALERT_LOG.length = 30;
  beep(level);
  renderAlerts();
}

function findRef(ms) {
  const now = Date.now();
  let best = null;
  for (const s of ALERT_SNAP) {
    if (now - s.t >= ms && now - s.t <= ms + 3 * 60 * 1000) best = s;
  }
  return best;
}

function fmtPct(v) {
  return (v >= 0 ? '+' : '') + Number(v).toFixed(2) + '%';
}

function detectAlerts(portRet, vals) {
  const now = Date.now();
  const px = {};
  for (const c in vals) px[c] = vals[c].p;
  ALERT_SNAP.push({t: now, port: portRet, px});
  while (ALERT_SNAP.length && now - ALERT_SNAP[0].t > 35 * 60 * 1000) ALERT_SNAP.shift();

  const ref5 = findRef(5 * 60 * 1000);
  const ref1 = findRef(60 * 1000);

  if (ref5) {
    const d = portRet - ref5.port;
    if (Math.abs(d) >= ALERT_CFG.port5) {
      const level = Math.abs(d) >= 1.2 ? 'danger' : 'warn';
      addAlert(level, '组合', '5分钟' + (d > 0 ? '快速拉升 ' : '快速下跌 ') + fmtPct(d));
    }
    for (const r of DATA.rows) {
      const a = ref5.px[r.code], b = vals[r.code] && vals[r.code].p;
      if (!a || !b) continue;
      const d1 = (b / a - 1) * 100;
      if (Math.abs(d1) >= ALERT_CFG.stock5) {
        const level = Math.abs(d1) >= 3 ? 'danger' : 'warn';
        addAlert(level, r.name, '5分钟' + (d1 > 0 ? '快速拉升 ' : '快速下跌 ') + fmtPct(d1));
      }
    }
  }

  if (ref1) {
    const d = portRet - ref1.port;
    if (Math.abs(d) >= ALERT_CFG.port1) {
      addAlert('warn', '组合', '1分钟' + (d > 0 ? '快速拉升 ' : '快速下跌 ') + fmtPct(d));
    }
    for (const r of DATA.rows) {
      const a = ref1.px[r.code], b = vals[r.code] && vals[r.code].p;
      if (!a || !b) continue;
      const d1 = (b / a - 1) * 100;
      if (Math.abs(d1) >= ALERT_CFG.stock1) {
        addAlert('warn', r.name, '1分钟' + (d1 > 0 ? '大幅拉升 ' : '大幅下跌 ') + fmtPct(d1));
      }
    }
  }

  if (Math.abs(portRet) >= ALERT_CFG.portDay) {
    addAlert('danger', '组合', '日内' + (portRet > 0 ? '大幅拉升 ' : '大幅下跌 ') + fmtPct(portRet));
  }
  for (const r of DATA.rows) {
    const x = vals[r.code];
    if (!x || !x.q) continue;
    const d = (x.p / x.q - 1) * 100;
    if (Math.abs(d) >= ALERT_CFG.stockDay) {
      addAlert('warn', r.name, '日内' + (d > 0 ? '大幅拉升 ' : '大幅下跌 ') + fmtPct(d));
    }
  }
}

function renderAlerts() {
  const bar = document.getElementById('alertbar');
  const log = document.getElementById('alertlog');
  if (!bar || !log) return;
  if (!ALERT_LOG.length) {
    bar.className = 'alertbar calm';
    bar.textContent = '预警监控中 · 暂无快速异动';
  } else {
    const a = ALERT_LOG[0];
    bar.className = 'alertbar ' + a.level;
    bar.textContent = a.time + '  ' + a.label + '  ' + a.message;
  }
  log.innerHTML = ALERT_LOG.slice(0, 12).map(a =>
    '<div class="alertrow ' + a.level + '"><b>' + a.time + '</b><span>' + a.label + '</span><em>' + a.message + '</em></div>'
  ).join('');
  document.title = (ALERT_LOG.length ? '【预警】' : '') + '红利完全体 B 等权';
}

function syncSoundButton() {
  const b = document.getElementById('soundBtn');
  if (b) b.textContent = soundOn ? '声音：开' : '声音：关';
}

function unlockAudio() {
  try {
    audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
    if (audioCtx.state === 'suspended') audioCtx.resume();
  } catch (e) {}
}

function toggleSound() {
  soundOn = !soundOn;
  syncSoundButton();
}

syncSoundButton();
document.addEventListener('click', unlockAudio, {once: true});
document.addEventListener('keydown', unlockAudio, {once: true});
