# -*- coding: utf-8 -*-
"""跑一遍模型，打印报告，并导出 site/data.json 供网页看板使用。

    python model/report.py              # 打印 + 导出
    python model/report.py --no-export  # 只打印
"""
from __future__ import annotations

import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent))

from traffic_model import (N_LINK, N_SIDE, N_VIS, PARK, S_GATE, S_MERGE,
                           S_SPLIT, S_TAIL, Params, at, cars_per_hour_over,
                           fit_lambda_peak, hm, simulate, smooth)

ROOT = pathlib.Path(__file__).parent.parent
BAR = "=" * 88
T_REF = 7 + 46 / 60


def main(export: bool = True):
    base = Params()

    # ---- 反解 λ 峰：让 7:46 恰好等于 404m
    lp = fit_lambda_peak(base)
    p = Params(**{**base.__dict__, "lam_peak": lp})
    rec = simulate(p)
    sm = smooth(rec)
    lc = p.light_cap(lp)

    print(BAR)
    print("一、几何：602m 上只有两处约束")
    print(BAR)
    print(f"""  队尾(斑马线) {S_TAIL:+.0f} ──404m── 红绿灯 0 ──80m── 分流点 {S_SPLIT:+.0f}
       ──43m── 闸门 {S_GATE:+.0f}（不落杆，不参与容量链）──43m── 2并1 {S_MERGE:+.0f}

  停车密度 {PARK:.0f} m/车 × 2 车道  →  可见队列 {N_VIS:.0f} 辆
  红绿灯北侧 166m 双车道 = {N_LINK:.0f} 格（隐形缓冲）；侧车道 86m = {N_SIDE:.0f} 格""")

    print("\n" + BAR)
    print("二、容量链：一处刚好够，一处差一整截")
    print(BAR)
    print(f"""  断面              能力      相对峰值 {lp:.0f}      判定
  ------------------------------------------------------------------
  红绿灯             {lc:6.0f}      {lc - lp:+6.0f}          余量薄到近乎零
  2 并 1（人工交替）   {p.mu_merge:6.0f}      {p.mu_merge - lp:+6.0f}          ★ 真瓶颈
  闸门（+123，不落杆）  不限流      —                不参与容量链

  红绿灯名义 {p.sat * p.green_ratio:.0f}（2×1800×60%），扣 3% 无相位左转阻塞损失后 {lc:.0f}。
  2 并 1 亏 {lp - p.mu_merge:.0f} veh/h，是红绿灯余量的 {abs((lp - p.mu_merge) / (lc - lp)):.0f} 倍。
  结论：改红绿灯无效 —— 瓶颈在灯下游 166m，不在这盏灯。""")

    print("\n" + BAR)
    print("三、反解：7:46 站在 404m，倒推需求峰值")
    print(BAR)
    print(f"""  模型里唯一「反解」的参数是需求峰值 λ_peak：
  二分搜索使 7:46 的队列恰为 {p.q_target:.0f}m，得 λ_peak = {lp:.0f} veh/h。

  在这条需求曲线下，红绿灯能力 {lc:.0f}、需求 {lp:.0f}，灯每周期满负荷放车，
  而下游只吃 {p.mu_merge:.0f}，多出来的 {lp - p.mu_merge:.0f} veh/h 全部沉进队列。""")

    print("\n" + BAR)
    print("四、一天怎么堆起来、怎么散掉")
    print(BAR)
    marks = [7.0, 7.10, 7.20, 7.30, 7.40, T_REF, 7.9, 8.0, 8 + 5 / 60, 8.2, 8.3, 8.5]
    print("  时刻    " + " ".join(f"{hm(t):>6s}" for t in marks))
    print("  队列 m  " + " ".join(f"{at(sm, t)[1]:6.0f}" for t in marks))
    print("  链路格  " + " ".join(f"{at(sm, t)[2]:6.0f}" for t in marks))

    peak = max(sm, key=lambda r: r[1])
    t_full = next((t for t, _, n in rec if n >= N_LINK - 0.5), None)
    t_clear = next((t for t, v, _ in sm if t > peak[0] and v < 20), None)
    plateau = [t for t, v, _ in sm if abs(v - peak[1]) < 20]
    # 起爆点：链路灌满后队列首次越过 50m
    t_burst = next((t for t, v, _ in sm if t >= t_full and v >= 50), t_full)
    rise_min = round((T_REF - t_burst) * 60)

    print(f"""
  · {hm(p.t_on)} 需求跨过 {p.mu_merge:.0f}，但队列几乎不动（{at(sm, p.t_on)[1]:.0f}m）
    —— 积压全被 {N_LINK:.0f} 格短链路吸收，路面看不出来。
  · 链路灌满于 {hm(t_full)}（{hm(p.t_on)} 之后 {round((t_full - p.t_on) * 60)} min），
    此后队列才往南冲：{hm(t_burst)} 到 {hm(T_REF)} 这 {rise_min} 分钟里，
    从 {at(sm, t_burst)[1]:.0f}m 涨到 {at(sm, T_REF)[1]:.0f}m。
  · 7:46 之后进入平台期：需求快速回落到 {p.lam_on:.0f}（≈ 2 并 1 能力），
    队列钉在 {peak[1]:.0f}m 不动（{hm(plateau[0])} ~ {hm(plateau[-1]) if plateau else '--'}）——
    这就是「稳定堵在那」的物理含义。""")
    if t_clear:
        print(f"  · {hm(p.t_off)} 需求开始快速回落，{hm(t_clear)} 队列消散，路面恢复畅通。")

    print("\n" + BAR)
    print("五、你要等多久：只由前方车数决定")
    print(BAR)
    print(f"""  过灯和过挤压段是同一个瓶颈的两个视角，不能相加：
      {N_VIS:.0f} 车 ÷ {p.mu_merge:.0f} veh/h = {cars_per_hour_over(N_VIS, p.mu_merge):.1f} min""")
    print()
    print("  队尾位置  前方车数  通过 2 并 1 用时")
    print("  " + "-" * 42)
    for L in (200, 300, 404, 500, 600):
        n = L * 2 / PARK
        print(f"  {L:5.0f} m  {n:6.0f}  {cars_per_hour_over(n, p.mu_merge):8.1f} min")
    print(f"""
  队伍翻 3 倍（200→600m），等待只从 {cars_per_hour_over(200 * 2 / PARK, p.mu_merge):.1f} 涨到
  {cars_per_hour_over(600 * 2 / PARK, p.mu_merge):.1f} min。你体感的「堵了很久」主要来自平台期的
  静止等待，不来自队伍长度本身。""")

    # ---- 情景对比
    print("\n" + BAR)
    print("六、四种改法：谁的曲线能压平（需求曲线固定不变）")
    print(BAR)
    cases = [
        ("A 现状", p.mu_merge, N_LINK, "人工交替 2 并 1"),
        ("B 保安更频繁让行", 1400, N_LINK, "侧车道绝对优先，主道让出更多"),
        ("C 信号交替替代人工", 1800, N_LINK, "仍低于 λ_peak，只是慢一点烂"),
        ("D 打通 86m 岛式段", 2600, 999, "双车道直通门口，2 并 1 消失"),
    ]
    rows = []
    print(f"  {'情景':<20}{'7:46':>8}{'8:00':>8}{'峰值':>8}   说明")
    print("  " + "-" * 70)
    for lab, mu, cap, note in cases:
        pp = Params(**{**p.__dict__, "mu_merge": mu, "cap_link": cap})
        rr = smooth(simulate(pp))
        q1, q2 = at(rr, T_REF)[1], at(rr, 8.0)[1]
        pk = max(rr, key=lambda r: r[1])[1]
        print(f"  {lab:<20}{q1:7.0f}m{q2:7.0f}m{pk:7.0f}m   {note}")
        rows.append({"label": lab, "mu": mu, "q746": round(q1), "q800": round(q2), "peak": round(pk)})
    print(f"""
  D 的峰值是 {rows[3]['peak']:.0f}m —— 但注意它也不是 0：因为 7:46 前后需求仍高于
  红绿灯能力 {lc:.0f}，队列是在灯前排队，不是合并点造成的。
  换句话说：打通 2 并 1 把瓶颈从下游搬回了红绿灯，剩余队列长度 = 红绿灯欠账。""")

    # ---- 导出
    if export:
        xs, qs, ls = [], [], []
        t = p.t0
        while t < 9.5:
            xs.append(round((t - p.t0) * 60))
            qs.append(round(at(sm, t)[1]))
            ls.append(round(p.lam(t)))
            t += 2 / 60
        curves = {}
        for lab, mu, cap, _ in cases:
            pp = Params(**{**p.__dict__, "mu_merge": mu, "cap_link": cap})
            rr = smooth(simulate(pp))
            curves[lab[0]] = [round(at(rr, p.t0 + x / 60)[1]) for x in xs]

        out = {
            "meta": {
                "title": "科学岛南门早高峰排队模型",
                "crs": "GCJ-02",
                "generated": "2026-12-02",
                "lambda_peak": round(lp),
                "mu_merge": p.mu_merge,
                "light_cap": round(lc),
                "t_on": hm(p.t_on), "t_peak": hm(p.t_peak), "t_off": hm(p.t_off),
                "t0": p.t0,
            },
            "geometry": {
                "tail": S_TAIL, "light": 0, "split": S_SPLIT, "merge": S_MERGE,
                "gate": S_GATE, "park": PARK, "n_link": round(N_LINK),
                "n_side": round(N_SIDE), "n_vis": round(N_VIS),
            },
            "capacity": [
                {"name": "红绿灯", "cap": round(lc), "nominal": round(p.sat * p.green_ratio),
                 "note": "2 车道 × 60/100，扣 3% 左转损失"},
                {"name": "2 并 1", "cap": p.mu_merge, "note": "人工交替，真瓶颈"},
                {"name": "闸门", "cap": None, "note": "不落杆，不参与容量链"},
            ],
            "series": {"xs_min": xs, "queue": qs, "lambda": ls, "curves": curves},
            "cases": rows,
            "wait": [{"L": L, "n": round(L * 2 / PARK),
                      "min": round(cars_per_hour_over(L * 2 / PARK, p.mu_merge), 1)}
                     for L in (200, 300, 404, 500, 600)],
        }
        dst = ROOT / "site" / "data.json"
        # newline="\n" 必须显式指定：Windows 默认写 CRLF，会与 .gitattributes 的 LF 冲突，
        # 导致每次重建后 git 都显示工作区为脏（内容其实没变）。
        dst.write_text(json.dumps(out, ensure_ascii=False, indent=1),
                       encoding="utf-8", newline="\n")
        print(f"\n  → 已导出 {dst.relative_to(ROOT)}")

    print("\n" + BAR)
    print("七、结论")
    print(BAR)
    wait = cars_per_hour_over(N_VIS, p.mu_merge)
    print(f"""  1. 瓶颈是红绿灯北 166m 的「2 并 1」，不是红绿灯，也不是闸门。
  2. 「每天都 404m」证明队列每天归零 —— 404m 是当天某个时刻的快照，
     不是无限增长的一帧，所以不能外推「每小时长 0.7km」。
  3. 前 15~20 分钟感觉不到堵，因为 166m 短链路先吃掉 {N_LINK:.0f} 辆积压。
  4. 7:46 之后队列钉在 {peak[1]:.0f}m 的平台上，因为需求回落到 ≈ 2 并 1 能力。
     「稳定」= λ ≈ μ 的平衡态，不是继续恶化。
  5. 每天损失 {N_VIS:.0f} 车 × {wait:.1f} min ≈ {N_VIS * wait / 60:.0f} 车·小时。
  6. 602m 里只有一处值得动：把 2 并 1 做到 ≥ {lp:.0f} veh/h。""")


if __name__ == "__main__":
    main(export="--no-export" not in sys.argv)