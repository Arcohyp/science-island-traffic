# -*- coding: utf-8 -*-
"""科学岛南门早高峰排队模型 —— 仿真引擎。

坐标系 s（米）：红绿灯 = 0，向岛内（北）为正。
    -404  队尾(斑马线)   0  红绿灯   +80 分流点   +123 闸门(不落杆)   +166 2并1

闸门夹在「分流点」与「2 并 1」之间，高峰不落杆，因此不参与容量链。

只做两件事：
    1. 逐秒推进 1 天（06:48 → 09:30）的车队状态
    2. 把状态换算成「路面上看得见的队列米数」

所有时间用「小时的小数」表示（7.5 = 7:30）。时间步长 1 秒，用 1/3600 小时。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

# ---------------------------------------------------------------- 几何常数
PARK = 7.0                 # 单车占用路段长度 (m)，含车长与跟车间距
S_TAIL = -404.0            # 队尾斑马线
S_SPLIT = 80.0             # 分流点：双车道 → 主/侧
S_MERGE = 166.0            # 2 并 1：双车道合流（真瓶颈）
S_GATE = 123.0             # 闸门：夹在分流点(+80)与 2并1(+166) 之间，不落杆 → 不参与容量链

N_LINK = 2 * S_MERGE / PARK    # 166m × 2 车道 = 47 格，红绿灯北侧的隐形缓冲
N_SIDE = (S_MERGE - S_SPLIT) / PARK   # 侧车道 86m ≈ 12 格
N_VIS = 2 * abs(S_TAIL) / PARK        # 404m × 2 车道 = 115 辆，可见队列


@dataclass
class Params:
    """一天的到达过程 + 两处断面的能力。改这些就能跑情景。"""

    # 信号配时
    cycle: float = 100.0           # 周期 (s)
    green_nb: float = 60.0         # 南北绿灯 (s)
    left_share: float = 0.03       # 无专用相位的左转占比
    left_block: float = 3.0        # 每辆左转阻塞后车的秒数

    # 断面能力
    mu_merge: float = 1650.0       # 2 并 1，人工交替 (veh/h)
    sat: float = 3600.0            # 绿灯期双车道饱和流率 (veh/h)
    cap_link: float = field(default_factory=lambda: N_LINK)

    # 到达过程：一条 (时刻, veh/h) 折线，线性插值。
    # 尖峰在 7:46（实测点），随后快速回落到「平台」= 2 并 1 的能力，
    # 平台持续到 8:05 再回落到平峰 —— 这条形状对应「7:46 之后稳定」。
    t0: float = 6.8
    t1: float = 9.7
    k_base: float = 800.0          # 平峰需求
    t_rise: float = 6 + 51 / 60    # 开始冲刺
    t_on: float = 7.0              # 跨过瓶颈能力
    lam_on: float = 1650.0         # ≈ 2 并 1 能力
    t_peak: float = 7 + 46 / 60    # 实测时刻（= 404m）
    lam_peak: float = 2019.0       # 峰值需求，反解得到
    ramp: float = 0.05             # 尖峰后回落到平台的时长 (h)
    t_off: float = 8 + 5 / 60      # 平台结束
    t_end: float = 8 + 50 / 60     # 回到平峰

    # 观测
    q_target: float = 404.0        # 7:46 实测队列长度 (m)

    @property
    def green_ratio(self) -> float:
        return self.green_nb / self.cycle

    @property
    def points(self) -> list[tuple[float, float]]:
        """需求折线的拐点。改情景时只动 lam_peak，其余不动。"""
        return [
            (self.t0, self.k_base),
            (self.t_rise, self.k_base),
            (self.t_on, self.lam_on),
            (self.t_peak, self.lam_peak),
            (self.t_peak + self.ramp, self.lam_on),
            (self.t_off, self.lam_on),
            (self.t_end, self.k_base),
        ]

    def lam(self, t: float) -> float:
        """t 时刻的到达率 (veh/h)，按 points 折线线性插值。

        **这条曲线不含 μ 的可调项**：改 mu_merge 跑情景时，
        需求折线保持不变，否则「拓宽瓶颈」会把需求一起抬走，
        情景对比就变成自己跟自己玩。
        """
        pts = self.points
        if t <= pts[0][0]:
            return pts[0][1]
        for (t0, v0), (t1, v1) in zip(pts, pts[1:]):
            if t <= t1:
                if t1 <= t0:
                    return v1
                k = (t - t0) / (t1 - t0)
                return v0 + (v1 - v0) * k
        return pts[-1][1]

    def light_cap(self, lam: float | None = None) -> float:
        """红绿灯的周期平均通行能力。

            名义      = sat × 绿信比            （双车道、绿灯全饱和）
            左转损失  = λ·p·block × sat/3600    （每辆左转钉住后车 block 秒）
        """
        lam = self.lam_peak if lam is None else lam
        nominal = self.sat * self.green_ratio
        lost = lam * self.left_share * self.left_block * self.sat / 3600.0
        return max(0.0, nominal - lost)


@dataclass
class State:
    q: float = 0.0     # 红绿灯南侧排队（还没过灯的）车数
    n: float = 0.0     # 已过灯、卡在 166m 双车道里的车数


def simulate(p: Params) -> list[tuple[float, float, float]]:
    """返回 [(t, q, n), ...]，步长 1 秒。

    q = 红绿灯南侧还没过灯的车数；n = 已过灯、卡在 166m 双车道里的车数。
    绿灯期的实际放行率把左转阻塞损失摊进去，保证与 light_cap() 口径一致。
    """
    dt = 1 / 3600
    sat_eff = p.light_cap() / p.green_ratio      # 绿灯期有效放行率 (veh/h)
    st = State()
    rec: list[tuple[float, float, float]] = []
    t, cap = p.t0, p.cap_link
    while t < p.t1:
        # ① 先让 2 并 1 放车（下游优先：下游不通，上游全堵）
        st.n -= min(p.mu_merge * dt, st.n)
        # ② 绿灯且链路没满 → 红绿灯往链路里灌
        if (t * 3600.0) % p.cycle < p.green_nb and st.q > 0 and st.n < cap:
            d = min(sat_eff * dt, st.q, cap - st.n)
            st.q -= d
            st.n += d
        # ③ 新到达
        st.q += p.lam(t) * dt
        rec.append((t, st.q, st.n))
        t += dt
    return rec


def smooth(rec, win: float = 100.0):
    """按灯周期滑动平均，消掉 Q 在红/绿之间的锯齿。

    返回 [(t, 队列米数, 链路车数), ...]。队列米数 = 车数 × PARK / 2（双车道）。
    用前缀和实现，O(n) 而不是 O(n·win)。
    """
    dt = 1 / 3600
    step = int(win / 3600 / dt)
    pref = [0.0]
    for r in rec:
        pref.append(pref[-1] + r[1] * PARK / 2)
    out = []
    for i in range(len(rec)):
        lo = max(0, i - step)
        cnt = i + 1 - lo
        out.append((rec[i][0], (pref[i + 1] - pref[lo]) / cnt, rec[i][2]))
    return out


def at(series, t: float):
    """取最接近 t 的那条记录。"""
    return min(series, key=lambda r: abs(r[0] - t))


def fit_lambda_peak(p: Params, target: float | None = None,
                    lo: float | None = None, hi: float = 4000.0,
                    t_target: float | None = None) -> float:
    """二分出使 t_target 时刻队列 = target 的 λ 峰值。

    这是模型唯一「反解」的参数：把观测（例：7:46 站在 404m）变成需求峰值。
    t_target 默认取 p.t_peak，传别的时刻即可拟合任意一次实测。
    """
    target = p.q_target if target is None else target
    t_target = p.t_peak if t_target is None else t_target
    lo = p.mu_merge + 1.0 if lo is None else lo

    def q_at(peak: float) -> float:
        pp = Params(**{**p.__dict__, "lam_peak": peak})
        return at(smooth(simulate(pp)), t_target)[1]

    for _ in range(30):
        mid = (lo + hi) / 2
        if q_at(mid) < target:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def hm(t: float) -> str:
    """小时小数 → HH:MM。四舍五入到分钟后再拆时/分，避免出现 7:61。"""
    total = int(round((t % 24) * 60))
    return f"{total // 60}:{total % 60:02d}"


def queue_m(cars: float) -> float:
    return cars * PARK / 2


def cars_per_hour_over(n: float, mu: float) -> float:
    """n 辆车以 μ 的速率全部通过所需分钟数。"""
    return n / mu * 60