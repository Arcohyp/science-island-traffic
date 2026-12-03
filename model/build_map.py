"""把 s 里程几何导成地图可用的经纬度，填进 map_proto.template.html。

和 build_site.py 同样套路：占位符替换，产出单文件、零依赖、不联网的 HTML。
"""
from __future__ import annotations

import json
from pathlib import Path

import geo
from traffic_model import N_VIS, Params

_P = Params()

ROOT = Path(__file__).resolve().parent.parent
TPL = ROOT / "site" / "map_proto.template.html"
OUT = ROOT / "site" / "map_proto.html"

S_TAIL, S_LIGHT, S_SPLIT, S_MERGE, S_GATE = -404.0, 0.0, 80.0, 166.0, 123.0


def main_line():
    """主车道：-404 → 166，每点带 s 值方便前端切段。"""
    pts = []
    n = 160
    for i in range(n + 1):
        s = S_TAIL + (S_MERGE - S_TAIL) * i / n
        e, nn = geo.main_lane(s)
        lat, lon = geo.to_gcj(e, nn)
        pts.append([round(lat, 6), round(lon, 6), round(s, 1)])
    return pts


def side_line():
    pts = []
    n = 40
    for i in range(n + 1):
        s = S_SPLIT + (S_MERGE - S_SPLIT) * i / n
        e, nn = geo.side_lane(s)
        lat, lon = geo.to_gcj(e, nn)
        pts.append([round(lat, 6), round(lon, 6), round(s, 1)])
    return pts


def offset_line():
    """双车道另一条边线，纯视觉用（画走廊宽度）。"""
    pts = []
    n = 60
    for i in range(n + 1):
        s = S_LIGHT + (S_MERGE - S_LIGHT) * i / n
        e, nn = geo.main_lane(s)
        de, dn = geo.lance_normal(s)
        lat, lon = geo.to_gcj(e + de * 7.0, nn + dn * 7.0)
        pts.append([round(lat, 6), round(lon, 6), round(s, 1)])
    return pts


NODES = [
    # 车数、配时、能力这三个数以前是写死的，改模型参数就会留下过期数字
    # （这里曾经写「115 车」「60/100s」）。现在一律从 traffic_model 取。
    (S_TAIL,  "queue_tail", f"排队末端 · {N_VIS:.0f} 车"),
    (S_LIGHT, "light",      f"红绿灯 · {_P.green_nb:.0f}/{_P.cycle:.0f}s"),
    (S_SPLIT, "split",      "分流点 · 双→主/侧"),
    (S_GATE,  "gate",       "闸门 · 不落杆"),
    (S_MERGE, "merge",      f"2 并 1 · {_P.mu_merge:.0f} veh/h ★"),
]


def nodes():
    out = []
    for s, kid, label in NODES:
        e, nn = geo.main_lane(s)
        lat, lon = geo.to_gcj(e, nn)
        out.append({"id": kid, "label": label,
                    "lat": round(lat, 6), "lon": round(lon, 6)})
    return out


def dump(obj) -> str:
    s = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    assert "</script" not in s.lower(), "数据里混进了 </script，会截断脚本"
    return s


def main():
    tpl = TPL.read_text(encoding="utf-8")
    html = (tpl
            .replace("__MAIN__", dump(main_line()))
            .replace("__OFFSET__", dump(offset_line()))
            .replace("__SIDE__", dump(side_line()))
            .replace("__NODES__", dump(nodes())))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        f.write(html)
    kb = len(html.encode("utf-8")) / 1024
    print(f"✓ {OUT.relative_to(ROOT)}  ({kb:.1f} KB)")
    print(f"  主车道 {len(main_line())} 点 · 侧车道 {len(side_line())} 点 · 断面 {len(NODES)} 个")


if __name__ == "__main__":
    main()