# -*- coding: utf-8 -*-
"""把 data.json 内嵌进 index.template.html，生成自包含的 site/index.html。

    python build_site.py

输出是单个 HTML 文件（无外部依赖），可以直接双击打开或丢到 GitHub Pages。
site/daily.json 存在时一并内嵌为 D.daily（用于「逐日观测」区块）。
"""
from __future__ import annotations

import json
import pathlib

ROOT = pathlib.Path(__file__).parent
SITE = ROOT / "site"


def main() -> None:
    data = json.loads((SITE / "data.json").read_text(encoding="utf-8"))

    daily_path = SITE / "daily.json"
    if daily_path.exists():
        data["daily"] = json.loads(daily_path.read_text(encoding="utf-8"))["obs"]

    tpl = (SITE / "index.template.html").read_text(encoding="utf-8")

    blob = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    # 防止内联脚本被数据里的 </script> 提前截断
    assert "</script" not in blob.lower(), "数据里出现了 </script，需要转义"
    out = tpl.replace("__DATA__", blob)

    dst = SITE / "index.html"
    dst.write_text(out, encoding="utf-8", newline="\n")
    n = len(data.get("daily", []))
    print(f"  → {dst.relative_to(ROOT)}  ({len(out) / 1024:.1f} KB, 逐日观测 {n} 条)")


if __name__ == "__main__":
    main()