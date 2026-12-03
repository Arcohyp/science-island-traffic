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
import lane_change as lc
from traffic_model import (N_LINK, N_SIDE, N_VIS, PARK, S_GATE, S_MERGE,
                           S_SPLIT, S_TAIL, Params, amplifier, at,
                           best_f_left, cars_per_hour_over, fit_lambda_peak,
                           hm, left_bound, ridge, ridge_slope, side_stock,
                           simulate, smooth, sweep_f_left)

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


def _uv_frame() -> tuple:
    """俯视图的旋转基底 (ue, un)，和 export_layout 用的是同一个。

    前端的 rot(e,n) 返回 [u, v]：
        u = -e·un + n·ue    横向（东为正），映射到画布纵轴
        v =  e·ue + n·un    沿路（上游为正），只用于算 s，不参与定位
    这里必须和前端逐位一致，否则导出的坐标画到图上会偏。
    """
    e0, n0 = geo.main_lane(S_TAIL)
    e1, n1 = geo.main_lane(S_MERGE)
    L = math.hypot(e1 - e0, n1 - n0) or 1.0
    return -(e1 - e0) / L, -(n1 - n0) / L


def _project_s(lat: float, lon: float, step: float = 2.0) -> tuple[float, float]:
    """把一点投影到主道中心线上，返回 (里程 s, 横向偏离 m)。"""
    e, n = geo.to_enu(lat, lon)
    best = (1e18, 0.0)
    ss = [S_TAIL + (S_MERGE - S_TAIL) * i / int((S_MERGE - S_TAIL) / step)
          for i in range(int((S_MERGE - S_TAIL) / step) + 1)]
    for s0, s1 in zip(ss, ss[1:]):
        e0, n0 = geo.main_lane(s0)
        e1, n1 = geo.main_lane(s1)
        ax, ay = e1 - e0, n1 - n0
        L2 = ax * ax + ay * ay or 1.0
        t = max(0.0, min(1.0, ((e - e0) * ax + (n - n0) * ay) / L2))
        px, py = e0 + t * ax, n0 + t * ay
        d = math.hypot(e - px, n - py)
        if d < best[0]:
            best = (d, s0 + t * (s1 - s0))
    return best[1], best[0]


def left_approach_export(p: Params) -> dict:
    """左转进口道 —— 俯视图里唯一一股来自西侧的车流。

    为什么之前图上没有它
    --------------------
    不是漏了，是被画布裁掉了。用户 12-02 标注的点 2「左转点」在主道中心
    **西侧 22m**，而两张俯视图的横向范围只有 u ∈ [-4.5, 27.5]（主道西侧
    4.5m 之外就不画了）。所以它一直在画布外，从来没被渲染过。

    能画的只有 24m
    --------------
    点 2 到红绿灯这一段两端都有实测坐标，长度 24.0m，可以按真比例画。
    **再往西南延伸多远、几条道、排多长，一个都没测** —— 所以这里只导出
    这两个端点，前端实线画到此为止，断口留给读者看，不编几何。

    它为什么不在 404m 那条队里
    --------------------------
    左转车排在环湖大道上（用户原话「这里的车左转上岛，几乎没有右转的车，
    单车道」），过灯后才并进 166m 走廊。所以它不进「灯南一列」那条队，
    但它**要占 166m 走廊的空间**，也**要占左转相位的能力** —— 这两笔都算进
    容量链了，只是从来没画在图上。
    """
    pj = ROOT / "data" / "points.json"
    if not pj.exists():
        return {}
    pts = json.loads(pj.read_text(encoding="utf-8"))["points"]
    p2 = next((p for p in pts if p.get("i") == 2), None)
    if not p2:
        return {}

    ue, un = _uv_frame()
    to_uv = lambda e, n: (-e * un + n * ue, e * ue + n * un)

    lat, lon = p2["gcj"]
    e_a, n_a = geo.to_enu(lat, lon)
    u_a, v_a = to_uv(e_a, n_a)
    s_a, off_a = _project_s(lat, lon)

    # 汇入点取红绿灯处的**主道中心**，不另标一个点 —— 那里就是两股流交会的地方
    e_m, n_m = geo.main_lane(0.0)
    u_m, v_m = to_uv(e_m, n_m)

    span = math.hypot(e_a - e_m, n_a - n_m)
    bearing = (math.degrees(math.atan2(e_m - e_a, n_m - n_a)) + 360) % 360

    # ---- 这股流到底占多少（画在图上必须同时给数，否则箭头只是个装饰）----
    lam_left = p.lam_left(T_REF)
    cap_left = p.cap_left
    red = p.cycle - p.green_left
    # 红灯期攒下的左转车：这就是环湖大道上那条队的最小值，任何路口都有，不是拥堵
    hold_n = lam_left * red / 3600
    return {
        "known": {"s": round(s_a, 1), "u": round(u_a, 1), "off_m": round(off_a, 1)},
        "mouth": {"s": 0.0, "u": round(u_m, 1)},
        "span_m": round(span, 1),
        # 从汇入点看向进口的方位角，前端用它画「往这个方向还有，但没测」
        "bearing_deg": round((bearing + 180) % 360, 1),
        # 流量与份额：左转不是一个可以忽略的旁支，它拿走了合流口近五分之一
        "f_left": p.f_left,
        "lam_left": round(lam_left),
        "cap": round(cap_left),
        "util": round(lam_left / cap_left, 3),
        "share_merge": round(lam_left / p.mu_merge, 3),
        "hold_n": round(hold_n, 1),
        "hold_m": round(hold_n * PARK),
        "red_s": round(red),
        "src": "data/points.json 点2「左转点」",
        "note": p2.get("note", ""),
    }


