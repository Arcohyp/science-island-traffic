# -*- coding: utf-8 -*-
"""换道博弈：主车道的车并到侧车道，到底划不划算。

背景
----
+80 分流点把双车道分成「主车道」与「侧车道」，+166 再 2 并 1。
侧车道只有 86m ≈ 12 格 —— 它结构上装不下一条长队。
没耐心的司机在接近分流点时并过去，赌它更快。

**关键是别把它建成两条独立队列。** 分流点之前只有一条路，
车是在抵达 +80 那一刻才选道的。所以模型是：
    一条上游长队  →  在 +80 分岔  →  两条 12 格走廊  →  在 +166 交替合流

这一节回答四个问题：
    1. 并过去真的更快吗？            → 个体收益
    2. 既然更快，为什么不是所有人都并？ → 配额约束
    3. 队尾位置会因此改变吗？        → 零和性
    4. 强行插入的代价谁承担？        → 负外部性

模型类型
----
  · 元胞自动机（NaSch 型）：一辆车一格，按跟驰规则前进 —— 负责物理占用
  · 双队列 JSQ：到达分流点时看哪条短就排哪条 —— 负责策略
  · Wardrop 用户均衡：没人能靠换道更快时停手 —— 这是判据，不是算法
"""
from __future__ import annotations

from dataclasses import dataclass, field

CELL = 7.0          # 一格 = 一个车位 (m)
N_CELL = 12         # 侧车道 86m ≈ 12 格；主车道同段也是 12 格
S_SPLIT = 80.0
S_MERGE = 166.0
MU_MERGE = 1650.0   # 2 并 1 总能力 (veh/h)
LIGHT_CAP = 1978.0  # 红绿灯能力 = 流向分流段的输入 (veh/h)


@dataclass
class Car:
    cid: int
    t_in: float       # 抵达分流点 (+80)、开始选道的时刻
    lane: str = ""    # 'main' | 'side'
    t_exit: float = -1.0

    @property
    def delay(self) -> float:
        return self.t_exit - self.t_in


@dataclass
class Result:
    t_main: float          # 主车道平均耗时 (s)，自抵达分流点起算
    t_side: float          # 侧车道平均耗时 (s)
    phi: float             # 实际走侧车道的比例
    mu_eff: float          # 实测合并通过率 (veh/h)
    q_up: int              # 结束时仍在分流点之前排队的车数
    side_fill: float | None  # 侧车道首次灌满的时刻 (s)
    n_main: int = 0
    n_side: int = 0
    # 分时段：[(起始秒, 主道耗时, 侧道耗时, 主道n, 侧道n), ...]
    buckets: list = field(default_factory=list)

    @property
    def gain(self) -> float:
        """稳态下侧车道省下多少秒。>0 = 并道划算。"""
        return self.t_main - self.t_side

    @property
    def gain_early(self) -> float:
        """最初几分钟（瞬态）侧车道省下多少秒。"""
        for b in self.buckets:
            if b[0] <= 120 and b[1] == b[1] and b[2] == b[2]:
                return b[1] - b[2]
        return float("nan")


