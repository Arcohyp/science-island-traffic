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

  const svg = store['plan'] ? store['plan'].innerHTML : '';
  console.log(`plan SVG ${svg.length} 字符 · NaN ${(svg.match(/NaN/g) || []).length} 个 · 越界 ${(svg.match(/-\d{3,}\.\d/g) || []).length} 处负数超大值`);
  if ((svg.match(/NaN/g) || []).length) fail++;

  console.log(`PLANTAIL 注册：${typeof out.PLANTAIL}`);
  if (typeof out.PLANTAIL !== 'function') fail++;

  const qBand = store['@#plan svg'].querySelector('#qBand');
  const qLine = store['@#plan svg'].querySelector('#qLine');
  const gt = store['@#plan svg'].children.find(c => c._key === 'g');
  const tLab = gt ? gt.children[2] : null;
  const tSub = gt ? gt.children[3] : null;

  // 单调性：队列越长，队尾游标越靠左（x 越小），到 −404 后夹住在左边界
  let prev = Infinity, mono = true;
  [0, 40, 120, 250, 404, 454, 520].forEach(q => {
    const n = out.PLANTAIL(q);
    const hidden = qBand.style.opacity === 0;
    const d = qBand.attrs.d || 'M0,0';
    const x = hidden ? prev : +d.match(/M([\d.]+)/)[1];
    const lx1 = +(gt ? gt.children[0].attrs.x1 : NaN);
    if (!hidden && x > prev + 0.01) mono = false;
    console.log(`  q=${String(q).padStart(3)} m → 带起点 ${hidden ? '(隐藏)' : 'x=' + x.toFixed(1)} · 游标 x=${lx1.toFixed(1)} · ${n} 车 · "${tLab ? tLab.textContent : ''}" / "${tSub ? tSub.textContent : ''}"`);
    prev = x;
  });
  if (!mono) { console.log('✗ 队尾游标非单调'); fail++; }

  const nanAttr = [qBand, qLine, gt].filter(Boolean).some(n =>
    Object.values(n.attrs).concat(gt ? gt.children.map(c => Object.values(c.attrs)).flat() : [])
      .some(v => /NaN|Infinity/.test(v)));
  if (nanAttr) { console.log('✗ 队列带出现 NaN 坐标'); fail++; }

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