/* ============ 平面俯视图（真比例） ============ */
/* 同一套几何画两遍：上面是全程概览（1:20 真实比例，看得见整条路），
   下面是瓶颈段放大（−24→166m，横向拉开到能看清每一辆车）。
   两遍共用一个渲染函数 —— 形状、车道、车辆位置完全同源，不会互相打架。 */
(function plan(){
  const T = D.track, L = D.layout, g = D.geometry;
  const ue = L.u_axis[0], un = L.u_axis[1];
  // rot 返回 [u, v]：u = 横向（右/东为正，米），v = 沿路（越小越靠下游）
  const rot = (e, n) => [-e*un + n*ue, e*ue + n*un];

  const LANE_M = 3.75;              // 一条车道宽（米）
  const CAR_L = 6.2, CAR_W = 3.2;   // 车长 / 车宽（米）
  const SP = g.park;                // 车头间距 7m

  const interp = (A, s) => {
    if (!A || !A.length) return null;
    if (s <= A[0][2]) return [A[0][0], A[0][1]];
    if (s >= A[A.length - 1][2]) return [A[A.length-1][0], A[A.length-1][1]];
    for (let i = 0; i < A.length - 1; i++){
      if (A[i][2] <= s && s <= A[i+1][2]){
        const f = (s - A[i][2]) / ((A[i+1][2] - A[i][2]) || 1);
        return [A[i][0] + f*(A[i+1][0]-A[i][0]), A[i][1] + f*(A[i+1][1]-A[i][1])];
      }
    }
    return null;
  };

  /* 灯南的排队：**只有一列**，压在靠西那条车道上。
     这一处以前是两道交替摆的（105 辆、每道 52 排、只铺到 −36m），
     等价于假设「两条队一样长」—— 正是最早那个错。
     真实观测是：主车道一列从 −404 一路排到 +166（81 辆），
     而右边那条道（侧车道）灯南几乎是空的，正因为空，才有车想挤进去。
     所以这里只画一列，另一条道留白 —— 留白本身就是这张图要说的事。

     灯北那 166m 由 CARLINK 单独画（双车道、47 格），不在这里重复。 */
  const CARLIST = [];
  const N_S = Math.round(-g.tail / SP);           // 灯南一列 = 404/7 ≈ 58 辆
  const OFF_MAIN = -LANE_M / 2;                   // 靠西那条道
  for (let i = 0; i < N_S; i++){
    const sc = g.tail + SP * (i + 0.5);
    if (sc > -0.4) break;
    const p = interp(T.main, sc), q = interp(T.main, sc + 1.2);
    if (!p || !q) continue;
    const u1 = rot(p[0], p[1])[0] + OFF_MAIN;
    const u2 = rot(q[0], q[1])[0] + OFF_MAIN;
    // 车身角度只跟 u 的变化有关，与缩放无关，算一次就够
    CARLIST.push([sc, u1, Math.atan2(u2 - u1, 1.2) * 180 / Math.PI]);
  }

  /* 灯北 166m 里压着的车（模型里叫「链路格」，共 47 格 = 2×166/7）。
     这一段路面本身看不出堵 —— 绿灯亮着、车不动，全因为下游合流点吃不下。

     **几何不是两条平行线走到底**，要按真实拓扑分两段摆：
       0 → +80   主道双车道，红绿灯出来就分左右两条（偏移 ±LANE_M/2）
       +80 → +166 主道一条（居中）+ 侧道（走 T.side 那条弧线）
     所以 47 格 = 23（前段双车道）+ 24（后段主道 12 + 侧道 12）。

     以前这里把 47 格全摆在 T.main 两侧，于是侧道那列被画在主道中间，
     而真正凸向东边的弧线上是空的 —— 图和文字对不上。 */
  const CARLINK = [];
  const pushLink = (sc, u1, u2) => {
    CARLINK.push([sc, u1, Math.atan2(u2 - u1, 1.2) * 180 / Math.PI]);
  };
  const linkPt = (A, sc, off) => {
    const p = interp(A, Math.min(sc, g.merge - 0.5));
    const q = interp(A, Math.min(sc, g.merge - 0.5) + 1.2);
    if (!p || !q) return null;
    return [rot(p[0], p[1])[0] + off, rot(q[0], q[1])[0] + off];
  };

  // 前段 0→80：双车道
  for (let k = 0; 7 * (Math.floor(k/2) + 0.5) < g.split; k++){
    const off = (k % 2 ? 1 : -1) * LANE_M / 2;
    const sc = SP * (Math.floor(k/2) + 0.5);
    const pt = linkPt(T.main, sc, off);
    if (pt) pushLink(sc, pt[0], pt[1]);
  }
  // 后段 80→166：主道居中 + 侧道走弧线，成对往北铺
  const nB = Math.round((g.merge - g.split) / SP);   // 12 排
  for (let k = 0; k < nB; k++){
    const sc = g.split + SP * (k + 0.5);
    const pm = linkPt(T.main, sc, 0);
    if (pm) pushLink(sc, pm[0], pm[1]);
    const ps = linkPt(T.side, Math.min(sc, g.merge - 0.5), 0);
    if (ps) pushLink(sc, ps[0], ps[1]);
  }

  const REFS = [];
  // 各面板的真实坐标范围，供冒烟测试核对越界（渲染时实测，不是从 SVG 字符串瞎猜）
  window.PLAN_BOUNDS = [];

  function panel(cfg){
    const { id, W, padL, padR, sFrom, sTo, uFrom, uTo, y0, stub, cursor, ruler } = cfg;
    const BOUNDS = { id, minX: 1e9, maxX: -1e9, minY: 1e9, maxY: -1e9 };
    window.PLAN_BOUNDS.push(BOUNDS);
    const SC = (W - padL - padR) / (sTo - sFrom + stub);   // px per metre，横纵同一个值
    const lw = LANE_M * SC;
    const xOf = s => padL + (s - sFrom) * SC;              // s 越大（越靠岛内）越靠右
    const yOf = u => y0 + (u - uFrom) * SC;                // u 越大（越靠东）越靠下
    const bandBot = y0 + (uTo - uFrom) * SC;
    // 底部留白按"这张图底下到底要放多少东西"算，不用一个数糊弄两张图。
    // 从下往上排：南北方向 → 比例尺 → 段长标尺 → 节点标签，逐行给间距。
    const botPad = ruler ? 130 : 96;
    const H = bandBot + botPad;
    const yRow0 = bandBot + 30, yRow1 = bandBot + 50;
    const yRuler = bandBot + 74;                  // 段长标尺线
    const yBar = bandBot + (ruler ? 112 : 78);    // 比例尺线
    const yNS = bandBot + (ruler ? 124 : 90);     // 南北方向
    const fy = n => n.toFixed(1);

    const proj = (A, s, off) => {
      const p = interp(A, s); if (!p) return null;
      const q = [xOf(s), yOf(rot(p[0], p[1])[0] + (off || 0))];
      // 记下所有真正画到画布上的点，冒烟测试据此查越界
      if (q[0] < BOUNDS.minX) BOUNDS.minX = q[0];
      if (q[0] > BOUNDS.maxX) BOUNDS.maxX = q[0];
      if (q[1] < BOUNDS.minY) BOUNDS.minY = q[1];
      if (q[1] > BOUNDS.maxY) BOUNDS.maxY = q[1];
      return q;
    };
    const projM = (s, off) => proj(T.main, s, off);
    const projS = (s, off) => proj(T.side, s, off);
    const poly = pts => pts.map((p, i) => `${i ? 'L' : 'M'}${fy(p[0])},${fy(p[1])}`).join(' ');
    const along = (fn, a, b, off) => {
      const out = [], step = Math.max(1.2, (b - a) / 220);
      for (let s = a; s < b - 1e-6; s += step){ const q = fn(s, off); if (q) out.push(q); }
      const q = fn(b, off); if (q) out.push(q);
      return out;
    };

    const S_END = g.merge;
    const S_TP = S_END - 15;      // 右车道开始收窄的位置
    // 路面从本面板自己的视野起点开始画。放大图只看 −26→166，
    // 不能从 −404 起 —— 否则整条路会被投到画布外几千像素处。
    const S_BEG = Math.max(sFrom, g.tail);

    let s = `<svg viewBox="0 0 ${W} ${H.toFixed(0)}" role="img" aria-label="${cfg.label}">`;

    s += `<defs>
      <linearGradient id="qg-${id}" gradientUnits="userSpaceOnUse"
        x1="${fy(xOf(g.tail))}" y1="0" x2="${fy(xOf(0))}" y2="0">
        <stop offset="0" stop-color="#e2574c" stop-opacity="0"/>
        <stop offset=".5" stop-color="#e2574c" stop-opacity=".10"/>
        <stop offset="1" stop-color="#e2574c" stop-opacity=".28"/>
      </linearGradient>
      <clipPath id="qc-${id}"><rect id="qcR-${id}" x="0" y="0" width="${W}" height="${H.toFixed(0)}"/></clipPath>
      <clipPath id="rt-${id}"><rect x="0" y="0" width="${W}" height="${H.toFixed(0)}"/></clipPath>
      <filter id="gl-${id}" x="-90%" y="-90%" width="280%" height="280%">
        <feGaussianBlur stdDeviation="${cursor ? 2.4 : 4.5}" result="b"/>
        <feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge>
      </filter>
    </defs>
    <g clip-path="url(#rt-${id})" id="rtg-${id}">`;

    /* --- 路基：比路面宽一圈，压出硬边 --- */
    s += `<path d="${poly(along(projM, S_BEG, S_TP, 0))}" fill="none"
           stroke="#0a0d12" stroke-width="${(lw*2 + 8).toFixed(1)}" stroke-linejoin="round"/>`;
    s += `<path d="${poly(along(projS, Math.max(sFrom, g.split), S_END, 0))}" fill="none"
           stroke="#0a0d12" stroke-width="${(lw + 7).toFixed(1)}" stroke-linejoin="round"/>`;

    /* --- 沥青 --- */
    s += `<path d="${poly(along(projM, S_BEG, S_TP, 0))}" fill="none"
           stroke="#20262f" stroke-width="${(lw*2).toFixed(1)}" stroke-linejoin="round"/>`;
    const tp = [projM(S_TP, -LANE_M), projM(S_TP, LANE_M), projM(S_END, 0), projM(S_END, -LANE_M)];
    s += `<path d="${poly(tp)} Z" fill="#20262f"/>`;
    s += `<path d="${poly(along(projS, Math.max(sFrom, g.split), S_END, 0))}" fill="none"
           stroke="#20262f" stroke-width="${lw.toFixed(1)}" stroke-linejoin="round"/>`;
    if (stub > 0){
      const p0 = projM(S_END, -LANE_M / 2), x1 = xOf(S_END + stub);
      s += `<path d="M${fy(p0[0])},${fy(p0[1])} L${fy(x1)},${fy(p0[1])}"
             stroke="#20262f" stroke-width="${(lw*0.9).toFixed(1)}" stroke-opacity=".8"/>`;
    }

    /* --- 标线：两侧实线 + 中间虚线 --- */
    [-LANE_M, LANE_M].forEach(off => {
      const end = off > 0 ? S_TP : S_END;
      s += `<path d="${poly(along(projM, S_BEG, end, off))}" fill="none"
             stroke="#404b5a" stroke-width="1" stroke-opacity=".95"/>`;
    });
    s += `<path d="${poly(along(projM, S_BEG, S_TP - 3, 0))}" fill="none"
           stroke="#5f6e80" stroke-width="1" stroke-dasharray="9 9" stroke-opacity=".75"/>`;
    const e1 = projM(S_TP, LANE_M), e2 = projM(S_END, 0);
    s += `<path d="M${fy(e1[0])},${fy(e1[1])} L${fy(e2[0])},${fy(e2[1])}"
           stroke="#404b5a" stroke-width="1" stroke-opacity=".95"/>`;

    /* --- 排队热区 + 车辆（一起被同一个 clip 裁，随队尾伸缩） --- */
    s += `<g clip-path="url(#qc-${id})">`;
    s += `<path d="${poly(along(projM, S_BEG, 0, 0))}" fill="none"
           stroke="url(#qg-${id})" stroke-width="${(lw*2 + 6).toFixed(1)}" stroke-linecap="butt"/>`;
    const cl = CAR_L * SC, cw = CAR_W * SC;
    let nPainted = 0;
    CARLIST.forEach(c => {
      const sc = c[0], u1 = c[1], ang = c[2];
      if (sc < sFrom - 4 || sc > sTo + 4) return;
      nPainted++;
      const x = xOf(sc), y = yOf(u1);
      s += `<rect x="${(-cl/2).toFixed(1)}" y="${(-cw/2).toFixed(1)}"
             width="${cl.toFixed(1)}" height="${cw.toFixed(1)}" rx="${(cw*0.3).toFixed(1)}"
             fill="#c1493f" stroke="#0a0d12" stroke-width=".55"
             transform="translate(${fy(x)},${fy(y)}) rotate(${ang.toFixed(1)})"/>`;
    });
    s += `</g>`;

    /* --- 灯北走廊里的车：按当前 link 格数往北铺 --- */
    s += `<g id="lk-${id}">`;
    CARLINK.forEach((c, i) => {
      const sc = c[0], u1 = c[1], ang = c[2];
      if (sc < sFrom - 4 || sc > sTo + 4) return;
      const x = xOf(sc), y = yOf(u1);
      // 前 nLink 辆不透明，其余藏起来 —— 靠 opacity 切换比重建 DOM 便宜
      s += `<rect data-i="${i}" x="${(-cl/2).toFixed(1)}" y="${(-cw/2).toFixed(1)}"
             width="${cl.toFixed(1)}" height="${cw.toFixed(1)}" rx="${(cw*0.3).toFixed(1)}"
             fill="#6d4b48" stroke="#0a0d12" stroke-width=".55"
             transform="translate(${fy(x)},${fy(y)}) rotate(${ang.toFixed(1)})"/>`;
    });
    s += `</g>`;

    /* --- 行车方向箭头（合流段以北，这里不排队） --- */
    [[10, 34], [70, 94], [128, 152]].forEach(ab => {
      if (ab[1] > S_TP - 4) return;
      const a = projM(ab[0], 0), b = projM(ab[1], 0);
      if (!a || !b) return;
      s += `<path d="M${fy((a[0]+b[0])/2 - 3)},${fy(a[1] - 3.2)} l4.5,0 l0,6.4 l-4.5,0 z"
             fill="#5f6e80" opacity=".55"/>`;
      s += `<path d="M${fy((a[0]+b[0])/2 + 1)},${fy(a[1] - 4.6)} l5.5,4.6 l-5.5,4.6 z"
             fill="#5f6e80" opacity=".55"/>`;
    });

    /* --- 红绿灯：右侧路肩上的一个信号头 --- */
    const lg = projM(0, LANE_M + 2.6);
    if (lg){
      const r0 = cursor ? 4.6 : 7.5;
      s += `<circle cx="${fy(lg[0])}" cy="${fy(lg[1])}" r="${r0}" fill="#e2574c" opacity=".20" filter="url(#gl-${id})"/>`;
      s += `<circle cx="${fy(lg[0])}" cy="${fy(lg[1])}" r="${cursor ? 2.4 : 3.6}"
             fill="#ff7164" stroke="#0a0d12" stroke-width="1.2"/>`;
    }

    /* --- 闸门：不落杆，只画一道虚线 --- */
    const ga = projM(g.gate, -LANE_M - 1.2), gb = projM(g.gate, LANE_M + 1.2);
    if (ga && gb){
      s += `<line x1="${fy(ga[0])}" y1="${fy(ga[1])}" x2="${fy(gb[0])}" y2="${fy(gb[1])}"
             stroke="#d9a13b" stroke-width="1.2" stroke-dasharray="3 3" opacity=".7"/>`;
    }

    /* --- 断面节点：标签统一放在路带下方，两行交错避让 --- */
    const yRow = [yRow0, yRow1];
    cfg.nodes.forEach(n => {
      const p = projM(n.s, 0); if (!p) return;
      const ly = yRow[n.row];
      s += `<line x1="${fy(p[0])}" y1="${fy(p[1])}" x2="${fy(p[0])}" y2="${fy(ly - 12)}"
             stroke="${n.c}" stroke-width="1" stroke-opacity=".32"/>`;
      s += `<circle cx="${fy(p[0])}" cy="${fy(p[1])}" r="${cursor ? 3.4 : 4.6}"
             fill="${n.c}" stroke="#0a0d12" stroke-width="1.4"/>`;
      s += `<text x="${fy(p[0])}" y="${ly}" font-size="12" text-anchor="${n.anc}">
             <tspan fill="${n.c}" font-weight="600">${n.t}</tspan><tspan
               fill="#6b7a8c" font-size="10.5" dx="6">${n.tag}</tspan></text>`;
    });

    /* --- 段长标尺 --- */
    if (ruler){
      const yR = yRuler;
      const SEG = [
        [g.tail, 0, '404 m · 排队段', '#e2574c'],
        [0, g.split, '80 m', '#8b9aad'],
        [g.split, g.gate, '43 m', '#8b9aad'],
        [g.gate, g.merge, '43 m', '#8b9aad'],
      ];
      SEG.forEach(sg => {
        const x1 = xOf(sg[0]), x2 = xOf(sg[1]);
        s += `<line x1="${fy(x1)}" y1="${yR}" x2="${fy(x2)}" y2="${yR}"
               stroke="${sg[3]}" stroke-width="2" opacity=".45"/>`;
        [x1, x2].forEach(x => {
          s += `<line x1="${fy(x)}" y1="${yR-4}" x2="${fy(x)}" y2="${yR+4}"
                 stroke="${sg[3]}" stroke-width="1.2" opacity=".45"/>`;
        });
        s += `<text x="${fy((x1+x2)/2)}" y="${yR+16}" fill="${sg[3]}" font-size="10.5"
               text-anchor="middle" opacity=".9">${sg[2]}</text>`;
      });
    }

    /* --- 南北标注：挪到底部一行，顶部整条留给队尾游标的动态标签 --- */
    const ny = yNS;
    s += `<text x="${padL}" y="${ny}" fill="#63707f" font-size="11">岛外 · 南</text>`;
    s += `<text x="${W - padR}" y="${ny}" fill="#3fb950" font-size="11" text-anchor="end">岛内 · 北 →</text>`;

    /* --- 比例尺 --- */
    let barM = 10;
    [10, 20, 50, 100, 200, 500].forEach(c => {
      if (Math.abs(c*SC - 110) < Math.abs(barM*SC - 110)) barM = c;
    });
    const barPx = barM * SC, bx = padL, by = yBar;
    s += `<line x1="${bx}" y1="${by}" x2="${fy(bx+barPx)}" y2="${by}" stroke="#4a5a70" stroke-width="1.5"/>`;
    [0, barPx].forEach(dx => {
      s += `<line x1="${fy(bx+dx)}" y1="${by-4}" x2="${fy(bx+dx)}" y2="${by+4}" stroke="#4a5a70" stroke-width="1.5"/>`;
    });
    s += `<text x="${fy(bx+barPx+8)}" y="${by+4}" fill="#63707f" font-size="10">${barM} m</text>`;
    s += `<text x="${bx}" y="${by-11}" fill="#4a5a70" font-size="9.5">等比 ${SC.toFixed(2)} px/m</text>`;

    s += `</g></svg>`;

    const host = document.getElementById(id);
    host.innerHTML = s;

    const svgEl = host.querySelector('svg');
    BOUNDS.H = H; BOUNDS.bandBot = bandBot; BOUNDS.bandTop = y0;
    BOUNDS.cars = nPainted; BOUNDS.SC = SC;
    const ref = { id, svg: svgEl, W, padL, padR, xOf, bounds: BOUNDS };
    if (cursor){
      const NSX = 'http://www.w3.org/2000/svg';
      const grp = svgEl.querySelector(`#rtg-${id}`);
      const gCur = document.createElementNS(NSX, 'g');
      const mk = (tag, at) => {
        const el = document.createElementNS(NSX, tag);
        for (const k in at) el.setAttribute(k, at[k]);
        gCur.appendChild(el); return el;
      };
      const line = mk('line', { y1: y0 - 8, y2: bandBot + 8, stroke:'#ffd479',
        'stroke-width':1.5, 'stroke-dasharray':'4 4', opacity:.8 });
      const dot = mk('circle', { cy: (y0 + bandBot) / 2, r:4.6, fill:'#ffd479',
        stroke:'#0a0d12', 'stroke-width':1.8 });
      const t1 = mk('text', { y: y0 - 30, fill:'#ffd479', 'font-size':11.5, 'font-weight':600 });
      const t2 = mk('text', { y: y0 - 16, fill:'#b08f4a', 'font-size':10.5 });
      grp.appendChild(gCur);
      ref.cur = { line, dot, t1, t2 };
    }
    ref.lk = svgEl.querySelector(`#lk-${id}`);
    REFS.push(ref);
  }

  /* ---------- 上：全程概览（真比例，1:20） ---------- */
  panel({
    id: 'plan', label: '瓶颈链路平面俯视图（全程真比例）',
    W: 1000, padL: 46, padR: 46,
    sFrom: g.tail, sTo: g.merge, stub: 34,
    uFrom: -4.5, uTo: 27.5, y0: 66, cursor: true, ruler: true,
    nodes: [
      { s:g.tail,  t:'排队末端', tag:`${D.geometry.n_vis} 车`, c:'#e2574c', row:0, anc:'start'  },
      { s:0,       t:'红绿灯',   tag:`${D.meta.cap_nb}`, c:'#3fb950', row:0, anc:'middle' },
      { s:g.split, t:'分流点',   tag:'+80',    c:'#7d8ea4', row:1, anc:'middle' },
      { s:g.gate,  t:'闸门',     tag:'+123',   c:'#a98b45', row:0, anc:'middle' },
      { s:g.merge, t:'2 并 1',   tag:`${D.meta.mu_merge.toFixed(0)} ★`, c:'#e2574c', row:1, anc:'end'    },
    ],
  });

  /* ---------- 下：瓶颈段放大（每辆车都看得清） ---------- */
  panel({
    id: 'planZ', label: '瓶颈段放大：红绿灯到合流点',
    W: 1000, padL: 62, padR: 62,
    sFrom: -26, sTo: g.merge, stub: 30,
    uFrom: -5.5, uTo: 28, y0: 58, cursor: false, ruler: false,
    nodes: [
      { s:-24,     t:'排队队尾方向', tag:'← 404m', c:'#e2574c', row:0, anc:'start'  },
      { s:0,       t:'红绿灯',       tag:`${D.meta.cap_nb}`, c:'#3fb950', row:0, anc:'middle' },
      { s:g.split, t:'分流点',       tag:'+80',    c:'#7d8ea4', row:1, anc:'middle' },
      { s:g.gate,  t:'闸门不落杆',   tag:'+123',   c:'#a98b45', row:0, anc:'middle' },
      { s:g.merge, t:'2 并 1',       tag:`${D.meta.mu_merge.toFixed(0)} ★`, c:'#e2574c', row:1, anc:'end'    },
    ],
  });

  document.getElementById('planNote').innerHTML =
    `两条车道各 ${LANE_M}m 宽、车 ${CAR_L}×${CAR_W}m，按 7m 车头间距一格格摆。<br>` +
    `<b>灯南 404m 只有一列</b>（${N_S} 辆，靠西那条道），另一条道留空 —— ` +
    `这是你实测到的样子，也正是「为什么有人想挤侧道」的原因。<br>` +
    `灯北 166m 才是双车道：主道 + 侧道一起排到 +166，共 ${D.geometry.n_vis} 辆。` +
    `侧车道在 +80 分叉、向东凸出最多 15m 再收回，就是你圈的「这是个弯路」。`;

  /* --- 队尾游标：由「一天怎么堆起来」那一节的悬停驱动 --- */
  window.PLANTAIL = function(q){
    const qq = Math.max(0, Math.min(q, 660));
    // 只算**灯南这一列**。以前这里是 qq*2/SP，把两条道都算进去，
    // 于是 404m 报 115 辆 —— 那个 ×2 是「两队一样长」的残留。
    // 现在灯南就是一列，405m 报 58 辆，跟图上画的车数对得上。
    const nCars = Math.round(Math.min(qq, -g.tail) / SP);
    REFS.forEach(r => {
      // 队列超过 −404 时几何就没了，裁切与游标一起夹在左边界，不在空白处画假车
      const cut = Math.max(r.xOf(-qq), r.padL);
      const rc = r.svg.querySelector(`#qcR-${r.id}`);
      if (rc){
        rc.setAttribute('x', cut.toFixed(1));
        rc.setAttribute('width', Math.max(0, r.W - cut).toFixed(1));
      }
      if (!r.cur) return;
      const over = qq > Math.abs(g.tail) + 0.5;
      const cx = cut;
      r.cur.line.setAttribute('x1', cx); r.cur.line.setAttribute('x2', cx);
      r.cur.dot.setAttribute('cx', cx);
      // 靠边时改对齐，避免字被画布切掉
      const anc = cx < 190 ? 'start' : (cx > r.W - 190 ? 'end' : 'middle');
      const dx = anc === 'start' ? 6 : (anc === 'end' ? -6 : 0);
      [r.cur.t1, r.cur.t2].forEach(t => {
        t.setAttribute('text-anchor', anc);
        t.setAttribute('x', cx + dx);
      });
      r.cur.t1.textContent = qq < 1 ? '队尾 · 无排队' : `队尾 −${Math.round(qq)} m`;
      r.cur.t2.textContent = qq < 1 ? ''
        : over ? `约 ${nCars} 辆 · 已越出你标注的 −404`
        : `约 ${nCars} 辆车压在这里`;
    });
    return nCars;
  };
  /* --- 灯北走廊占用：n 格就点亮 n 辆，其余藏着 --- */
  window.LINKFILL = function(n){
    const nn = Math.max(0, Math.min(Math.round(n || 0), CARLINK.length));
    REFS.forEach(r => {
      if (!r.lk || !r.lk.children) return;
      r.lk.children.forEach(rc => {
        const i = +(rc.getAttribute ? rc.getAttribute('data-i') : rc.attrs['data-i']);
        if (rc.style) rc.style.opacity = (i < nn) ? 1 : 0;
      });
    });
    return nn;
  };

  // 初始停在你到队尾那一刻的快照
  const iRef0 = D.series.xs_min.findIndex(v => v >= (7 + 46/60 - D.meta.t0) * 60);
  const i0 = Math.max(0, iRef0);
  window.PLANTAIL(D.series.queue[i0]);
  window.LINKFILL(D.series.link ? D.series.link[i0] : 0);
})();