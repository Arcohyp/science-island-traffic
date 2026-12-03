# -*- coding: utf-8 -*-
"""简并脊线：单点观测到底能钉死几个参数？

    python model/degeneracy.py              # 用今天(2026-12-03)的观测
    python model/degeneracy.py 254.8 07:43

为什么必须做这件事
------------------
模型要求解两个未知量：

    λ_peak   走廊总需求峰值
    f_left   左转占走廊总需求的比例（= 走侧道那部分）

但每天只能量到一个数（某个时刻队尾有多远）。一个方程两个未知数 ——
解不唯一。真实情况是：能命中同一个距离的 (λ, f_left) 组成一条**脊线**，
线上每一点都对得上观测，物理含义却完全不同：

    f_left 小 → 车少但都直行 → 需求降了
    f_left 大 → 车多但更多人左转 → 需求没降，分流变了

这条线不显式画出来，就会误以为「反解出 λ=1753 就是需求降了 3.2%」。
那只是把 f_left 按 0.18 钉死之后的一个切片，不是结论。

还有一个放大器：μ_merge=1650 是唯一真瓶颈，而早高峰 λ 只比它高
100~200。在这个区间里队列长度 ≈ (λ−μ)·时长，所以 λ 动 3%、
队列能动 35%。所以「队列短了很多」不代表「需求少了很多」。
"""
from __future__ import annotations

import sys
import pathlib

sys.path.insert(0, str(pathlib.Path(__file__).parent))

from traffic_model import (PARK, Params, at, fit_lambda_peak, hm,
                           simulate, smooth)


def ridge(target: float, t: float, base: Params,
          f_lo: float = 0.14, f_hi: float = 0.32, n: int = 10):
    """扫 f_left，每次反解出对应的 λ_peak。返回脊线上的点。"""
    pts = []
    for k in range(n):
        fl = f_lo + (f_hi - f_lo) * k / (n - 1)
        p = Params(**{**base.__dict__, "f_left": fl})
        try:
            lp = fit_lambda_peak(p, target=target, t_target=t)
        except Exception:
            continue
        p2 = Params(**{**base.__dict__, "f_left": fl, "lam_peak": lp})
        resid = at(smooth(simulate(p2)), t)[1] - target
        pts.append({"f_left": fl, "lam": lp, "resid": resid})
    return pts


def main(argv: list[str]) -> None:
    target = float(argv[0]) if len(argv) > 0 else 254.8
    hhmm = argv[1] if len(argv) > 1 else "07:43"
    h, m = hhmm.split(":")
    t = int(h) + int(m) / 60
    base = Params()

    print("=" * 80)
    print(f"简并脊线：{hm(t)} 队尾 {target:.0f} m —— 有多少组 (λ, f_left) 能命中？")
    print("=" * 80)
    print(f"""
  模型有两个未知量，每天只量一个数：

      λ_peak   走廊总需求（直行 + 左转北上）
      f_left   其中左转（= 走侧道）的比例

  一个方程、两个未知数 → 解是一条线，不是一个点。
  下面把所有能命中 {target:.0f}m 的组合列出来，看结论对 f_left 有多敏感。""")

    pts = ridge(target, t, base)
    print(f"\n  {'f_left':>7}{'λ_peak':>9}{'λ×f_nb':>9}{'λ×f_left':>10}"
          f"{'λ−μ':>8}{'拟合残差':>9}")
    print("  " + "-" * 54)
    for r in pts:
        fl, lp = r["f_left"], r["lam"]
        print(f"  {fl:>7.2f}{lp:>9.0f}{lp*(1-fl):>9.0f}{lp*fl:>10.0f}"
              f"{lp-base.mu_merge:>+8.0f}{r['resid']:>+8.1f}m")

    if len(pts) >= 2:
        a, b = pts[0], pts[-1]
        slope = (b["lam"] - a["lam"]) / (b["f_left"] - a["f_left"])
        print(f"""
  → f_left 每升 1 个百分点，为维持同一个 {target:.0f}m，
    需要的 λ 变化 {slope/100:+.0f} veh/h。

  这条线上每个点都对得上观测，但故事完全不同：""")
        print(f"""      {a['f_left']:.2f}  λ={a['lam']:.0f}   → 车少、几乎都直行，主道被压满
      {b['f_left']:.2f}  λ={b['lam']:.0f}   → 车多、更多人去侧道，主道被分流

  能区分这两者的，只有**侧道排到哪**这一个现场观测量。
  模型里 f_left 是标定量，但它在不同天之间是否稳定，没有实测支持。""")

    # ---- 放大器：λ 动一点，队列动多少 ----
    print(f"""
  ├─ 顺带一个必须知道的事实：放大器
  │
  │   μ_merge = {base.mu_merge:.0f} 是唯一真瓶颈，早高峰 λ 只比它高 {base.lam_peak-base.mu_merge:.0f}。
  │   在 λ≈μ 附近，队列长度 ≈ (λ−μ)×时长，所以 λ 动 1% 能放大成队列动 10%+。
""")
    print(f"  {'λ':>6}{'λ−μ':>8}{'7:43 队列':>11}{'相对 1800 的变化':>18}")
    print("  " + "-" * 44)
    ref = None
    for lam in [1700, 1750, 1800, 1850, 1900]:
        p = Params(**{**base.__dict__, "lam_peak": float(lam)})
        q = at(smooth(simulate(p)), t)[1]
        if lam == 1800:
            ref = q
        print(f"  {lam:>6}{lam-base.mu_merge:>+8.0f}{q:>10.0f}m", end="")
        if ref:
            print(f"{(q-ref)/ref*100:>+17.0f}%")
        else:
            print()
    print(f"""
  │   所以「今天队列短了 149m」**不能**直接读成「需求少了 37%」。
  │   按这个放大器，λ 少 3% 就够解释 149m。
  │
  └─ 要拆开，需要第二类观测：
       · 侧道排到哪（分隔 λ 和 f_left）
       · 同一天量两个时刻（能定斜率 = λ−μ）
       · 记红灯/绿灯相位（消掉采样噪声，把有效精度提上去）""")


if __name__ == "__main__":
    main(sys.argv[1:])