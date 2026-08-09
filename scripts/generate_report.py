#!/usr/bin/env python3
"""生成「自动化效率分析」HTML 报告。

- 汇总自动化/批量的月度与逐周数据
- 计算增长概率（按占比分档 + 按自动化消耗增减分组）
- 输出自包含 HTML（内联 SVG 图表 + 亮暗主题 + 交互提示 + 用户明细表）
输出: data/output/自动化效率分析报告.html
"""

import csv
import json
import math
import os

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COST_ROOT = os.path.join(BASE_DIR, "data", "raw", "cost")
USERS_CSV = os.path.join(BASE_DIR, "data", "raw", "users.csv")
COMPARE_CSV = os.path.join(BASE_DIR, "data", "processed", "user_cost_comparison.csv")
OUT_HTML = os.path.join(BASE_DIR, "data", "output", "自动化效率分析报告.html")

MONTHS = ["2026-06", "2026-07"]


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def load_cost(month: str, type_name: str) -> list[dict]:
    """读取某月某类型的所有原始响应。"""
    d = os.path.join(COST_ROOT, month, type_name)
    out = []
    if not os.path.isdir(d):
        return out
    for fn in os.listdir(d):
        if fn.endswith(".json"):
            with open(os.path.join(d, fn), encoding="utf-8") as f:
                out.append(json.load(f))
    return out


def agg_month(month: str) -> dict[str, dict]:
    """月度汇总：automation / batch 两个 key。"""
    result = {}
    for t in ("automation", "batch"):
        tot = {"cost": 0.0, "recharge": 0.0, "adcnt": 0.0, "newUsers": 0.0,
               "iaa": 0.0, "meet": 0.0, "users": 0}
        for d in load_cost(month, t):
            c = num(d.get("costTotal"))
            tot["cost"] += c
            tot["recharge"] += num(d.get("rechargeNsNewTotal"))
            tot["adcnt"] += num(d.get("effectiveAdCnt"))
            tot["newUsers"] += num(d.get("dailyNewUsersTotals"))
            tot["iaa"] += num(d.get("d0IaaTotals"))
            m = d.get("comprehensiveMeetStandardRateTotal")
            tot["meet"] += num(m[:-1]) if isinstance(m, str) and m.endswith("%") else num(m)
            if c > 0:
                tot["users"] += 1
        tot["roi"] = tot["recharge"] / tot["cost"] * 100 if tot["cost"] else 0.0
        result[t] = tot
    return result


def weekly_trend() -> list[dict]:
    """逐周聚合（周一为一周起点）。"""
    from collections import defaultdict
    import datetime
    daily = defaultdict(float)  # (dt, type) -> cost
    for month in MONTHS:
        for t in ("automation", "batch"):
            for d in load_cost(month, t):
                for day in d.get("dayCostCollectVos") or []:
                    k = (day["dt"], "auto" if t == "automation" else "batch")
                    daily[k] += num(day.get("cost"))
    weeks = {}
    for (dt, t), c in daily.items():
        dd = datetime.date.fromisoformat(dt)
        wk = dd - datetime.timedelta(days=dd.weekday())
        weeks.setdefault(str(wk), {"auto": 0.0, "batch": 0.0})[t] += c
    rows = []
    for wk in sorted(weeks):
        a, b = weeks[wk]["auto"], weeks[wk]["batch"]
        rows.append({
            "week": wk,
            "auto": round(a, 0),
            "batch": round(b, 0),
            "share": round(a / (a + b) * 100, 1) if a + b else 0.0,
        })
    return rows


def wilson(k, n):
    if n == 0:
        return (0.0, 0.0)
    z, ph = 1.96, k / n
    den = 1 + z * z / n
    c = (ph + z * z / (2 * n)) / den
    h = z * math.sqrt(ph * (1 - ph) / n + z * z / (4 * n * n)) / den
    return (c - h, c + h)


def prob_share() -> list[dict]:
    """视角一：按 7 月自动化占比分档的 P(增长)。"""
    data = load_comparison()
    buckets = [
        (0.0, 0.0001, "0%"),
        (0.0001, 0.10, "0-10%"),
        (0.10, 0.30, "10-30%"),
        (0.30, 0.50, "30-50%"),
        (0.50, 1.01, "50%+"),
    ]
    out = []
    for lo, hi, label in buckets:
        gs = [d for d in data if lo <= d["share"] < hi]
        n = len(gs)
        if n == 0:
            continue
        k = sum(1 for g in gs if g["growth"] is not None and g["growth"] > 0)
        lo_c, hi_c = wilson(k, n)
        out.append({"label": label, "n": n, "k": k, "p": k / n, "lo": lo_c, "hi": hi_c})
    return out


