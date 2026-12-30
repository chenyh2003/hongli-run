# -*- coding: utf-8 -*-
"""红利完全体 B 版 14 只等权持仓面板；建仓日锁定股数，盘中只更新价格。"""
import json
import re
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd

from common import path, outdir

CAPITAL = 1_000_000
E = pd.read_csv(outdir("holdings") / "B_equal_2026.csv", encoding="utf-8-sig", dtype={"code": str})
E["code"] = E["code"].str.zfill(6)
E = E.sort_values("code").reset_index(drop=True)
BASE_DATE = "2026-10-08"
BASE = E.set_index("code")

z = np.load(path("cache") / ("daily_cache_slim.npz" if (path("cache") / "daily_cache_slim.npz").exists() else "daily_cache.npz"), allow_pickle=True)
dates = pd.to_datetime(z["dates"])
codes = [str(c).zfill(6) for c in z["codes"]]
raw = pd.DataFrame(z["raw"], index=dates, columns=codes)
rawf = raw.ffill()
today = raw.index[-1]
prev = raw.index[-2]

target = BASE["target"].astype(float)
base_px = BASE["base_px"].astype(float)
shares = (np.floor(target * CAPITAL / base_px / 100) * 100).astype(int)
cost = shares * base_px
cash = CAPITAL - cost.sum()

close_px = base_px.copy()
prev_px = base_px.copy()
for c in BASE.index:
    if c in rawf.columns:
        v = rawf.at[today, c]
        p = rawf.at[prev, c]
        if pd.notna(v) and v > 0:
            close_px[c] = float(v)
        if pd.notna(p) and p > 0:
            prev_px[c] = float(p)

value = shares * close_px
day_pnl = shares * (close_px - prev_px)
cum_pnl = value - cost
total = value.sum() + cash
aw = pd.Series(value.values / total, index=value.index)
pret = day_pnl.sum() / (value.sum() - day_pnl.sum() + cash) * 100 if (value.sum() - day_pnl.sum() + cash) else 0.0

T = pd.DataFrame({
    "code": BASE.index, "name": BASE["name"].values, "l3": BASE["l3"].values,
    "target": target.values, "shares": shares.reindex(BASE.index).values,
    "lots": (shares.reindex(BASE.index) // 100).values,
    "base_px": base_px.values, "prev_close": prev_px.reindex(BASE.index).values,
    "close_px": close_px.reindex(BASE.index).values,
    "value": value.reindex(BASE.index).values,
    "aw": aw.reindex(BASE.index).values,
    "day_pnl": day_pnl.reindex(BASE.index).values,
    "cum_pnl": cum_pnl.reindex(BASE.index).values,
})
T["day_ret"] = T["close_px"] / T["prev_close"] - 1
T["contrib"] = T["day_pnl"] / CAPITAL
T["cost"] = cost.reindex(BASE.index).values
T = T.sort_values("value", ascending=False).reset_index(drop=True)


def fetch_kline(code):
    sym = ("sh" if code.startswith("6") else "sz") + code
    start = BASE_DATE
    end = pd.Timestamp.today().strftime("%Y-%m-%d")
    url = (
        "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
        f"?param={sym},day,{start},{end},640,"
    )
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            j = json.loads(resp.read().decode("utf-8", "ignore"))
        data = j.get("data", {}).get(sym, {})
        rows = data.get("day") or data.get("qfqday") or []
        if not rows:
            return pd.Series(dtype=float)
        return pd.Series(
            {pd.Timestamp(r[0]): float(r[2]) for r in rows if len(r) >= 3}
        ).sort_index()
    except Exception:
        return pd.Series(dtype=float)


def build_curves():
    base_ts = pd.Timestamp(BASE_DATE)
    fallback = rawf.loc[
        rawf.index >= base_ts,
        [c for c in BASE.index if c in rawf.columns],
    ].copy()
    frames = {}
    for code in BASE.index:
        s = fetch_kline(code)
        if len(s):
            frames[code] = s[s.index >= base_ts]

    if frames:
        P = pd.DataFrame(frames).sort_index()
        if len(fallback):
            P = P.reindex(P.index.union(fallback.index)).combine_first(fallback)
    else:
        P = fallback

    P = P.reindex(columns=BASE.index)
    if len(P):
        if P.index.min() > base_ts:
            P = pd.concat([pd.DataFrame([base_px], index=[base_ts]), P]).sort_index()
        P = P.ffill().fillna(base_px.reindex(P.columns))
    else:
        P = pd.DataFrame([base_px], index=[base_ts])

    total_value = P.mul(shares.reindex(BASE.index), axis=1).sum(axis=1) + cash
    port = ((total_value / CAPITAL - 1) * 100).fillna(0.0)
    stock_ret = ((P.divide(base_px.reindex(BASE.index), axis=1) - 1) * 100).fillna(0.0)

    return {
        "asof": P.index[-1].strftime("%Y-%m-%d"),
        "dates": [d.strftime("%Y-%m-%d") for d in P.index],
        "port": [round(float(x), 4) for x in port],
        "stocks": [
            {
                "code": code,
                "name": str(BASE.at[code, "name"]),
                "ret": [round(float(x), 4) for x in stock_ret[code]],
            }
            for code in BASE.index
        ],
    }


CURVE = build_curves()


def fetch_hist_kline(code):
    sym = ("sh" if code.startswith("6") else "sz") + code
    cb = "hist_" + sym
    url = (
        "https://quotes.sina.cn/cn/api/jsonp_v2.php/"
        f"{cb}=/CN_MarketData.getKLineData?symbol={sym}&scale=15&ma=no&datalen=1023"
    )
    try:
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": "Mozilla/5.0",
                "Referer": "https://finance.sina.com.cn/",
            },
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            text = resp.read().decode("gbk", "ignore")
        m = re.search(r"=\s*\((\[.*\])\)", text, re.S)
        if not m:
            return pd.Series(dtype=float)
        rows = json.loads(m.group(1))
        return pd.Series(
            {pd.Timestamp(r["day"]): float(r["close"]) for r in rows if r.get("close")}
        ).sort_index()
    except Exception:
        return pd.Series(dtype=float)


