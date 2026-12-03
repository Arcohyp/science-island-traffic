# -*- coding: utf-8 -*-
"""换道博弈：插到侧车道赌一把，到底值不值。

结构（按现场实测修正）
----------------------
一条走廊，两列车，从 -404 一路并行到 +166。

    -404 队尾 ──── 0 红绿灯 ──── +80 分流点 ── +123 闸门 ── +166 合并
     主道 单列 58 辆            主道 24 格            合流 1650
     侧道 空跑，可换道          侧道 24 辆，保安封顶

两条硬约束，整个模型都由它们推出来：

  ① 换道只在 s < 0 发生。过灯后车道锁死，只能走到 +166。
  ② +166 是双车道并单车道，人工放行，总能力 1650 veh/h。

由 ① 和 ② 立刻得到一个反直觉的结论：**走侧道本身不产生任何收益。**
它和主道一样要过 +166 那个口子，还要多付一次 404m 的空跑。
唯一的收益来源是 —— 在南段找到主道车流的间隙，插回去，跳过前面那一截。

    插得回去 = 赚；插不回去 = 净亏一次空跑。

所以这一节算的不是「哪条队快」，而是一张彩票：
    中奖  → 省下前面那一截的排队时间
    没中  → 罚掉一次空跑

上一版错在把两条道当成两条等长的独立队列（各 12 格），
于是「份额」变成了容量分配问题，锁死在 1:1。真实情况是：
主道 570m 排满、侧道 166m 封顶，份额只能由长度比决定（≈23%）。
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

# ---------------------------------------------------------------- 几何与能力
CELL = 7.0            # 一格 = 一个车位 (m)
S_TAIL = -404.0       # 队尾（主车道）
S_LIGHT = 0.0         # 红绿灯：换道分界线
S_SPLIT = 80.0        # 分流点
S_GATE = 123.0        # 闸门，左右两道都抬杆
S_MERGE = 166.0       # 双车道并单车道
L_ZONE = S_LIGHT - S_TAIL          # 404m 可换道段
L_SIDE_Q = S_MERGE - S_LIGHT       # 166m 侧道封顶长度

MU = 1650.0           # +166 合并总能力 (veh/h)
V_FREE = 35.0 / 3.6   # 侧道空跑速度 (m/s)，35 km/h，有非机动车干扰
T_RUN = L_ZONE / V_FREE            # 空跑 404m 的时间 (s)

# 观测：主道一直排到 -404，侧道封在红绿灯
N_MAIN = (S_MERGE - S_TAIL) / CELL   # 570m = 81 辆
N_SIDE = L_SIDE_Q / CELL             # 166m = 24 辆
N_TOT = N_MAIN + N_SIDE


def share(n_main: float = N_MAIN, n_side: float = N_SIDE) -> float:
    """侧道拿到的合流份额。

    均衡时两道等待必须相等，而等待 = 本道车数 / 本道份额，
    所以份额 = 本道车数 / 总车数。这是**观测反解**，不是假设。

    上一版锁死 50%，等价于假设侧道也排 570m —— 那正是"两队一样长"。
    """
    return n_side / (n_main + n_side)


def waits(n_main: float = N_MAIN, n_side: float = N_SIDE, mu: float = MU):
    """两条队的排队耗时 (s)，不含空跑。"""
    f = share(n_main, n_side)
    return n_main / ((1 - f) * mu) * 3600.0, n_side / (f * mu) * 3600.0


# ---------------------------------------------------------------- 个体策略
@dataclass
class Payoff:
    """一个想插队的司机，三种走法的耗时 (s)，都从队尾算起。"""
    stay_main: float      # 老实排主道
    side_fail: float      # 走侧道，插不回去，一路到 +166
    side_ok: float        # 走侧道，在 s 处插回主道
    s_insert: float       # 插入位置

    @property
    def gain_if_insert(self) -> float:
        return self.stay_main - self.side_ok

    @property
    def loss_if_fail(self) -> float:
        return self.side_fail - self.stay_main


def payoff(s_insert: float, n_main: float = N_MAIN, n_side: float = N_SIDE,
           mu: float = MU, v_free: float = V_FREE) -> Payoff:
    """在 s_insert 插回主道，三种走法各要多久。

    插入点 s 越靠北，前面剩的主道车越少，赚得越多；
    但空跑代价也随里程线性增长（很便宜，404m 才 42 秒）。
    """
    t_main, _ = waits(n_main, n_side, mu)
    f = share(n_main, n_side)
    t_side_q = n_side / (f * mu) * 3600.0

    ahead = (S_MERGE - s_insert) / CELL          # 插入后前面还有几辆
    run = (s_insert - S_TAIL) / v_free           # 空跑到插入点
    return Payoff(
        stay_main=t_main,
        side_fail=(S_MERGE - S_TAIL) / v_free + t_side_q,
        side_ok=run + ahead / ((1 - f) * mu) * 3600.0,
        s_insert=s_insert,
    )


def best_case(n_main: float = N_MAIN, n_side: float = N_SIDE, mu: float = MU) -> Payoff:
    """最理想：就在红绿灯南侧插进去。"""
    return payoff(-CELL, n_main, n_side, mu)


def worst_case(n_main: float = N_MAIN, n_side: float = N_SIDE, mu: float = MU) -> Payoff:
    """最差：刚出队尾就插（等于没插）。"""
    return payoff(S_TAIL + CELL, n_main, n_side, mu)


# ---------------------------------------------------------------- 插入成功率
def p_insert(q_gap: float, span: float = L_ZONE) -> float:
    """一路扫过去，至少找到一个可用间隙的概率。

    q_gap 是"每米遇到一个可用间隙"的概率。用独立伯努利近似 ——
    真实间隙会成串出现（车流是离散的团），但一阶近似够用，
    而且这个参数最后是用观测反解的，不是拍的。
    """
    return 1.0 - (1.0 - q_gap) ** span


def breakeven_q(n_main: float = N_MAIN, n_side: float = N_SIDE,
                mu: float = MU) -> float:
    """让"赌一把"的期望收益刚好为零的那个 q_gap。

    中奖概率 p、中奖省 G、失败亏 C：p·G = (1-p)·C
    取中奖收益为最好情况（插在灯南），失败的损失是固定的。
    """
    b, w = best_case(n_main, n_side, mu), worst_case(n_main, n_side, mu)
    g = b.gain_if_insert
    c = w.loss_if_fail
    # 中奖位置取平均（均匀分布下插入点约在中段）
    g_avg = (b.gain_if_insert + w.gain_if_insert) / 2
    if g_avg + c <= 0:
        return 0.0
    p_req = c / (g_avg + c)
    if p_req >= 1.0:
        return 1.0
    # p = 1-(1-q)^L  →  q = 1-(1-p)^(1/L)
    return 1.0 - (1.0 - p_req) ** (1.0 / L_ZONE)


def simulate_lottery(q_gap: float, n: int = 40000, seed: int = 7,
                     n_main: float = N_MAIN, n_side: float = N_SIDE,
                     mu: float = MU) -> dict:
    """蒙一次卡洛：n 个司机各自决定赌不赌，赌的各自抽插入位置。

    返回期望耗时、中奖率、以及"赌"相对"不赌"的净收益。
    """
    rng = random.Random(seed)
    t_main, _ = waits(n_main, n_side, mu)
    f = share(n_main, n_side)
    t_side_q = n_side / (f * mu) * 3600.0
    t_fail = (S_MERGE - S_TAIL) / V_FREE + t_side_q

    ok = 0
    sum_ok = 0.0
    sum_all = 0.0
    for _ in range(n):
        # 扫 404m，第一个可用间隙就插
        hit = None
        for k in range(int(L_ZONE)):
            if rng.random() < q_gap:
                hit = S_TAIL + k
                break
        if hit is None:
            sum_all += t_fail
        else:
            ahead = (S_MERGE - hit) / CELL
            t = (hit - S_TAIL) / V_FREE + ahead / ((1 - f) * mu) * 3600.0
            ok += 1
            sum_ok += t
            sum_all += t
    return {
        "q_gap": q_gap,
        "p": ok / n,
        "t_side_expect": sum_all / n,
        "t_side_if_ok": sum_ok / ok if ok else float("nan"),
        "t_main": t_main,
        "net": t_main - sum_all / n,     # >0 = 赌划算
    }


def solve_q_from_obs(n_main: float = N_MAIN, n_side: float = N_SIDE,
                     mu: float = MU) -> float:
    """用观测反解 q_gap —— 走的是守恒，不是调参。

    侧道里那 24 辆不是凭空来的：它是"想插但没插成"的库存。
    稳态下侧道的出口就是 +166 给它的份额（372 veh/h），所以

        进入侧道的速率 × (1 − p) = 372 veh/h

    而进入速率不可能超过整条走廊的需求（1812），于是

        1 − p ≥ 372/1812 = 20.5%   →   p ≤ 79.5%

    这是**上界**，由观测硬约束出来，不依赖任何主观参数。
    把 p 换算成 q 得到 q 的上界；真正的 q 在这之下。
    """
    f = share(n_main, n_side)
    q_side = f * mu                       # 侧道必须通过的流量
    q_total = 1812.0                      # 反解需求峰值，见 traffic_model.meta.lambda_peak
    p_max = 1.0 - q_side / q_total
    return 1.0 - (1.0 - p_max) ** (1.0 / L_ZONE)


def p_upper_bound(n_main: float = N_MAIN, n_side: float = N_SIDE,
                  mu: float = MU) -> float:
    """侧道库存 24 辆给出的插入成功率上界。"""
    return p_insert(solve_q_from_obs(n_main, n_side, mu))


# ---------------------------------------------------------------- 系统层
def single_lane(mu_one: float = MU, n_tot: float = N_TOT) -> dict:
    """对照情景：不给右侧分流（只用职工车道一个口）。

    通过量不变（瓶颈还是 +166 那道单车道），但所有车只能排一列。

    口径必须分清，否则会算出「长 1.8 倍」这种吓人的假数：
      现状主道一列 = 570m（−404 → +166，81 辆），侧道另有一列 166m；
      取消分流后所有人排一列 = 105 × 7 = 735m，从 +166 往南铺到 −569。

    所以队尾是从 −404 **南移 165m**（对应灯南那段从 404→569，+41%），
    而不是「404 变 735」—— 404 只是灯南的那一截，不是整列的长度。
    """
    t = n_tot / mu_one * 3600.0
    col_m = n_tot * CELL                     # 单列总长 = 735m
    tail_s = S_MERGE - col_m                 # 队尾里程 = 166 − 735 = −569
    return {"mu": mu_one, "wait": t,
            "tail_m": tail_s,                # 队尾 s 里程（负数，灯南）
            "col_m": col_m,                  # 一列总长
            "south_m": -tail_s,              # 灯南段长度 569m
            "delta_m": abs(tail_s - S_TAIL), # 相对现状再往南 165m
            "n_tot": n_tot}


def lane_queue_note() -> str:
    return (f"主道 {S_MERGE - S_TAIL:.0f}m 排满 = {N_MAIN:.0f} 辆；"
            f"侧道封顶 {L_SIDE_Q:.0f}m = {N_SIDE:.0f} 辆")


# ---------------------------------------------------------------- 报告
def analysis() -> dict:
    """把这一节要用的数字一次算全，供 report.py 导出到网页。"""
    t_main, t_side = waits()
    b, w = best_case(), worst_case()
    q_req = breakeven_q()

    # 敏感性：插入成功率从 0 到 1
    curve = []
    for p in (0.0, 0.1, 0.2, 0.3, 0.5, 0.7, 0.9, 1.0):
        g_avg = (b.gain_if_insert + w.gain_if_insert) / 2
        net = p * g_avg - (1 - p) * w.loss_if_fail
        curve.append({"p": p, "net": round(net, 1)})

    # 门槛：净收益刚好为 0 时的 p
    g_avg = (b.gain_if_insert + w.gain_if_insert) / 2
    p_req = w.loss_if_fail / (g_avg + w.loss_if_fail)

    # 插入位置剖面
    prof = []
    for s in (-404, -350, -300, -250, -200, -150, -100, -50, -7):
        pf = payoff(s)
        prof.append({"s": s, "run": round((s - S_TAIL) / V_FREE, 1),
                     "wait": round(pf.side_ok, 1),
                     "gain": round(pf.gain_if_insert, 1)})

    single = single_lane()

    return {
        "n_main": round(N_MAIN), "n_side": round(N_SIDE), "n_tot": round(N_TOT),
        "share": round(share(), 4),
        "mu_main": round((1 - share()) * MU), "mu_side": round(share() * MU),
        "t_main": round(t_main, 1), "t_side_queue": round(t_side, 1),
        "t_run": round(T_RUN, 1),
        "stay_main": round(b.stay_main, 1),
        "side_fail": round(b.side_fail, 1),
        "side_ok_at_light": round(b.side_ok, 1),
        "gain_best": round(b.gain_if_insert, 1),
        "loss_fail": round(w.loss_if_fail, 1),
        "q_breakeven": round(q_req, 7),
        "p_req": round(p_req, 3),
        "p_upper": round(p_upper_bound(), 3),
        "curve": curve,
        "profile": prof,
        "single": {"mu": single["mu"], "wait": round(single["wait"], 1),
                   "tail_m": round(single["tail_m"]),
                   "col_m": round(single["col_m"]),
                   "south_m": round(single["south_m"]),
                   "delta_m": round(single["delta_m"])},
    }


def main() -> None:
    BAR = "=" * 88
    a = analysis()
    print(BAR)
    print("换道博弈：插到侧车道赌一把，到底值不值")
    print(BAR)
    print(f"""
  走廊结构（全程并行，换道只在灯南）

    {S_TAIL:+.0f} 队尾 ────── {S_LIGHT:+.0f} 红绿灯 ────── {S_MERGE:+.0f} 合并
      主道 单列 {a['n_main']} 辆             主道 24 格
      侧道 空跑 {L_ZONE:.0f}m，可换道        侧道 {a['n_side']} 辆（保安封顶 {L_SIDE_Q:.0f}m）
                                            合流 {MU:.0f} veh/h ← 唯一瓶颈

  两条硬约束推出一个反直觉的结论：
    · 过了灯，车道就锁死了 —— 不能从侧道再回主道
    · 两条道最后都要过 +166 那个口子，谁也没特权""")

    print("\n" + "-" * 88)
    print("一、先算清份额：不是 50%，是观测直接反解出来的")
    print("-" * 88)
    print(f"""  均衡时两条队的等待必须相等，于是
        份额 = 本道车数 / 总车数 = {a['n_side']}/{a['n_tot']} = {a['share']:.1%}
    主道 {a['mu_main']} veh/h，侧道 {a['mu_side']} veh/h。

  这不是假设，是**观测**。如果我硬说份额是 50%，等于说侧道也得排到 570m ——
  那就是"两队一样长"，正好是你发现的那个错。
  你看到的侧道只有 166m，所以它只能拿到 {a['share']:.0%}。""")

    print("\n" + "-" * 88)
    print("二、走侧道本身是亏的，而且亏得很精确")
    print("-" * 88)
    print(f"""  老实排主道：        {a['stay_main']:6.0f} 秒
  走侧道，插不回去：  {a['side_fail']:6.0f} 秒   ← 净亏 {a['loss_fail']:+.0f} 秒

  为什么"排队时间相等、总耗时却更久"？因为份额是**照车数比例**分的：
    主道 {a['n_main']} 辆 ÷ 主道份额 = 侧道 {a['n_side']} 辆 ÷ 侧道份额
  两边的等待被这条等式锁在一起，一秒钟都不差。
  侧道多的那一截，纯粹是它要把 {S_MERGE - S_TAIL:.0f}m 空着跑一遍（{a['loss_fail']:.0f} 秒）。

  **纯排队模型里，侧道永远更慢，慢得刚好等于一次空跑。**""")

    print("\n" + "-" * 88)
    print("三、全部收益都在「插得回去」上：插在灯南能省多少")
    print("-" * 88)
    print(f"  {'插入位置':>10}{'空跑 s':>9}{'总耗时 s':>10}{'相对主道':>10}")
    print("  " + "-" * 42)
    for r in a["profile"]:
        print(f"  {r['s']:>8.0f}m{r['run']:>9.1f}{r['wait']:>10.1f}{r['gain']:>+10.1f}")
    print(f"""
  越靠北插越赚，因为前面剩的主道车越少；而空跑很便宜（404m 才 {a['t_run']:.0f} 秒）。
  最理想是在灯南插进去，省 {a['gain_best']:.0f} 秒 —— 等于一次空跑的时间还多。
  刚出队尾就插，等于没插（省 {a['profile'][0]['gain']:.0f} 秒，白跑一趟）。

  这就是全部的秘密：**侧道的价值不在"排得短"，在"能跳队"。**""")

    print("\n" + "-" * 88)
    print("四、于是它变成一张彩票")
    print("-" * 88)
    print(f"  {'插入成功率':>12}{'期望净收益 s':>14}  判定")
    print("  " + "-" * 46)
    for c in a["curve"]:
        verdict = "划算" if c["net"] > 0 else "亏本"
        print(f"  {c['p']:>12.0%}{c['net']:>+14.0f}  {verdict}")
    print(f"""
  门槛是 {a['p_req']:.0%}：成功率过不了这个数，赌就是亏的。

  这个门槛可以拿观测去卡。侧道里那 {a['n_side']} 辆是"想插没插成"的库存，
  稳态下侧道出口就是它分到的 {a['mu_side']} veh/h，所以

      进入侧道的速率 × (1 − p) = {a['mu_side']}

  进入速率再大也大不过整条走廊的需求 1812，于是 p ≤ {a['p_upper']:.0%}。
  也就是说：**成功率有个理论天花板 {a['p_upper']:.0%}，但它到底落在门槛之上还是之下，
  只有现场能定。** 这正是这个模型唯一还没被观测钉死的地方。""")

    print("\n" + "-" * 88)
    print("五、你怀疑的那件事：不给右侧分流，是不是更好")
    print("-" * 88)
    s = a["single"]
    print(f"""  关掉右侧登记道 → 只剩一个口，无合流、无换道可能。

    通过量    {s['mu']:.0f} veh/h（不变 —— 瓶颈还是 +166 那道单车道）
    等待      {s['wait']:.0f} 秒（不变 —— 车数 ÷ 通过量）
    一列总长  {s['col_m']:.0f} 米（{a['n_tot']} 辆 × 7m）
    队尾      {s['tail_m']:.0f}（从 +{S_MERGE:.0f} 往南铺满一列）
    灯南段    {s['south_m']:.0f} 米（现状是 {abs(S_TAIL):.0f} 米）

  你的直觉对了一半：**队伍确实更长，灯南那段从 {abs(S_TAIL):.0f}m 涨到 {s['south_m']:.0f}m，
  队尾再往南推 {s['delta_m']:.0f} 米（+{s['south_m'] / abs(S_TAIL) - 1:.0%}）**。
  但"更长"不等于"更慢"：等待时间一分不差，因为通过的那个口子宽度没变。

  所以取消分流在**通过量**口径上是平的，代价是队尾从 {abs(S_TAIL):.0f}m 推到 {s['south_m']:.0f}m，
  视觉上像堵了一大截。这是典型的"看起来更糟，其实没变"，也是最容易被投诉的那类改动。""")

    print("\n" + BAR)
    print("结论")
    print(BAR)
    print(f"""  1. 份额不是 50%，是 {a['share']:.0%}（观测反解）。上一版锁死 1:1 是错的，
     那个"稳态两道差 0.0 秒"的结论建立在两队等长的假设上，作废。
  2. 走侧道本身必亏 {a['loss_fail']:.0f} 秒 —— 多付一次空跑，通过量一点没多。
  3. 唯一收益是插回主道、跳过前面那一截，最好能省 {a['gain_best']:.0f} 秒。
  4. 所以这是彩票：成功率要过 {a['p_req']:.0%} 才划算。门槛可以拿侧道库存卡出上界
     {a['p_upper']:.0%}，但要判断它落在门槛哪一侧，需要一次现场计数。
  5. 取消右侧分流：通过量和等待都不变，队尾从灯南 {abs(S_TAIL):.0f}m 推到 {s['south_m']:.0f}m
     （再往南 {s['delta_m']:.0f} 米）。你的怀疑成立，代价是更长的一条队。""")
    print(BAR)


if __name__ == "__main__":
    main()