def prob_change() -> dict:
    """视角二：按自动化消耗增减分组的 P(总增长) + z 检验。"""
    data = load_comparison()
    def pick(lo, hi):
        gs = [d for d in data if lo <= d["d_auto"] < hi]
        n = len(gs)
        k = sum(1 for g in gs if g["growth"] is not None and g["growth"] > 0)
        lo_c, hi_c = wilson(k, n)
        return {"label": "持平", "n": n, "k": k, "p": k / n, "lo": lo_c, "hi": hi_c}
    inc = [d for d in data if d["d_auto"] > 1000]
    flat = [d for d in data if abs(d["d_auto"]) <= 1000]
    dec = [d for d in data if d["d_auto"] < -1000]

    def g(gs):
        n = len(gs)
        k = sum(1 for x in gs if x["growth"] is not None and x["growth"] > 0)
        return n, k, k / n if n else 0, wilson(k, n)

    n_inc, k_inc, p_inc, ci_inc = g(inc)
    n_dec, k_dec, p_dec, ci_dec = g(dec)
    n_flat, k_flat, p_flat, ci_flat = g(flat)

    # 两比例 z 检验（增加 vs 减少）
    pp = (k_inc + k_dec) / (n_inc + n_dec) if (n_inc + n_dec) else 0
    se = math.sqrt(pp * (1 - pp) * (1 / n_inc + 1 / n_dec)) if n_inc and n_dec else 0
    z = (p_inc - p_dec) / se if se else 0
    pval = 2 * (1 - 0.5 * (1 + math.erf(abs(z) / math.sqrt(2))))
    or_ = ((k_inc / n_inc) / (1 - k_inc / n_inc)) / ((k_dec / n_dec) / (1 - k_dec / n_dec)) \
        if n_dec and k_dec < n_dec else float("inf")

    groups = [
        {"label": "自动化增加", "color": "blue", "n": n_inc, "k": k_inc, "p": p_inc, "lo": ci_inc[0], "hi": ci_inc[1]},
        {"label": "持平", "color": "gray", "n": n_flat, "k": k_flat, "p": p_flat, "lo": ci_flat[0], "hi": ci_flat[1]},
        {"label": "自动化减少", "color": "red", "n": n_dec, "k": k_dec, "p": p_dec, "lo": ci_dec[0], "hi": ci_dec[1]},
    ]
    return {"groups": groups, "z": z, "p": pval, "or": or_}


