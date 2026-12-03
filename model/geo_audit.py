# -*- coding: utf-8 -*-
"""标注点 → 模型里程 s 的几何审计。

    python model/geo_audit.py                          # 审计 data/points_2026-12-03.json
    python model/geo_audit.py data/xxx.json            # 审计指定文件

做三件事，任何一件不过就是标注有问题，别急着往模型里塞数据：

  ① 段长自洽：把每段的球面直线距离算出来，和标注工具给的 dist_m 比。
     差几米是正常的（标注工具走的可能是沿路而非直线），差几十米说明
     要么点位放错了，要么段的起止点对错了。

  ② 投影到 s：把每个点投到「以红绿灯为原点、沿路累加弧长」的一维坐标上。
     这是模型唯一认的坐标系。关键点（红绿灯 / 分流点 / 闸门 / 合流点 /
     队尾斑马线）投出来的 s 必须和 traffic_model.py 里的常量对得上 ——
     对不上说明经纬度和模型不是一回事，后面所有反解都会偏。

  ③ 报矛盾：同一个物理量如果既能从口述读数、又能从点位算出来，
     两个值不一致就必须显式列出来。差多少、会不会影响结论，
     都要说清楚，不能挑一个顺手的用。

为什么值得单独做一个脚本
------------------------
模型里 -404 / +80 / +123 / +166 这四个数一旦错了，后面每一个 λ_peak
都是错的，而且错得很「合理」—— 不会报错，只是慢偏移。所以每次标注
更新都要重新审计一遍，而不是相信上次的结果。
"""
from __future__ import annotations

import json
import math
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT = ROOT / "data" / "points_2026-12-03.json"

R_EARTH = 6371008.8

# 模型常量：审计时拿它们当「应然值」
S_LIGHT = 0.0
S_TAIL = -404.0
S_SPLIT = 80.0
S_GATE = 123.0
S_MERGE = 166.0


def hav(a, b) -> float:
    """两点球面大圆距离（米）。a/b = [lat, lon]。"""
    la1, lo1 = math.radians(a[0]), math.radians(a[1])
    la2, lo2 = math.radians(b[0]), math.radians(b[1])
    h = (math.sin((la2 - la1) / 2) ** 2
         + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2)
    return 2 * R_EARTH * math.asin(math.sqrt(h))


