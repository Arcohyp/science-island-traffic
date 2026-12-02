# -*- coding: utf-8 -*-
"""把 data.json 内嵌进 index.template.html，生成自包含的 site/index.html。

    python build_site.py

输出是单个 HTML 文件（无外部依赖），可以直接双击打开或丢到 GitHub Pages。
site/daily.json 存在时一并内嵌为 D.daily（用于「逐日观测」区块）。

同时把 model/_plan_block.js 拼回模板的「平面俯视图」段。
这个块有 500 多行 JS，单独成文件才改得动；但模板是自包含的，
所以每次构建都从源文件覆盖一次 —— 避免改了一份、跑的是另一份。
"""
from __future__ import annotations

import json
import pathlib
import re

ROOT = pathlib.Path(__file__).parent
SITE = ROOT / "site"
PLAN_SRC = ROOT / "model" / "_plan_block.js"

PLAN_HEAD = "/* ============ 平面俯视图（真比例） ============ */"
PLAN_END = "/* ============ 地图（可选增强：有 key 才加载） ============ */"


def stitch_plan_block(tpl: str) -> str:
    """把 _plan_block.js 覆盖到模板里「平面俯视图」那一段。"""
    if not PLAN_SRC.exists():
        return tpl
    i = tpl.find(PLAN_HEAD)
    j = tpl.find(PLAN_END, i + 1)
    if i < 0 or j < 0:
        raise SystemExit("模板里找不到平面俯视图段的边界，拼接中止")
    block = PLAN_SRC.read_text(encoding="utf-8").replace("\r\n", "\n")
    # 归一化：头部注释由源文件自带，这里只保证末尾干净
    return tpl[:i] + block.rstrip("\n") + "\n" + tpl[j:]


def main() -> None:
    data = json.loads((SITE / "data.json").read_text(encoding="utf-8"))

    daily_path = SITE / "daily.json"
    if daily_path.exists():
        data["daily"] = json.loads(daily_path.read_text(encoding="utf-8"))["obs"]

    tpl = (SITE / "index.template.html").read_text(encoding="utf-8")
    tpl2 = stitch_plan_block(tpl)
    if tpl2 != tpl:
        (SITE / "index.template.html").write_text(tpl2, encoding="utf-8", newline="\n")
        print("  ↻ 平面俯视图段已从 model/_plan_block.js 同步回模板")
    tpl = tpl2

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