def map_export(p: Params) -> dict:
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
    for s, kid, label in ((S_TAIL, "tail", f"排队末端 {N_VIS:.0f} 车"),
                          (0.0, "light", f"红绿灯 {p.cap_light:.0f}"),
                          (S_SPLIT, "split", "分流点 +80"),
                          (S_GATE, "gate", "闸门 +123"),
                          (S_MERGE, "merge", f"2 并 1 · {p.mu_merge:.0f} ★")):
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
    """换道这一节的数字，直接从 lane_change.analysis() 取。

    那一节现在是解析式的（长度比 → 份额 → 等待 → 彩票），不再跑微观仿真，
    所以这里几乎没有额外开销。
    """
    return lc.analysis()


def degeneracy_export(base: Params | None = None) -> dict:
    """导出「单点观测能说什么」那一节要的全部数据。

    为什么必须在后端算：前端没有仿真引擎，脊线上的每一个 λ 都是一次
    `fit_lambda_peak`（二分 40 轮 × 每次一整天的逐秒仿真）。把它搬到浏览器
    不现实，所以这里算完直接塞进 data.json。

    目标观测取 data/daily.json 里最新的一条 —— 每天记一条，这一节自动跟着走。
    """
    base = Params() if base is None else base
    daily = ROOT / "data" / "daily.json"
    obs = json.loads(daily.read_text(encoding="utf-8"))["obs"]
    last = max(obs, key=lambda o: o["date"])

    # 有 pts 就用坐标，没有就用口述 —— 和 daily/compare 保持同一条口径
    if last.get("pts"):
        import daily as _d
        target = _d.from_points(last["pts"])[0]
        src = "点位标注"
    else:
        target = float(last.get("dist_light", last["dist"]))
        src = "口述读数"
    t = hm_to_float(last["time"])

    pts = ridge(target, t, base, f_lo=0.14, f_hi=0.34, n=11)
    slope = ridge_slope(pts)
    t_show = [t]
    amp = amplifier(t_show, base, lams=[1600, 1700, 1800, 1900, 2000, 2100])
    amp[0]["ref"] = True                       # 前端以这一行为 0% 参照
    # 左转相位能力把脊线截断 —— 目前唯一一条真能压缩脊线的独立约束
    lcut = left_bound(pts, base)
    if pts:
        p_lo = Params(**{**base.__dict__, "f_left": pts[0]["f_left"],
                         "lam_peak": pts[0]["lam_peak"]})
        p_hi = Params(**{**base.__dict__, "f_left": pts[-1]["f_left"],
                         "lam_peak": pts[-1]["lam_peak"]})
        stock = {"low": side_stock(p_lo, t), "high": side_stock(p_hi, t)}
    else:
        stock = {}

    return {
        "target": round(target, 1), "t": last["time"], "date": last["date"],
        "src": src,
        "pts": pts, "slope": round(slope) if pts else None,
        "amp": amp,
        "lcut": lcut,
        "cap_left": round(base.cap_left),
        # 今天实测到的侧道车数。模型给不出这个数（n 与 λ 无关，见
        # traffic_model.side_stock 的注释），所以这里把「实测 vs 模型」
        # 并排放出来，让看板自己承认这一点，而不是假装能解释。
        "side_obs": last.get("side") if isinstance(last.get("side"), (int, float)) else None,
        "stock": stock,
    }