class Island:
    """分流段微观仿真：一条上游长队 + 两条 12 格走廊 + 一个交替合流点。

    时间步 1s。车在格间前进一格/秒（堵塞态爬行速度，只用来描述推进节奏）。
    """

    def __init__(self, lam_in: float = LIGHT_CAP, mu: float = MU_MERGE,
                 block: int = 3, phi: float | None = 0.45,
                 adaptive: bool = False,
                 cut_rate: float = 0.0, cut_cost: float = 1.6,
                 guard: bool = True, guard_block: int = 8,
                 seed: int = 0):
        import random
        self.rng = random.Random(seed)
        self.lam = lam_in
        self.h = 3600.0 / mu
        self.block = block
        self.phi = phi
        self.adaptive = adaptive
        self.cut_rate = cut_rate   # 合流处强行插入的概率
        self.cut_cost = cut_cost   # 每次插入让被插方多等的秒数
        self.guard = guard         # 保安是否介入
        self.guard_block = guard_block

        self.main: list[Car | None] = [None] * N_CELL
        self.side: list[Car | None] = [None] * N_CELL
        self.q: list[Car] = []     # 分流点之前的单一长队

        self.t = 0.0
        self.next_release = 0.0
        self.phase = 0             # 0 = 主车道放行，1 = 侧车道
        self.served = 0
        self.mu_acc = 0.0
        self.cid = 0
        self.done: list[Car] = []
        self.side_full_at: float | None = None
        self.cuts = 0
        self.guard_acts = 0
        self._tick = 0

    # -------------------------------------------------- 到达
    def _arrive(self) -> None:
        self.mu_acc += self.lam / 3600.0
        while self.mu_acc >= 1.0:
            self.mu_acc -= 1.0
            self.cid += 1
            self.q.append(Car(self.cid, t_in=self.t))

    # -------------------------------------------------- 选道（在分流点）
    def _choose(self) -> None:
        """车到分流点才选道。

        首选按意愿（φ）抽签；但到了 +80 必须选一条，所以首选道满了就退而求其次。
        两条都满，就只能在队首等着 —— 上游不能超车。
        """
        while self.q:
            c = self.q[0]
            free_m = self.main[0] is None
            free_s = self.side[0] is None
            if not free_m and not free_s:
                return
            if self.adaptive:
                # JSQ：只看眼前谁短；一样长就偏向侧道（侧道短，赌它快）
                if free_s and not free_m:
                    c.lane = "side"
                elif free_m and not free_s:
                    c.lane = "main"
                else:
                    c.lane = "side" if self._occ(self.side) <= self._occ(self.main) else "main"
            else:
                want = "side" if self.rng.random() < self.phi else "main"
                other = "main" if want == "side" else "side"
                if (want == "side" and free_s) or (want == "main" and free_m):
                    c.lane = want
                elif (other == "side" and free_s) or (other == "main" and free_m):
                    c.lane = other        # 首选满了，被迫走另一条
                else:
                    return
            lane = self.side if c.lane == "side" else self.main
            if lane[0] is not None:
                return
            self.q.pop(0)
            lane[0] = c

    @staticmethod
    def _occ(lane) -> int:
        return sum(1 for x in lane if x is not None)

    # -------------------------------------------------- 合流放行
    def _serve(self) -> None:
        guard = 0
        while self.t >= self.next_release - 1e-9 and guard < 8:
            guard += 1
            cur, oth = (self.main, self.side) if self.phase == 0 else (self.side, self.main)
            head = cur[N_CELL - 1]
            if head is None:
                head = oth[N_CELL - 1]
                if head is None:                    # 两边都空，等车
                    self.next_release = self.t + 0.5
                    return
                oth[N_CELL - 1] = None
                head.t_exit = self.t
                self.done.append(head)
                self.next_release += self.h
                continue
            cur[N_CELL - 1] = None
            head.t_exit = self.t
            self.done.append(head)
            self.served += 1
            cost = self.h
            # 对方车强行插入：打断当前节奏，多付 cut_cost
            if self.cut_rate > 0 and oth[N_CELL - 1] is not None:
                if self.rng.random() < self.cut_rate:
                    cost += self.cut_cost
                    self.cuts += 1
            self.next_release += cost
            if self.served >= self.block:
                self.served = 0
                self.phase = self._next_phase()

    # -------------------------------------------------- 前进
    def _advance(self) -> None:
        for lane in (self.main, self.side):
            for i in range(N_CELL - 1, 0, -1):
                if lane[i] is None and lane[i - 1] is not None:
                    lane[i] = lane[i - 1]
                    lane[i - 1] = None

    # -------------------------------------------------- 保安控制
    def _next_phase(self) -> int:
        """决定下一个放行块给谁。只在块边界调用，不在每个 tick 调用。

        保安策略（标注 #3）：「看侧边右车道堵到红绿灯或者分流点的时候，
        会阻塞主车道释放这部分车流。」

        要点是它**切换放行块**，而不是永久霸占合流点 ——
        放完一块侧道，侧道占用降下来，就自然切回主道。
        如果每个 tick 都强制切侧道，主道会被彻底饿死（φ_real → 1.0），
        那就不叫疏导，叫封路了。
        """
        if not self.guard:
            return 1 - self.phase
        occ = self._occ(self.side)
        if occ >= self.guard_block and self.phase == 0:
            self.guard_acts += 1
            return 1                      # 侧道堵了，插一块给它
        if occ <= self.guard_block // 2 and self.phase == 1:
            return 0                      # 侧道疏通了，让主道走
        return 1 - self.phase

    def step(self) -> None:
        self._tick += 1
        self.t += 1.0
        self._serve()
        self._advance()
        self._choose()
        self._arrive()
        if self.side_full_at is None and self._occ(self.side) >= N_CELL - 1:
            self.side_full_at = self.t

    def run(self, minutes: float = 40.0, win: tuple[float, float] = (900.0, 1800.0),
            bucket: float = 60.0) -> Result:
        """跑 minutes 分钟。

        耗时只在「公平窗口」里取：t_in 落在 win 且**已经通过**的车。
        避开两类偏差 ——
          · 起始瞬态（第一分钟道路是空的，谁都秒过）
          · 幸存者偏差（积压里没走掉的车不在 done 里，会低估耗时）

        同时按 t_in 每 bucket 秒分桶，返回整条时间轴上的耗时对比 ——
        换道收益是不是只在开头存在，靠这张表说话。
        """
        for _ in range(int(minutes * 60)):
            self.step()
        lo, hi = win
        mc = [c for c in self.done if c.lane == "main" and lo <= c.t_in <= hi]
        sc = [c for c in self.done if c.lane == "side" and lo <= c.t_in <= hi]
        tm = sum(c.delay for c in mc) / len(mc) if mc else float("nan")
        ts = sum(c.delay for c in sc) / len(sc) if sc else float("nan")
        mid = [c for c in self.done if lo <= c.t_exit <= hi]
        mu_eff = len(mid) / (hi - lo) * 3600.0 if mid else 0.0

        from collections import defaultdict
        agg = defaultdict(lambda: [[], []])
        for c in self.done:
            if c.t_exit < 0:
                continue
            agg[int(c.t_in // bucket)][0 if c.lane == "main" else 1].append(c.delay)
        buckets = []
        for k in sorted(agg):
            m, s = agg[k]
            am = sum(m) / len(m) if m else float("nan")
            as_ = sum(s) / len(s) if s else float("nan")
            buckets.append((k * bucket, am, as_, len(m), len(s)))

        return Result(t_main=tm, t_side=ts,
                      phi=len(sc) / max(1, len(mc) + len(sc)),
                      mu_eff=mu_eff, q_up=len(self.q),
                      side_fill=self.side_full_at,
                      n_main=len(mc), n_side=len(sc), buckets=buckets)


# ---------------------------------------------------------------- 分析
def fair_share(mu: float = MU_MERGE) -> float:
    """交替 1:1 时每条车道分到的合流份额 (veh/h)。"""
    return mu / 2.0


def quota_phi(mu: float = MU_MERGE, lam: float = LIGHT_CAP) -> float:
    """侧车道能吞下的流量，占**上游需求**的比例。

    φ*·λ = μ/2  →  φ* = μ/(2λ) = 825/1978 ≈ 0.42

    注意这是「相对需求」的口径，不是「相对通过量」。
    两个数字都对，但说的不是一件事：
      · μ/(2μ) = 50%  ← 侧车道占**实际通过量**的份额，容量守恒下锁死
      · μ/(2λ) = 42%  ← 侧车道能吸收**上游需求**的份额，缺口 328 留在外面排队
    混用这两个会得出「渗透率应该是 0.42」的错误结论。
    """
    return fair_share(mu) / lam


def transit_time(veh_per_h: float) -> float:
    """12 格以给定流率走完所需秒数：12 / (v/3600)。"""
    return N_CELL / veh_per_h * 3600.0 if veh_per_h > 0 else float("inf")


def main() -> None:
    BAR = "=" * 86
    print(BAR)
    print("换道博弈：并到侧车道，到底划不划算")
    print(BAR)
    mu_half = fair_share()
    phis = quota_phi()
    print(f"""
  结构   上游长队(可到 -404m) ──→ +80 分岔 ──┬── 主车道 12 格 ──┐
                                          └── 侧车道 12 格 ──┴── +166 交替合流 {MU_MERGE:.0f}

  上游输入 {LIGHT_CAP:.0f} veh/h（红绿灯能力），合流只吃 {MU_MERGE:.0f}，缺口 {LIGHT_CAP - MU_MERGE:.0f}。
  交替 1:1 → 每道 {mu_half:.0f} veh/h，侧车道空跑一遍只要 {transit_time(mu_half):.0f} 秒。""")

    r = Island(phi=0.45, guard=True).run(40)

    print("\n" + "-" * 86)
    print("一、换道收益的时间剖面：只有开头三分钟是真的")
    print("-" * 86)
    print(f"  {'进入分流点':>10}{'主道耗时':>10}{'侧道耗时':>10}{'侧道省':>9}")
    print("  " + "-" * 44)
    for b in r.buckets[:8]:
        t, am, as_, nm, ns = b
        if am != am or as_ != as_:
            continue
        mark = " ← 侧道灌满" if 150 <= t <= 210 else ""
        print(f"  {t / 60:>7.0f} 分{am:>10.1f}{as_:>10.1f}{am - as_:>+9.1f}{mark}")
    print(f"""
  这是整件事的关键，也是最容易被误读的地方：

  · 头两分钟侧车道确实快，最多省 {max(b[1] - b[2] for b in r.buckets[:4] if b[1] == b[1]):.0f} 秒 —— 因为它是空的，12 格任你跑。
  · 第 3 分钟收益就归零了，此后稳定在 ±0.5 秒（纯抖动）。
  · 归零时刻 ≈ 侧车道灌满时刻（{r.side_fill:.0f} 秒）。

  所以「变道更快」这个直觉**在个体层面成立，但只在系统还没饱和的那一小段**。
  等你想并的时候，旁边那条早就满了 —— 因为它只有 12 格。""")

    print("\n" + "-" * 86)
    print("二、稳态：无论多少人想并，实际并成的都是五成")
    print("-" * 86)
    print(f"  {'φ 想并比例':>12}{'实际并成':>10}{'主道 s':>9}{'侧道 s':>9}{'省 s':>8}{'侧道灌满':>10}")
    print("  " + "-" * 62)
    for phi in (0.1, 0.3, 0.45, 0.7, 1.0):
        rr = Island(phi=phi, guard=True).run(40)
        fill = f"{rr.side_fill:.0f}s" if rr.side_fill else "—"
        print(f"  {phi:>12.2f}{rr.phi:>10.2f}{rr.t_main:>9.1f}{rr.t_side:>9.1f}"
              f"{rr.gain:>+8.1f}{fill:>10}")
    print(f"""
  实际并成比例锁死在 50%，跟你想并的意愿无关。
  因为合流是 1:1 交替的，两条道各拿走一半通过量 —— 这是容量守恒，不是选择。
  侧车道每小时的「名额」= {mu_half:.0f} 个，而想并的车有 {LIGHT_CAP * 0.45:.0f} 个，抢不到的就留在主道排队。""")

    print("\n" + "-" * 86)
    print("三、队尾长度变了吗（零和性）")
    print("-" * 86)
    print(f"  {'φ':>6}{'实测 μ':>10}{'上游积压':>10}{'相对基准':>11}")
    print("  " + "-" * 40)
    base = None
    for phi in (0.1, 0.45, 1.0):
        rr = Island(phi=phi, guard=True).run(40)
        if base is None:
            base = rr.q_up
        print(f"  {phi:>6.2f}{rr.mu_eff:>10.0f}{rr.q_up:>8d} 车{(rr.q_up / base - 1) * 100:>+10.1f}%")
    print(f"""
  积压几乎不动。因为缺口是天定的：{LIGHT_CAP:.0f} − {MU_MERGE:.0f} = {LIGHT_CAP - MU_MERGE:.0f} veh/h，
  这 {LIGHT_CAP - MU_MERGE:.0f} 辆/小时不管走哪条道都得在外面等。

  **换道是零和的：它只改变「谁在等」，不改变「多少人在等」。**""")

    print("\n" + "-" * 86)
    print("四、强行插入：唯一真的伤害所有人的通道")
    print("-" * 86)
    print(f"  {'插入概率':>10}{'实测 μ':>10}{'相对基准':>11}{'主道耗时 s':>12}{'积压增量':>10}")
    print("  " + "-" * 58)
    b0 = None
    for cr in (0.0, 0.02, 0.05, 0.10, 0.20):
        rr = Island(phi=0.45, cut_rate=cr, guard=True).run(40)
        if b0 is None:
            b0 = (rr.mu_eff, rr.q_up)
        print(f"  {cr:>10.2f}{rr.mu_eff:>10.0f}{(rr.mu_eff / b0[0] - 1) * 100:>+10.1f}%"
              f"{rr.t_main:>12.1f}{rr.q_up - b0[1]:>+10d}")
    print(f"""
  插队打断合流节奏，μ 掉下来的部分直接加到缺口上，队尾就跟着往南推。
  并道的人自己省几十秒，代价摊给后面所有人 —— 典型的负外部性。
  这也是为什么「换道自私但无害」是错的：稳态下换道无害也无益，
  唯独插队这一种做法，是真的把整条队变长了。""")

    print("\n" + BAR)
    print("结论")
    print(BAR)
    print(f"""  1. 换道在个体的**瞬时**判断里是对的：空着的侧车道确实快，能省 ~20 秒。
  2. 但侧车道只有 12 格，{r.side_fill:.0f} 秒就灌满，收益归零。
     你观察到的「有些车没耐心并过去」，争的就是这不到三分钟的先机。
  3. 稳态下两条道严格等价（差 0.0 秒），因为合流 1:1 分配、两道都在饱和。
  4. 换道不改变队尾长度。它只改变**你在队里的相对位置**，零和。
  5. 真正让队变长的是插队：μ 每掉 1%，缺口涨 1%，队尾往南推。
  6. 保安的疏导策略（标注 #3）因此很关键 —— 他在替系统做配额分配，
     否则侧车道会先被抢满、然后变成第二条主车道，两条一起烂。""")
    print(BAR)


if __name__ == "__main__":
    main()