def build_history_curves():
    base_ts = pd.Timestamp(BASE_DATE + " 09:30")
    frames = {}
    for code in BASE.index:
        s = fetch_hist_kline(code)
        if len(s):
            frames[code] = s[s.index >= base_ts]
    if not frames:
        return {"asof": "", "stamps": [], "port": [], "stocks": []}

    P = pd.DataFrame(frames).sort_index()
    P = P.reindex(columns=BASE.index).ffill().bfill()
    P = P.fillna(base_px.reindex(P.columns))
    if len(P) == 0:
        return {"asof": "", "stamps": [], "port": [], "stocks": []}

    total_value = P.mul(shares.reindex(BASE.index), axis=1).sum(axis=1) + cash
    port = ((total_value / CAPITAL - 1) * 100).fillna(0.0)
    stock_ret = ((P.divide(base_px.reindex(BASE.index), axis=1) - 1) * 100).fillna(0.0)
    return {
        "asof": P.index[-1].strftime("%m-%d %H:%M"),
        "stamps": [d.strftime("%Y-%m-%d %H:%M") for d in P.index],
        "port": [round(float(x), 4) for x in port],
        "stocks": [
            {
                "code": code,
                "name": str(BASE.at[code, "name"]),
                "ret": [round(float(x), 4) for x in stock_ret[code]],
            }
            for code in BASE.index
        ],
    }


HIST = build_history_curves()

rows = []
for _, r in T.iterrows():
    dcls = "up" if r["day_ret"] > 0 else ("down" if r["day_ret"] < 0 else "")
    ccls = "up" if r["cum_pnl"] > 0 else ("down" if r["cum_pnl"] < 0 else "")
    rows.append(
        f"<tr data-code='{r['code']}'><td>{r['name']}</td><td>{r['code']}</td><td>{r['l3']}</td>"
        f"<td class='c-target'>{r['target']*100:.2f}</td>"
        f"<td class='c-now'><b>{r['aw']*100:.2f}</b></td>"
        f"<td class='c-dw'>+0.00</td>"
        f"<td class='c-ret {dcls}'>{r['day_ret']*100:+.2f}%</td>"
        f"<td class='c-contrib {dcls}'>{r['contrib']*100:+.2f}%</td>"
        f"<td class='c-price'>{r['close_px']:.2f}</td>"
        f"<td class='c-lots'>{r['lots']:,}</td>"
        f"<td class='c-value'>{r['value']:,.0f}</td>"
        f"<td class='c-cum {ccls}'>{r['cum_pnl']:+,.0f}</td></tr>"
    )

