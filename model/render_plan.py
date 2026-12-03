"""把 index.html 里生成的两张俯视图 SVG 渲染成 PNG，用来肉眼验收。

为什么走 Edge：本机没有 cairosvg（缺 libcairo）、没有 sharp、没有 inkscape。
手写 SVG 子集渲染器试过一版，但 `l` 相对命令、多 `M` 子路径、`tspan` 换行、
`clip-path`、`translate+rotate` 这些语义只要漏一个，画出来就是错的
——而"验收图本身是错的"比没有验收图更坏。

本机装了 Edge，用它的 headless 模式截图就是真实浏览器渲染，零近似：

    python model/render_plan.py

产物：model/_preview/plan.png、planZ.png（以及临时 _preview/view.html）
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "model" / "_preview"

EDGE_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
]

# 复用之前的 DOM shim：跑一遍页面脚本，把两张 SVG 的 innerHTML 抠出来
NODE_DUMP = r"""
const fs=require('fs');
const html=fs.readFileSync(process.argv[2],'utf8');
const blocks=html.match(/<script>([\s\S]*?)<\/script>/g)||[];
const code=blocks[1].replace(/^<script>/,'').replace(/<\/script>$/,'')
  .replace(/^const D = [\s\S]*?;\n/m,'');
const D=JSON.parse(html.match(/const D = (\{[\s\S]*?\});\n/)[1]);
function el(tag,key){const attrs={},kids={};return{tag,attrs,children:[],style:{},_html:'',textContent:'',
 _key:key||tag,set innerHTML(v){this._html=String(v)},get innerHTML(){return this._html},
 setAttribute(k,v){attrs[k]=String(v)},getAttribute(k){return attrs[k]},
 appendChild(c){this.children.push(c);return c},addEventListener(){},
 querySelector(sel){const k=this._key+'::'+sel;return kids[k]||(kids[k]=el('g',k))},
 querySelectorAll(){return[]}}}
const store={};
global.document={getElementById:id=>store[id]||(store[id]=el('div',id)),
 querySelector:s=>store['@'+s]||(store['@'+s]=el('svg',s)),querySelectorAll:()=>[],
 createElementNS:(n,t)=>el(t),head:{appendChild(){}}};
global.window={TENCENT_MAP_KEY:''};global.innerWidth=1200;global.innerHeight=900;
global.addEventListener=()=>{};
new Function('D',code)(D);
// 强制最坏画面：灯北 47 格全部灌满 + 队列越过 −404。
// 这样验收图一定覆盖到最容易出错的边界，而不是只看到"平时好看"的那一帧。
// 454 是实测平滑峰值（旧版写的是 454 那个错误口径，现在是 438），
// 故意取 454 而不是 438：要越过 −404 一点点，好验裁切与游标夹边。
if (window.LINKFILL) window.LINKFILL(47);
if (window.PLANTAIL) window.PLANTAIL(454);
const out={};
['plan','planZ'].forEach(id=>{ out[id]=store[id].innerHTML; });
console.log(JSON.stringify(out));
"""

PAGE = """<!DOCTYPE html>
<html lang="zh"><head><meta charset="utf-8">
<style>
  html,body{{margin:0;padding:0;background:#0c1017;}}
  .wrap{{padding:10px;background:#0c1017;}}
  .t{{color:#8b9bb0;font:12px/1.6 "Microsoft YaHei",sans-serif;margin:0 0 6px 2px;}}
  svg{{display:block;}}
</style></head><body>
<div class="wrap"><p class="t">{label}</p>{svg}</div>
</body></html>
"""


def dump_svgs() -> dict:
    script = ROOT / "model" / "_dump_svg.js"
    script.write_text(NODE_DUMP, encoding="utf-8")
    r = subprocess.run(["node", str(script), str(ROOT / "site" / "index.html")],
                       capture_output=True, text=True, check=True)
    return json.loads(r.stdout)


def edge() -> str:
    for p in EDGE_CANDIDATES:
        if Path(p).exists():
            return p
    sys.exit("找不到 Edge/Chrome，无法渲染。请手动打开 model/_preview/view.html 截图。")


def main():
    OUT.mkdir(exist_ok=True)
    svgs = dump_svgs()
    labels = {
        "plan": "⑧ 瓶颈链路平面俯视图（全程真比例）— 最坏画面：队尾越过 −404，灯北 47 格全满",
        "planZ": "⑧b 瓶颈段放大：红绿灯 → 合流点",
    }
    exe = edge()
    for name, svg in svgs.items():
        page = OUT / f"_{name}.html"
        page.write_text(PAGE.format(label=labels.get(name, name), svg=svg),
                        encoding="utf-8")
        png = OUT / f"{name}.png"
        # 窗口高度由 SVG 自身决定，宽度固定 1000 + 内边距。
        # --force-device-scale-factor=2 出 2x 图，肉眼能看清车道线和车
        subprocess.run([
            exe, "--headless=new", "--disable-gpu", "--hide-scrollbars",
            "--force-device-scale-factor=2",
            f"--window-size=1020,{svg_height(svg) + 46}",
            f"--screenshot={png}",
            page.resolve().as_uri(),
        ], check=True, capture_output=True)
        print(f"  {png.relative_to(ROOT)}  {png.stat().st_size // 1024} KB")


def svg_height(svg: str) -> int:
    import re
    m = re.search(r'viewBox="0 0 ([\d.]+) ([\d.]+)"', svg)
    return int(float(m.group(2))) if m else 400


if __name__ == "__main__":
    main()