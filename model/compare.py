# -*- coding: utf-8 -*-
"""两次观测之间「差在哪」—— 守恒分解。

    python model/compare.py                  # 最近两条观测对比
    python model/compare.py 2026-12-02 2026-12-03

为什么需要这个脚本
------------------
单点观测只能反解一个 λ_peak，看不出「为什么今天的队列比昨天短」。
但走廊内的车数是守恒的：

    主道灯南 + 主道灯北 + 侧道 = 常数（同一时刻）

所以主道的「变短」只有两个来源：

    ① 侧道多吸走了（别人插队）  → 主道短、总数不少
    ② 总数本来就少（到得早）    → 主道短、总数也少

两者都表现为「主道变短」，不拆开就会归错因。这就是本脚本的全部目的。

符号约定：全部写成「B 相对 A 的变化」，即 B − A。
所以「主道 −18.7 辆」= 主道少了 18.7 辆，读起来和直觉一致。

关键约束：侧道排到哪**只存在于观测里**，模型推不出来。
这是每天必须现场记的参数（daily.json 的 side 字段）。
"""
from __future__ import annotations

import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent))

from traffic_model import (PARK, S_GATE, S_MERGE, S_SPLIT,
                           Params, at, simulate, smooth)

ROOT = pathlib.Path(__file__).parent.parent
DAILY = ROOT / "data" / "daily.json"
BAR = "=" * 72

N_MAIN_NORTH = S_MERGE / PARK            # 主道灯北段（0→+166）满员时的车数
SIDE_SHORT = (S_MERGE - S_SPLIT) / PARK  # 侧道只排到分流点 +80
SIDE_FULL = S_MERGE / PARK               # 侧道排到红绿灯 s=0


def hhmm_to_float(s: str) -> float:
    h, m = s.strip().split(":")
    return int(h) + int(m) / 60


def to_light_dist(o: dict) -> float:
    """统一换算到「队尾到红绿灯」的距离。

    参照物不同会差 123m（闸门在 s=+123），而一整天的队列波动只有几十米，
    所以这一层换算必须显式做，不能靠人记。
    """
    ref = o.get("ref", "light")
    if ref == "gate":
        return abs(S_GATE - float(o["dist"]))
    return float(o["dist"])


def side_cars(o: dict) -> tuple[float, str]:
    """侧道排了多少辆。

    side 字段：full=满到红绿灯 / split=只到分流点 / 数字=直接给辆数。
    缺省 "full"：高峰后期侧道基本都是满的。
    但比对时会把两种口径都算一遍，展示结论对它的敏感度 ——
    因为这是估的量，不能让它悄悄决定结论。
    """
    v = o.get("side", "full")
    if isinstance(v, (int, float)):
        return float(v), f"给定 {v:g} 辆"
    if v == "full":
        return SIDE_FULL, "满到红绿灯"
    if v == "split":
        return SIDE_SHORT, "只到分流点"
    raise ValueError(f"未知 side={v!r}，只支持 full / split / 数字")


def breakdown(o: dict) -> dict:
    """单条观测拆成三段车数。"""
    d = to_light_dist(o)
    n_side, side_tag = side_cars(o)
    return {
        "date": o["date"], "time": o["time"], "t": hhmm_to_float(o["time"]),
        "dist": d, "main_south": d / PARK, "main_north": N_MAIN_NORTH,
        "side": n_side, "side_tag": side_tag,
        "total": d / PARK + N_MAIN_NORTH + n_side,
        "raw_dist": o["dist"], "ref": o.get("ref", "light"),
    }


