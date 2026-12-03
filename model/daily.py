# -*- coding: utf-8 -*-
"""每日观测 → 逐日反解需求峰值 → 汇总统计。

    python model/daily.py                 # 读 data/daily.json，打印每日反解结果
    python model/daily.py --export        # 额外写 site/daily.json 给看板
    python model/daily.py --add 07:48 430 # 追加今天的一行（写入 data/daily.json）

为什么每天单独反解：
    模型里唯一可反解的自由度是需求峰值 λ_peak。
    每天的时间+距离是两条独立观测，各自反解出一个 λ_peak，
    它们的**分布**才说明需求稳不稳；把多天硬拼成一条曲线是错的
    （不同天之间需求本来就不同）。
"""
from __future__ import annotations

import json
import pathlib
import statistics
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent))

from traffic_model import PARK, Params, at, cars_per_hour_over, fit_lambda_peak, hm, simulate, smooth

ROOT = pathlib.Path(__file__).parent.parent
DAILY = ROOT / "data" / "daily.json"
BAR = "=" * 88


def hhmm_to_float(s: str) -> float:
    """'07:46' → 7.7667"""
    h, m = s.strip().split(":")
    return int(h) + int(m) / 60


def load() -> list[dict]:
    data = json.loads(DAILY.read_text(encoding="utf-8"))
    obs = sorted(data["obs"], key=lambda o: o["date"])
    for o in obs:
        o["t"] = hhmm_to_float(o["time"])
    return obs


def solve(obs: dict, base: Params) -> dict:
    """对单日观测反解 λ_peak，并给出该天的全部派生量。"""
    lp = fit_lambda_peak(base, target=obs["dist"], t_target=obs["t"])
    p = Params(**{**base.__dict__, "lam_peak": lp})
    sm = smooth(simulate(p))
    peak = max(sm, key=lambda r: r[1])
    # 观测的「距红绿灯 XXX 米」量的永远是**主道那一列** —— 灯南 404m 只有一列
    # （另一条道留空，正因为空才有车想挤进去）。所以车数 = dist / PARK，
    # 不是 dist×2/PARK。旧版那个 ×2 是「两条队一样长」假设的残留：
    # 404m 会报 115 辆，而图上画的、模型里算的都是 58 辆。
    cars = obs["dist"] / PARK
    # 观测所在的曲线段：决定这次反解是否可信
    d = (p.lam(obs["t"] + 1 / 60) - p.lam(obs["t"] - 1 / 60)) * 30
    if abs(d) < 50:
        seg, trust = "平台", "高"
    elif d > 0:
        seg, trust = "上升段", "低"
    else:
        seg, trust = "回落段", "中"
    return {
        **obs,
        "lam_peak": lp,
        "light_cap": p.light_cap(lp),
        "peak_m": peak[1],
        "peak_t": hm(peak[0]),
        "over_mu": lp - p.mu_merge,
        "cars": cars,
        "wait_min": cars_per_hour_over(cars, p.mu_merge),
        "seg": seg, "trust": trust,
    }


def main(argv: list[str]) -> None:
    if "--add" in argv:
        i = argv.index("--add")
        try:
            tm, dist = argv[i + 1], float(argv[i + 2])
        except (IndexError, ValueError):
            print("  用法: python model/daily.py --add 07:48 430")
            return
        note = argv[i + 3] if len(argv) > i + 3 else ""
        data = json.loads(DAILY.read_text(encoding="utf-8"))
        import datetime
        data["obs"].append({
            "date": datetime.date.today().isoformat(),
            "time": tm, "dist": dist, "note": note,
        })
        DAILY.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                         encoding="utf-8", newline="\n")
        print(f"  → 已追加 {tm} / {dist:.0f}m 到 data/daily.json（共 {len(data['obs'])} 条）")

    obs = load()
    base = Params()
    rows = [solve(o, base) for o in obs]

    print(BAR)
    print("逐日反解：每天一条观测，各自反解一个需求峰值")
    print(BAR)
    print(f"  {'日期':<12}{'时刻':>7}{'距离':>7}{'λ_peak':>8}{'超 μ':>7}{'峰值':>7}{'等待':>6}  段/可信度")
    print("  " + "-" * 70)
    for r in rows:
        print(f"  {r['date']:<12}{r['time']:>7}{r['dist']:>6.0f}m"
              f"{r['lam_peak']:>8.0f}{r['over_mu']:>+7.0f}"
              f"{r['peak_m']:>6.0f}m{r['wait_min']:>5.1f}m  {r['seg']}/{r['trust']}")

    print("""
  为什么标注「段/可信度」：反解的稳定性取决于观测落在需求曲线哪一段。
    平台期（λ 恒定 = μ）  → 队列长度几乎冻结，反解最稳，可信度高
    上升段（λ 在爬坡）    → 同一距离可能对应很宽的 λ 范围，可信度低
    回落段                → 介于两者之间
  所以「每天固定时刻」比「每天随机时刻」更有价值 —— 固定时刻才可比。""")

    # 一致性自检：λ_peak 是需求峰值，理论上应与观测时刻无关
    odd = [r for r in rows if not (1500 <= r["lam_peak"] <= 2600)]
    if odd:
        print(f"""
  ⚠ {len(odd)} 条观测反解出的 λ_peak 明显偏离 1500~2600：
""" + "\n".join(f"      {r['date']} {r['time']} {r['dist']:.0f}m → {r['lam_peak']:.0f}"
                for r in odd) + """
  这不是需求变了，更可能是：
    · 那个时刻队列还没堆到观测距离（或已经散掉）→ 模型与观测矛盾
    · 量的不是同一条队（比如排的是另一个方向）
    · 2 并 1 的实际能力 μ 变了（人力/管控方式改了）
  优先怀疑第三条：μ 是唯一靠估的参数，也是模型最脆的地方。""")

    if len(rows) >= 2:
        lams = [r["lam_peak"] for r in rows]
        dists = [r["dist"] for r in rows]
        print(f"""
  λ_peak  n={len(lams)}  均值 {statistics.mean(lams):.0f}  标准差 {statistics.stdev(lams):.0f}  范围 {min(lams):.0f}~{max(lams):.0f}
  距离    n={len(dists)}  均值 {statistics.mean(dists):.0f}m  标准差 {statistics.stdev(dists):.0f}  范围 {min(dists):.0f}~{max(dists):.0f}m""")
        print(f"""
  解读：λ_peak 的标准差就是「每天需求波动」的度量。
    < 5%  → 需求稳定，固定配时/固定人力够用
    > 15% → 波动大，说明有外部变量（天气、周几、开学季）在动需求""")
    else:
        print("""
  只有 1 条观测，还看不出波动。再积累几天，「距 404m 有多远」才有意义：
  单天只能反解需求峰值，多天才能分出「需求在变」还是「能力在变」。""")

    if "--export" in argv:
        out = [{k: v for k, v in r.items() if k != "t"} for r in rows]
        for o in out:
            o["lam_peak"] = round(o["lam_peak"], 0)
            o["light_cap"] = round(o["light_cap"], 0)
            o["peak_m"] = round(o["peak_m"], 0)
            o["over_mu"] = round(o["over_mu"], 0)
            o["cars"] = round(o["cars"], 0)
            o["wait_min"] = round(o["wait_min"], 1)
        dst = ROOT / "site" / "daily.json"
        dst.write_text(json.dumps({"obs": out}, ensure_ascii=False, indent=1),
                       encoding="utf-8", newline="\n")
        print(f"\n  → 已导出 {dst.relative_to(ROOT)}")


if __name__ == "__main__":
    main(sys.argv[1:])