def project_corridor(points: list[dict], light_ll: list[float]) -> dict[int, float]:
    """把点投到「走廊折线」上，返回一维里程 s（红绿灯 = 0，向北为正）。

    为什么不直接沿 1→2→…→8 累加弧长
    ---------------------------------
    标注顺序不是路的走向。检出来的两个横向跳变：

        1→2   3m    两条直行道并排，横向偏 3m
        7→8  17m    两个闸门并排，**纬度只差 1.4m、经度差 16.6m**

    把 7→8 这 17m 当成「往北又走了 17m」，侧道闸门就会被算成 +138.8，
    而它其实和主道闸门在同一断面上（+122）。这一错会让「距闸门 XXX 米」
    的换算偏 17m —— 比一天的队列波动还大。

    所以只取真正沿路推进的点当折线顶点，横向并排的点靠垂足命中：

        3 南侧路口 → 4 公交站 → 5 队尾 → L 红绿灯 → 6 侧道队尾 → 7 闸门

    其余点（1/2 在西侧、8 在东侧）投到最近垂足，s 落在同断面上，正确。
    """

    def foot(seg_a, seg_b, pt):
        """点 pt 到线段 seg_a-seg_b 的垂足：返回 (t 参数, 垂足经纬度, 垂距)。"""
        kx = math.cos(math.radians((seg_a[0] + seg_b[0]) / 2)) * math.pi / 180 * R_EARTH
        ky = math.pi / 180 * R_EARTH
        bx, by = (seg_b[1] - seg_a[1]) * kx, (seg_b[0] - seg_a[0]) * ky
        px, py = (pt[1] - seg_a[1]) * kx, (pt[0] - seg_a[0]) * ky
        den = bx * bx + by * by
        t = 0.0 if den == 0 else max(0.0, min(1.0, (px * bx + py * by) / den))
        foot_ll = [seg_a[0] + t * (seg_b[0] - seg_a[0]),
                   seg_a[1] + t * (seg_b[1] - seg_a[1])]
        return t, foot_ll, hav(foot_ll, pt)

    # ---- 走廊折线顶点：按 name 关键词找，找不到就不放进链 ----
    def pick(*keys):
        for i, p in sorted(P_ALL.items()):
            if any(k in p["name"] for k in keys):
                return i
        return None

    P_ALL = {p["i"]: p for p in points}
    v3 = pick("南侧左转")
    v4 = pick("公交站点", "公交站")
    v5 = pick("队尾排队点")
    v6 = pick("侧车道队尾")
    v7 = pick("主车道闸门")

    verts: list[tuple[float, float] | None] = []
    for i in (v3, v4, v5):
        if i is not None:
            verts.append(tuple(P_ALL[i]["gcj"]))
    verts.append(tuple(light_ll))
    for i in (v6, v7):
        if i is not None:
            verts.append(tuple(P_ALL[i]["gcj"]))

    # 沿折线累加弧长
    cum = [0.0]
    for a, b in zip(verts, verts[1:]):
        cum.append(cum[-1] + hav(a, b))

    # 红绿灯那个顶点在 verts 里的弧长位置
    arc_light = None
    for k, v in enumerate(verts):
        if hav(v, light_ll) < 1e-6:
            arc_light = cum[k]
            break
    if arc_light is None:
        arc_light = 0.0

    # 每个点找最近垂足
    out = {}
    for i, p in P_ALL.items():
        best = (float("inf"), 0.0)
        for k in range(len(verts) - 1):
            t, _, d = foot(verts[k], verts[k + 1], p["gcj"])
            if d < best[0]:
                arc = cum[k] + t * (cum[k + 1] - cum[k])
                best = (d, arc)
        out[i] = best[1] - arc_light
    return out


