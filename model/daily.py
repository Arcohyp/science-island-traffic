# -*- coding: utf-8 -*-
"""每日观测 → 逐日反解需求峰值 → 汇总统计。

    python model/daily.py                 # 读 data/daily.json，打印每日反解结果
    python model/daily.py --export        # 额外写 site/daily.json 给看板
    python model/daily.py --add 07:48 430 # 追加今天的一行（写入 data/daily.json）

为什么每天单独反解：
    模型里唯一可反解的自由度是需求峰值 λ_peak。
    每天的时间+距离是两条独立观测，各自反解出一个 λ_peak，
    它们的**分布**才说明需求稳不稳；把多天硬拼成一条曲线是错的
    （不同天之间需求本来就不同）。
"""
from __future__ import annotations

import json
import pathlib
import statistics
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent))

from traffic_model import (PARK, S_GATE, S_SPLIT, S_MERGE, N_SIDE_STOCK,
                           Params, at, cars_per_hour_over, fit_lambda_peak,
                           hm, simulate, smooth)

ROOT = pathlib.Path(__file__).parent.parent
DAILY = ROOT / "data" / "daily.json"
BAR = "=" * 88


def hhmm_to_float(s: str) -> float:
    """'07:46' → 7.7667"""
    h, m = s.strip().split(":")
    return int(h) + int(m) / 60


def load() -> list[dict]:
    data = json.loads(DAILY.read_text(encoding="utf-8"))
    obs = sorted(data["obs"], key=lambda o: o["date"])
    for o in obs:
        o["t"] = hhmm_to_float(o["time"])
    return obs


def to_light_dist(obs: dict) -> float:
    """把观测距离统一换算成「队尾到红绿灯」的米数。

    现场量队尾位置，参照物经常不是同一个：
        站牌/斑马线/路口 → 直接就是到红绿灯的距离，ref 省略即可
        闸门             → ref="gate"，闸门在 s=+123，所以
                           到红绿灯 = ref_s − dist = 123 − dist

    这一层换算必须显式做。差一个参照物就是 123m 的错，而 123m
    比一整天的队列波动还大（7:43→7:46 只长 42m），会把反解带偏。
    """
    ref = obs.get("ref", "light")
    if ref == "light":
        return float(obs["dist"])
    if ref == "gate":
        # 队尾在 s = S_GATE − dist（闸门往南数）。到红绿灯的距离取正值。
        # 例：距闸门 396m → s = 123−396 = −273 → 到红绿灯 273m
        return abs(S_GATE - float(obs["dist"]))
    raise ValueError(f"未知参照物 ref={ref!r}，只支持 'light' / 'gate'")


def from_points(rel: str) -> tuple[float, float | None]:
    """从当天标注文件算出 (到红绿灯距离, 侧道车数)。

    为什么优先用坐标而不是口述读数
    ------------------------------
    口述「距闸门 396m」有两个问题：

      ① 参照物歧义 —— 主道闸门 s=+122、侧道闸门 s=+120，横向并排 17m。
         按哪个换算差 17m，比一天的队列波动还大。
      ② 朝向差异 —— 人坐在车里看的是沿路里程，不是直线距离。

    2026-12-03 实检：口述 396 若按侧道闸门换算，s = −257，
    与点位算出的 −254.8 只差 2.2m；按主道闸门换算则差 19m。
    所以口述值没错，是我一开始选错了参照闸门。

    有坐标就用坐标，坐标是硬的；口述值降级为交叉检验。
    """
    import geo_audit
    path = pathlib.Path(rel)
    if not path.is_absolute():
        path = ROOT / path
    d = json.loads(path.read_text(encoding="utf-8"))
    P = {p["i"]: p for p in d["points"]}
    light = next((p["gcj"] for p in d["points"] if "红绿灯" in p["name"]),
                 [31.884550, 117.171462])
    s_of = geo_audit.project_corridor(d["points"], light)

    tail = next((i for i in P if "队尾排队点" in P[i]["name"]
                 and "侧车" not in P[i]["name"]), None)
    side = next((i for i in P if "侧车道队尾" in P[i]["name"]), None)
    if tail is None:
        raise ValueError(f"{rel} 里找不到「队尾排队点」")

    dist_light = abs(s_of[tail])
    side_cars = None
    if side is not None:
        side_cars = round((S_MERGE - s_of[side]) / PARK, 1)
    return dist_light, side_cars