def hm_to_float(s: str) -> float:
    h, m = s.strip().split(":")
    return int(h) + int(m) / 60


def school_export(p: Params, t: float | None = None) -> dict:
    """岛上学制作息 —— 一个模型里没有、但确实在动的外生变量。

    为什么它不是「又一个可以调的旋钮」
    ----------------------------------
    用户说「岛上的学校上学放假确实会极大影响车流量」。这个判断是对的，
    而且模型现在会把它放大成另一件事：

        λ 只比 μ 高 1.0~1.1 倍 → 队列 ≈ (λ−μ)×时长
        → 需求动 1%，队列动 9%

    实测这段：λ=1812、μ=1650，d(q)/dλ ≈ 1.84 m per veh/h。
    也就是说 **需求少 18 veh/h（1%），7:43 的队尾就短 33 米**。

    这带来一个方法论上的后果，也是这里要讲清的重点：
    学校放假那天队列短了 150m，**不能读成「需求降了 8%」** ——
    它也可能只是 f_left 从 18% 升到 22%（分流变多），或者你到早了 3 分钟。
    所以学校作息必须作为**独立的观测变量**记下来（今天上学/放假/周末），
    而不是让它混进 λ 的反解里，冒充「需求真的变了」。

    为什么不直接建模
    ----------------
    因为一个学校有多少人开车、几点到，我一个数都没有。
    这样硬编一个「放假系数 0.8」出来，得到的只会是我编的系数在自我印证。
    所以这里只导出**敏感度**（模型确实算得出来的部分），
    把「哪天上学、哪天放假」留给观测表去记。

    t 参数是钟点（小时）；默认取最近一条观测的时刻。
    必须用**同一个时刻**做对比 —— 标定点是 7:46 的 404m，而最近观测是
    7:43 的 254.8m，两个数混着看会把「时间效应」误读成「需求变化」。
    """
    if t is None:
        dj = ROOT / "data" / "daily.json"
        last = json.loads(dj.read_text(encoding="utf-8"))["obs"][-1] if dj.exists() else None
        t = hm_to_float(last["time"]) if last else T_REF
    mu = p.mu_merge
    lam0 = p.lam_peak
    # 数值求导：在标定 λ 附近取 ±5% 的割线斜率
    def q_at(lam: float) -> float:
        pp = Params(**{**p.__dict__, "lam_peak": float(lam)})
        return at(smooth(simulate(pp)), t)[1]

    q0 = q_at(lam0)
    dq = (q_at(lam0 * 1.05) - q_at(lam0 * 0.95)) / (lam0 * 0.10)   # m per veh/h
    # 拐点：λ 刚好等于 μ 的地方。低于它，排队只是因为红灯，不再增长。
    floor_q = q_at(mu)

    curve = []
    for pct in (-20, -15, -10, -5, -2, 0, 2, 5, 10):
        lam = lam0 * (1 + pct / 100)
        q = q_at(lam)
        # 反解：这一档需求下，队尾会排到哪里（相对红绿灯）
        curve.append({"pct": pct, "lam": round(lam), "q": round(q),
                      "dq": round(q - q0)})

    return {
        "t": round(t, 3),
        "lam0": round(lam0), "mu": round(mu), "q0": round(q0),
        # 每 1% 需求变化，队尾动多少米 —— 这就是放大器的手感
        "sens_m_per_pct": round(dq * lam0 / 100, 1),
        "sens_m_per_veh": round(dq, 2),
        "over_pct": round((lam0 / mu - 1) * 100, 1),
        "floor_q": round(floor_q),
        "curve": curve,
        "note": "学校上学/放假属于需求侧外生波动，模型不预测，只给敏感度",
    }


