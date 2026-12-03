# -*- coding: utf-8 -*-
"""真浏览器校验：用无头 Edge 打开 site/index.html，确认每一块都真的画出来了。

    python model/_browser_check.py

为什么需要这个，而不是只靠 _smoke.js
--------------------------------------
_smoke.js 用极简 DOM shim 把脚本跑一遍，快、能查 NaN 坐标。
但 shim 是「我以为 DOM 长什么样」，不是 DOM 本身：

    shim 里  el.children === []        （真数组，有 forEach）
    浏览器里 el.children === HTMLCollection（**没有 forEach**）

于是 `r.lk.children.forEach(...)` 在 shim 里跑得通、在浏览器里抛
TypeError，整段脚本停在那里。页面不白屏、俯视图也画好了，
但后面所有章节都是空的 —— 2026-12-03 线上就是这个样子。
冒烟测试全绿，用户看到的却是「图表显示不出来」。

结论：DOM API 用错只能被真浏览器抓到。这个脚本就是那道闸。

退出码：0 = 全过，1 = 有区块没渲染 / 有控制台异常。
"""
from __future__ import annotations

import json
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
PAGE = ROOT / "site" / "index.html"

# 每一块必须有内容。keys 里任一条命中就算这块渲染成功。
BLOCKS = {
    "plan":     ["<svg"],
    "planZ":    ["<svg"],
    "chart":    ["<svg"],
    "cases":    ["<svg"],
    "lcChart":  ["<svg"],
    "lcLottery": ["<table"],
    "daily":    ["<table"],
    "degen":    ["<table"],       # 脊线表
    "cmp":      ["<table"],
    "school":   ["<table"],       # 学校作息敏感度表
}

# 这几个是「有数字才算画对」的，光有标签不够
NEED_TEXT = {
    "degen": ["斜率", "veh/h"],
    "cmp":   ["时间能解释多少"],
    "school": ["veh/h", "信号基线"],
}

EDGE_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    "/usr/bin/microsoft-edge",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
]


def find_edge() -> str | None:
    for p in EDGE_CANDIDATES:
        if pathlib.Path(p).exists():
            return p
    for name in ("msedge", "microsoft-edge", "google-chrome", "chromium"):
        p = shutil.which(name)
        if p:
            return p
    return None


def extract_block(html: str, block_id: str) -> str:
    """从 id="X" 起截到下一个已知区块起点（或 footer / script），够判断有没有内容。

    最后一个区块没有「下一个 id」可截，早先直接取到 i+40000，
    于是把整段 <script> 都算进去 —— school 报到 34KB，实际只有 3KB。
    这种「越界截取」会让校验形同虚设：容器是空的，也能从后面的源码里
    搜到 '<table' 而判过。所以停止点必须包含结构边界，而不只是兄弟 id。
    """
    i = html.find(f'id="{block_id}"')
    if i < 0:
        return ""
    stops = [len(html)]
    for key in list(BLOCKS) + ["hover"]:
        j = html.find(f'id="{key}"', i + 1)
        if j > i:
            stops.append(j)
    for tag in ("<footer", "<script", "</body"):
        k = html.find(tag, i + 1)
        if k > i:
            stops.append(k)
    return html[i:min(stops)]


def main() -> int:
    if not PAGE.exists():
        print(f"✗ 找不到 {PAGE}，先跑 python build_site.py")
        return 1

    edge = find_edge()
    if not edge:
        print("⚠ 没找到 Edge/Chrome，跳过真浏览器校验（这不代表页面没问题）")
        return 0

    with tempfile.TemporaryDirectory() as td:
        dom_path = pathlib.Path(td) / "dom.html"
        err_path = pathlib.Path(td) / "err.txt"
        cmd = [
            edge, "--headless=new", "--disable-gpu", "--no-sandbox",
            "--enable-logging=stderr", "--v=0",
            "--virtual-time-budget=9000", "--dump-dom",
            PAGE.as_uri(),
        ]
        with open(err_path, "w", encoding="utf-8", errors="replace") as ef:
            subprocess.run(cmd, stdout=open(dom_path, "w", encoding="utf-8", errors="replace"),
                           stderr=ef, timeout=180)
        html = dom_path.read_text(encoding="utf-8", errors="replace")
        err = err_path.read_text(encoding="utf-8", errors="replace")

    fail = 0

    # ---- 1. 控制台有没有未捕获异常 ----
    # 只认页面自身的 console 输出，扩展和浏览器的无关噪音不算
    bad_console = []
    for line in err.splitlines():
        if "CONSOLE" not in line:
            continue
        if re.search(r"Uncaught|TypeError|is not a function|is not defined", line):
            if "chrome-extension://" in line:
                continue
            bad_console.append(line.strip()[:220])
    if bad_console:
        print("✗ 页面抛了未捕获异常（脚本会中途停住，后面的区块全空）：")
        for b in bad_console[:5]:
            print("   " + b)
        fail += 1
    else:
        print("✓ 无未捕获异常")

    # ---- 2. 每一块都渲染出内容 ----
    for bid, needles in BLOCKS.items():
        seg = extract_block(html, bid)
        if not seg:
            print(f"✗ {bid:10} 容器不存在")
            fail += 1
            continue
        miss = [n for n in needles if n not in seg]
        # 空容器特征：innerHTML 没写进去，div 里只有空白
        stripped = re.sub(r"\s+", "", seg)
        emptyish = len(stripped) < 60
        if miss or emptyish:
            print(f"✗ {bid:10} 没渲染（缺 {','.join(miss) or '内容'}，{len(stripped)} 字符）")
            fail += 1
        else:
            print(f"✓ {bid:10} {len(stripped):6} 字符 · svg {seg.count('<svg')} · table {seg.count('<table')}")

    # ---- 3. 关键区块要有数字，不能只有标题 ----
    for bid, needles in NEED_TEXT.items():
        seg = extract_block(html, bid)
        # 表格里应该有一堆 <td>
        if seg.count("<td") < 3:
            print(f"✗ {bid:10} 表格是空的（<td> 只有 {seg.count('<td')} 个）")
            fail += 1

    # ---- 4. 正文里不能出现 undefined / NaN / [object Object] ----
    # 这三样是「渲染成功了但内容是错的」的典型形态：页面不报错、区块有内容、
    # 上面四关全绿，读者看到的却是「左转断面只有 undefined veh/h」。
    # 2026-12-03 就出过一次（`R.cap_left` 写成了 `LC.cap_left`），
    # 所以必须有一道闸直接扫可见文本，而不是靠每个区块自己记得断言。
    #
    # 只扫块内文本（extract_block 已在 <script 前截断），
    # 否则 JS 源码里的 `!== undefined` 会全天候误报。
    junk = []
    for bid in BLOCKS:
        seg = extract_block(html, bid)
        if not seg:
            continue
        # 去掉标签，只留读者真能看见的字
        text = re.sub(r"<[^>]*>", " ", seg)
        for pat in ("undefined", "NaN", "Infinity", "[object"):
            k = text.find(pat)
            if k >= 0:
                junk.append((bid, pat, re.sub(r"\s+", " ", text[max(0, k - 45):k + 25]).strip()))
    if junk:
        print("✗ 正文里出现了不该给读者看的东西：")
        for bid, pat, ctx in junk[:6]:
            print(f"   {bid:10} 出现 {pat:9} …{ctx}…")
        fail += 1

    print()
    if fail:
        print(f"✗ 真浏览器校验失败：{fail} 项")
        return 1
    print("✓ 真浏览器校验全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())