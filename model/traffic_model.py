# -*- coding: utf-8 -*-
"""科学岛南门早高峰排队模型 —— 仿真引擎。

坐标系 s（米）：红绿灯 = 0，向岛内（北）为正。
    -404  队尾(斑马线)   0  红绿灯   +80 分流点   +123 闸门(不落杆)   +166 2并1

闸门夹在「分流点」与「2 并 1」之间，高峰不落杆，因此不参与容量链。

只做两件事：
    1. 逐秒推进 1 天（06:48 → 09:30）的车队状态
    2. 把状态换算成「路面上看得见的队列米数」

所有时间用「小时的小数」表示（7.5 = 7:30）。时间步长 1 秒，用 1/3600 小时。

容量链的第一个断面上有两股流
--------------------------------
环湖大道 / 科学岛路交口（s = 0）往北吐出两股车：

    南北直行      → 就是那条排到 -404 的队伍
    东西向左转北上 → 排在环湖大道上，不在这条队伍里

两股车过了灯都挤进同一条 166m 双车道，最后在 +166 并成一列。
所以 λ 统一取**走廊总需求**（两股之和），再按 f_left 拆开算各自的供给：

    直行需求 = (1 − f_left) · λ      直行供给 = 2 × 1800 × 40/106
    左转需求 =     f_left  · λ      左转供给 = 1 × 1800 × 40/106
    下游需求 = λ                     下游供给 = 1650

这样 λ 的口径和「平台期 λ ≈ 1650 = 2 并 1 能力」对得上，
同时 f_left 一变就能看出「直行到底够不够压满下游」。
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

N_LINK = 2 * S_MERGE / PARK            # 166m × 2 车道 = 47 格，红绿灯北侧的隐形缓冲
N_SIDE = (S_MERGE - S_SPLIT) / PARK    # 侧车道 86m ≈ 12 格（分岔点到闸门）

# ---- 可见队列：红绿灯以南两辆车并排，但「队尾 404m」量的是**主车道**那一列
#
# 现场是这样的：
#   · 主车道从 -404 到 +166 一路排满，404m 就是 58 辆
#   · 侧车道（登记道）的队列被保安卡在红绿灯 —— 「快堵到红绿灯就准备放」，
#     所以侧车道的存量上限只有灯北的 166m = 24 辆，永远短于主道的 404m
#
# 「主车道远超侧车道」在长度和密度两个口径上都成立，原因就是这个：
# 侧车道不是排不长，是不许它排长。
#
# 所以 404m → 58 辆，不是 404×2/7 = 115 辆。旧版按 ×2 算，等价于假设
# 两条队一样长 —— 而它们恰恰不一样长，这正是那个错的根源。
N_MAIN_COL = (S_MERGE - S_TAIL) / PARK   # 主道一列，队尾到合流点 = 81 辆
N_SIDE_STOCK = S_MERGE / PARK            # 侧道存量（灯北） = 24 辆
N_VIS = N_MAIN_COL + N_SIDE_STOCK        # 走廊内总车数 = 105 辆


@dataclass
class Params:
    """一天的到达过程 + 三处断面的能力。改这些就能跑情景。"""

    # ---- 信号配时（2026-12-02 现场实测，环湖大道 / 科学岛路交口）
    #
    #   南北直行     红灯 66s，绿灯约 40s
    #   东西向左转北上  绿灯 40s
    #
    # 40 + 66 = 106s 周期。旧版拍的是 100s 周期、60s 绿灯，绿信比 60%，
    # 把直行能力高估到 2160 —— 实际只有 1358，高估了 59%。
    # 这一处修正把「红绿灯余量充裕」的结论直接翻掉了。
    cycle: float = 106.0
    green_nb: float = 40.0         # 南北直行绿
    green_left: float = 40.0       # 东西向左转北上绿

    # ---- 车道与饱和流率
    sat_lane: float = 1800.0       # 单车道饱和流率 (veh/h)
    lanes_nb: int = 2              # 直行机动车道（实测 2 条；灯南那段有非机动车占道）
    lanes_left: int = 1            # 左转车道（按 1 条估，待现场核实）

    # ---- 下游断面
    mu_merge: float = 1650.0       # 2 并 1，人工交替 (veh/h)
    cap_link: float = field(default_factory=lambda: N_LINK)

    # ---- 左转占走廊总需求的比例
    #
    # 先说清这个数是怎么来的，因为它决定了「瓶颈是谁」这个核心结论。
    #
    # 404m 是单点观测，它只能给出一个方程，却要定 λ_peak 和 f_left 两个未知数，
    # 单靠它解不出来。真正能钉住 f_left 的是**第二个观测：平台期**。
    #
    #   用户实测：7:46 冲顶之后队列「稳定堵在那」，钉住不动。
    #
    # 这条定性描述有很强的判别力。因为平台期 λ_on = 1650 恰好等于合流能力，
    # 此时队列是否继续涨，完全取决于直行那一股是否超过它的相位能力：
    #
    #   f_left 太小 → 直行需求 1650·(1−f_left) > cap_nb=1358，平台期继续涨
    #   f_left 太大 → 直行绰绰有余，队列早就在消，看不到平台
    #   只有 f_left ≈ 17.7% 时，两处瓶颈同时打平，队列才真的「钉住」
    #
    # 数值扫描（见 sweep_f_left）给出：f_left = 18% 时 7:50→8:05 漂移 −8m，
    # 16% 时 +50m，20% 时 −65m。所以 18% 不是拍的，是被「钉住」这个
    # 定性观测夹出来的 —— 而它恰好落在两处瓶颈的交叉点上，这本身是个巧合，
    # 也是为什么这个路口「改哪一处都只能改一半」。
    f_left: float = 0.18

    # ---- 到达过程：一条 (时刻, veh/h) 折线，线性插值。
    # λ 是**走廊总需求**（直行 + 左转），不是单看直行。
    # 尖峰在 7:46（实测点），随后快速回落到「平台」= 2 并 1 的能力，
    # 平台持续到 8:05 再回落到平峰 —— 这条形状对应「7:46 之后稳定」。
    t0: float = 6.8
    t1: float = 9.7
    k_base: float = 800.0          # 平峰需求
    t_rise: float = 6 + 51 / 60    # 开始冲刺
    t_on: float = 7.0              # 跨过瓶颈能力
    lam_on: float = 1650.0         # 平台 ≈ 2 并 1 能力
    t_peak: float = 7 + 46 / 60    # 实测时刻（= 404m）
    lam_peak: float = 1863.0       # 峰值需求，反解得到
    ramp: float = 0.05             # 尖峰后回落到平台的时长 (h)
    t_off: float = 8 + 5 / 60      # 平台结束
    t_end: float = 8 + 50 / 60     # 回到平峰

    # 观测
    q_target: float = 404.0        # 7:46 实测队列长度 (m)

    # ------------------------------------------------------------ 能力
    @property
    def green_ratio(self) -> float:
        """直行绿信比 = 40/106 ≈ 37.7%。"""
        return self.green_nb / self.cycle

    @property
    def nominal(self) -> float:
        """直行名义能力：全绿时的双车道饱和流率 = 3600。"""
        return self.lanes_nb * self.sat_lane

    @property
    def cap_nb(self) -> float:
        """直行实际能力 = 2 × 1800 × 40/106 ≈ 1358 veh/h。"""
        return self.lanes_nb * self.sat_lane * self.green_nb / self.cycle

    @property
    def cap_left(self) -> float:
        """东西向左转北上能力 = 1 × 1800 × 40/106 ≈ 679 veh/h。"""
        return self.lanes_left * self.sat_lane * self.green_left / self.cycle

    @property
    def cap_light(self) -> float:
        """整个交口往北的吐出能力（直行 + 左转）≈ 2038 veh/h。"""
        return self.cap_nb + self.cap_left

    @property
    def f_left_req(self) -> float:
        """两处瓶颈打平时的左转占比 = 17.7%。

        判据：直行断面按比例折算后能承受的总需求上限是 cap_nb/(1−f_left)，
        合流断面是 μ_merge = 1650。两者相等时

            cap_nb / (1 − f_left) = μ_merge    →   f_left = 1 − cap_nb/μ_merge

        1358/1650 = 82.3%，所以交叉点在 f_left = 17.7%。
        f_left 低于它 → 合流更紧（打通 2 并 1 有效）；高于它 → 直行相位更紧
        （打通 2 并 1 一点用都没有）。**这个符号翻转是整个模型的要害。**
        """
        return max(0.0, 1.0 - self.cap_nb / self.mu_merge)

    def bottleneck(self) -> tuple[str, float]:
        """返回 (谁更紧, 直行折算上限)。

        直行断面能承受的总需求 = cap_nb / (1 − f_left)；合流断面 = μ_merge。
        谁小谁先塌。
        """
        nb_total = self.cap_nb / self.f_nb if self.f_nb > 0 else float("inf")
        if nb_total < self.mu_merge:
            return "红绿灯直行相位", nb_total
        return "2 并 1 合流", self.mu_merge

    def light_cap(self, lam: float | None = None) -> float:
        """向后兼容：整灯能力。lam 已无意义，保留只为旧调用不炸。"""
        return self.cap_light

    @property
    def f_nb(self) -> float:
        """直行占走廊总需求的比例。"""
        return 1.0 - self.f_left

    # ------------------------------------------------------------ 需求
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
        """t 时刻的走廊总到达率 (veh/h)，按 points 折线线性插值。

        **这条曲线不含 μ 的可调项**：改 mu_merge 跑情景时，
        需求折线保持不变，否则「拓宽瓶颈」会把需求一并抬走，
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

    def lam_nb(self, t: float) -> float:
        """直行到达率 = (1 − f_left) · λ。这才是灌进 404m 队伍的那股流。"""
        return self.lam(t) * self.f_nb

    def lam_left(self, t: float) -> float:
        """东西向左转到达率 = f_left · λ。它排在环湖大道上，不在这条队伍里。"""
        return self.lam(t) * self.f_left


