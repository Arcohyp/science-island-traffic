# -*- coding: utf-8 -*-
"""跑一遍模型，打印报告，并导出 site/data.json 供网页看板使用。

    python model/report.py              # 打印 + 导出
    python model/report.py --no-export  # 只打印
"""
from __future__ import annotations

import json
import math
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent))

import geo
from lane_change import Island, fair_share, quota_phi
from traffic_model import (N_LINK, N_SIDE, N_VIS, PARK, S_GATE, S_MERGE,
                           S_SPLIT, S_TAIL, Params, at, cars_per_hour_over,
                           fit_lambda_peak, hm, simulate, smooth)

ROOT = pathlib.Path(__file__).parent.parent
BAR = "=" * 88
T_REF = 7 + 46 / 60


def export_track(s_from: float, s_to: float, side: bool = False,
                 step: float = 5.0) -> list[list]:
    """采样车道中心线，返回 [[E, N, s], ...]。

    坐标是局部 ENU（米），不是经纬度 —— 网页画的是俯视图，
    平面内直接用米当单位最省事，也避免前端再做投影。
    """
    lane = geo.side_lane if side else geo.main_lane
    n = max(2, int(abs(s_to - s_from) / step) + 1)
    out = []
    for i in range(n):
        s = s_from + (s_to - s_from) * i / (n - 1)
        e, nn = lane(s)
        out.append([round(e, 2), round(nn, 2), round(s, 1)])
    return out


def export_side_offset(off: float = 7.0, step: float = 5.0) -> list[list]:
    """主车道向右侧偏移 off 米 —— 画双车道走廊的另一条边。"""
    n = int((S_MERGE - 0) / step) + 1
    out = []
    for i in range(n):
        s = 0 + S_MERGE * i / (n - 1)
        e, nn = geo.main_lane(s)
        de, dn = geo.lance_normal(s)
        out.append([round(e + de * off, 2), round(nn + dn * off, 2), round(s, 1)])
    return out


def export_layout() -> dict:
    """把主轴旋转到竖直，算出网页 SVG 的 viewBox 尺寸。

    为什么要旋转：真实道路在 ENU 里是倾斜 30° 的（队尾在东南、合流在西北），
    斜着画会浪费大片画布，标注也没法水平排。旋到竖直后，
    「南在上游、北在下游」这个直觉方向反而更直观 —— 车是从下往上开的。

    返回的坐标仍是米，前端按 1:1 映射到 px，不做二次缩放。
    """
    pts = []
    for i in range(0, 241):
        s = S_TAIL + (S_MERGE - S_TAIL) * i / 240
        pts.append(geo.main_lane(s))
    for i in range(0, 61):
        s = S_SPLIT + (S_MERGE - S_SPLIT) * i / 60
        pts.append(geo.side_lane(s))
    for i in range(0, 61):
        s = 0 + S_MERGE * i / 60
        e, nn = geo.main_lane(s)
        de, dn = geo.lance_normal(s)
        pts.append((e + de * 7.0, nn + dn * 7.0))

    (e0, n0), (e1, n1) = geo.main_lane(S_TAIL), geo.main_lane(S_MERGE)
    de_, dn_ = e1 - e0, n1 - n0
    L = math.hypot(de_, dn_) or 1.0
    # 主轴的竖直单位向量（指向上游 = 队尾方向）
    ue, un = -de_ / L, -dn_ / L

    proj = [(e * ue + nn * un, -e * un + nn * ue) for e, nn in pts]
    vs = [a for a, _ in proj]
    us = [b for _, b in proj]
    vmin, vmax = min(vs), max(vs)
    umin, umax = min(us), max(us)

    # 旋转角（度）：把主轴从 ENU 转到竖直需要转多少
    rot = -math.degrees(math.atan2(ue, un))

    return {
        "rot_deg": round(rot, 2),
        "u_axis": [round(ue, 5), round(un, 5)],
        "extent": {"v": [round(vmin, 1), round(vmax, 1)],
                   "u": [round(umin, 1), round(umax, 1)],
                   "w": round(umax - umin, 1), "h": round(vmax - vmin, 1)},
    }