def main(argv: list[str]) -> None:
    path = pathlib.Path(argv[0]) if argv else DEFAULT
    if not path.is_absolute():
        path = ROOT / path
    d = json.loads(path.read_text(encoding="utf-8"))
    P = {p["i"]: p for p in d["points"]}

    # 红绿灯：优先用文件里点位的名字找，找不到就用模型常量对应的坐标
    light = None
    for p in d["points"]:
        if "红绿灯" in p["name"]:
            light = p["gcj"]
            break
    if light is None:
        light = [31.884550, 117.171462]
        print("  （文件里没有名为「红绿灯」的点，用内置坐标 " + str(light) + "）")

    print("=" * 78)
    print(f"几何审计：{path.relative_to(ROOT)}   共 {len(P)} 点")
    print("=" * 78)

    # ---------- ① 段长自洽 ----------
    print("\n① 段长：标注工具给的 dist_m  vs  球面独立复算")
    print(f"   {'段':<8}{'名称':<26}{'标注':>8}{'复算':>9}{'差':>8}  判定")
    print("   " + "-" * 70)
    worst = 0.0
    for s in d.get("segments") or []:
        a, b, v = s["from"], s["to"], s["dist_m"]
        got = hav(P[a]["gcj"], P[b]["gcj"])
        diff = got - v
        worst = max(worst, abs(diff))
        # 3m 或 0.5% 以内就算正常（直线 vs 沿路会有一点差）
        ok = abs(diff) <= max(3.0, v * 0.005)
        print(f"   {a}→{b:<6}{P[a]['name'][:22]:<26}{v:>8.0f}{got:>9.1f}{diff:>+8.1f}  "
              f"{'✓' if ok else '⚠ 偏差过大'}")
    print(f"\n   最大偏差 {worst:.1f} m —— "
          + ("标注自洽，可以直接用。" if worst <= 10 else "有段对不上，先别用。"))

    # ---------- ② 投影到 s ----------
    s_of = project_corridor(d["points"], light)
    print("\n② 投影到模型里程 s（红绿灯 = 0，向北为正）")
    print(f"   {'点':<4}{'名称':<26}{'s (m)':>10}  备注")
    print("   " + "-" * 70)
    for i in sorted(P):
        print(f"   {i:<4}{P[i]['name'][:22]:<26}{s_of[i]:>+10.1f}  "
              f"{(P[i].get('note') or '').strip()[:28]}")

    # ---------- ③ 与模型常量对账 ----------
    #
    # 这里只对「结构点」—— 位置固定的断面（红绿灯 / 分流点 / 闸门 / 合流点）。
    # 「队尾」不能进这张表：队尾每天在动，它是一个**观测值**，不是几何常量。
    # 早先版本用「队尾」二字去匹配，结果把今天的 -254.8 拿去和 -404 比，
    # 报出 149m「偏差」—— 那是两回事，不是标注错了。
    print("\n③ 与 traffic_model.py 的常量对账（只比结构点，队尾是观测量不参与）")
    checks = [
        ("分流点",    S_SPLIT, ["分流"]),
        ("闸门",      S_GATE,  ["闸门"]),
        ("2并1 合流", S_MERGE, ["结合", "合流", "并1", "并 1"]),
    ]
    print(f"   {'断面':<12}{'模型常量':>10}{'点位算得':>10}{'差':>8}  依据")
    print("   " + "-" * 66)
    worst_s = 0.0
    for name, const, keys in checks:
        cand = [i for i in P if any(k in P[i]["name"] for k in keys)]
        if not cand:
            print(f"   {name:<12}{const:>10.0f}{'—':>10}{'—':>8}  本文件无对应点")
            continue
        i = cand[0]
        got = s_of[i]
        diff = got - const
        worst_s = max(worst_s, abs(diff))
        print(f"   {name:<12}{const:>10.0f}{got:>+10.1f}{diff:>+8.1f}  点{i} {P[i]['name'][:16]}")
    print(f"\n   最大偏差 {worst_s:.1f} m —— "
          + ("模型常量站得住，几何标定可以继续用。"
             if worst_s <= 3 else "常量需要复核，别急着往下算。"))
    print(f"   （-404 队尾斑马线是 12-02 的历史低点，属于观测不是常量，已单独存在"
          f" data/points.json）")

    # ---------- ④ 队尾与侧道：今天的两个实测量 ----------
    print("\n④ 今天的两个实测量（直接用点位算，不用口述读数）")
    tail = [i for i in P if "队尾排队点" in P[i]["name"]]
    side = [i for i in P if "侧车道队尾" in P[i]["name"]]
    gate = [i for i in P if "主车道闸门" in P[i]["name"]]
    if tail and gate:
        st, sg = s_of[tail[0]], s_of[gate[0]]
        print(f"   队尾 s = {st:+.1f}   闸门 s = {sg:+.1f}")
        print(f"   → 队尾到闸门 {sg - st:.1f} m ；队尾到红绿灯 {abs(st):.1f} m")
    if side:
        ss = s_of[side[0]]
        print(f"   侧道队尾 s = {ss:+.1f}  →  侧道占用 {S_MERGE - ss:.1f} m "
              f"= {(S_MERGE - ss) / 7.0:.1f} 辆（PARK=7m）")

    print("\n   PARK=7m 时三种侧道口径的车数：")
    print(f"     满到红绿灯 (s=0)     {(S_MERGE - 0) / 7:.1f} 辆")
    print(f"     只到分流点 (s=+80)   {(S_MERGE - S_SPLIT) / 7:.1f} 辆")
    if side:
        ss = s_of[side[0]]
        print(f"     今天实测 (s={ss:+.0f})     {(S_MERGE - ss) / 7:.1f} 辆")


if __name__ == "__main__":
    main(sys.argv[1:])