def main(argv: list[str]) -> None:
    data = json.loads(DAILY.read_text(encoding="utf-8"))
    obs = sorted(data["obs"], key=lambda o: o["date"])
    if len(obs) < 2:
        print("  至少需要 2 条观测才能比对。先用 python model/daily.py --add 记一条。")
        return

    if len(argv) >= 2:
        pick = [o for o in obs if o["date"] in (argv[0], argv[1])]
        if len(pick) != 2:
            print(f"  找不到这两天的观测：{argv[0]} / {argv[1]}")
            return
        a, b = sorted(pick, key=lambda o: o["date"])
    else:
        a, b = obs[-2], obs[-1]

    A, B = breakdown(a), breakdown(b)

    # 全部写成 B − A
    d_main = B["main_south"] - A["main_south"]
    d_side = B["side"] - A["side"]
    d_tot = B["total"] - A["total"]

    print(BAR)
    print(f"守恒分解：{A['date']} {A['time']}  →  {B['date']} {B['time']}")
    print(BAR)
    print(f"  {'':14}{'主道灯南':>10}{'主道灯北':>10}{'侧道':>10}{'合计':>10}")
    print(f"  {A['date']:<14}{A['main_south']:>10.1f}{A['main_north']:>10.1f}"
          f"{A['side']:>10.1f}{A['total']:>10.1f}")
    print(f"  {B['date']:<14}{B['main_south']:>10.1f}{B['main_north']:>10.1f}"
          f"{B['side']:>10.1f}{B['total']:>10.1f}")
    print("  " + "-" * 56)
    print(f"  {'差 (B−A)':14}{d_main:>+10.1f}{B['main_north']-A['main_north']:>+10.1f}"
          f"{d_side:>+10.1f}{d_tot:>+10.1f}")
    print(f"  （侧道口径：{A['side_tag']} → {B['side_tag']}）")

    print(f"""
  主道灯南 {A['main_south']:.0f} → {B['main_south']:.0f} 辆，
  即短了 {abs(d_main):.1f} 辆 = {abs(d_main)*PARK:.0f} m。两个来源：""")

    # 主道的变化 = 侧道吸走的那部分 + 总数本来少的那部分
    #   d_main = d_tot − d_side
    # 侧道多吸 d_side 辆 → 主道相应少 d_side 辆（贡献 −d_side）
    # 总数少 d_tot 辆    → 主道相应少 d_tot 辆（贡献 +d_tot，本身为负）
    t_eff, s_eff = d_tot * PARK, -d_side * PARK
    print(f"""
  {abs(s_eff):>5.0f} m  ({abs(d_side):>5.1f} 辆)  侧道多吸走      ← 别人插队，主道被分流
  {abs(t_eff):>5.0f} m  ({abs(d_tot):>5.1f} 辆)  总车数本来就少  ← 到得早，队列还没长起来
  {'-'*46}
  {abs(d_main)*PARK:>5.0f} m           合计""")

    resid = d_main - (d_tot - d_side)
    ok = abs(resid) < 0.05
    print(f"""
  守恒检验：{d_main:+.1f} = {d_tot:+.1f} − {d_side:+.1f}  →  """
          f"""{'✓ 完全吻合' if ok else f'✗ 残差 {resid:+.1f} 辆'}""")

    # ---- 独立验证：时刻差本身就决定了总车数该变多少 ----
    gap_min = (B["t"] - A["t"]) * 60
    p = Params()
    sm = smooth(simulate(p))
    grow = (at(sm, B["t"])[1] - at(sm, A["t"])[1]) / PARK   # 辆
    consistent = abs(grow - d_tot) < max(3.0, abs(grow) * 0.4)
    print(f"""
  独立验证：B 比 A {'晚' if gap_min > 0 else '早'} {abs(gap_min):.0f} 分钟。
    模型按这条曲线算，总车数该变 {grow:+.1f} 辆（{grow*PARK:+.0f} m）
    实测总车数变           {d_tot:+.1f} 辆（{d_tot*PARK:+.0f} m）
    {'✓ 吻合 —— 时间这一项能独立解释总车数的变化' if consistent else '⚠ 对不上 —— 除了时间还有别的变量'}""")

    # ---- 侧道口径敏感度：结论会不会翻？ ----
    print("""
  侧道口径敏感度（这个量是估的，必须看结论稳不稳）：""")
    for tag, n in [("只到分流点", SIDE_SHORT), ("满到红绿灯", SIDE_FULL)]:
        ds = n - A["side"]
        # 侧道多吸 ds 辆 → 主道少 ds 辆；剩下全归时间
        print(f"    若 B 侧道{tag}（{n:4.1f} 辆）→ 侧道占 {ds*PARK:+5.0f} m，"
              f"时间占 {(d_main + ds)*PARK:+5.0f} m")
    print(f"""
  读法：
    · 侧道贡献大 → 那天真有更多车走侧道，主道因此变短（行为变化）
    · 时间效应大 → 只是到得早，队列还没长起来（采样偏差）
    两种都让主道变短，含义却完全不同。要分开，只能每天同时记侧道排到哪。""")

    # ---- 相位噪声：单点分辨率 ----
    rec = simulate(p)
    amps = []
    for o in (A, B):
        seg = [r[1] * PARK for r in rec
               if o["t"] - 0.5 / 60 <= r[0] <= o["t"] + 0.5 / 60]
        if seg:
            amps.append(max(seg) - min(seg))
    if amps:
        print(f"""
  本底噪声：单次观测所在 1 分钟内，队列本身摆动 {max(amps):.0f} m
  （红灯期涨、绿灯期落）。两次观测的差若小于这个数，不能断定需求变了 ——
  优先怀疑采样相位，其次才是行为变化。""")


if __name__ == "__main__":
    main(sys.argv[1:])