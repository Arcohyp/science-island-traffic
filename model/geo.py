"""s 里程 ↔ GCJ-02 经纬度 的双向映射。

模型内部全部用一维里程 s（米，红绿灯=0，向岛内/北为正）。
画地图需要真实经纬度，所以这里用用户手标的 10 个点当骨架，
在局部 ENU 平面上做分段线性插值。

骨架为什么可信：用户标点反算出来的里程和模型常量对得上，
不是凑的 —— 见 geo.py 的 self_check()。
"""
from __future__ import annotations

import json
import math
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data" / "points.json"

# 骨架锚点：(s, lat, lon, 名称)。全部来自 data/points.json，GCJ-02。
# s 值就是模型里的里程，不是从经纬度算的 —— 经纬度只用来定形状。
ANCHORS = [
    (-404.0, 31.881111, 117.172862, "tail"),      # 点10 排队末端
    (   0.0, 31.884550, 117.171462, "light"),     # 点1  红绿灯
    (  80.0, 31.885268, 117.171260, "split"),     # 点4  分流点
    ( 166.0, 31.886014, 117.171105, "merge"),     # 点3  2并1
]
# 侧车道中段独立锚点（点5）—— 主车道不走这里。用户明确说"这是个弯路"。
SIDE_ANCHORS = [
    (  80.0, 31.885268, 117.171260, "split"),
    ( 123.0, 31.885656, 117.171364, "side_mid"),  # 点5 侧车道中间点
    ( 166.0, 31.886014, 117.171105, "merge"),
]

LAT0 = 31.8845
M_PER_DEG_LAT = 110946.0
M_PER_DEG_LON = 111320.0 * math.cos(math.radians(LAT0))


def to_enu(lat: float, lon: float) -> tuple[float, float]:
    """经纬度 → 局部 ENU（米）。原点取链路中部，600m 尺度上误差可忽略。"""
    return (lon - 117.1715) * M_PER_DEG_LON, (lat - LAT0) * M_PER_DEG_LAT


def to_gcj(e: float, n: float) -> tuple[float, float]:
    """ENU（米）→ 经纬度。"""
    return LAT0 + n / M_PER_DEG_LAT, 117.1715 + e / M_PER_DEG_LON


def _interp(anchors, s: float) -> tuple[float, float]:
    """在一串 (s, lat, lon) 锚点上按 s 线性插值，返回 ENU。"""
    if s <= anchors[0][0]:
        return to_enu(anchors[0][1], anchors[0][2])
    if s >= anchors[-1][0]:
        return to_enu(anchors[-1][1], anchors[-1][2])
    for (s0, la0, lo0, _), (s1, la1, lo1, _) in zip(anchors, anchors[1:]):
        if s0 <= s <= s1:
            f = (s - s0) / (s1 - s0) if s1 > s0 else 0.0
            e0, n0 = to_enu(la0, lo0)
            e1, n1 = to_enu(la1, lo1)
            return e0 + f * (e1 - e0), n0 + f * (n1 - n0)
    return to_enu(anchors[-1][1], anchors[-1][2])


def main_lane(s: float) -> tuple[float, float]:
    """主车道中心线在里程 s 处的 ENU。"""
    return _interp(ANCHORS, s)


def side_lane(s: float) -> tuple[float, float]:
    """侧车道中心线在里程 s 处的 ENU。s 超出 [80,166] 时夹到端点。"""
    return _interp(SIDE_ANCHORS, s)


def lance_normal(s: float) -> tuple[float, float]:
    """主车道在 s 处的单位法向量（指向右侧 = 东侧 = 侧车道那侧）。"""
    d = 1.0
    e0, n0 = main_lane(s - d)
    e1, n1 = main_lane(s + d)
    te, tn = e1 - e0, n1 - n0
    L = math.hypot(te, tn) or 1.0
    te, tn = te / L, tn / L
    # 向北行驶，右手边 = 东 = 切线顺时针转 90°
    return tn, -te


def track(s_from: float, s_to: float, step: float = 4.0, side: bool = False):
    """按里程采样一条车道的经纬度折线，给地图直接画。"""
    lane = side_lane if side else main_lane
    lo, hi = (s_from, s_to) if s_from <= s_to else (s_to, s_from)
    n = max(2, int(abs(hi - lo) / step) + 1)
    pts = []
    for i in range(n):
        s = lo + (hi - lo) * i / (n - 1)
        e, nn = lane(s)
        lat, lon = to_gcj(e, nn)
        pts.append([round(lat, 6), round(lon, 6)])
    if s_from > s_to:
        pts.reverse()
    return pts


def offset_track(s_from: float, s_to: float, off: float, step: float = 4.0):
    """主车道中心线向右侧偏移 off 米 —— 用来画双车道的另一条。"""
    lo, hi = (s_from, s_to) if s_from <= s_to else (s_to, s_from)
    n = max(2, int(abs(hi - lo) / step) + 1)
    pts = []
    for i in range(n):
        s = lo + (hi - lo) * i / (n - 1)
        e, nn = main_lane(s)
        de, dn = lance_normal(s)
        lat, lon = to_gcj(e + de * off, nn + dn * off)
        pts.append([round(lat, 6), round(lon, 6)])
    if s_from > s_to:
        pts.reverse()
    return pts


def self_check() -> list[str]:
    """用独立的 Haversine 反算核对骨架里程，确认这不是凑出来的数字。"""
    out = []
    R = 6371008.8

    def hav(a, b):
        la1, lo1 = math.radians(a[0]), math.radians(a[1])
        la2, lo2 = math.radians(b[0]), math.radians(b[1])
        h = (math.sin((la2 - la1) / 2) ** 2
             + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2)
        return 2 * R * math.asin(math.sqrt(h))

    pairs = [(0, 1), (1, 2), (1, 3)]
    labels = ["队尾→红绿灯", "红绿灯→分流点", "红绿灯→合流点"]
    for (i, j), lab in zip(pairs, labels):
        a = (ANCHORS[i][1], ANCHORS[i][2])
        b = (ANCHORS[j][1], ANCHORS[j][2])
        got = hav(a, b)
        want = abs(ANCHORS[j][0] - ANCHORS[i][0])
        out.append(f"{lab}: 实测 {got:6.1f} m / 模型 {want:5.1f} m / 差 {got-want:+.1f} m")
    return out


if __name__ == "__main__":
    for line in self_check():
        print(line)
    print()
    print("主车道 -404→166 采样点数:", len(track(-404, 166)))
    print("侧车道  80→166 采样点数:", len(track(80, 166, side=True)))
    e, n = main_lane(123)
    es, ns = side_lane(123)
    print(f"s=123 处 主/侧 横向间距: {math.hypot(es-e, ns-n):.1f} m")