def solve(obs: dict, base: Params) -> dict:
    """对单日观测反解 λ_peak，并给出该天的全部派生量。"""
    # 有标注点就以坐标为准：口述读数只做交叉检验，不参与反解
    pts_side = None
    if obs.get("pts"):
        dist, pts_side = from_points(obs["pts"])
        src = "点位"
    else:
        dist = to_light_dist(obs)
        src = "口述"
    lp = fit_lambda_peak(base, target=dist, t_target=obs["t"])
    p = Params(**{**base.__dict__, "lam_peak": lp})
    sm = smooth(simulate(p))
    peak = max(sm, key=lambda r: r[1])
    # 观测的「距红绿灯 XXX 米」量的永远是**主道那一列** —— 灯南 404m 只有一列
    # （另一条道留空，正因为空才有车想挤进去）。所以车数 = dist / PARK，
    # 不是 dist×2/PARK。旧版那个 ×2 是「两条队一样长」假设的残留：
    # 404m 会报 115 辆，而图上画的、模型里算的都是 58 辆。
    cars = dist / PARK
    # 观测所在的曲线段：决定这次反解是否可信
    d = (p.lam(obs["t"] + 1 / 60) - p.lam(obs["t"] - 1 / 60)) * 30
    if abs(d) < 50:
        seg, trust = "平台", "高"
    elif d > 0:
        seg, trust = "上升段", "低"
    else:
        seg, trust = "回落段", "中"
    return {
        **obs,
        "dist_light": dist,
        "dist_src": src,
        "side_pts": pts_side,
        "lam_peak": lp,
        "light_cap": p.light_cap(lp),
        "peak_m": peak[1],
        "peak_t": hm(peak[0]),
        "over_mu": lp - p.mu_merge,
        "cars": cars,
        "wait_min": cars_per_hour_over(cars, p.mu_merge),
        "seg": seg, "trust": trust,
    }


