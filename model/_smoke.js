// 前端脚本冒烟测试：用极简 DOM shim 把 site/index.html 的内联 JS 跑一遍，
// 检查有没有 NaN 坐标、有没有运行时异常、PLANTAIL 联动是否工作。
const fs = require('fs');
const path = require('path');

const ROOT = path.resolve(__dirname, '..');
const html = fs.readFileSync(path.join(ROOT, 'site', 'index.html'), 'utf8');
const blocks = html.match(/<script>([\s\S]*?)<\/script>/g) || [];
const code = blocks[1].replace(/^<script>/, '').replace(/<\/script>$/, '')
  // 数据已经内联进去了，这里是它自己的 const D = {...}; 抠掉换成参数注入
  .replace(/^const D = [\s\S]*?;\n/m, '');
const dataSrc = html.match(/const D = (\{[\s\S]*?\});\n/)[1];

function el(tag, key) {
  const attrs = {};
  const kids = {};
  const node = {
    tag, attrs, children: [], style: {}, _html: '', textContent: '', _key: key || tag,
    set innerHTML(v) { this._html = String(v); },
    get innerHTML() { return this._html; },
    setAttribute(k, v) { attrs[k] = String(v); },
    getAttribute(k) { return attrs[k]; },
    appendChild(c) { this.children.push(c); return c; },
    addEventListener() {},
    // 每个 (父, 选择器) 组合返回同一个节点，这样 setAttribute 之后还能读到
    querySelector(sel) {
      const k = this._key + '::' + sel;
      return kids[k] || (kids[k] = el('g', k));
    },
    querySelectorAll() { return []; },
  };
  return node;
}

const store = {};
global.document = {
  getElementById: id => store[id] || (store[id] = el('div', id)),
  querySelector: sel => store['@' + sel] || (store['@' + sel] = el('svg', sel)),
  querySelectorAll: () => [],
  createElementNS: (ns, tag) => el(tag),
  head: { appendChild() {} },
};
global.window = { TENCENT_MAP_KEY: '' };
global.innerWidth = 1200;
global.innerHeight = 900;
global.addEventListener = () => {};

let fail = 0;
try {
  const D = JSON.parse(dataSrc);
  const f = new Function('D', code + '\n;return { PLANTAIL: window.PLANTAIL };');
  const out = f(D);

  // ---- 两张俯视图都要画出来 ----
  const nanos = [];
  ['plan', 'planZ'].forEach(id => {
    const host = store[id];
    const svg = host ? host.innerHTML : '';
    const nNan = (svg.match(/NaN|Infinity/g) || []).length;
    nanos.push([id, nNan]);
    console.log(`${id.padEnd(6)} SVG ${String(svg.length).padStart(6)} 字符 · NaN ${nNan} 个 · 车 ${(svg.match(/<rect /g) || []).length} 辆`);
    if (!svg.length || nNan) fail++;
  });

  console.log(`PLANTAIL 注册：${typeof out.PLANTAIL}`);
  if (typeof out.PLANTAIL !== 'function') fail++;

  // ---- 渲染时实测的坐标范围，任何一条路的点跑出画布都得报 ----
  (global.window.PLAN_BOUNDS || []).forEach(b => {
    const bad = [];
    if (b.minX < b.padL - 40) bad.push(`左 ${b.minX.toFixed(1)}`);
    if (b.maxX > 1000) bad.push(`右 ${b.maxX.toFixed(1)}`);
    if (b.minY < -6) bad.push(`上 ${b.minY.toFixed(1)}`);
    if (b.maxY > b.H + 6) bad.push(`下 ${b.maxY.toFixed(1)}`);
    console.log(`  ${b.id.padEnd(6)} x ${b.minX.toFixed(0)}..${b.maxX.toFixed(0)} · y ${b.minY.toFixed(0)}..${b.maxY.toFixed(0)} · H=${b.H.toFixed(0)}`
      + (bad.length ? '  ✗ 越界 ' + bad.join('/') : '  ✓'));
    if (bad.length) fail++;
  });

  // ---- 队列伸缩靠 clipPath 的 x/width，游标靠 gCur 里那四个元素 ----
  const panels = ['plan', 'planZ'].map(id => {
    const svgEl = store[id].querySelector('svg');
    const rc = svgEl.querySelector('#qcR-' + id);
    const rtg = svgEl.querySelector('#rtg-' + id);
    const gCur = rtg.children[0] || null;   // cursor=true 的那张才有
    return { id, rc, gCur };
  });

  const main = panels.find(p => p.id === 'plan');
  if (!main.gCur) { console.log('✗ 概览图没有队尾游标组'); fail++; }

  // 单调性：队列越长，队尾越靠左（clip 左边界 x 越小），到 −404 后夹在左边界
  let prev = Infinity, mono = true;
  [0, 40, 120, 250, 404, 454, 520].forEach(q => {
    const n = out.PLANTAIL(q);
    const x = +(main.rc.attrs.x || 0);
    const lx = main.gCur ? +main.gCur.children[0].attrs.x1 : NaN;
    const t1 = main.gCur ? main.gCur.children[2].textContent : '';
    const t2 = main.gCur ? main.gCur.children[3].textContent : '';
    if (x > prev + 0.01) mono = false;
    console.log(`  q=${String(q).padStart(3)} m → 裁切左边界 x=${x.toFixed(1)} · 游标 x=${lx.toFixed(1)} · ${n} 车 · "${t1}" / "${t2}"`);
    prev = x;
  });
  if (!mono) { console.log('✗ 队尾非单调'); fail++; }

  // 面板宽度：两张图共用一个 W，缩放后裁切宽度必须落在画布内
  panels.forEach(p => {
    const x = +(p.rc.attrs.x || 0), w = +(p.rc.attrs.width || 0);
    if (!(w >= 0) || x + w > 1001) { console.log(`✗ ${p.id} 裁切矩形越界 x=${x} w=${w}`); fail++; }
  });

  // 各面板是否都填上了内容
  ['chart', 'cases', 'lcChart', 'wait', 'daily'].forEach(id => {
    const h = store[id] ? store[id].innerHTML : '';
    console.log(`${id.padEnd(8)} ${h.length ? h.length + ' 字符' : '★ 空'}`);
    if (!h.length) fail++;
  });
} catch (e) {
  console.log('✗ 运行时异常：' + e.message);
  console.log(e.stack.split('\n').slice(1, 4).join('\n'));
  fail++;
}
console.log(fail ? `\n✗ ${fail} 项失败` : '\n✓ 全部通过');
process.exit(fail ? 1 : 0);