DATA = {
    "capital": CAPITAL, "cash": round(float(cash), 2), "exposure": 1.0,
    "mwd": BASE_DATE, "next_reb": "不再平衡",
    "rows": [{"code": r["code"], "name": r["name"], "l3": r["l3"], "target": float(r["target"]),
              "shares": int(r["shares"]), "cost": round(float(r["cost"]), 2), "base_px": round(float(r["base_px"]), 4),
              "prev_close": round(float(r["prev_close"]), 4), "close_px": round(float(r["close_px"]), 4)} for _, r in T.iterrows()],
}
JS = r"""
const SYM = c => (c[0] === '6' ? 'sh' : 'sz') + c;
function apply() {
  const px = {}, pv = {}, tm = {};
  let tstr = '';
  for (const r of DATA.rows) {
    const v = window['v_' + SYM(r.code)];
    if (!v) continue;
    const f = v.split('~');
    const p = parseFloat(f[3]), q = parseFloat(f[4]);
    if (!isFinite(p) || !isFinite(q) || q <= 0) continue;
    px[r.code] = p; pv[r.code] = q; tm[r.code] = f[30] || '';
    if (f[30]) tstr = f[30];
  }
  if (!Object.keys(px).length) return;
  const vals = {};
  let mv = 0, dayPnl = 0, prevMv = 0;
  for (const r of DATA.rows) {
    const p = px[r.code] || r.close_px, q = pv[r.code] || r.prev_close;
    const val = r.shares * p, pval = r.shares * q;
    vals[r.code] = {p, q, val, pval}; mv += val; prevMv += pval; dayPnl += r.shares * (p - q);
  }
  const total = mv + DATA.cash, prevTotal = prevMv + DATA.cash;
  const qdate = tstr && tstr.length >= 8 ? tstr.slice(0,4) + '-' + tstr.slice(4,6) + '-' + tstr.slice(6,8) : '';
  if (typeof updateCurveLive === 'function') updateCurveLive(total, vals, qdate);
  if (typeof updateIntradayLive === 'function') updateIntradayLive(total, vals, qdate, tstr);
  const tb = document.getElementById('tb');
  for (const r of DATA.rows) {
    const x = vals[r.code], aw = x.val / total, paw = x.pval / prevTotal, dw = aw - paw;
    const ret = x.p / x.q - 1, contrib = r.shares * (x.p - x.q) / prevTotal, cum = x.val - r.cost;
    const tr = tb.querySelector("tr[data-code='" + r.code + "']");
    if (!tr) continue;
    tr.querySelector('.c-now').innerHTML = '<b>' + (aw * 100).toFixed(2) + '</b>';
    const e1 = tr.querySelector('.c-dw');
    e1.textContent = (dw >= 0 ? '+' : '') + (dw * 100).toFixed(2);
    e1.className = 'c-dw ' + (dw > 0 ? 'up' : (dw < 0 ? 'down' : ''));
    const e2 = tr.querySelector('.c-ret');
    e2.textContent = (ret >= 0 ? '+' : '') + (ret * 100).toFixed(2) + '%';
    e2.className = 'c-ret ' + (ret > 0 ? 'up' : (ret < 0 ? 'down' : ''));
    const e3 = tr.querySelector('.c-contrib');
    e3.textContent = (contrib >= 0 ? '+' : '') + (contrib * 100).toFixed(2) + '%';
    e3.className = 'c-contrib ' + (contrib > 0 ? 'up' : (contrib < 0 ? 'down' : ''));
    tr.querySelector('.c-price').textContent = x.p.toFixed(2);
    tr.querySelector('.c-value').textContent = Math.round(x.val).toLocaleString();
    const e4 = tr.querySelector('.c-cum');
    e4.textContent = (cum >= 0 ? '+' : '') + Math.round(cum).toLocaleString();
    e4.className = 'c-cum ' + (cum > 0 ? 'up' : (cum < 0 ? 'down' : ''));
  }
  const cum = total - DATA.capital, pret = dayPnl / prevTotal * 100;
  detectAlerts(pret, vals);
  document.getElementById('total').textContent = Math.round(total).toLocaleString();
  document.getElementById('mv').textContent = Math.round(mv).toLocaleString();
  document.getElementById('cash').textContent = Math.round(DATA.cash).toLocaleString();
  const ec = document.getElementById('cum');
  ec.textContent = (cum >= 0 ? '+' : '') + Math.round(cum).toLocaleString();
  ec.className = cum >= 0 ? 'up' : 'down';
  const ep = document.getElementById('pnl');
  ep.textContent = (dayPnl >= 0 ? '+' : '') + Math.round(dayPnl).toLocaleString();
  ep.className = dayPnl >= 0 ? 'up' : 'down';
  const er = document.getElementById('pret');
  er.textContent = (pret >= 0 ? '+' : '') + pret.toFixed(2) + '%';
  er.className = pret >= 0 ? 'up' : 'down';
  document.getElementById('tcontrib').textContent = (pret >= 0 ? '+' : '') + pret.toFixed(2) + '%';
  document.getElementById('tmv').textContent = Math.round(mv).toLocaleString();
  document.getElementById('tcum').textContent = (cum >= 0 ? '+' : '') + Math.round(cum).toLocaleString();
  const t = tstr && tstr.length >= 14 ? tstr.slice(0,4)+'-'+tstr.slice(4,6)+'-'+tstr.slice(6,8)+' '+tstr.slice(8,10)+':'+tstr.slice(10,12)+':'+tstr.slice(12,14) : '';
  document.getElementById('st').textContent = '实时估值 ' + new Date().toLocaleTimeString() + (t ? ' · 行情时间 ' + t : '') + ' · 建仓日 ' + DATA.mwd + ' · 不再平衡';
}
function refresh() {
  const s = document.createElement('script');
  s.charset = 'gbk';
  s.src = 'https://qt.gtimg.cn/q=' + DATA.rows.map(r => SYM(r.code)).join(',') + '&_=' + Date.now();
  s.onload = () => { try { apply(); } catch (e) { console.log(e); } s.remove(); };
  s.onerror = () => { document.getElementById('st').textContent = '实时行情不可用，显示最近收盘估值 · 建仓日 ' + DATA.mwd; s.remove(); };
  document.head.appendChild(s);
}
refresh(); setInterval(refresh, 15000);
document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });
"""
CHART_JS = r"""
const CHART_COLORS = ['#1e8449','#c0392b','#2c7fb8','#8e44ad','#d35400','#16a085','#7f8c8d','#e67e22','#2c3e50','#c2185b','#00897b','#5d4037','#f39c12','#6a1b9a'];
const chartState = {selected: new Set(), mode: 'history'};
const zoomMap = {};
let dragState = null;
let INTRADAY = {date: '', times: [], port: [], stocks: [], asof: ''};
let LAST_LIVE = null;
let minuteLoading = false;

function chartColor(i) { return CHART_COLORS[i % CHART_COLORS.length]; }
function stockColor(code) {
  const i = (CURVE.stocks || []).findIndex(s => s.code === code);
  return chartColor(i < 0 ? 0 : i);
}
function fmtPct(v, digits) {
  const d = digits === undefined ? 2 : digits;
  const n = Number(v);
  if (!isFinite(n)) return '--';
  return (n >= 0 ? '+' : '') + n.toFixed(d) + '%';
}
function fmtDate(s) { return String(s).slice(5); }
function fmtMinute(t) { return String(t).slice(0, 2) + ':' + String(t).slice(2, 4); }
function fmtDate8(s) {
  const u = String(s);
  return u.length >= 8 ? u.slice(0, 4) + '-' + u.slice(4, 6) + '-' + u.slice(6, 8) : '';
}
function round4(v) { return Math.round(Number(v) * 10000) / 10000; }

function fitCanvas(cv) {
  const r = cv.getBoundingClientRect();
  const w = Math.max(260, Math.round(r.width || 360));
  const h = Math.max(140, Math.round(r.height || 220));
  const dpr = window.devicePixelRatio || 1;
  if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(h * dpr)) {
    cv.width = Math.round(w * dpr);
    cv.height = Math.round(h * dpr);
  }
  const ctx = cv.getContext('2d');
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  return {ctx, w, h, x0: 48, x1: w - 10, y0: 12, y1: h - 26};
}
function chartBounds(seriesList) {
  let lo = Infinity, hi = -Infinity;
  for (const vals of seriesList) {
    for (const v of vals) {
      const n = Number(v);
      if (!isFinite(n)) continue;
      if (n < lo) lo = n;
      if (n > hi) hi = n;
    }
  }
  if (!isFinite(lo) || !isFinite(hi)) return [0, 1];
  if (hi - lo < 0.01) { lo -= 0.5; hi += 0.5; }
  const pad = (hi - lo) * 0.12;
  return [lo - pad, hi + pad];
}
function xOf(box, i, n) {
  if (n <= 1) return (box.x0 + box.x1) / 2;
  return box.x0 + (box.x1 - box.x0) * i / (n - 1);
}
function yOf(box, v, lo, hi) {
  return box.y0 + (hi - v) / (hi - lo) * (box.y1 - box.y0);
}
function drawFrame(ctx, box, dates, lo, hi, axis, start, end) {
  ctx.font = '11px Microsoft YaHei,sans-serif';
  ctx.textBaseline = 'middle';
  for (let i = 0; i <= 4; i++) {
    const y = box.y0 + (box.y1 - box.y0) * i / 4;
    ctx.strokeStyle = '#e8e8e8';
    ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(box.x0, y); ctx.lineTo(box.x1, y); ctx.stroke();
    ctx.fillStyle = '#888';
    ctx.textAlign = 'right';
    ctx.fillText(fmtPct(hi - (hi - lo) * i / 4, 1), box.x0 - 6, y);
  }
  if (lo < 0 && hi > 0) {
    const zy = yOf(box, 0, lo, hi);
    ctx.save();
    ctx.strokeStyle = '#aaa';
    ctx.setLineDash([4, 4]);
    ctx.beginPath(); ctx.moveTo(box.x0, zy); ctx.lineTo(box.x1, zy); ctx.stroke();
    ctx.restore();
  }
  const count = end - start + 1;
  if (count <= 0) return;
  const idxs = [...new Set([start, start + Math.round((count - 1) / 3), start + Math.round(2 * (count - 1) / 3), end])];
  ctx.fillStyle = '#888';
  ctx.textBaseline = 'top';
  for (const idx of idxs) {
    const x = xOf(box, idx - start, count);
    ctx.textAlign = idx === start ? 'left' : (idx === end ? 'right' : 'center');
    const label = axis === 'time' ? dates[idx] : (axis === 'stamp' ? String(dates[idx]).slice(5, 16) : fmtDate(dates[idx]));
    ctx.fillText(label, x, box.y1 + 7);
  }
}
function drawLine(ctx, box, vals, lo, hi, color, fill, start, end) {
  const n = end - start + 1;
  if (n <= 0) return;
  const x = i => xOf(box, i, n);
  const y = v => yOf(box, v, lo, hi);
  const val = i => vals[start + i];
  if (fill) {
    ctx.beginPath();
    ctx.moveTo(x(0), y(val(0)));
    for (let i = 1; i < n; i++) ctx.lineTo(x(i), y(val(i)));
    ctx.lineTo(x(n - 1), y(0));
    ctx.lineTo(x(0), y(0));
    ctx.closePath();
    ctx.fillStyle = 'rgba(30,132,73,.08)';
    ctx.fill();
  }
  ctx.beginPath();
  ctx.moveTo(x(0), y(val(0)));
  for (let i = 1; i < n; i++) ctx.lineTo(x(i), y(val(i)));
  ctx.strokeStyle = color;
  ctx.lineWidth = 1.8;
  ctx.lineJoin = 'round';
  ctx.stroke();
}
function hoverPoint(ctx, box, idx, vals, lo, hi, color, start, end) {
  const n = end - start + 1;
  if (n <= 0) return;
  const x = xOf(box, idx - start, n), y = yOf(box, vals[idx], lo, hi);
  ctx.strokeStyle = '#c9c9c9';
  ctx.lineWidth = 1;
  ctx.beginPath(); ctx.moveTo(x, box.y0); ctx.lineTo(x, box.y1); ctx.stroke();
  ctx.fillStyle = '#fff';
  ctx.beginPath(); ctx.arc(x, y, 4, 0, Math.PI * 2); ctx.fill();
  ctx.strokeStyle = color;
  ctx.lineWidth = 2;
  ctx.stroke();
}
function placeTip(tip, cv, idx, n, start, end) {
  if (!tip || idx === null || n <= 1) return;
  const r = cv.getBoundingClientRect();
  const frac = (idx - start) / Math.max(1, end - start);
  const x = 48 + (r.width - 58) * frac;
  tip.style.left = Math.min(Math.max(4, x + 8), Math.max(4, r.width - 180)) + 'px';
  tip.style.top = '6px';
  tip.style.display = 'block';
}
function idxForEvent(cv, ev) {
  const src = currentSeries();
  if (!src) return null;
  const r = cv.getBoundingClientRect();
  const w = Math.max(260, Math.round(r.width || 360));
  const x = ev.clientX - r.left;
  const x0 = 48, x1 = w - 10;
  const n = src.dates.length;
  if (n < 1 || x < x0 - 8 || x > x1 + 8) return null;
  if (n === 1) return 0;
  const z = zoomStateFor(chartState.mode, n);
  return Math.max(z.start, Math.min(z.end, Math.round(z.start + (x - x0) / (x1 - x0) * (z.end - z.start))));
}
function hideTip(tip) { if (tip) tip.style.display = 'none'; }

function currentSeries() {
  if (chartState.mode === 'history') {
    if (!HIST || !HIST.stamps || !HIST.stamps.length) return null;
    return {dates: HIST.stamps, port: HIST.port, stocks: HIST.stocks, asof: HIST.asof, axis: 'stamp'};
  }
  if (chartState.mode === 'intraday') {
    if (!INTRADAY || !INTRADAY.times.length) return null;
    return {dates: INTRADAY.times, port: INTRADAY.port, stocks: INTRADAY.stocks, asof: INTRADAY.asof, axis: 'time'};
  }
  if (!CURVE || !CURVE.dates || !CURVE.dates.length) return null;
  return {dates: CURVE.dates, port: CURVE.port, stocks: CURVE.stocks, asof: CURVE.asof, axis: 'day'};
}
function seriesLabel(src, idx) {
  if (src.axis === 'time') return (INTRADAY.date ? INTRADAY.date + ' ' : '') + src.dates[idx];
  return src.dates[idx];
}
function noDataText(mode) {
  if (mode === 'intraday') return '分时数据加载中...';
  if (mode === 'history') return '历史分时暂无数据';
  return '暂无曲线数据';
}
function zoomStateFor(mode, n) {
  let z = zoomMap[mode];
  if (!z) {
    z = {start: 0, end: n - 1, follow: true};
    zoomMap[mode] = z;
  }
  if (z.follow) { z.start = 0; z.end = n - 1; }
  z.end = Math.max(0, Math.min(z.end, n - 1));
  z.start = Math.max(0, Math.min(z.start, z.end));
  return z;
}
function resetZoomState() {
  const src = currentSeries();
  if (!src) return;
  const z = zoomStateFor(chartState.mode, src.dates.length);
  z.start = 0;
  z.end = src.dates.length - 1;
  z.follow = true;
}
function zoomCurrent(factor, anchorIdx) {
  const src = currentSeries();
  if (!src) return;
  const n = src.dates.length;
  if (n < 2) return;
  const z = zoomStateFor(chartState.mode, n);
  const span = z.end - z.start + 1;
  const newSpan = Math.max(12, Math.min(n, Math.round(span * factor)));
  if (newSpan >= n) {
    z.start = 0;
    z.end = n - 1;
    z.follow = true;
  } else {
    const anchor = anchorIdx === null || anchorIdx === undefined
      ? Math.round((z.start + z.end) / 2)
      : Math.max(z.start, Math.min(z.end, anchorIdx));
    const frac = (anchor - z.start) / Math.max(1, span - 1);
    let ns = Math.round(anchor - frac * (newSpan - 1));
    ns = Math.max(0, Math.min(n - newSpan, ns));
    z.start = ns;
    z.end = ns + newSpan - 1;
    z.follow = false;
  }
  drawPortfolioChart(null);
  drawStockChart(null);
}

function drawPortfolioChart(hoverIdx) {
  const cv = document.getElementById('portChart');
  if (!cv) return;
  const c = fitCanvas(cv);
  const box = {x0: c.x0, x1: c.x1, y0: c.y0, y1: c.y1};
  const tip = document.getElementById('portTip');
  const end = document.getElementById('portEnd');
  const src = currentSeries();
  if (!src || !src.port || !src.port.length) {
    c.ctx.fillStyle = '#999'; c.ctx.font = '12px Microsoft YaHei,sans-serif';
    c.ctx.textAlign = 'center';
    c.ctx.fillText(noDataText(chartState.mode), c.w / 2, c.h / 2);
    if (end) end.textContent = '';
    hideTip(tip);
    return;
  }
  const vals = src.port;
  const z = zoomStateFor(chartState.mode, src.dates.length);
  const [lo, hi] = chartBounds([vals.slice(z.start, z.end + 1)]);
  drawFrame(c.ctx, box, src.dates, lo, hi, src.axis, z.start, z.end);
  drawLine(c.ctx, box, vals, lo, hi, '#1e8449', true, z.start, z.end);
  if (end) {
    end.textContent = '至 ' + src.asof + '  ' + fmtPct(vals[vals.length - 1]);
    end.style.color = vals[vals.length - 1] >= 0 ? '#c0392b' : '#2c7fb8';
  }
  const asof = document.getElementById('curveAsof');
  if (asof) asof.textContent = src.asof;
  if (hoverIdx !== null && hoverIdx !== undefined && vals.length > 1) {
    const idx = Math.max(z.start, Math.min(z.end, hoverIdx));
    hoverPoint(c.ctx, box, idx, vals, lo, hi, '#1e8449', z.start, z.end);
    if (tip) {
      const label = seriesLabel(src, idx);
      tip.innerHTML = '<b>' + label + '</b><br>累计收益 <b>' + fmtPct(vals[idx]) + '</b>';
      placeTip(tip, cv, idx, vals.length, z.start, z.end);
    }
  } else {
    hideTip(tip);
  }
}

function updateStockLegend(selected) {
  const el = document.getElementById('stockLegend');
  if (!el) return;
  if (!selected.length) { el.textContent = '点击上方个股名称选择曲线'; return; }
  el.innerHTML = selected.map(s => {
    const last = s.ret[s.ret.length - 1];
    return '<span style="color:' + stockColor(s.code) + '">●</span> ' + s.name + ' <b>' + fmtPct(last) + '</b>';
  }).join(' <span style="color:#ccc">|</span> ');
}
function drawStockChart(hoverIdx) {
  const cv = document.getElementById('stockChart');
  if (!cv) return;
  const c = fitCanvas(cv);
  const box = {x0: c.x0, x1: c.x1, y0: c.y0, y1: c.y1};
  const tip = document.getElementById('stockTip');
  const end = document.getElementById('stockEnd');
  const src = currentSeries();
  const selected = src ? (src.stocks || []).filter(s => chartState.selected.has(s.code)) : [];
  updateStockLegend(selected);
  if (!src || !selected.length) {
    c.ctx.fillStyle = '#999';
    c.ctx.font = '12px Microsoft YaHei,sans-serif';
    c.ctx.textAlign = 'center';
    c.ctx.fillText(!src ? noDataText(chartState.mode) : '选择个股查看曲线', c.w / 2, c.h / 2);
    if (end) end.textContent = !src ? '' : '未选择';
    hideTip(tip);
    return;
  }
  const z = zoomStateFor(chartState.mode, src.dates.length);
  const [lo, hi] = chartBounds(selected.map(s => s.ret.slice(z.start, z.end + 1)));
  drawFrame(c.ctx, box, src.dates, lo, hi, src.axis, z.start, z.end);
  for (const s of selected) drawLine(c.ctx, box, s.ret, lo, hi, stockColor(s.code), false, z.start, z.end);
  if (end) end.textContent = selected.length + '只 · ' + (src.axis === 'time' ? '今日 ' : (src.axis === 'stamp' ? '历史 ' : '')) + src.asof;
  if (hoverIdx !== null && hoverIdx !== undefined && src.dates.length > 1) {
    const idx = Math.max(z.start, Math.min(z.end, hoverIdx));
    for (const s of selected) hoverPoint(c.ctx, box, idx, s.ret, lo, hi, stockColor(s.code), z.start, z.end);
    if (tip) {
      const label = seriesLabel(src, idx);
      tip.innerHTML = '<b>' + label + '</b><br>' + selected.map(s =>
        '<span style="color:' + stockColor(s.code) + '">●</span> ' + s.name + ' ' + fmtPct(s.ret[idx])
      ).join('<br>');
      placeTip(tip, cv, idx, src.dates.length, z.start, z.end);
    }
  } else {
    hideTip(tip);
  }
}

function setupStockChips() {
  const wrap = document.getElementById('stockChips');
  if (!wrap) return;
  const stocks = CURVE.stocks || [];
  const def = stocks.find(s => s.code === '600188') || stocks[0];
  if (def) chartState.selected.add(def.code);
  wrap.innerHTML = stocks.map(s =>
    '<button type="button" class="stock-chip" data-code="' + s.code + '" style="color:' + stockColor(s.code) + '">' + s.name + '</button>'
  ).join('');
  function paint() {
    for (const b of wrap.querySelectorAll('.stock-chip')) {
      const on = chartState.selected.has(b.dataset.code);
      b.classList.toggle('on', on);
      b.style.borderColor = on ? stockColor(b.dataset.code) : '#ddd';
      b.style.backgroundColor = on ? '#fff' : '#fafafa';
    }
  }
  paint();
  wrap.addEventListener('click', ev => {
    const b = ev.target.closest('.stock-chip');
    if (!b) return;
    const code = b.dataset.code;
    if (chartState.selected.has(code)) chartState.selected.delete(code);
    else chartState.selected.add(code);
    paint();
    drawStockChart(null);
  });
}

function setupTabs() {
  const tabs = document.querySelectorAll('.chart-tab');
  for (const b of tabs) {
    b.addEventListener('click', () => {
      chartState.mode = b.dataset.mode;
      for (const t of tabs) t.classList.toggle('on', t.dataset.mode === chartState.mode);
      if (chartState.mode === 'intraday' && (!INTRADAY || !INTRADAY.times.length)) loadMinuteData();
      drawPortfolioChart(null);
      drawStockChart(null);
    });
  }
}

function buildIntraday(results) {
  const valid = results.filter(x => x.times && x.times.length);
  if (!valid.length) return {date: '', times: [], port: [], stocks: [], asof: ''};
  const date = (valid.find(x => x.date) || {}).date || '';
  const timeSet = new Set();
  for (const r of valid) for (const t of r.times) timeSet.add(t);
  const times = [...timeSet].sort();
  const prices = {};
  for (const r of valid) {
    const arr = times.map(t => r.rows[t]);
    let first = arr.find(v => v !== undefined && v !== null);
    if (first === undefined) first = null;
    for (let i = 0; i < arr.length; i++) if (arr[i] === undefined || arr[i] === null) arr[i] = i ? arr[i - 1] : first;
    for (let i = arr.length - 1; i >= 0; i--) if (arr[i] === undefined || arr[i] === null) arr[i] = i < arr.length - 1 ? arr[i + 1] : first;
    prices[r.code] = arr;
  }
  const stocks = DATA.rows.map(row => {
    let px = prices[row.code] || [];
    if (!px.length) px = times.map(() => row.base_px);
    return {
      code: row.code,
      name: row.name,
      ret: px.map(p => p === null || p === undefined ? 0 : round4((p / row.base_px - 1) * 100)),
    };
  });
  const port = times.map((t, i) => {
    let total = DATA.cash;
    for (const row of DATA.rows) {
      const arr = prices[row.code];
      const p = arr && arr[i] !== undefined && arr[i] !== null ? arr[i] : row.base_px;
      total += row.shares * p;
    }
    return round4((total / DATA.capital - 1) * 100);
  });
  const last = times[times.length - 1];
  return {
    date,
    times: times.map(fmtMinute),
    port,
    stocks,
    asof: (date ? date.slice(5) + ' ' : '') + fmtMinute(last),
  };
}

async function loadMinuteData() {
  if (minuteLoading) return;
  minuteLoading = true;
  try {
    const results = await Promise.all(DATA.rows.map(async row => {
      const sym = SYM(row.code);
      const url = 'https://web.ifzq.gtimg.cn/appstock/app/minute/query?code=' + sym + '&_=' + Date.now();
      try {
        const res = await fetch(url, {cache: 'no-store'});
        if (!res.ok) throw new Error('HTTP ' + res.status);
        const j = await res.json();
        const d = j.data && j.data[sym] && j.data[sym].data;
        if (!d) return {code: row.code, date: '', times: [], rows: {}};
        const rows = {}, times = [];
        for (const line of (d.data || [])) {
          const p = String(line).trim().split(/\s+/);
          const t = p[0], px = parseFloat(p[1]);
          if (/^\d{4}$/.test(t) && isFinite(px) && px > 0 && rows[t] === undefined) {
            rows[t] = px;
            times.push(t);
          }
        }
        return {code: row.code, date: fmtDate8(d.date), times, rows};
      } catch (err) {
        console.log('minute stock failed', row.code, err);
        return {code: row.code, date: '', times: [], rows: {}};
      }
    }));
    INTRADAY = buildIntraday(results);
    if (LAST_LIVE && INTRADAY.times.length) {
      updateIntradayLive(LAST_LIVE.total, LAST_LIVE.vals, LAST_LIVE.qdate, LAST_LIVE.tstr);
    }
    drawPortfolioChart(null);
    drawStockChart(null);
  } catch (e) {
    console.log('minute fetch failed', e);
    drawPortfolioChart(null);
    drawStockChart(null);
  } finally {
    minuteLoading = false;
  }
}

function updateIntradayLive(total, vals, qdate, tstr) {
  LAST_LIVE = {total, vals, qdate, tstr};
  if (!INTRADAY || !INTRADAY.times.length) return;
  const d = qdate || INTRADAY.date;
  if (d && INTRADAY.date && d !== INTRADAY.date) { loadMinuteData(); return; }
  if (!tstr || tstr.length < 12) return;
  const t = tstr.slice(8, 10) + ':' + tstr.slice(10, 12);
  const last = INTRADAY.times[INTRADAY.times.length - 1];
  if (t < last) return;
  if (t > last) {
    INTRADAY.times.push(t);
    INTRADAY.port.push(0);
    for (const s of INTRADAY.stocks) s.ret.push(s.ret[s.ret.length - 1] || 0);
  }
  const idx = INTRADAY.times.length - 1;
  INTRADAY.port[idx] = round4((total / DATA.capital - 1) * 100);
  for (const s of INTRADAY.stocks) {
    const row = DATA.rows.find(r => r.code === s.code);
    const v = vals[s.code];
    if (row && v && isFinite(v.p) && v.p > 0) s.ret[idx] = round4((v.p / row.base_px - 1) * 100);
  }
  INTRADAY.asof = (INTRADAY.date ? INTRADAY.date.slice(5) + ' ' : '') + t;
  if (chartState.mode === 'intraday') {
    drawPortfolioChart(null);
    drawStockChart(null);
  }
}

function updateCurveLive(total, vals, qdate) {
  if (!CURVE || !CURVE.dates || !CURVE.dates.length) return;
  const lastDate = CURVE.dates[CURVE.dates.length - 1];
  const d = qdate || lastDate;
  if (d < lastDate) return;
  if (d > lastDate) {
    CURVE.dates.push(d);
    CURVE.port.push(0);
    for (const s of CURVE.stocks) s.ret.push(s.ret[s.ret.length - 1] || 0);
  }
  const idx = CURVE.dates.length - 1;
  CURVE.port[idx] = round4((total / DATA.capital - 1) * 100);
  for (const s of CURVE.stocks) {
    const row = DATA.rows.find(r => r.code === s.code);
    const v = vals[s.code];
    if (row && v && isFinite(v.p) && v.p > 0) s.ret[idx] = round4((v.p / row.base_px - 1) * 100);
  }
  CURVE.asof = CURVE.dates[idx];
  if (chartState.mode === 'daily') {
    drawPortfolioChart(null);
    drawStockChart(null);
  }
}

function bindChartHover(cv, redraw) {
  if (!cv) return;
  cv.addEventListener('mousemove', ev => {
    if (dragState) return;
    const idx = idxForEvent(cv, ev);
    if (idx !== null) redraw(idx);
  });
  cv.addEventListener('mouseleave', () => { if (!dragState) redraw(null); });
}
function setupZoomControls() {
  const zin = document.getElementById('zoomIn');
  const zout = document.getElementById('zoomOut');
  const zreset = document.getElementById('zoomReset');
  if (zin) zin.addEventListener('click', () => zoomCurrent(0.8, null));
  if (zout) zout.addEventListener('click', () => zoomCurrent(1.25, null));
  if (zreset) zreset.addEventListener('click', () => {
    resetZoomState();
    drawPortfolioChart(null);
    drawStockChart(null);
  });
  const portCv = document.getElementById('portChart');
  const stockCv = document.getElementById('stockChart');
  for (const cv of [portCv, stockCv]) {
    if (!cv) continue;
    cv.addEventListener('wheel', ev => {
      const src = currentSeries();
      if (!src) return;
      ev.preventDefault();
      const idx = idxForEvent(cv, ev);
      zoomCurrent(ev.deltaY < 0 ? 0.8 : 1.25, idx);
    }, {passive: false});
    cv.addEventListener('dblclick', () => {
      resetZoomState();
      drawPortfolioChart(null);
      drawStockChart(null);
    });
    cv.addEventListener('mousedown', ev => {
      const src = currentSeries();
      if (!src) return;
      const n = src.dates.length;
      const z = zoomStateFor(chartState.mode, n);
      if (z.end - z.start + 1 >= n) return;
      dragState = {cv, x: ev.clientX, start: z.start, end: z.end, mode: chartState.mode};
      cv.style.cursor = 'grabbing';
      ev.preventDefault();
    });
  }
  window.addEventListener('mousemove', ev => {
    if (!dragState) return;
    const src = currentSeries();
    if (!src || chartState.mode !== dragState.mode) return;
    const n = src.dates.length;
    const z = zoomStateFor(chartState.mode, n);
    const span = dragState.end - dragState.start;
    const rect = dragState.cv.getBoundingClientRect();
    const shift = Math.round((ev.clientX - dragState.x) / Math.max(1, rect.width - 58) * span);
    const ns = Math.max(0, Math.min(n - 1 - span, dragState.start - shift));
    z.start = ns;
    z.end = ns + span;
    z.follow = false;
    dragState.x = ev.clientX;
    dragState.start = ns;
    dragState.end = ns + span;
    drawPortfolioChart(null);
    drawStockChart(null);
  });
  window.addEventListener('mouseup', () => {
    if (dragState) {
      dragState.cv.style.cursor = '';
      dragState = null;
    }
  });
}
function setupCharts() {
  if (typeof CURVE === 'undefined' || !CURVE.dates || !CURVE.dates.length) return;
  setupStockChips();
  setupTabs();
  setupZoomControls();
  const portCv = document.getElementById('portChart');
  const stockCv = document.getElementById('stockChart');
  bindChartHover(portCv, drawPortfolioChart);
  bindChartHover(stockCv, drawStockChart);
  drawPortfolioChart(null);
  drawStockChart(null);
  loadMinuteData();
  setInterval(loadMinuteData, 60000);
  window.addEventListener('resize', () => { drawPortfolioChart(null); drawStockChart(null); });
}
setupCharts();

"""