def main(argv: list[str]) -> None:
    if "--add" in argv:
        i = argv.index("--add")
        try:
            tm, dist = argv[i + 1], float(argv[i + 2])
        except (IndexError, ValueError):
            print("""  用法: python model/daily.py --add 07:48 430 [备注] [选项]
        选项：
          --ref gate     量的参照物是闸门（自动换算成到红绿灯的距离）
          --side full    侧道排到哪：full=满到红绿灯 / split=只到分流点 / 数字=辆数
        省略 --ref 时，默认量的是到红绿灯的距离。""")
            return
        # 选项解析：--ref / --side 各自带一个值，剩下的是备注
        ref, side, rest = "light", "full", []
        k = i + 3
        while k < len(argv):
            if argv[k] == "--ref" and k + 1 < len(argv):
                ref = argv[k + 1]; k += 2
            elif argv[k] == "--side" and k + 1 < len(argv):
                side = argv[k + 1]; k += 2
            else:
                rest.append(argv[k]); k += 1
        note = " ".join(rest)

        if ref == "gate":
            dist_light = abs(S_GATE - dist)
            note = (note + f"（距闸门 {dist:.0f}m）").strip()
        else:
            dist_light = dist

        data = json.loads(DAILY.read_text(encoding="utf-8"))
        import datetime
        rec = {
            "date": datetime.date.today().isoformat(),
            "time": tm, "dist": dist, "ref": ref, "side": side, "note": note,
        }
        data["obs"].append(rec)
        DAILY.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                         encoding="utf-8", newline="\n")
        tag = {"full": "满到红绿灯", "split": "只到分流点"}.get(side, f"{side} 辆")
        print(f"  → 已追加 {tm} / {dist:.0f}m（参照 {ref} → 到红绿灯 {dist_light:.0f}m，"
              f"侧道 {tag}）到 data/daily.json（共 {len(data['obs'])} 条）")

    obs = load()
    base = Params()
    rows = [solve(o, base) for o in obs]

    print(BAR)
    print("逐日反解：每天一条观测，各自反解一个需求峰值")
    print(BAR)
    print(f"  {'日期':<12}{'时刻':>7}{'原测':>8}{'到灯':>7}{'λ_peak':>8}{'超 μ':>7}{'峰值':>7}{'等待':>6}  段/可信度")
    print("  " + "-" * 79)
    for r in rows:
        ref = r.get("ref", "light")
        orig = f"{r['dist']:>5.0f}{'闸' if ref == 'gate' else '灯'}m"
        print(f"  {r['date']:<12}{r['time']:>7}{orig:>8}"
              f"{r['dist_light']:>6.0f}m"
              f"{r['lam_peak']:>8.0f}{r['over_mu']:>+7.0f}"
              f"{r['peak_m']:>6.0f}m{r['wait_min']:>5.1f}m  {r['seg']}/{r['trust']}")

    print("""
  为什么标注「段/可信度」：反解的稳定性取决于观测落在需求曲线哪一段。
    平台期（λ 恒定 = μ）  → 队列长度几乎冻结，反解最稳，可信度高
    上升段（λ 在爬坡）    → 同一距离可能对应很宽的 λ 范围，可信度低
    回落段                → 介于两者之间
  所以「每天固定时刻」比「每天随机时刻」更有价值 —— 固定时刻才可比。""")

    # 一致性自检：λ_peak 是需求峰值，理论上应与观测时刻无关
    odd = [r for r in rows if not (1500 <= r["lam_peak"] <= 2600)]
    if odd:
        print(f"""
  ⚠ {len(odd)} 条观测反解出的 λ_peak 明显偏离 1500~2600：
""" + "\n".join(f"      {r['date']} {r['time']} {r['dist']:.0f}m → {r['lam_peak']:.0f}"
                for r in odd) + """
  这不是需求变了，更可能是：
    · 那个时刻队列还没堆到观测距离（或已经散掉）→ 模型与观测矛盾
    · 量的不是同一条队（比如排的是另一个方向）
    · 2 并 1 的实际能力 μ 变了（人力/管控方式改了）
  优先怀疑第三条：μ 是唯一靠估的参数，也是模型最脆的地方。""")

    if len(rows) >= 2:
        lams = [r["lam_peak"] for r in rows]
        # 距离统计必须用「换算到红绿灯」的那一列，不能混用原测值 ——
        # 否则 396m（距闸门）和 404m（距红绿灯）会被当成只差 8m 的两个数。
        dists = [r["dist_light"] for r in rows]
        print(f"""
  λ_peak  n={len(lams)}  均值 {statistics.mean(lams):.0f}  标准差 {statistics.stdev(lams):.0f}  范围 {min(lams):.0f}~{max(lams):.0f}
  到灯距离 n={len(dists)}  均值 {statistics.mean(dists):.0f}m  标准差 {statistics.stdev(dists):.0f}  范围 {min(dists):.0f}~{max(dists):.0f}m""")

        # ---- 观测点分辨率：单点能钉死 λ 到什么程度 ----
        #
        # 单个 (时刻, 距离) 观测看着很硬，其实很软：同一分钟内，队列会在
        # 一个信号周期里上下摆动。红灯期涨、绿灯期落，振幅可达百米级。
        # 所以「差了几十米」往往不等于「需求变了」。
        win_lo, win_hi = [], []
        for r in rows:
            pp = Params(**{**base.__dict__, "lam_peak": r["lam_peak"]})
            rec = simulate(pp)
            seg = [x[1] * PARK for x in rec
                   if r["t"] - 0.5 / 60 <= x[0] <= r["t"] + 0.5 / 60]
            if seg:
                win_lo.append(min(seg))
                win_hi.append(max(seg))
        if win_lo:
            amp = max(h - l for l, h in zip(win_lo, win_hi))
            print(f"""
  单点分辨率：每次观测所在的那 1 分钟内，模型给出的瞬时队列摆动幅度
    最大 {amp:.0f} m（红灯期涨、绿灯期落）。
    也就是说，两次观测相差不到 {amp:.0f} m 时，**不能据此断定需求变了** ——
    可能只是采样落在了周期的不同相位上。
    要压掉这层噪声：要么固定在同一个相位采样（比如每次都在绿灯刚亮时），
    要么每次记下是红灯还是绿灯 —— 后者更好，能直接把相位一起反解。""")

            # ---- 单一 λ 能否同时解释所有观测 ----
            #
            # 若两天的观测真的来自同一条需求曲线，应该存在一个 λ 同时命中。
            # 检查观测偏离该 λ 的模型值多少，超过摆动幅度就是「真的不一致」。
            lam_mean = statistics.mean(lams)
            pp = Params(**{**base.__dict__, "lam_peak": lam_mean})
            sm = smooth(simulate(pp))
            miss = [(r, at(sm, r["t"])[1] - r["dist_light"]) for r in rows]
            worst = max(miss, key=lambda x: abs(x[1]))
            if abs(worst[1]) > amp:
                print(f"""
  ⚠ 单一 λ={lam_mean:.0f} 装不下全部观测：
      最大偏差出现在 {worst[0]['date']} {worst[0]['time']}，
      模型 {worst[0]['dist_light'] + worst[1]:.0f}m vs 实测 {worst[0]['dist_light']:.0f}m
      （差 {worst[1]:+.0f}m，超过摆动幅度 {amp:.0f}m）
    这说明存在模型没表达的变量。按可能性排：
      ① 侧道吸收量不同（侧道从 +166 排到红绿灯？）—— 差几辆就够差几十米
      ② 采样相位不同（红灯前 vs 绿灯刚过）—— 最容易被忽略，也最容易修
      ③ 当天 μ 变了（保安放行更勤/更松）
    别急着归因到 ③，先把 ② 排除：下次同时记下红灯还是绿灯。""")
            else:
                print(f"""
  ✓ 单一 λ={lam_mean:.0f} 能装下全部观测（最大偏差 {abs(worst[1]):.0f}m < 摆动幅度 {amp:.0f}m）
    —— 两天的差别可以由采样相位解释，不需要引入额外的需求波动。""")
        print(f"""
  解读：λ_peak 的标准差就是「每天需求波动」的度量。
    < 5%  → 需求稳定，固定配时/固定人力够用
    > 15% → 波动大，说明有外部变量（天气、周几、开学季）在动需求""")
    else:
        print("""
  只有 1 条观测，还看不出波动。再积累几天，「距 404m 有多远」才有意义：
  单天只能反解需求峰值，多天才能分出「需求在变」还是「能力在变」。""")

    if "--export" in argv:
        out = [{k: v for k, v in r.items() if k != "t"} for r in rows]
        for o in out:
            o["lam_peak"] = round(o["lam_peak"], 0)
            o["light_cap"] = round(o["light_cap"], 0)
            o["peak_m"] = round(o["peak_m"], 0)
            o["over_mu"] = round(o["over_mu"], 0)
            o["cars"] = round(o["cars"], 0)
            o["wait_min"] = round(o["wait_min"], 1)
        dst = ROOT / "site" / "daily.json"
        dst.write_text(json.dumps({"obs": out}, ensure_ascii=False, indent=1),
                       encoding="utf-8", newline="\n")
        print(f"\n  → 已导出 {dst.relative_to(ROOT)}")


if __name__ == "__main__":
    main(sys.argv[1:])