def load_comparison() -> list[dict]:
    """读取个人对比 CSV 并扩展 d_auto / d_batch。"""
    out = []
    with open(COMPARE_CSV, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            jun, jul = num(r["jun_cost"]), num(r["jul_cost"])
            ja, jb = num(r["jul_auto"]), num(r["jul_batch"])
            ia, ib = num(r["jun_auto"]), num(r["jun_batch"])
            g = r.get("growth_pct")
            growth = num(g) if g not in (None, "", "None") else None
            out.append({
                "userid": r["userid"], "name": r["username"],
                "jun": jun, "jul": jul,
                "junAuto": ia, "julAuto": ja,
                "junBatch": ib, "julBatch": jb,
                "share": num(r["jul_auto_share"]),
                "growth": growth,
                "d_auto": ja - ia, "d_batch": jb - ib,
            })
    return out


# ---------------- 生成 HTML ----------------

JUN = agg_month("2026-06")
JUL = agg_month("2026-07")
WEEKLY = weekly_trend()
PA = prob_share()
PB = prob_change()
USERS = sorted(load_comparison(), key=lambda u: -u["jul"])

DATA_JSON = json.dumps({
    "jun": JUN, "jul": JUL,
    "weekly": WEEKLY,
    "pa": PA, "pb": PB,
    "users": USERS,
}, ensure_ascii=False)

HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>自动化效率分析报告</title>
<style>
:root { color-scheme: light; }
[data-theme="dark"] { color-scheme: dark; }
* { box-sizing: border-box; }
body { margin: 0; font-family: system-ui, -apple-system, "Segoe UI", sans-serif; background: var(--page); color: var(--ink); }
:root { --page:#f9f9f7; --surface:#fcfcfb; --ink:#0b0b0b; --ink2:#52514e; --muted:#898781;
  --grid:#e1e0d9; --axis:#c3c2b7; --border:rgba(11,11,11,0.10);
  --b1:#2a78d6; --b2:#eb6834; --good:#0ca30c; --bad:#e34948; }
[data-theme="dark"] { --page:#0d0d0d; --surface:#1a1a19; --ink:#ffffff; --ink2:#c3c2b7; --muted:#898781;
  --grid:#2c2c2a; --axis:#383835; --border:rgba(255,255,255,0.10);
  --b1:#3987e5; --b2:#d95926; --good:#0ca30c; --bad:#e66767; }
.wrap { max-width: 1080px; margin: 0 auto; padding: 32px 24px 80px; }
html { scroll-behavior: smooth; }
section[id] { scroll-margin-top: 18px; }
header.top { border-bottom: 1px solid var(--border); padding-bottom: 20px; margin-bottom: 28px; }
h1 { font-size: 26px; margin: 0 0 6px; font-weight: 650; }
.sub { color: var(--ink2); margin: 0; font-size: 14px; }
.tools { margin-top: 12px; }
button.toggle { background: var(--surface); color: var(--ink2); border: 1px solid var(--axis); border-radius: 8px; padding: 5px 12px; font-size: 12px; cursor: pointer; }
.hero { display: flex; align-items: baseline; gap: 14px; padding: 18px 0 6px; }
.hero .num { font-size: 48px; font-weight: 650; line-height: 1; }
.hero .cap { color: var(--ink2); font-size: 14px; }
section.card { background: var(--surface); border: 1px solid var(--border); border-radius: 14px; padding: 22px 24px; margin: 22px 0; }
h2 { font-size: 19px; margin: 0 0 4px; font-weight: 650; }
.sec-note { color: var(--ink2); font-size: 13px; margin: 0 0 16px; }
.stats { display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: 12px; margin: 16px 0; }
.tile { border: 1px solid var(--border); border-radius: 10px; padding: 12px 14px; }
.tile .l { color: var(--ink2); font-size: 12px; margin-bottom: 4px; }
.tile .v { font-size: 20px; font-weight: 600; }
.tile .d { font-size: 12px; margin-top: 2px; }
.up { color: var(--good); } .down { color: var(--bad); } .mut { color: var(--muted); }
.chart { width: 100%; overflow-x: auto; }
.chart svg { display: block; }
.legend { display: flex; gap: 16px; flex-wrap: wrap; margin: 10px 0; font-size: 12px; color: var(--ink2); }
.legend .sw { display: inline-block; width: 12px; height: 12px; border-radius: 3px; margin-right: 5px; vertical-align: -1px; }
table { width: 100%; border-collapse: collapse; font-size: 13px; }
th, td { padding: 6px 10px; text-align: right; border-bottom: 1px solid var(--grid); white-space: nowrap; }
th { cursor: pointer; user-select: none; color: var(--ink2); font-weight: 600; position: sticky; top: 0; background: var(--surface); }
th.l, td.l { text-align: left; }
td { font-variant-numeric: tabular-nums; }
.tbl-wrap { max-height: 460px; overflow: auto; border: 1px solid var(--grid); border-radius: 10px; }
.search { width: 240px; padding: 7px 10px; border: 1px solid var(--axis); border-radius: 8px; background: var(--surface); color: var(--ink); margin-bottom: 10px; font-size: 13px; }
.concl { line-height: 1.75; font-size: 14.5px; }
.concl li { margin-bottom: 8px; }
.cc-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 12px; margin-top: 14px; }
.cc-item { border: 1px solid var(--border); border-radius: 10px; padding: 14px 16px; background: var(--page); }
.cc-item .cc-title { font-size: 15px; font-weight: 650; margin-bottom: 6px; }
.cc-item .cc-title a { color: var(--ink); text-decoration: none; }
.cc-item .cc-title a:hover { text-decoration: underline; }
.cc-item .cc-desc { color: var(--ink2); font-size: 13px; line-height: 1.6; }
.cc-link { display: inline-block; margin-top: 8px; font-size: 12px; color: var(--b1); text-decoration: none; font-weight: 600; }
.cc-link:hover { text-decoration: underline; }
.cc-num { display: inline-flex; align-items: center; justify-content: center; width: 20px; height: 20px; border-radius: 50%; background: var(--b1); color: var(--surface); font-size: 12px; font-weight: 700; margin-right: 8px; vertical-align: 1px; }
.cc-item.key { border: 2px solid var(--b1); background: linear-gradient(135deg, color-mix(in srgb, var(--b1) 14%, var(--page)), color-mix(in srgb, var(--b1) 4%, var(--page))); box-shadow: 0 4px 16px color-mix(in srgb, var(--b1) 18%, transparent); position: relative; padding-left: 24px; }
.cc-item.key::before { content: ''; position: absolute; left: 0; top: 0; bottom: 0; width: 6px; background: linear-gradient(180deg, var(--b1), color-mix(in srgb, var(--b1) 55%, #0d366b)); border-radius: 6px 0 0 6px; }
.cc-badge { display: inline-block; font-size: 12.5px; font-weight: 800; color: var(--surface); background: linear-gradient(135deg, var(--b1), color-mix(in srgb, var(--b1) 50%, #0d366b)); border-radius: 22px; padding: 2px 13px; margin-left: 8px; vertical-align: 2px; letter-spacing: .06em; box-shadow: 0 2px 7px color-mix(in srgb, var(--b1) 45%, transparent); }
.highlight { background: color-mix(in srgb, var(--b1) 10%, transparent); border-radius: 4px; padding: 1px 5px; }
code { background: var(--surface); border: 1px solid var(--grid); border-radius: 4px; padding: 0 4px; font-size: 12.5px; }
.tooltip { position: fixed; pointer-events: none; background: var(--ink); color: var(--page); font-size: 12px; border-radius: 6px; padding: 7px 10px; opacity: 0; transition: opacity .08s; z-index: 99; line-height: 1.6; box-shadow: 0 2px 8px rgba(0,0,0,.15); }
</style>
</head>
<body>
<div class="wrap">
<header class="top">
  <h1>自动化效率分析报告</h1>
  <p class="sub">自动化创建（linkCreateTypes=3） vs 批量（linkCreateTypes=2）· 2026 年 6–7 月 · 87 用户 · 7,358 条任务</p>
  <div class="tools"><button class="toggle" id="themeBtn">切换深色/浅色</button></div>
</header>

<div class="hero"><div class="num">3.0% → 28.9%</div><div class="cap">自动化消耗占比，6 月首周 → 7 月最后一周</div></div>

<section class="card" id="sec-conclusions">
  <h2>核心结论</h2>
  <p class="sec-note">点击每条结论可跳转到对应的具体分析。</p>
  <div class="cc-grid">
    <div class="cc-item key">
      <div class="cc-title"><span class="cc-num">1</span><a href="#view1">加大自动化投入与<b>总消耗</b>增长强相关</a><span class="cc-badge">★ 重点</span></div>
      <div class="cc-desc">增加自动化投入的用户，<b>总消耗</b>增长概率 <b>66.7%</b>（vs 减少组 11.1%，p=0.0019，OR=15）。作为参照，全量用户总消耗整体增长 <b>9.95%</b>。</div>
      <a class="cc-link" href="#view1">查看概率分析 · 视角一 →</a>
    </div>
    <div class="cc-item key">
      <div class="cc-title"><span class="cc-num">2</span><a href="#view2">占比水平不预示增长</a><span class="cc-badge">★ 重点</span></div>
      <div class="cc-desc">按自动化占比分档的 P(总消耗增长) 无显著差异（趋势检验 p=0.69），占比高低本身不预示增长。</div>
      <a class="cc-link" href="#view2">查看概率分析 · 视角二 →</a>
    </div>
    <div class="cc-item key">
      <div class="cc-title"><span class="cc-num">3</span><a href="#sec-prob">因果方向需谨慎</a><span class="cc-badge">★ 重点</span></div>
      <div class="cc-desc">存在「效果好才加大投入」的反向可能，建议抓取 8 月数据验证滞后效应。</div>
      <a class="cc-link" href="#sec-prob">查看概率分析 →</a>
    </div>
    <div class="cc-item">
      <div class="cc-title"><span class="cc-num">4</span><a href="#sec-compare">自动化效率更高</a></div>
      <div class="cc-desc">7 月自动化充值 ROI 36.9%，高于批量的 31.9%，以约 1/3 的消耗取得更高回报。</div>
      <a class="cc-link" href="#sec-compare">查看效率对比 →</a>
    </div>
    <div class="cc-item">
      <div class="cc-title"><span class="cc-num">5</span><a href="#sec-trend">自动化替代批量，而非扩大总量</a></div>
      <div class="cc-desc">总量稳定在 500–670 万/周；69 个加自动化的用户中 64% 同时削减了批量。</div>
      <a class="cc-link" href="#sec-trend">查看逐周趋势 →</a>
    </div>
    <div class="cc-item">
      <div class="cc-title"><span class="cc-num">6</span><a href="#sec-trend">自动化占比持续攀升</a></div>
      <div class="cc-desc">自动化消耗占比 6 月首周 3.0% → 7 月最后一周 28.9%，周均消耗增长约 7.5 倍。</div>
      <a class="cc-link" href="#sec-trend">查看逐周趋势 →</a>
    </div>
  </div>
</section>

<section class="card" id="sec-prob">
  <h2>1 · 增长概率分析（6→7 月总消耗是否增长）</h2>
  <p class="sec-note">视角一按「自动化消耗增减」分组——差异显著；视角二按「自动化占比水平」分档——无显著差异。</p>
  <h3 id="view1" style="font-size:15px;margin:6px 0 12px">视角一 · P(总消耗增长) 按 6→7 月自动化消耗变化</h3>
  <div id="chart-pb" class="chart"></div>
  <h3 id="view2" style="font-size:15px;margin:26px 0 12px">视角二 · P(总消耗增长) 按 7 月自动化占比</h3>
  <div id="chart-pa" class="chart"></div>
  <p class="sec-note" style="margin-top:10px">
    <span class="highlight">关键结论</span>：增加自动化投入的用户 <b>66.7%</b> 概率<b>总消耗</b>增长（vs 减少组仅 <b>11.1%</b>）；两比例 z 检验 z=<span id="zval"></span>, p=<span id="pval"></span>（显著），增长胜算 <b id="orval"></b> 倍。作为参照，全量用户整体<b>总消耗</b>增长约 <b>9.95%</b>。即使其中 64% 的用户削减了批量，总消耗仍以 2/3 概率增长。
  </p>
</section>

<section class="card" id="sec-compare">
  <h2>2 · 自动化 vs 批量（2026-07 全用户）</h2>
  <p class="sec-note">自动化以约 1/3 的消耗取得更高的充值 ROI，但规模远小于批量。</p>
  <div class="stats">
    <div class="tile"><div class="l">总消耗</div><div class="v">自动 700.9万</div><div class="d">批量 2106.6万 <span class="mut">· 1:3.0</span></div></div>
    <div class="tile"><div class="l">充值 ROI（新用户充值/消耗）</div><div class="v up">36.9%</div><div class="d up">批量 31.9% · +5.0pp</div></div>
    <div class="tile"><div class="l">新增用户</div><div class="v">132.6万</div><div class="d">批量 799.1万 <span class="mut">· 1:6.0</span></div></div>
    <div class="tile"><div class="l">综合达标率</div><div class="v">95.5%</div><div class="d">批量 同量级</div></div>
  </div>
  <div id="chart-july" class="chart"></div>
</section>

<section class="card" id="sec-trend">
  <h2>3 · 逐周消耗趋势（6–7 月）</h2>
  <p class="sec-note">自动化从 19 万/周升至 145 万+/周（≈7.5×），批量同步收缩，总量稳定——自动化在替代而非扩大。</p>
  <div class="legend"><span><span class="sw" style="background:var(--b1)"></span>自动化</span><span><span class="sw" style="background:var(--b2)"></span>批量</span></div>
  <div id="chart-weekly" class="chart"></div>
  <div id="chart-share" class="chart" style="margin-top:14px"></div>
</section>

<section class="card" id="sec-users">
  <h2>4 · 用户明细（87 人，按 7 月总消耗排序）</h2>
  <p class="sec-note">点击列头排序，可用用户名搜索。</p>
  <input class="search" id="search" type="text" placeholder="搜索用户名…">
  <div class="tbl-wrap"><table id="users"></table></div>
</section>

</div>
<div class="tooltip" id="tip"></div>

<script>
const DATA = __DATA__;
const $ = (id) => document.getElementById(id);
const tip = $('tip');
const NS = 'http://www.w3.org/2000/svg';
function fmt(n){ return Math.round(n).toLocaleString('en-US'); }

/* ---------- SVG 基础 ---------- */
function el(name, attrs, parent){
  const e = document.createElementNS(NS, name);
  for(const k in attrs) e.setAttribute(k, attrs[k]);
  if(parent) parent.appendChild(e);
  return e;
}

/* ---------- 折线图（多序列 / 单序列），带悬停十字线与提示 ---------- */
function lineChart(id, series, opts){
  const c = $(id); if(!c) return;
  const W = opts.width || 920, H = opts.height || 300,
        m = {l:64, r:70, t:14, b:36};
  const svg = el('svg', {viewBox:'0 0 '+W+' '+H, width:'100%'}, c);
  const n = series[0].values.length;
  const x = (i) => m.l + (W-m.l-m.r) * (n===1?0.5:i/(n-1));
  const maxV = Math.max(...series.flatMap(s=>s.values)) * 1.12 || 1;
  const y = (v) => m.t + (H-m.t-m.b) * (1 - v/maxV);
  // 网格线 + y 刻度
  const ticks = niceTicks(maxV, 5);
  for(const t of ticks){
    el('line', {x1:m.l, y1:y(t), x2:W-m.r, y2:y(t), stroke:'var(--grid)', 'stroke-width':1}, svg);
    const tx = el('text', {x:m.l-8, y:y(t)+4, 'text-anchor':'end', 'font-size':11, fill:'var(--muted)'}, svg);
    tx.textContent = t>=1000 ? (t/1000)+'万' : fmt(t);
  }
  // x 刻度（每点）
  for(let i=0;i<n;i++){
    const tx = el('text', {x:x(i), y:H-12, 'text-anchor':'middle', 'font-size':11, fill:'var(--muted)'}, svg);
    tx.textContent = series[0].labels[i].slice(5);
  }
  // 折线
  const hover = el('line', {x1:0, y1:m.t, x2:0, y2:H-m.b, stroke:'var(--axis)', 'stroke-width':1, opacity:0}, svg);
  series.forEach(s=>{
    const pts = s.values.map((v,i)=>[x(i),y(v)]);
    let d = 'M'+pts.map(p=>p[0]+','+p[1]).join(' L');
    el('path', {d, fill:'none', stroke:'var(--'+(s.var||'b1')+')', 'stroke-width':2, 'stroke-linecap':'round','stroke-linejoin':'round'}, svg);
    pts.forEach((p,i)=>{
      const dot = el('circle', {cx:p[0], cy:p[1], r:4, fill:'var(--'+(s.var||'b1')+')', stroke:'var(--surface)', 'stroke-width':2}, svg);
      dot.dataset.i = i; dot.dataset.s = s.name;
    });
  });
  // 最后点直标
  series.forEach(s=>{
    const i=n-1, v=s.values[i];
    const tx = el('text', {x:x(i)+8, y:y(v)+4, 'font-size':12, fill:'var(--ink2)', 'font-weight':600}, svg);
    tx.textContent = s.name+' '+fmt(v);
  });
  // 悬停
  const rect = el('rect', {x:m.l, y:m.t, width:W-m.l-m.r, height:H-m.t-m.b, fill:'transparent'}, svg);
  rect.addEventListener('mousemove', (ev)=>{
    const r = svg.getBoundingClientRect();
    const px = (ev.clientX-r.left) * (W/r.width);
    let best=0, bd=1e9;
    for(let i=0;i<n;i++){ const dd=Math.abs(x(i)-px); if(dd<bd){bd=dd;best=i;} }
    hover.setAttribute('x1', x(best)); hover.setAttribute('x2', x(best)); hover.setAttribute('opacity', 1);
    const rows = series.map(s=>'<span style="color:var(--'+(s.var||'b1')+')">■</span> '+s.name+': '+fmt(s.values[best]));
    showTip(ev, series[0].labels[best]+'<br>'+rows.join('<br>'));
  });
  rect.addEventListener('mouseleave', ()=>{ hover.setAttribute('opacity',0); hideTip(); });
}

function niceTicks(maxV, count){
  const step0 = maxV/count;
  const mag = Math.pow(10, Math.floor(Math.log10(step0)));
  const norm = step0/mag;
  const step = (norm<1.5?1:norm<3?2:norm<7?5:10)*mag;
  const out=[]; for(let v=0; v<=maxV; v+=step) out.push(v);
  return out;
}

/* ---------- 条形图（带置信区间误差线） ---------- */
function barCI(id, items, opts){
  const c = $(id); if(!c) return;
  const W = opts.width||920, H = opts.height||320, m = {l:60, r:30, t:20, b:42};
  const svg = el('svg', {viewBox:'0 0 '+W+' '+H, width:'100%'}, c);
  const bw = Math.min(24, (W-m.l-m.r)/items.length * 0.45);
  const gap = 2;
  const band = (W-m.l-m.r)/items.length;
  const maxV = Math.max(...items.map(i=>i.hi)) * 1.15;
  const y = (v)=> m.t + (H-m.t-m.b)*(1-v/maxV);
  const ticks = niceTicks(maxV, 5);
  for(const t of ticks){
    el('line', {x1:m.l, y1:y(t), x2:W-m.r, y2:y(t), stroke:'var(--grid)','stroke-width':1}, svg);
    const tx = el('text', {x:m.l-8, y:y(t)+4, 'text-anchor':'end','font-size':11, fill:'var(--muted)'}, svg);
    tx.textContent = Math.round(t*100)+'%';
  }
  items.forEach((it, i)=>{
    const cx = m.l + band*i + band/2;
    const h = y(0)-y(it.p);
    const varName = opts.colors[it.color] || '--b1';
    const r = 4;
    // 条形：数据端 4px 圆角，基线端直角
    const path = `M ${cx-bw/2} ${y(0)} L ${cx-bw/2} ${y(it.p)+r} Q ${cx-bw/2} ${y(it.p)} ${cx-bw/2+r} ${y(it.p)} L ${cx+bw/2-r} ${y(it.p)} Q ${cx+bw/2} ${y(it.p)} ${cx+bw/2} ${y(it.p)+r} L ${cx+bw/2} ${y(0)} Z`;
    el('path', {d:path, fill:'var('+varName+')', opacity:0.9}, svg);
    // CI 误差线
    el('line', {x1:cx, y1:y(it.lo), x2:cx, y2:y(it.hi), stroke:'var(--ink2)','stroke-width':2}, svg);
    el('line', {x1:cx-5, y1:y(it.lo), x2:cx+5, y2:y(it.lo), stroke:'var(--ink2)','stroke-width':2}, svg);
    el('line', {x1:cx-5, y1:y(it.hi), x2:cx+5, y2:y(it.hi), stroke:'var(--ink2)','stroke-width':2}, svg);
    // 值标签（条顶）
    const tx = el('text', {x:cx, y:y(it.p)-8, 'text-anchor':'middle','font-size':12.5, fill:'var(--ink)','font-weight':650}, svg);
    tx.textContent = Math.round(it.p*100)+'%';
    // x 标签
    const lx = el('text', {x:cx, y:H-14, 'text-anchor':'middle','font-size':12, fill:'var(--ink2)'}, svg);
    lx.textContent = it.label;
    const nx = el('text', {x:cx, y:H-2, 'text-anchor':'middle','font-size':11, fill:'var(--muted)'}, svg);
    nx.textContent = 'n='+it.n;
    // 提示
    const hit = el('rect', {x:m.l+band*i, y:m.t, width:band, height:H-m.t-m.b, fill:'transparent'}, svg);
    hit.addEventListener('mousemove', (ev)=> showTip(ev,
      '<b>'+it.label+'</b>（n='+it.n+'）<br>增长 '+it.k+' 人 · P='+Math.round(it.p*100)+'%<br>95%CI: '+Math.round(it.lo*100)+'%–'+Math.round(it.hi*100)+'%'));
    hit.addEventListener('mouseleave', hideTip);
  });
}

/* ---------- 分组条形（7月对比） ---------- */
function barGrouped(id, opts){
  const c = $(id); if(!c) return;
  const W=920, H=300, m={l:64, r:30, t:16, b:40};
  const svg = el('svg', {viewBox:'0 0 '+W+' '+H, width:'100%'}, c);
  const cats = opts.categories; // [labels]
  const maxV = Math.max(...opts.series.flatMap(s=>s.values)) * 1.15;
  const band = (W-m.l-m.r)/cats.length;
  const bw = Math.min(24, band*0.30);
  const gap = 2;
  const y = (v)=> m.t + (H-m.t-m.b)*(1-v/maxV);
  const ticks = niceTicks(maxV, 5);
  for(const t of ticks){
    el('line',{x1:m.l,y1:y(t),x2:W-m.r,y2:y(t),stroke:'var(--grid)','stroke-width':1},svg);
    const tx=el('text',{x:m.l-8,y:y(t)+4,'text-anchor':'end','font-size':11,fill:'var(--muted)'},svg);
    tx.textContent = t>=1000? (t/1000)+'万' : fmt(t);
  }
  opts.series.forEach((s, si)=>{
    s.values.forEach((v, i)=>{
      const cxs = m.l + band*i + band/2 + (si-0.5)*(bw+gap);
      const h = y(0)-y(v);
      const path = `M ${cxs-bw/2} ${y(0)} L ${cxs-bw/2} ${y(v)+4} Q ${cxs-bw/2} ${y(v)} ${cxs-bw/2+4} ${y(v)} L ${cxs+bw/2-4} ${y(v)} Q ${cxs+bw/2} ${y(v)} ${cxs+bw/2} ${y(v)+4} L ${cxs+bw/2} ${y(0)} Z`;
      el('path',{d:path,fill:'var('+(s.var||'b1')+')',opacity:0.92},svg);
      const tx=el('text',{x:cxs,y:y(v)-6,'text-anchor':'middle','font-size':11.5,fill:'var(--ink2)'},svg);
      tx.textContent = (v/10000).toFixed(0)+'万';
    });
  });
  cats.forEach((lab,i)=>{
    const tx=el('text',{x:m.l+band*i+band/2,y:H-14,'text-anchor':'middle','font-size':12,fill:'var(--ink2)'},svg);
    tx.textContent=lab;
  });
}

function showTip(ev, html){
  tip.innerHTML = html; tip.style.opacity=1;
  const w=tip.offsetWidth;
  tip.style.left=Math.min(ev.clientX+12, window.innerWidth-w-8)+'px';
  tip.style.top=(ev.clientY-10)+'px';
}
function hideTip(){ tip.style.opacity=0; }

/* ---------- 渲染 ---------- */
document.addEventListener('DOMContentLoaded', ()=>{
  // 1. 七月对比
  barGrouped('chart-july', {
    categories:['总消耗(万元)'],
    series:[
      {name:'自动化', var:'b1', values:[DATA.jul.automation.cost]},
      {name:'批量',   var:'b2', values:[DATA.jul.batch.cost]},
    ]
  });
  // 2. 周趋势
  lineChart('chart-weekly', [
    {name:'自动化', var:'b1', values:DATA.weekly.map(w=>w.auto), labels:DATA.weekly.map(w=>w.week)},
    {name:'批量',   var:'b2', values:DATA.weekly.map(w=>w.batch), labels:DATA.weekly.map(w=>w.week)},
  ], {height:300});
  lineChart('chart-share', [
    {name:'自动化占比', var:'b1', values:DATA.weekly.map(w=>w.share), labels:DATA.weekly.map(w=>w.week)},
  ], {height:220});
  // 3. 概率
  barCI('chart-pa', DATA.pa.map(d=>({...d, color:'blue'})), {colors:{blue:'--b1'}});
  barCI('chart-pb', DATA.pb.groups.map(g=>({label:g.label,n:g.n,k:g.k,p:g.p,lo:g.lo,hi:g.hi,color:g.color})),
        {colors:{blue:'--b1', gray:'--muted', red:'--bad'}});
  $('zval').textContent = DATA.pb.z.toFixed(2);
  $('pval').textContent = DATA.pb.p < 0.001 ? '<0.001' : DATA.pb.p.toFixed(4);
  $('orval').textContent = DATA.pb.or === Infinity ? '∞' : DATA.pb.or.toFixed(0);
  // 4. 用户表
  renderTable(DATA.users);
});

let sortKey='jul', sortDir=-1;
function renderTable(users){
  const rows = users.slice().sort((a,b)=> (a[sortKey]-b[sortKey])*sortDir);
  const ths = [['name','用户名','l'],['jun','6月总',''],['jul','7月总',''],['julAuto','7月自动化',''],['share','自动化占比',''],['growth','增长',''],['junBatch','7月批量','']];
  const t = $('users');
  let h='<tr>'+ths.map(([k,lab,cl])=>'<th class="'+cl+'" data-k="'+k+'">'+lab+(sortKey===k?(sortDir<0?' ▼':' ▲'):'')+'</th>').join('')+'</tr>';
  rows.forEach(r=>{
    const g = r.growth;
    const gCls = g===null?'mut':(g>0?'up':'down');
    const gTxt = g===null?'—':(g>0?'+':'')+g.toFixed(1)+'%';
    h+='<tr><td class="l">'+r.name+'</td><td>'+fmt(r.jun)+'</td><td>'+fmt(r.jul)+'</td><td>'+fmt(r.julAuto)+'</td><td>'+(r.share*100).toFixed(1)+'%</td><td class="'+gCls+'">'+gTxt+'</td><td>'+fmt(r.julBatch)+'</td></tr>';
  });
  t.innerHTML=h;
  t.querySelectorAll('th').forEach(th=> th.onclick = ()=>{
    const k=th.dataset.k;
    if(sortKey===k) sortDir*=-1; else {sortKey=k; sortDir=-1;}
    renderTable(users);
  });
}
$('search').addEventListener('input', (e)=>{
  const q=e.target.value.trim();
  renderTable(DATA.users.filter(u=>!q || u.name.includes(q)));
});

$('themeBtn').onclick = ()=>{
  const root=document.documentElement;
  root.dataset.theme = root.dataset.theme==='dark' ? 'light' : 'dark';
};
</script>
</body>
</html>
"""

# 注入数据
HTML = HTML.replace("__DATA__", DATA_JSON)

os.makedirs(os.path.dirname(OUT_HTML), exist_ok=True)
with open(OUT_HTML, "w", encoding="utf-8") as f:
    f.write(HTML)
print(f"报告已生成: {OUT_HTML}")
print(f"  - 7月: 自动化ROI={JUL['automation']['roi']:.1f}% / 批量ROI={JUL['batch']['roi']:.1f}%")
print(f"  - 周趋势: {len(WEEKLY)} 周")
print(f"  - 概率A: {len(PA)} 组  概率B z={PB['z']:.2f} p={PB['p']:.4f} OR={PB['or']:.1f}")