def main(export: bool = True):
    base = Params()

    # ---- 反解 λ 峰：让 7:46 恰好等于 404m
    lp = fit_lambda_peak(base)
    p = Params(**{**base.__dict__, "lam_peak": lp})
    rec = simulate(p)
    sm = smooth(rec)

    nb_peak = p.lam_nb(T_REF)
    left_peak = p.lam_left(T_REF)
    who, whom = p.bottleneck()

    print(BAR)
    print("一、几何：570m 上只有两处约束")
    print(BAR)
    print(f"""  队尾(斑马线) {S_TAIL:+.0f} ──404m── 红绿灯 0 ──80m── 分流点 {S_SPLIT:+.0f}
       ──43m── 闸门 {S_GATE:+.0f}（不落杆，不参与容量链）──43m── 2并1 {S_MERGE:+.0f}

  灯南 404m 那条路有两条机动车道，但**只有一条在排队**：
      主道一列从 {S_TAIL:+.0f} 排到 {S_MERGE:+.0f}，{S_MERGE - S_TAIL:.0f}m 排满 = {N_VIS - S_MERGE / PARK:.0f} 辆
      侧道（登记道）只在灯北有存量，被保安封在 {S_MERGE:.0f}m 内 = {S_MERGE / PARK:.0f} 辆
      合计 {N_VIS:.0f} 辆 —— 不是 404×2/7 = {abs(S_TAIL) * 2 / PARK:.0f}

  主道远超侧道，原因不是「主道车多」，而是**侧道不许排长**：
  保安看到侧道快堵到灯就抬杆放行，把它封在 {S_MERGE:.0f}m 以内。
  旧模型按 ×2 算队列，等于假设两条队一样长 —— 那正是错的那一处。
  反过来说，灯南那条道空着正是「为什么有车想挤进侧道」。

  红绿灯北侧 166m 双车道 = {N_LINK:.0f} 格；分流点到闸门 {N_SIDE:.0f} 格。
  这 {N_LINK:.0f} 格旧版叫它「隐形缓冲」，其实是错的：峰值只用到 22 格，每个绿灯都清空，
  它跟着直行相位一起抖动，没有「先替你把积压吸收掉」这回事（见第五节）。""")

    print("\n" + BAR)
    print("二、容量链：旧版把直行能力高估了 59%，这才是旧结论错的原因")
    print(BAR)
    print(f"""  信号配时（2026-12-02 实测，环湖大道 / 科学岛路交口）
      南北直行      红灯 66s，绿灯 {p.green_nb:.0f}s
      东西左转北上   绿灯 {p.green_left:.0f}s
      周期 {p.cycle:.0f}s               绿信比 {p.green_ratio:.1%}

  断面                    能力        公式
  ----------------------------------------------------------------------
  红绿灯 直行           {p.cap_nb:7.0f}      {p.lanes_nb}×{p.sat_lane:.0f}×{p.green_nb:.0f}/{p.cycle:.0f}
  红绿灯 左转           {p.cap_left:7.0f}      {p.lanes_left}×{p.sat_lane:.0f}×{p.green_left:.0f}/{p.cycle:.0f}
  红绿灯 合计           {p.cap_light:7.0f}      直行 + 左转
  2 并 1（人工交替）     {p.mu_merge:7.0f}      实测
  闸门（+123，不落杆）     不限流      —

  旧版拍的周期 100s、绿灯 60s（绿信比 60%），把直行能力算成 2160 ——
  实际只有 {p.cap_nb:.0f}，高估了 {2160 / p.cap_nb - 1:.0%}。这个错直接把结论带歪了。""")

    print("\n" + BAR)
    print("三、瓶颈到底是谁：取决于左转占多少，而这一点被平台期钉住了")
    print(BAR)
    print(f"""  直行供给 {p.cap_nb:.0f} 已经低于合流 {p.mu_merge:.0f}。所以「谁更紧」不能一眼看，
  要按比例折算：

      直行断面能承受的**总需求**上限 = cap_nb / (1 − f_left)
      合流断面能承受的总需求上限  = μ_merge = {p.mu_merge:.0f}

  两者相等时 f_left = 1 − {p.cap_nb:.0f}/{p.mu_merge:.0f} = {p.f_left_req:.1%}。这是**交叉点**：

      f_left < {p.f_left_req:.1%}  →  直行相位更紧，打通 2 并 1 一点用都没有
      f_left > {p.f_left_req:.1%}  →  合流更紧，改红绿灯没用

  f_left 没法从 404m 反解 —— 那只是一个方程，定不了两个未知数。
  真正钉住它的是**你说的那句「稳定堵在那」**：平台期 λ_on = {p.lam_on:.0f} 恰等于合流能力，
  此时队列是否继续涨，完全由直行那一股决定。扫描给出：""")

    f_rows = sweep_f_left(fs=[0.15, 0.16, 0.17, 0.18, 0.19, 0.20, 0.21])
    f_best = min(f_rows, key=lambda r: abs(r["drift"]))["f_left"]
    for r in f_rows:
        mark = "  ← 钉住（漂移最小）" if r["f_left"] == f_best else ""
        print(f"      f_left={r['f_left']:4.0%}  λ峰={r['lam_peak']:5d}  "
              f"7:50={r['q_a']:4d}m  8:05={r['q_b']:4d}m  漂移={r['drift']:+4d}m{mark}")

    print(f"""
  只有 {base.f_left:.0%} 附近，平台期才真的「钉住」。于是 f_left ≈ {base.f_left:.0%}，
  而它几乎正落在交叉点 {p.f_left_req:.1%} 上 —— 这就是为什么这个路口
  **改哪一处都只能改一半**，两处瓶颈一样高。

  当前参数下判定：★ 更紧的是「{who}」，折算上限 {whom:.0f} veh/h。""")

    print("\n" + BAR)
    print("四、反解：7:46 站在 404m，倒推需求峰值")
    print(BAR)
    print(f"""  λ 取**走廊总需求**（直行 + 左转），不是单看直行。二分使 7:46 恰为 {p.q_target:.0f}m：

      λ_peak = {lp:.0f} veh/h
        其中直行 {(1 - p.f_left) * lp:.0f}（对 cap_nb {p.cap_nb:.0f}，缺口 {nb_peak - p.cap_nb:+.0f}）
             左转 {p.f_left * lp:.0f}（对 cap_left {p.cap_left:.0f}，绰绰有余）
        对合流 {p.mu_merge:.0f}，缺口 {lp - p.mu_merge:+.0f}

  注意两处缺口同时存在。这就是「怎么改都不够」的定量形态：
  需求同时压着两个断面，补一处另一处立刻顶上来。""")

    print("\n" + BAR)
    print("五、一天怎么堆起来、怎么散掉")
    print(BAR)
    marks = [7.0, 7.10, 7.20, 7.30, 7.40, T_REF, 7.9, 8.0, 8 + 5 / 60, 8.2, 8.3, 8.5]
    print("  时刻    " + " ".join(f"{hm(t):>6s}" for t in marks))
    print("  队列 m  " + " ".join(f"{at(sm, t)[1]:6.0f}" for t in marks))
    print("  链路格  " + " ".join(f"{at(sm, t)[2]:6.0f}" for t in marks))

    peak = max(sm, key=lambda r: r[1])
    t_full = next((t for t, _, n in rec if n >= N_LINK - 0.5), None)
    t_clear = next((t for t, v, _ in sm if t > peak[0] and v < 20), None)
    plateau = [t for t, v, _ in sm if abs(v - peak[1]) < 20]
    # 链路实际用到了多少格 —— 用来看「47 格缓冲」这个旧叙事到底成不成立
    link_max = max(n for _, _, n in rec)

    print(f"""
  · {hm(p.t_on)} 需求就跨过瓶颈，队列此时已有 {at(sm, p.t_on)[1]:.0f}m，之后**一路往上爬**，
    不是「先被灯北链路吃掉一段时间」：7:00 {at(sm, 7.0)[1]:.0f}m → 7:24 {at(sm, 7.4)[1]:.0f}m
    → 7:46 {at(sm, T_REF)[1]:.0f}m。积压从第一分钟起就在往南长。
  · 灯北那 {N_LINK:.0f} 格（166m×2）**从头到尾没灌满过**，峰值只用到 {link_max:.0f} 格，
    每个绿灯都清空一次（见「链路格」列 0 的地方）。所以它不是「隐形缓冲」，
    只是跟着直行相位一起抖动 —— 真正欠账的是**直行相位本身**：
    直行需求 {nb_peak:.0f} 对供给 {p.cap_nb:.0f}，每周期净亏 {nb_peak - p.cap_nb:.0f} veh/h。
  · 7:46 冲到 {at(sm, T_REF)[1]:.0f}m，之后进入平台期：
    需求回落到 {p.lam_on:.0f} ≈ 合流能力，队列钉在 {peak[1]:.0f}m 附近
    （{hm(plateau[0])} ~ {hm(plateau[-1]) if plateau else '--'}）——「稳定堵在那」。""")
    if t_clear:
        print(f"  · {hm(p.t_off)} 需求快速回落，{hm(t_clear)} 队列消散，路面恢复畅通。")

    print("\n" + BAR)
    print("六、你要等多久：只由前方车数决定")
    print(BAR)
    print(f"""  过灯和过挤压段是同一个瓶颈的两个视角，不能相加：
      {N_VIS:.0f} 车 ÷ {p.mu_merge:.0f} veh/h = {cars_per_hour_over(N_VIS, p.mu_merge):.1f} min""")
    print()
    print("  队尾位置  主道车数  通过瓶颈用时")
    print("  " + "-" * 40)
    for L in (200, 300, 404, 500, 600):
        n = L / PARK
        print(f"  {L:5.0f} m  {n:6.0f}  {cars_per_hour_over(n, p.mu_merge):8.1f} min")
    print(f"""
  404m 是 {404 / PARK:.0f} 辆（一列），不是 {404 * 2 / PARK:.0f} 辆 —— 这是旧版第二处 ×2 的错。
  队伍翻 3 倍（200→600m），等待只从 {cars_per_hour_over(200 / PARK, p.mu_merge):.1f} 涨到
  {cars_per_hour_over(600 / PARK, p.mu_merge):.1f} min。你体感的「堵了很久」主要来自平台期的
  静止等待，不来自队伍长度本身。""")

    # ---- 情景对比
    print("\n" + BAR)
    print("七、改哪一处有效：两处瓶颈打平时，必须同时动")
    print(BAR)
    cases = [
        ("A 现状",                    {},                                              "直行 40s + 合流 1650"),
        ("B 只打通 2 并 1",            {"mu_merge": 2600, "cap_link": 999},            "μ→2600，红绿灯不动"),
        ("C 只加直行绿灯 (50/30)",     {"green_nb": 50.0, "green_left": 30.0},         "直行 {:.0f}，左转让出 10s".format(2 * 1800 * 50 / 106)),
        ("D 直行 56s / 左转 24s",      {"green_nb": 56.0, "green_left": 24.0},         "把左转压到最少"),
        ("E C + 打通 2 并 1",          {"green_nb": 50.0, "green_left": 30.0,
                                        "mu_merge": 2600, "cap_link": 999},            "两处一起动"),
        ("F 只加一条直行道",            {"lanes_nb": 3},                                "3×1800×40/106"),
    ]
    rows = []
    print(f"  {'情景':<22}{'7:46':>8}{'8:00':>8}{'峰值':>8}   说明")
    print("  " + "-" * 74)
    for lab, kw, note in cases:
        pp = Params(**{**p.__dict__, **kw})
        rr = smooth(simulate(pp))
        q1, q2 = at(rr, T_REF)[1], at(rr, 8.0)[1]
        pk = max(rr, key=lambda r: r[1])[1]
        print(f"  {lab:<22}{q1:7.0f}m{q2:7.0f}m{pk:7.0f}m   {note}")
        rows.append({"label": lab, "mu": kw.get("mu_merge", p.mu_merge),
                     "q746": round(q1), "q800": round(q2), "peak": round(pk)})

    # 红灯期的信号基线：红灯期间攒下的车排起来有多长。
    # 这不是拥堵，是「每周期必然发生一次的停车」，任何路口都有。
    # 只有超出基线的部分才是真堵 —— 用它把「看起来堵」和「确实堵」分开。
    #
    # 口径提醒：这里是**瞬时**队尾（红灯末最长），而表里的峰值是 106s
    # 滑动平均后的值，两者不能直接相减。要比就都取未平滑的瞬时值。
    red_a = p.cycle - p.green_nb
    base_a = nb_peak * red_a / 3600 * PARK
    peak_raw_a = max(r[1] for r in rec if 7.3 < r[0] < 8.2) * PARK

    print(f"""
  关键在 B 那一行：**只打通 2 并 1，一点改善都没有**（{rows[0]['peak']:.0f}m → {rows[1]['peak']:.0f}m）。
  因为直行供给 {p.cap_nb:.0f} 本来就过不去 {nb_peak:.0f} 的直行需求，
  瓶颈根本不在合并点。这是新参数带来的最大反转 —— 旧版说「改红绿灯无效」，正好说反了。

  但 C 为什么也压不到 0？剩的那一截不是拥堵，是**信号基线**：
  红灯 {red_a:.0f}s 里直行仍以 {nb_peak:.0f} veh/h 到达，攒下
  {nb_peak * red_a / 3600:.1f} 辆 = {base_a:.0f}m。绿灯一开就清空，下个红灯再攒。
  这个值只跟「红灯多长 × 到达多密」有关，加车道、打通合并点都去不掉它。

  把账拆成两笔（都取**瞬时**队尾，未平滑 —— 表里的峰值是 106s 平均，不能直接减）：

      现状瞬时峰值 {peak_raw_a:.0f}m  =  信号基线 {base_a:.0f}m（去不掉）  +  真拥堵 {peak_raw_a - base_a:.0f}m

  加绿灯（C）把红灯从 {red_a:.0f}s 压到 {p.cycle - 50:.0f}s，基线跟着降到
  {nb_peak * (p.cycle - 50) / 3600 * PARK:.0f}m，真拥堵几乎清零。

  这也解释了表里 C 的峰值为什么只有 {rows[2]['peak']:.0f}m —— 它是 106s 滑动平均，
  把「红灯末 {nb_peak * (p.cycle - 50) / 3600 * PARK:.0f}m / 绿灯初 0m」这条锯齿削平了，
  平均值天然低于锯齿顶端。所以看「还剩多少真拥堵」要看未平滑的瞬时值，
  看「一整段时间的平均体感」才用平滑值，两个别混着比。""")

    # ---- 导出
    if export:
        # 序列步长 1 分钟，不是 2 分钟。观测时刻都是整分钟，
        # 1 分钟网格能让前端直接命中，不用插值；2 分钟网格下 7:43 落在 7:42/7:44 正中，
        # 「时间效应」那一项会算出 -4.7 辆而不是 -6.7 辆 —— 同一份数据两个答案。
        xs, qs, ls = [], [], []
        t = p.t0
        while t < 9.5:
            xs.append(round((t - p.t0) * 60))
            qs.append(round(at(sm, t)[1]))
            ls.append(round(p.lam(t)))
            t += 1 / 60
        curves = {}
        for lab, kw, _ in cases:
            pp = Params(**{**p.__dict__, **kw})
            rr = smooth(simulate(pp))
            curves[lab[0]] = [round(at(rr, p.t0 + x / 60)[1]) for x in xs]

        out = {
            "meta": {
                "title": "科学岛南门早高峰排队模型",
                "crs": "GCJ-02",
                "generated": __import__("datetime").date.today().isoformat(),
                "lambda_peak": round(lp),
                "lam_nb_peak": round(nb_peak),
                "lam_left_peak": round(left_peak),
                "f_left": p.f_left,
                "mu_merge": p.mu_merge,
                "cap_nb": round(p.cap_nb),
                "cap_left": round(p.cap_left),
                "light_cap": round(p.cap_light),
                "cycle": p.cycle, "green_nb": p.green_nb, "green_left": p.green_left,
                "bottleneck": who,
                "t_on": hm(p.t_on), "t_peak": hm(p.t_peak), "t_off": hm(p.t_off),
                "t0": p.t0,
            },
            "geometry": {
                "tail": S_TAIL, "light": 0, "split": S_SPLIT, "merge": S_MERGE,
                "gate": S_GATE, "park": PARK, "n_link": round(N_LINK),
                "n_side": round(N_SIDE), "n_vis": round(N_VIS),
            },
            "capacity": [
                {"name": "红绿灯 直行", "cap": round(p.cap_nb),
                 "note": f"{p.lanes_nb} 车道 × 绿信比 {p.green_ratio:.0%}"},
                {"name": "红绿灯 左转", "cap": round(p.cap_left),
                 "note": f"{p.lanes_left} 车道 × {p.green_left:.0f}/{p.cycle:.0f}"},
                {"name": "2 并 1", "cap": p.mu_merge, "note": "人工交替"},
                {"name": "闸门", "cap": None, "note": "不落杆，不参与容量链"},
            ],
            # link = 灯北 166m 双车道里压着几格（47 格满）。路面看不见的那部分积压，
            # 全靠这一条才讲得清 —— 放大图按它摆灯北走廊里的车。
            "series": {"xs_min": xs, "queue": qs, "lambda": ls,
                       "link": [round(at(sm, p.t0 + x / 60)[2]) for x in xs],
                       "curves": curves},
            "cases": rows,
            "wait": [{"L": L, "n": round(L / PARK),
                      "min": round(cars_per_hour_over(L / PARK, p.mu_merge), 1)}
                     for L in (200, 300, 404, 500, 600)],
            # 真实平面几何（局部 ENU 米）。网页用它画俯视图，不再用手绘示意。
            "track": {
                "main": export_track(S_TAIL, S_MERGE),
                "offset": export_side_offset(7.0),
                "side": export_track(S_SPLIT, S_MERGE, side=True, step=4.0),
            },
            "layout": export_layout(),
            # 左转进口道：仅 24m 有实测坐标（12-02 点2 ↔ 红绿灯），再往西没测。
            # 它一直是"看不见的那股流"—— 不在 404m 那条队里，却占合流口 19%、
            # 吃左转相位 46%，还是唯一能截断简并脊线的约束。
            "left_in": left_approach_export(p),
            # 学校作息：岛上有学校这件事模型不预测，但它决定了「哪天该跟哪天比」。
            # 导出敏感度而不是编一个放假系数。
            "school": school_export(p),
            # 同一套几何的 GCJ-02 版本，供地图 SDK 使用（可选增强，无 key 时前端整块隐藏）
            "geo": map_export(p),
            "lane_change": lane_change_export(),
            "f_sweep": sweep_f_left(fs=[0.12, 0.14, 0.16, 0.18, 0.20, 0.22, 0.24]),
        }
        # 简并脊线：前端没有仿真引擎，必须后端算好。
        # 用今天(最新)那条观测的 (时刻, 距离) 当目标，随便改 data/daily.json 就跟着变。
        out["ridge"] = degeneracy_export()
        dst = ROOT / "site" / "data.json"
        # newline="\n" 必须显式指定：Windows 默认写 CRLF，会与 .gitattributes 的 LF 冲突，
        # 导致每次重建后 git 都显示工作区为脏（内容其实没变）。
        dst.write_text(json.dumps(out, ensure_ascii=False, indent=1),
                       encoding="utf-8", newline="\n")
        print(f"\n  → 已导出 {dst.relative_to(ROOT)}")

    print("\n" + BAR)
    print("八、结论")
    print(BAR)
    wait = cars_per_hour_over(N_VIS, p.mu_merge)
    print(f"""  1. 灯南 {abs(S_TAIL):.0f}m 只有一条道在排（{abs(S_TAIL) / PARK:.0f} 辆），另一条道空着；
     主道一列从 {S_TAIL:+.0f} 排到 {S_MERGE:+.0f}，共 {S_MERGE - S_TAIL:.0f}m / {N_VIS - S_MERGE / PARK:.0f} 辆。
     侧道只在灯北有存量，被保安封在 {S_MERGE:.0f}m 内（{S_MERGE / PARK:.0f} 辆）。
     总 {N_VIS:.0f} 辆，不是 {abs(S_TAIL) * 2 / PARK:.0f} 辆。
  2. 实测信号是 {p.cycle:.0f}s 周期、直行绿灯仅 {p.green_nb:.0f}s，直行能力 {p.cap_nb:.0f}，
     旧版假设的 2160 高估了 {2160 / p.cap_nb - 1:.0%}。**旧结论「改红绿灯无效」错了。**
  3. 直行 {p.cap_nb:.0f} < 合流 {p.mu_merge:.0f}，所以两处瓶颈同时存在，交叉点在
     f_left = {p.f_left_req:.1%}。平台期「钉住」把 f_left 夹到 ≈ {p.f_left:.0%}，
     恰好落在交叉点 —— 改哪一处都只改一半。
  4. 瞬时峰值 {peak_raw_a:.0f}m = 信号基线 {base_a:.0f}m（去不掉）+ 真拥堵 {peak_raw_a - base_a:.0f}m。
     只打通 2 并 1：零收益（已验证）。只加直行绿灯：{rows[0]['peak']:.0f}m → {rows[2]['peak']:.0f}m，
     里面基本只剩基线。
  5. 每天损失 {N_VIS:.0f} 车 × {wait:.1f} min ≈ {N_VIS * wait / 60:.0f} 车·小时。
  6. 最该去现场数的两个数：**左转到底占多少**（f_left），和**直行绿灯实际多长**。
     这两个数一钉死，B/C 该选哪个就没有余地了。""")
    print(BAR)


if __name__ == "__main__":
    main(export="--no-export" not in sys.argv)