def map_export() -> dict:
    """导出真实经纬度折线，供网页叠加到腾讯地图底图上。

    和 export_track 的区别：那边给的是局部 ENU（米，画俯视图），
    这边给的是 GCJ-02（度，喂地图 SDK）。同一套几何，两种单位。
    步长放宽到 6~8m —— 460px 高的地图上，6m 只有一个像素。
    """
    def line(s_from: float, s_to: float, step: float,
             side: bool = False, off: float = 0.0) -> list[list]:
        lane = geo.side_lane if side else geo.main_lane
        n = max(2, int(abs(s_to - s_from) / step) + 1)
        pts = []
        for i in range(n):
            s = s_from + (s_to - s_from) * i / (n - 1)
            e, nn = lane(s)
            if off:
                de, dn = geo.lance_normal(s)
                e, nn = e + de * off, nn + dn * off
            lat, lon = geo.to_gcj(e, nn)
            pts.append([round(lat, 6), round(lon, 6), round(s, 1)])
        return pts

    nodes = []
    for s, kid, label in ((S_TAIL, "tail", "排队末端 115 车"),
                          (0.0, "light", "红绿灯 1978"),
                          (S_SPLIT, "split", "分流点 +80"),
                          (S_GATE, "gate", "闸门 +123"),
                          (S_MERGE, "merge", "2 并 1 · 1650 ★")):
        e, nn = geo.main_lane(s)
        lat, lon = geo.to_gcj(e, nn)
        nodes.append({"id": kid, "label": label,
                      "lat": round(lat, 6), "lon": round(lon, 6)})

    mid_s = (S_TAIL + S_MERGE) / 2
    e0, n0 = geo.main_lane(mid_s)
    clat, clon = geo.to_gcj(e0, n0)
    return {
        "center": [round(clat, 6), round(clon, 6)],
        "main": line(S_TAIL, S_MERGE, 8.0),
        "offset": line(0.0, S_MERGE, 8.0, off=7.0),
        "side": line(S_SPLIT, S_MERGE, 6.0, side=True),
        "nodes": nodes,
    }


def lane_change_export() -> dict:
    """跑换道博弈，抽出网页要用的三组结论。

    只跑必要的几组 φ / cut_rate，控制在 10 秒量级 ——
    这函数在每次 rebuild 时都会执行，不能拖太久。
    """
    mu_half = fair_share()

    # ① 收益时间剖面：每 60s 一桶，看「省多少秒」怎么随进入时刻衰减
    r = Island(phi=0.45, guard=True).run(40)
    prof = []
    for t, am, as_, nm, ns in r.buckets[:10]:
        if am != am or as_ != as_:
            continue
        prof.append({"t": round(t), "main": round(am, 1),
                     "side": round(as_, 1), "gain": round(am - as_, 1)})
    side_fill = round(r.side_fill) if r.side_fill else None

    # ② 稳态：φ 想并多少，实际并成多少（锁死 50%）
    steady = []
    for phi in (0.1, 0.3, 0.45, 0.7, 1.0):
        rr = Island(phi=phi, guard=True).run(40)
        steady.append({"phi_want": phi, "phi_real": round(rr.phi, 2),
                       "t_main": round(rr.t_main, 1), "t_side": round(rr.t_side, 1),
                       "gain": round(rr.gain, 1), "q_up": rr.q_up})

    # ③ 插队：唯一有负外部性的行为
    cut = []
    b0 = None
    for cr in (0.0, 0.05, 0.10, 0.20):
        rr = Island(phi=0.45, cut_rate=cr, guard=True).run(40)
        if b0 is None:
            b0 = (rr.mu_eff, rr.q_up)
        cut.append({"rate": cr, "mu": round(rr.mu_eff),
                    "mu_pct": round((rr.mu_eff / b0[0] - 1) * 100, 1),
                    "q_up": rr.q_up, "q_delta": rr.q_up - b0[1]})

    return {
        "mu_half": mu_half,
        "side_fill": side_fill,
        "profile": prof,
        "steady": steady,
        "cut": cut,
        "max_gain": max((b["gain"] for b in prof[:4]), default=0),
    }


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
            # link = 灯北 166m 双车道里压着几格（47 格满）。路面看不见的那部分积压，
            # 全靠这一条才讲得清 —— 放大图按它摆灯北走廊里的车。
            "series": {"xs_min": xs, "queue": qs, "lambda": ls,
                       "link": [round(at(sm, p.t0 + x / 60)[2]) for x in xs],
                       "curves": curves},
            "cases": rows,
            "wait": [{"L": L, "n": round(L * 2 / PARK),
                      "min": round(cars_per_hour_over(L * 2 / PARK, p.mu_merge), 1)}
                     for L in (200, 300, 404, 500, 600)],
            # 真实平面几何（局部 ENU 米）。网页用它画俯视图，不再用手绘示意。
            "track": {
                "main": export_track(S_TAIL, S_MERGE),
                "offset": export_side_offset(7.0),
                "side": export_track(S_SPLIT, S_MERGE, side=True, step=4.0),
            },
            "layout": export_layout(),
            # 同一套几何的 GCJ-02 版本，供地图 SDK 使用（可选增强，无 key 时前端整块隐藏）
            "geo": map_export(),
            "lane_change": lane_change_export(),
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