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
  // 438 是实测平滑峰值，454/520 故意越界，验「越过 −404 之后」的裁切与夹边
  let prev = Infinity, mono = true;
  [0, 40, 120, 250, 404, 438, 520].forEach(q => {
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

  // ---- 左转进口：它曾经整段在画布外（u=−23.8 vs 画布 −4.5），
  // 于是「图上没有左转车流」一直没人发现。这里钉三件事：
  //   ① data.json 带了 left_in 且数值合理
  //   ② 两张图里都真的画了它（有 #b4552a 左转色）
  //   ③ 画布左边界容得下 u=−23.8，不再被裁掉
  {
    const LI = D.left_in;
    if (!LI || !LI.known || !LI.mouth) {
      console.log('✗ left_in 缺失 —— 左转进口会从图上消失'); fail++;
    } else {
      if (!(LI.span_m > 10 && LI.span_m < 60)) { console.log(`✗ left_in.span_m=${LI.span_m} 不合理`); fail++; }
      if (!(LI.known.u < -15)) { console.log(`✗ left_in.known.u=${LI.known.u}，左转进口应在主道西侧 15m 外`); fail++; }
      const uFromMain = -26.5;
      if (!(LI.known.u > uFromMain + 1)) {
        console.log(`✗ 左转进口 u=${LI.known.u} 超出画布左边界 ${uFromMain} —— 又会被裁掉`); fail++;
      }
      ['plan', 'planZ'].forEach(id => {
        const svg = store[id] ? store[id].innerHTML : '';
        const n = (svg.match(/b4552a/gi) || []).length;
        if (n < 3) { console.log(`✗ ${id} 里左转元素只有 ${n} 处（应 ≥3：沥青边/箭头/车）`); fail++; }
        else console.log(`${id.padEnd(6)} 左转元素 ${n} 处 · 占合流 ${(LI.share_merge*100).toFixed(0)}% · 相位用到 ${(LI.util*100).toFixed(0)}%`);
      });
    }
  }

  // 面板宽度：两张图共用一个 W，缩放后裁切宽度必须落在画布内
  panels.forEach(p => {
    const x = +(p.rc.attrs.x || 0), w = +(p.rc.attrs.width || 0);
    if (!(w >= 0) || x + w > 1001) { console.log(`✗ ${p.id} 裁切矩形越界 x=${x} w=${w}`); fail++; }
  });

  // 各面板是否都填上了内容
  ['chart', 'cases', 'lcChart', 'wait', 'daily', 'cmp', 'degen', 'school'].forEach(id => {
    const h = store[id] ? store[id].innerHTML : '';
    console.log(`${id.padEnd(8)} ${h.length ? h.length + ' 字符' : '★ 空'}`);
    if (!h.length) fail++;
  });

  // 简并脊线：这一节的立论就是「每个点残差都是 0」。
  // 若哪天后端导出漏了、或 ridge() 撞到二分边界混进了假点，
  // 页面会照样渲染成一张漂亮的表，但结论已经失效 —— 所以必须断言。
  {
    const h = store['degen'] ? store['degen'].innerHTML : '';
    const txt = h.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ');
    const R = D.ridge || {};
    const P = R.pts || [];
    // 脊线至少要有 5 个点，否则「一条线」讲不成立
    if (P.length < 5) { console.log(`✗ degen 脊线只有 ${P.length} 个点`); fail++; }
    // 每个点的残差必须接近 0 —— 有非零残差说明那一点没真命中，是假点
    const badResid = P.filter(r => Math.abs(r.resid) > 1.0);
    if (badResid.length) {
      console.log(`✗ degen 脊线含 ${badResid.length} 个未收敛点（残差 > 1m）`); fail++;
    }
    // λ 必须随 f_left 单调升 —— 这是脊线的物理含义，方向反了就是拟合出了问题
    const up = P.every((r, i) => i === 0 || r.lam_peak >= P[i - 1].lam_peak - 1);
    if (!up) { console.log('✗ degen 脊线 λ 非单调'); fail++; }
    // 页面必须真的把两端的 λ 都印出来
    const lamLo = Math.round(P[0] ? P[0].lam_peak : 0).toLocaleString('en-US');
    const lamHi = Math.round(P.length ? P[P.length - 1].lam_peak : 0).toLocaleString('en-US');
    if (lamLo && !txt.includes(lamLo)) { console.log(`✗ degen 没印出低端 λ=${lamLo}`); fail++; }
    if (lamHi && !txt.includes(lamHi)) { console.log(`✗ degen 没印出高端 λ=${lamHi}`); fail++; }
    if (!/侧道/.test(txt)) { console.log('✗ degen 缺侧道那段（今天新拿到的观测）'); fail++; }
    console.log(`脊线：${P.length} 点 · λ ${lamLo}→${lamHi} · 斜率 ${R.slope} veh/h per 1pp · 侧道实测 ${R.side_obs} vs 模型 ${R.stock ? R.stock.low.side_implied : '?'} 辆`);
  }

  // cmp 是守恒分解，三个数必须自洽：侧道吸走的 + 时间占的 = 主道缩短的
  // 数字对不上不会崩，但会把结论讲错，所以单独断言一遍
  {
    const h = store['cmp'] ? store['cmp'].innerHTML : '';
    const stripped = h.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ');
    const bad = /undefined|NaN|Infinity|\[object/.test(stripped);
    if (bad) { console.log('✗ cmp 输出含 undefined/NaN'); fail++; }
    // 两条观测都在场的情况下，必须出现「侧道多吸走」「总数本来就少」和守恒等式
    if (!/侧道多吸走/.test(stripped) || !/总数本来就少/.test(stripped)) {
      console.log('✗ cmp 缺少守恒分解两项'); fail++;
    }
    const m = stripped.match(/侧道多吸走\s*(\d+)\s*米[\s\S]*?总数本来就少\s*(\d+)\s*米/);
    if (!m) { console.log('✗ cmp 两项数值没解析出来'); fail++; }
    else console.log(`守恒分解：侧道 ${m[1]} m + 时间 ${m[2]} m = ${(+m[1]) + (+m[2])} m`);

    // 「时间能解释多少」必须真的算出一个数。series.xs_min 是相对 t0 的偏移，
    // 拿钟表时刻去查会静默夹到序列末端、得出 -0.0 辆仍显示「对不上」，
    // 这种「看着像正常数字」的错比崩溃更难发现，所以单独钉一条。
    const iv = stripped.match(/总车数该变\s*([+-]?\d+\.\d)\s*辆/);
    if (!iv) {
      if (/没法验/.test(stripped)) { console.log('✗ 时间效应：观测时刻落在曲线定义域外，检查 xs_min 的偏移换算'); fail++; }
      else { console.log('✗ 时间效应那一段没渲染出数字'); fail++; }
    } else {
      console.log(`时间效应：曲线预测 ${iv[1]} 辆 · 剩下 ${(stripped.match(/剩下\s*([+-]?\d+\.\d)\s*辆/) || [])[1] || '?'} 辆`);
      if (Math.abs(parseFloat(iv[1])) < 0.05) {
        console.log('✗ 时间效应预测 0.0 辆 —— series 时间轴对不上，基本可断定取错了索引');
        fail++;
      }
      // 守恒等式也必须出现：d_main = d_tot − d_side
      if (!/ⓐ|ⓑ/.test(stripped)) { console.log('✗ cmp 没给出 ⓐ/ⓑ 两种可能'); fail++; }
    }

    // 序列网格必须是整分钟的。前端 qAt 现在做线性插值，网格再粗也不会崩，
    // 但「观测时刻正好落在网格上」这个性质一丢，看板和 compare.py 就会各报一个数
    // （曾经是 -8.0 vs -6.0 辆）。这里直接钉住步长。
    const gxs = D.series.xs_min;
    const step = gxs.length > 1 ? gxs[1] - gxs[0] : 0;
    if (step !== 1) {
      console.log(`✗ series 网格步长 ${step} 分钟，应为 1 —— 看板与 compare.py 会在「时间效应」上分歧`);
      fail++;
    }
    if (gxs.length !== D.series.queue.length || gxs.length !== D.series.lambda.length) {
      console.log('✗ series 三条序列长度不一致'); fail++;
    }
  }

  // 学校作息：这一节回答「岛上有学校，放假影响多大」。
  // 它不是再加一个自由度，而是给一个斜率 —— 所以断言的重点是
  // 「斜率算出来了没有」「曲线是不是真的在 t 这个时刻算的」。
  // 若 school_export() 误用 T_REF（7:46 的 404m 标定点）而观测是 7:43 的 254.8m，
  // 表里 +0% 那行会印出 404m，和上面 daily 那张表自相矛盾 —— 页面照常渲染，
  // 但「需求动 1% = 33 米」这条结论就挂在了一个错基准上。
  {
    const S = D.school || {};
    const P = S.curve || [];
    const h = store['school'] ? store['school'].innerHTML : '';
    const txt = h.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ');

    if (!S.t || !P.length) {
      console.log('✗ school 缺失 —— 学校作息那节会是空的'); fail++;
    } else {
      if (P.length < 5) { console.log(`✗ school 曲线只有 ${P.length} 点`); fail++; }
      const z = P.find(r => r.pct === 0);
      if (!z) { console.log('✗ school 曲线没有 pct=0 的基准行'); fail++; }
      else {
        // 基准行必须就是 q0（同一时刻的自洽性）
        if (Math.abs(z.q - S.q0) > 1.5) {
          console.log(`✗ school 基准行 q=${z.q} 与 q0=${S.q0} 不一致`); fail++;
        }
        // 队尾必须随需求单调升：这是 λ>μ 的直接后果，方向反了说明参数被改坏了
        const mono = P.every((r, i) => i === 0 || r.q >= P[i - 1].q - 0.5);
        if (!mono) { console.log('✗ school 队尾不随需求单调'); fail++; }
        // 地板：λ 压到 μ 时队尾应该明显低于基准（信号基线），否则「压不下去」这话是假的
        if (!(S.floor_q < S.q0 * 0.6)) {
          console.log(`✗ school floor_q=${S.floor_q} 不比 q0=${S.q0} 低多少，地板结论站不住`); fail++;
        }
        // 敏感度必须为正且量级正确（m/veh/h）。实测约 1.8；放到 0.3~8 之间才算合理
        if (!(S.sens_m_per_veh > 0.3 && S.sens_m_per_veh < 8)) {
          console.log(`✗ school sens=${S.sens_m_per_veh} m/veh/h 量级不对`); fail++;
        }
        // 页面必须真的印出斜率与地板这两个数
        const pctStr = String(Math.round(S.sens_m_per_pct));
        if (!txt.includes(pctStr)) { console.log(`✗ school 没印出 ${pctStr} 米/1%`); fail++; }
        if (!/信号基线/.test(txt)) { console.log('✗ school 缺「信号基线」那段'); fail++; }
        if (/undefined|NaN/.test(txt)) { console.log('✗ school 输出含 undefined/NaN'); fail++; }
        console.log(`学校作息：t=${S.t} q0=${S.q0}m · λ ${S.lam0} vs μ ${S.mu}（+${S.over_pct}%）· `
          + `${S.sens_m_per_pct} m/1% · 地板 ${S.floor_q}m · ${P.length} 点`);
      }
    }
  }

  // 由 headline() 填的纯文本节点：以前这几处是硬编码（602m / 569m / 1978），
  // 模型参数一改就自相矛盾。这里断言它们真的被填了、且不是占位符。
  const textIds = ['kCapNb','kRatio','kMu','kLam','kLoss','kCross','noteMu','noteNb',
                   'hdrLen','planLen','planLen2','noteLinkMax','capNote','plateauTip'];
  const empties = textIds.filter(id => {
    const n = store[id];
    if (!n) return true;
    // 有的节点用 textContent 填、有的（带 <b> 标红的段落）走 innerHTML —— 两种都算
    const t = String(n.textContent || '').trim() || String(n.innerHTML || '').trim();
    return !t || t === '—';
  });
  if (empties.length) { console.log('✗ 未填充: ' + empties.join(', ')); fail++; }
  else console.log(`文本节点 ${textIds.length} 个全部已填充 ✓`);

  // 链路总长必须等于几何算出来的值，防止又有人手写一个数
  const hdr = store['hdrLen'] ? String(store['hdrLen'].textContent) : '';
  if (hdr !== '570') { console.log(`✗ 页头链路总长 = "${hdr}"，应为 570`); fail++; }
} catch (e) {
  console.log('✗ 运行时异常：' + e.message);
  console.log(e.stack.split('\n').slice(1, 4).join('\n'));
  fail++;
}
console.log(fail ? `\n✗ ${fail} 项失败` : '\n✓ 全部通过');
process.exit(fail ? 1 : 0);