@dataclass
class State:
    q: float = 0.0     # 红绿灯南侧排队（还没过灯的直行车）车数
    n: float = 0.0     # 已过灯、卡在 166m 双车道里的车数


def simulate(p: Params) -> list[tuple[float, float, float]]:
    """返回 [(t, q, n), ...]，步长 1 秒。

    q = 红绿灯南侧还没过灯的**直行**车数；n = 已过灯、卡在 166m 双车道里的车数。

    两股流共用同一条 166m 链路，各走各的相位：
      · 南北直行 —— 40s 绿，放行率 2 × 1800，受 q 库存和链路空间双重限制
      · 东西左转 —— 40s 绿，放行率 1 × 1800，只受链路空间限制
        （左转自己的排队在环湖大道上，模型不追，因为它不在 404m 这条队伍里）

    链路满了两个相位都放不动 —— 这就是「下游不通，上游全堵」。
    """
    dt = 1 / 3600
    nb_rate = p.lanes_nb * p.sat_lane       # 绿灯期直行放行率 (veh/h)
    left_rate = p.lanes_left * p.sat_lane   # 绿灯期左转放行率 (veh/h)
    st = State()
    rec: list[tuple[float, float, float]] = []
    t, cap = p.t0, p.cap_link
    while t < p.t1:
        # ① 先让 2 并 1 放车（下游优先：下游不通，上游全堵）
        st.n -= min(p.mu_merge * dt, st.n)

        phase = (t * 3600.0) % p.cycle
        if phase < p.green_nb:
            # ② 直行相位：从 q 里放，链路满了就放不动
            if st.q > 0 and st.n < cap:
                d = min(nb_rate * dt, st.q, cap - st.n)
                st.q -= d
                st.n += d
        elif phase < p.green_nb + p.green_left:
            # ③ 左转相位：直接由到达决定，只看链路还剩多少空间
            if st.n < cap:
                d = min(left_rate * dt, p.lam_left(t) * dt, cap - st.n)
                st.n += d

        # ④ 新到达（只有直行进主队列；左转不建队，见上）
        st.q += p.lam_nb(t) * dt
        rec.append((t, st.q, st.n))
        t += dt
    return rec


