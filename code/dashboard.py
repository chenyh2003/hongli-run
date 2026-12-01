# -*- coding: utf-8 -*-
"""红利完全体 B 版 14 只等权持仓面板；建仓日锁定股数，盘中只更新价格。"""
import json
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
<table><thead><tr><th>名称</th><th>代码</th><th>行业</th><th>目标%</th><th>当前%</th><th>Δ昨日</th><th>今日涨跌</th><th>今日贡献</th><th>价格</th><th>手数</th><th>市值(元)</th><th>累计盈亏</th></tr></thead>
<tbody id="tb">{''.join(rows)}</tbody>
<tfoot><tr><td colspan="3">合计（含现金）</td><td></td><td></td><td></td><td></td><td id="tcontrib">{pret:+.2f}%</td><td></td><td></td><td id="tmv">{value.sum():,.0f}</td><td id="tcum">{cum_pnl.sum():+,.0f}</td></tr></tfoot></table>
<p style="color:#777">14只等权，目标权重各 7.14%；手数在 {BASE_DATE} 建仓日锁定（目标权重 × 100 万 ÷ 建仓价，向下取整到 100 股），之后不再平衡。</p>
<p style="color:#777">当前% = 实时市值 ÷ 总资产；累计盈亏 = 市值 − 建仓成本；今日盈亏 = 股数 ×（现价 − 昨收）。数据源：腾讯实时行情。</p>
<script src="alerts.js"></script>
<script>const DATA = {json.dumps(DATA, ensure_ascii=False)};{JS}</script>
</body></html>"""
out = outdir("report") / "dashboard.html"
out.write_text(html, encoding="utf-8")
(outdir("report") / "index.html").write_text('<meta http-equiv="refresh" content="0; url=dashboard.html">', encoding="utf-8")
T.to_csv(outdir("report") / "今日权重.csv", index=False, encoding="utf-8-sig")
T.to_csv(outdir("stats") / "今日权重.csv", index=False, encoding="utf-8-sig")
print("面板已生成:", out)