html = f"""<!doctype html><html><head><meta charset="utf-8"><title>红利完全体 B 等权</title>
<style>
body{{font-family:Microsoft YaHei,sans-serif;margin:24px;color:#222;background:#fafafa}}
h1{{font-size:20px}} .cards{{display:flex;gap:14px;margin:12px 0;flex-wrap:wrap}}
.card{{background:#fff;border:1px solid #e3e3e3;border-radius:8px;padding:10px 16px;min-width:140px}}
.card span{{color:#777;font-size:12px}} .card b{{display:block;font-size:20px;margin-top:4px}}
table{{border-collapse:collapse;background:#fff;margin:8px 0}}
td,th{{border:1px solid #ddd;padding:5px 9px;font-size:13px;text-align:right}}
th{{background:#f2f2f2;text-align:center}} td:nth-child(-n+3){{text-align:left}} .up{{color:#c0392b}} .down{{color:#2c7fb8}}
tfoot td{{background:#f7f7f7;font-weight:bold}} #st{{color:#777;font-size:12px;margin:6px 0}}
.alertbar{{padding:10px 14px;border-radius:8px;font-size:14px;font-weight:700;margin:12px 0 6px;border:1px solid #d8e2e8;background:#eef7f0;color:#1e7b4d}}
.alertbar.warn{{background:#fff4e5;border-color:#f0c27a;color:#9a5b00}}
.alertbar.danger{{background:#fff0ee;border-color:#e8a39a;color:#b03a2e}}
.alerttools{{display:flex;align-items:center;gap:10px;margin:2px 0 8px;color:#777;font-size:11.5px}}
#soundBtn{{border:1px solid #d8d8d0;background:#fff;border-radius:7px;padding:5px 10px;cursor:pointer;font-size:12px}}
.alertlog{{max-height:150px;overflow:auto;margin:0 0 8px}}
.alertrow{{display:flex;gap:10px;padding:4px 8px;border-bottom:1px solid #f0f0ea;font-size:12px}}
.alertrow b{{color:#667085;font-weight:500;min-width:68px}}
.alertrow span{{font-weight:700;min-width:70px}}
.alertrow em{{font-style:normal;color:#425466}}
.alertrow.warn em{{color:#9a5b00}}
.alertrow.danger em{{color:#b03a2e}}
.main-grid{{display:grid;grid-template-columns:minmax(0,890px) minmax(360px,1fr);gap:16px;align-items:start;justify-content:start;margin-top:8px}}
.left-panel{{min-width:0;overflow-x:auto}}
.footnotes{{margin-top:8px;color:#777;font-size:12px}}
.footnotes summary{{cursor:pointer;color:#888;font-size:11px;user-select:none}}
.footnotes p{{margin:6px 0}}
.left-panel table{{min-width:860px;margin-top:0}}
.chart-panel{{display:flex;flex-direction:column;gap:12px;position:sticky;top:16px}}
.chart-tabs{{display:flex;gap:6px;background:#fff;border:1px solid #e3e3e3;border-radius:8px;padding:5px}}
.chart-tab{{border:0;background:transparent;color:#666;padding:4px 12px;border-radius:6px;font-size:12px;cursor:pointer;font-family:inherit}}
.chart-tab.on{{background:#1e8449;color:#fff;font-weight:700}}
.zoom-tools{{display:flex;align-items:center;gap:6px;background:#fff;border:1px solid #e3e3e3;border-radius:8px;padding:5px 8px;font-size:11px;color:#777;flex-wrap:wrap}}
.zoom-btn{{border:1px solid #d8d8d0;background:#fff;border-radius:6px;padding:2px 9px;font-size:11px;cursor:pointer;font-family:inherit;color:#444}}
.zoom-btn:hover{{background:#f4f8f5}}
.zoom-hint{{margin-left:auto;color:#999}}
.chart-card{{background:#fff;border:1px solid #e3e3e3;border-radius:8px;padding:12px}}
.chart-head{{display:flex;justify-content:space-between;align-items:center;margin-bottom:4px;gap:8px}}
.chart-head h2{{font-size:14px;margin:0}}
.chart-head span{{font-size:12px;color:#777;white-space:nowrap}}
.chart-wrap{{position:relative;height:220px;width:100%}}
.chart-wrap canvas{{display:block;width:100%;height:100%}}
.chart-tip{{position:absolute;display:none;background:rgba(255,255,255,.96);border:1px solid #ddd;border-radius:6px;padding:5px 7px;font-size:11px;line-height:1.5;color:#333;pointer-events:none;box-shadow:0 2px 8px rgba(0,0,0,.08);white-space:nowrap;z-index:2}}
.stock-chips{{display:flex;flex-wrap:wrap;gap:5px;margin:4px 0 6px;max-height:96px;overflow:auto}}
.stock-chip{{border:1px solid #ddd;background:#fafafa;border-radius:10px;padding:2px 7px;font-size:11px;cursor:pointer;color:#555;font-family:inherit}}
.stock-chip.on{{font-weight:700}}
.stock-legend{{font-size:11px;color:#555;line-height:1.6;min-height:16px;margin-bottom:2px}}
.chart-note{{font-size:11px;color:#888;line-height:1.5;background:#fff;border:1px solid #e3e3e3;border-radius:8px;padding:10px 12px}}
@media(max-width:1280px){{.main-grid{{grid-template-columns:1fr}}.chart-panel{{position:static;display:grid;grid-template-columns:1fr 1fr;align-content:start}}.chart-tabs,.zoom-tools,.chart-note{{grid-column:1 / -1}}}}
@media(max-width:760px){{.chart-panel{{grid-template-columns:1fr}}.chart-note{{grid-column:auto}}}}
</style></head><body>
<h1>红利完全体 B 等权</h1>
<div>建仓日：<b>{BASE_DATE}</b> ｜ 14只等权 ｜ 初始资金：{CAPITAL:,} 元 ｜ 仓位：100% ｜ 不再平衡</div>
<div id="st">建仓后持有不动；盘中只更新价格、市值、实际权重、盈亏</div>
<div class="cards">
<div class="card"><span>总资产</span><b id="total">{total:,.0f}</b></div>
<div class="card"><span>持仓市值</span><b id="mv">{value.sum():,.0f}</b></div>
<div class="card"><span>现金</span><b id="cash">{cash:,.0f}</b></div>
<div class="card"><span>累计盈亏</span><b id="cum" class="{'up' if cum_pnl.sum()>0 else 'down'}">{cum_pnl.sum():+,.0f}</b></div>
<div class="card"><span>今日盈亏</span><b id="pnl" class="{'up' if day_pnl.sum()>0 else 'down'}">{day_pnl.sum():+,.0f}</b></div>
<div class="card"><span>今日收益率</span><b id="pret" class="{'up' if pret>0 else 'down'}">{pret:+.2f}%</b></div>
</div>
<div id="alertbar" class="alertbar calm">预警监控中 · 暂无快速异动</div>
<div class="alerttools"><button id="soundBtn" onclick="toggleSound()">声音：关</button><span>监控：组合5分钟±0.8% / 个股5分钟±2% / 日内组合±2.5%</span></div>
<div id="alertlog" class="alertlog"></div>
<div class="main-grid">
<div class="left-panel">
<table><thead><tr><th>名称</th><th>代码</th><th>行业</th><th>目标%</th><th>当前%</th><th>Δ昨日</th><th>今日涨跌</th><th>今日贡献</th><th>价格</th><th>手数</th><th>市值(元)</th><th>累计盈亏</th></tr></thead>
<tbody id="tb">{''.join(rows)}</tbody>
<tfoot><tr><td colspan="3">合计（含现金）</td><td></td><td></td><td></td><td></td><td id="tcontrib">{pret:+.2f}%</td><td></td><td></td><td id="tmv">{value.sum():,.0f}</td><td id="tcum">{cum_pnl.sum():+,.0f}</td></tr></tfoot></table>
<details class="footnotes"><summary>口径说明</summary><p>14只等权，目标权重各 7.14%；手数在 {BASE_DATE} 建仓日锁定（目标权重 × 100 万 ÷ 建仓价，向下取整到 100 股），之后不再平衡。</p><p>当前% = 实时市值 ÷ 总资产；累计盈亏 = 市值 − 建仓成本；今日盈亏 = 股数 ×（现价 − 昨收）。数据源：腾讯实时行情。</p></details>
</div>
<aside class="chart-panel">
<div class="chart-tabs"><button type="button" class="chart-tab" data-mode="daily">日线</button><button type="button" class="chart-tab" data-mode="intraday">今日分时</button><button type="button" class="chart-tab on" data-mode="history">历史分时</button></div>
<div class="zoom-tools"><span>缩放</span><button type="button" class="zoom-btn" id="zoomOut" title="缩小">－</button><button type="button" class="zoom-btn" id="zoomIn" title="放大">＋</button><button type="button" class="zoom-btn" id="zoomReset" title="重置">重置</button><span class="zoom-hint">滚轮缩放 · 拖拽平移 · 双击重置</span></div>
<section class="chart-card">
<div class="chart-head"><h2>总收益曲线</h2><span id="portEnd"></span></div>
<div class="chart-wrap"><canvas id="portChart"></canvas><div id="portTip" class="chart-tip"></div></div>
</section>
<section class="chart-card">
<div class="chart-head"><h2>个股曲线</h2><span id="stockEnd"></span></div>
<div class="stock-chips" id="stockChips"></div>
<div class="stock-legend" id="stockLegend"></div>
<div class="chart-wrap"><canvas id="stockChart"></canvas><div id="stockTip" class="chart-tip"></div></div>
</section>
<div class="chart-note">历史分时：15分钟线，{BASE_DATE} 至最新；今日分时：1分钟线，60秒刷新并随实时行情推进末点；日线：日收盘。均为建仓日起累计收益；滚轮缩放、拖拽平移、双击重置。<br>总收益按当前14只建仓股数+现金；个股为相对建仓日涨跌幅，可多选。<br>最新：<b id="curveAsof">{HIST.get('asof', '')}</b></div>
</aside>
</div>
<script src="alerts.js"></script>
<script>
const DATA = {json.dumps(DATA, ensure_ascii=False)};
const CURVE = {json.dumps(CURVE, ensure_ascii=False)};
const HIST = {json.dumps(HIST, ensure_ascii=False)};
{JS}
{CHART_JS}
</script>
</body></html>"""
out = outdir("report") / "dashboard.html"
out.write_text(html, encoding="utf-8")
(outdir("report") / "index.html").write_text('<meta http-equiv="refresh" content="0; url=dashboard.html">', encoding="utf-8")
T.to_csv(outdir("report") / "今日权重.csv", index=False, encoding="utf-8-sig")
T.to_csv(outdir("stats") / "今日权重.csv", index=False, encoding="utf-8-sig")
print("面板已生成:", out)