def smooth(rec, win: float | None = None):
    """按灯周期滑动平均，消掉 Q 在红/绿之间的锯齿。

    返回 [(t, 队列米数, 链路车数), ...]。

    队列米数 = 车数 × PARK（**单列**）。灯南两辆车并排，但「队尾 404m」
    量的是主车道那一列 —— 侧车道被保安卡在红绿灯，根本没有 404m 那么长。
    旧版除以 2，等于假设两条队一样长。

    win 默认取一个完整信号周期。窗口不整除周期会造成采样混叠：
    旧版 100s 窗口撞上 106s 周期，把「链路格」搅成了 1/20/15/21 这种跳变。
    """
    win = 106.0 if win is None else win
    dt = 1 / 3600
    step = max(1, int(round(win / 3600 / dt)))
    pref = [0.0]
    for r in rec:
        pref.append(pref[-1] + r[1] * PARK)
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

    下界不能取 mu_merge —— λ 是总需求，而真正决定队列的瓶颈有两处，
    其中直行那一处按 (1−f_left) 折算后只有 cap_nb = 1358。
    取 min(μ, cap_nb/f_nb) 作为「无论如何都不会积压」的下界，
    否则二分会被卡在边界上，返回一个明显不合观测的值。
    """
    target = p.q_target if target is None else target
    t_target = p.t_peak if t_target is None else t_target
    if lo is None:
        lo = min(p.mu_merge, p.cap_nb / p.f_nb) - 1.0

    def q_at(peak: float) -> float:
        pp = Params(**{**p.__dict__, "lam_peak": peak})
        return at(smooth(simulate(pp)), t_target)[1]

    for _ in range(40):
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
    """车数 → 队尾米数。一列，每辆 7m。"""
    return cars * PARK


def cars_per_hour_over(n: float, mu: float) -> float:
    """n 辆车以 μ 的速率全部通过所需分钟数。"""
    return n / mu * 60


def sweep_f_left(fs=None, t_a: float = 7 + 50 / 60,
                 t_b: float = 8 + 5 / 60) -> list[dict]:
    """扫 f_left，看平台期队列的漂移，反解出「钉住」对应的取值。

    判别原理：平台期 λ_on = 1650 与合流能力相等，此时队列的变化率完全由
    直行相位决定。直行需求 1650·(1−f_left) 与 cap_nb = 1358 的差，
    就是平台期每天多出来（或少下去）的流量。

    漂移最接近 0 的那个 f_left，就是观测「稳定堵在那」对应的取值。
    """
    fs = [i / 100 for i in range(12, 27)] if fs is None else fs
    out = []
    for f in fs:
        p = Params(f_left=f)
        lp = fit_lambda_peak(p, hi=2600.0)
        pp = Params(**{**p.__dict__, "lam_peak": lp})
        s = smooth(simulate(pp))
        a, b = at(s, t_a)[1], at(s, t_b)[1]
        out.append({"f_left": f, "lam_peak": round(lp),
                    "q_a": round(a), "q_b": round(b), "drift": round(b - a)})
    return out


def best_f_left(**kw) -> dict:
    """漂移绝对值最小的 f_left —— 用平台期观测反解出来的那一个。"""
    rows = sweep_f_left(**kw)
    return min(rows, key=lambda r: abs(r["drift"]))


def ridge(target: float, t: float, base: Params | None = None,
          f_lo: float = 0.14, f_hi: float = 0.34, n: int = 11) -> list[dict]:
    """简并脊线：扫 f_left，每次反解出能命中 target 的 λ_peak。

    为什么会有这条线
    ----------------
    模型有两个未知量 —— λ_peak（总需求）和 f_left（左转占比）——
    而一天只能量一个数（某时刻队尾多远）。一个方程两个未知数，
    解出来的是**一条线**，不是点。线上每一点都对得上观测。

    所以「反解出 λ=1753，需求降了 3%」这种说法不成立：
    那只是把 f_left 按 0.18 钉死之后的一个切片。f_left 取 0.14 时
    λ=1580（车少、几乎都直行），取 0.30 时 λ=2209（车多、更多人去侧道），
    两个故事对同一份观测同样拟合。

    f_left 低于约 0.13 时 fit_lambda_peak 会撞到二分下界（残差不为 0），
    那种点不能算「命中」，直接跳过 —— 否则会画出一条假装收敛的尾巴。
    """
    base = Params() if base is None else base
    out = []
    for k in range(n):
        fl = f_lo + (f_hi - f_lo) * k / (n - 1)
        p = Params(**{**base.__dict__, "f_left": fl})
        try:
            lp = fit_lambda_peak(p, target=target, t_target=t)
        except Exception:
            continue
        p2 = Params(**{**base.__dict__, "f_left": fl, "lam_peak": lp})
        resid = at(smooth(simulate(p2)), t)[1] - target
        if abs(resid) > 1.0:        # 撞到二分边界，不是真命中
            continue
        out.append({"f_left": round(fl, 4), "lam_peak": round(lp),
                    "resid": round(resid, 1)})
    return out


def ridge_slope(pts: list[dict]) -> float:
    """脊线斜率：f_left 每升 1 个百分点，为维持同一距离需要 λ 变多少 veh/h。"""
    if len(pts) < 2:
        return float("nan")
    a, b = pts[0], pts[-1]
    return (b["lam_peak"] - a["lam_peak"]) / (b["f_left"] - a["f_left"]) / 100.0


def left_bound(pts: list[dict], p: Params | None = None,
               unprot: float = 0.55) -> dict:
    """用左转相位能力，把简并脊线**截断**成一段有限区间。

    这是整个模型里第二条独立约束 —— 也是目前唯一一条能真正压缩
    脊线的物理上限。前一条（侧道 20.9 辆）失败了，见 side_stock()。

    为什么它能截断
    --------------
    脊线上每个点代表的都是「同一份观测的另一种可能世界」。但每个可能世界
    都要付一样账：左转车也得过得去。左转断面能力只有

        cap_left = 1 车道 × 1800 veh/h × 40/106 ≈ 679 veh/h

    沿着脊线往上走，λ 和 f_left 同时变大，左转需求 λ×f_left 涨得比 λ 快，
    总会撞上 679。撞上之后那个点就不是「另一种解释」，而是**物理上做不到**。

    两种相位假设差很多
    ------------------
    保护相位（左转专用箭头，不礼让对向直行）：679 可用。
    无保护相位（圆饼灯，要让对向直行）：实际通行能力只有一半上下，
    取 unprot 系数 0.55 → 约 370。这时截断点会低得多。

    现场到底哪种，我没确认过 —— 所以两种都算出来，把不确定性摆在明面上，
    而不是挑一个好看的当结论。
    """
    p = Params() if p is None else p
    cap_prot = p.cap_left
    cap_unprot = cap_prot * unprot

    def cut(cap: float) -> dict | None:
        ok = [r for r in pts if r["f_left"] * r["lam_peak"] <= cap]
        if not ok:
            return None
        t = ok[-1]
        return {
            "cap": round(cap),
            "f_left": t["f_left"],
            "lam_peak": t["lam_peak"],
            "left_demand": round(t["f_left"] * t["lam_peak"]),
            "n_ok": len(ok),
            "n_all": len(pts),
            # 被这条约束砍掉的比例，前端用来说「脊线其实只有这么长」
            "cut_frac": round(1 - len(ok) / len(pts), 3),
        }

    return {"prot": cut(cap_prot), "unprot": cut(cap_unprot),
            "unprot_factor": unprot}


def amplifier(ts: list[float], base: Params | None = None,
              lams: list[float] | None = None) -> list[dict]:
    """放大器：λ 动一点，队列动多少。

    μ_merge = 1650 是唯一真瓶颈，而早高峰 λ 只比它高 100~200。
    在 λ≈μ 附近队列长度 ≈ (λ−μ)×时长，所以 λ 动 3% 能放大成队列动 35%。
    这是「队列短了 149m」不能直接读成「需求少了 37%」的原因。
    """
    base = Params() if base is None else base
    lams = [1700, 1750, 1800, 1850, 1900] if lams is None else lams
    out = []
    for lam in lams:
        p = Params(**{**base.__dict__, "lam_peak": float(lam)})
        sm = smooth(simulate(p))
        out.append({"lam": lam, "over": round(lam - base.mu_merge),
                    "q": [round(at(sm, t)[1]) for t in ts]})
    return out


def side_stock(p: Params, t: float) -> dict:
    """灯北链路在 t 时刻的存量拆解。

    这是今天(12-03)新增侧道观测之后必须补的一个诊断：
    模型里链路存量 n 是**两股流共用**的一个数，不区分主道/侧道。
    而现场能量到「侧道队尾排到 s=+19.9」——那是侧道单独的车数。

    若 n 基本不随 λ 变，就说明侧道观测量在当前模型里**无法**拆开
    简并的脊线。与其编一个解释，不如把这个局限直接摆出来。
    """
    rec = simulate(p)
    win = [r for r in rec if t - p.cycle / 2 / 3600 <= r[0] <= t + p.cycle / 2 / 3600]
    if not win:
        return {}
    n_pk = max(r[2] for r in win)
    return {
        "n_peak": round(n_pk, 1),
        "cap_link": round(p.cap_link, 1),
        "main_north": round(S_MERGE / PARK, 1),
        # 链路里除去「主道灯北那 24 辆」剩下的，才可能是侧道的
        "side_implied": round(max(0.0, n_pk - S_MERGE / PARK), 1),
    }