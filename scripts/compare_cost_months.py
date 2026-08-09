#!/usr/bin/env python3
"""按月对比自动化/批量消耗，个人维度分析「使用自动化是否带来消耗增长」。

- 读取 data/raw/cost/2026-06 与 data/raw/cost/2026-07（默认，可 --months 指定）
- 汇总每个用户每月的总消耗 / 自动化消耗 / 批量消耗
- 输出 data/processed/user_cost_comparison.csv（每人一行，含增长率、自动化占比）
- 打印分组对比：7 月是否使用自动化 -> 消耗增长率差异
"""

import csv
import json
import os
import sys

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
USERS_CSV = os.path.join(BASE_DIR, "data", "raw", "users.csv")
COST_ROOT = os.path.join(BASE_DIR, "data", "raw", "cost")
OUT_CSV = os.path.join(BASE_DIR, "data", "processed", "user_cost_comparison.csv")


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def load_month(month: str) -> dict[str, dict[str, float]]:
    """返回 {userid: {"cost_total": x, "auto": x, "batch": x}}"""
    base = os.path.join(COST_ROOT, month)
    result = {}
    for type_name in ("automation", "batch"):
        d = os.path.join(base, type_name)
        if not os.path.isdir(d):
            continue
        for fn in os.listdir(d):
            if not fn.endswith(".json"):
                continue
            uid = fn[:-5]
            with open(os.path.join(d, fn), encoding="utf-8") as f:
                data = json.load(f)
            cost = num(data.get("costTotal"))
            row = result.setdefault(uid, {"cost_total": 0.0, "auto": 0.0, "batch": 0.0})
            row["cost_total"] += cost
            row["auto" if type_name == "automation" else "batch"] = cost
    return result


def main() -> int:
    months = ["2026-06", "2026-07"]
    if "--months" in sys.argv:
        i = sys.argv.index("--months")
        months = sys.argv[i + 1].split(",")

    jun = load_month(months[0])
    jul = load_month(months[1])
    print(f"6月数据: {len(jun)} 人, 7月数据: {len(jul)} 人")

    # 用户名映射
    names = {}
    with open(USERS_CSV, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            names[r["userid"]] = r["username"]

    all_ids = set(jun) | set(jul)
    rows = []
    for uid in sorted(all_ids):
        j6, j7 = jun.get(uid, {"cost_total": 0, "auto": 0, "batch": 0}), \
                 jul.get(uid, {"cost_total": 0, "auto": 0, "batch": 0})
        prev, cur = j6["cost_total"], j7["cost_total"]
        growth = (cur - prev) / prev if prev else (float("nan") if cur else 0.0)
        rows.append({
            "userid": uid,
            "username": names.get(uid, ""),
            "jun_cost": round(prev, 2),
            "jun_auto": round(j6["auto"], 2),
            "jun_batch": round(j6["batch"], 2),
            "jul_cost": round(cur, 2),
            "jul_auto": round(j7["auto"], 2),
            "jul_batch": round(j7["batch"], 2),
            "growth_pct": round(growth * 100, 1) if growth == growth else None,
            "jul_auto_share": round(j7["auto"] / cur, 4) if cur else 0.0,
            "used_auto_jul": 1 if j7["auto"] > 0 else 0,
            "used_auto_jun": 1 if j6["auto"] > 0 else 0,
        })

    os.makedirs(os.path.dirname(OUT_CSV), exist_ok=True)
    with open(OUT_CSV, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print(f"已输出: {OUT_CSV}（{len(rows)} 人）\n")

    # ---- 分组分析 ----
    def stats(rs):
        costs = [r["growth_pct"] for r in rs if r["growth_pct"] is not None]
        ups = sum(1 for r in rs if r.get("growth_pct") and r["growth_pct"] > 0)
        if not costs:
            return "无数据"
        costs.sort()
        n = len(costs)
        med = costs[n // 2] if n % 2 else (costs[n // 2 - 1] + costs[n // 2]) / 2
        avg = sum(costs) / n
        return f"n={n}  平均增长率={avg:.1f}%  中位数={med:.1f}%  增长人数占比={ups/n*100:.0f}%"

    group_auto = [r for r in rows if r["used_auto_jul"]]
    group_noauto = [r for r in rows if not r["used_auto_jul"]]
    print(f"== 7月有自动化消耗的 {len(group_auto)} 人 ==")
    print("  6->7 消耗变化:", stats(group_auto))
    print(f"== 7月无自动化消耗的 {len(group_noauto)} 人 ==")
    print("  6->7 消耗变化:", stats(group_noauto))

    # 采用自动化的用户（6月无->7月有，或自动化占比提升）
    adopted = [r for r in rows if r["used_auto_jul"] and not r["used_auto_jun"]]
    print(f"\n== 6月没用自动化、7月新用的 {len(adopted)} 人 ==")
    print("  6->7 消耗变化:", stats(adopted))
    if adopted:
        print("  明细:")
        for r in adopted:
            print(f"    {r['username']:<6} 6月={r['jun_cost']:>12,.0f}  7月={r['jul_cost']:>12,.0f}  增长={r['growth_pct']}%  (7月自动化={r['jul_auto']:,.0f})")

    return 0


if __name__ == "__main__":
    sys.exit(main())
