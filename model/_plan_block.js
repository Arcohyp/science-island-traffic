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
    const { id, W, padL, padR, sFrom, sTo, uFrom, uTo, y0, stub, cursor, ruler, liLbl } = cfg;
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
        <stop offset="0" stop-color="#d33b2f" stop-opacity="0"/>
        <stop offset=".5" stop-color="#d33b2f" stop-opacity=".10"/>
        <stop offset="1" stop-color="#d33b2f" stop-opacity=".28"/>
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
           stroke="#ffffff" stroke-width="${(lw*2 + 8).toFixed(1)}" stroke-linejoin="round"/>`;
    s += `<path d="${poly(along(projS, Math.max(sFrom, g.split), S_END, 0))}" fill="none"
           stroke="#ffffff" stroke-width="${(lw + 7).toFixed(1)}" stroke-linejoin="round"/>`;

    /* --- 沥青 --- */
    s += `<path d="${poly(along(projM, S_BEG, S_TP, 0))}" fill="none"
           stroke="#e4e9ef" stroke-width="${(lw*2).toFixed(1)}" stroke-linejoin="round"/>`;
    const tp = [projM(S_TP, -LANE_M), projM(S_TP, LANE_M), projM(S_END, 0), projM(S_END, -LANE_M)];
    s += `<path d="${poly(tp)} Z" fill="#e4e9ef"/>`;
    s += `<path d="${poly(along(projS, Math.max(sFrom, g.split), S_END, 0))}" fill="none"
           stroke="#e4e9ef" stroke-width="${lw.toFixed(1)}" stroke-linejoin="round"/>`;
    if (stub > 0){
      const p0 = projM(S_END, -LANE_M / 2), x1 = xOf(S_END + stub);
      s += `<path d="M${fy(p0[0])},${fy(p0[1])} L${fy(x1)},${fy(p0[1])}"
             stroke="#e4e9ef" stroke-width="${(lw*0.9).toFixed(1)}" stroke-opacity=".8"/>`;
    }

    /* --- 标线：两侧实线 + 中间虚线 --- */
    [-LANE_M, LANE_M].forEach(off => {
      const end = off > 0 ? S_TP : S_END;
      s += `<path d="${poly(along(projM, S_BEG, end, off))}" fill="none"
             stroke="#aab6c4" stroke-width="1" stroke-opacity=".95"/>`;
    });
    s += `<path d="${poly(along(projM, S_BEG, S_TP - 3, 0))}" fill="none"
           stroke="#b6c1cd" stroke-width="1" stroke-dasharray="9 9" stroke-opacity=".75"/>`;
    const e1 = projM(S_TP, LANE_M), e2 = projM(S_END, 0);
    s += `<path d="M${fy(e1[0])},${fy(e1[1])} L${fy(e2[0])},${fy(e2[1])}"
           stroke="#aab6c4" stroke-width="1" stroke-opacity=".95"/>`;

    /* --- 左转进口（环湖大道 → 北上）：整张图上唯一一股来自西侧的车流 ---

       为什么它必须画出来
       ------------------
       左转车排在环湖大道上，不进灯南那 404m 的队伍 —— 所以模型里它一直
       「看不见」。但过了灯它就并进 166m 走廊：占合流口约 20%、吃掉左转
       相位近一半、还决定简并脊线能走多远（撞 cap_left 就被截断）。
       一句话：整个模型里只剩这一个断面还能给出「做不到」，而不是「另一种解释」。

       为什么不是"三条约束" —— 那个说法在这里是空的
       ----------------------------------------------
       容量链上有三个断面（直行 1358 / 左转 679 / 合流 1650），但只有左转
       能截断脊线。原因是不对称的：
         · 直行 1358 和合流 1650 都被 λ 直接顶满，脊线左右移动时它们始终
           是"紧的" —— 紧的约束不给区间，只给一个点。
         · 侧道 20.9 辆那条试过了（见"侧道那 20.9 辆，拆不开这条脊线"），
           它是模型内部的自由度，跟着脊线一起动，拆不开。
         · 只有左转 cap=679 是一个"外部天花板"：脊线往右走时左转需求 λ×f
           涨得比 λ 快，撞上就是物理上做不到，跟模型怎么假设无关。

       为什么只有 24m
       --------------
       全世界只有两个坐标是实测的：12-02 点2「左转点」和红绿灯。
       两点相距 24.0m，可以按真比例画。再往西多远、几条道、排多长，
       一个数都没有 —— 所以实线到此为止，断口用虚线加折断符号标出来。
       那个断口不是画不出来，是不编。

       为什么停在主道边线外
       --------------------
       左转车是「过灯北上」，不是「斜插进主道」。所以这段沥青画到主道
       西边线为止，再往前是路口本身，不属于这条进口道。停在边线外 1m，
       箭头跨过这道缝 —— 缝隙就是路口。 */
    const LFT = D.left_in;
    if (LFT && LFT.known && LFT.mouth){
      const Ax = LFT.known.s, Ay = LFT.known.u;      // 实测端点（12-02 点2）
      const Bx = LFT.mouth.s, By = LFT.mouth.u;      // 汇入点 = 红绿灯处主道中心
      const U_STOP = By - LANE_M / 2 - 1.0;          // 停在主道西边线外 1m
      // 沿 u 参数化：u 从 Ay 走到 U_STOP，s 同比插值（两点之间是直线）
      const uAt = u => [Ax + (u - Ay) / ((By - Ay) || 1) * (Bx - Ax), u];
      const P = su => {
        const q = [xOf(su[0]), yOf(su[1])];
        if (q[0] < BOUNDS.minX) BOUNDS.minX = q[0];
        if (q[0] > BOUNDS.maxX) BOUNDS.maxX = q[0];
        if (q[1] < BOUNDS.minY) BOUNDS.minY = q[1];
        if (q[1] > BOUNDS.maxY) BOUNDS.maxY = q[1];
        return q;
      };
      const pA = P([Ax, Ay]), pB = P(uAt(U_STOP)), pM = P([Bx, By]);
      const dx = pM[0] - pA[0], dy = pM[1] - pA[1];
      const dlen = Math.hypot(dx, dy) || 1;
      const ux = dx / dlen, uy = dy / dlen;          // 进口 → 汇入
      const nx = -uy, ny = ux;                        // 法向
      const half = lw / 2;
      const pxPerM = dlen / (LFT.span_m || 1);
      const EXT = 4.5 * pxPerM;                       // 未测段：再画 4.5m 就断
      const pE = [pA[0] - ux * EXT, pA[1] - uy * EXT];
      if (pE[1] < BOUNDS.minY) BOUNDS.minY = pE[1];
      const segPx = Math.hypot(pB[0] - pA[0], pB[1] - pA[1]);
      const angL = Math.atan2(dy, dx) * 180 / Math.PI;
      const pMid = [(pA[0] + pE[0]) / 2, (pA[1] + pE[1]) / 2];

      // 沥青：实测段实心，未测段两截虚线（越往外越淡）
      s += `<path d="M${fy(pA[0])},${fy(pA[1])} L${fy(pB[0])},${fy(pB[1])}"
             stroke="#e4e9ef" stroke-width="${lw.toFixed(1)}" stroke-linecap="butt"/>`;
      s += `<path d="M${fy(pMid[0])},${fy(pMid[1])} L${fy(pA[0])},${fy(pA[1])}"
             stroke="#e4e9ef" stroke-width="${lw.toFixed(1)}" stroke-dasharray="6 5"
             stroke-opacity=".62" stroke-linecap="butt"/>`;
      s += `<path d="M${fy(pE[0])},${fy(pE[1])} L${fy(pMid[0])},${fy(pMid[1])}"
             stroke="#e4e9ef" stroke-width="${lw.toFixed(1)}" stroke-dasharray="3 7"
             stroke-opacity=".32" stroke-linecap="butt"/>`;

      // 标线：两侧实线（只画实测段）+ 中心虚线
      [half, -half].forEach(o => {
        const oo = o * 0.92;
        s += `<path d="M${fy(pA[0]+nx*oo)},${fy(pA[1]+ny*oo)} L${fy(pB[0]+nx*oo)},${fy(pB[1]+ny*oo)}"
               stroke="#aab6c4" stroke-width="1" stroke-opacity=".95"/>`;
      });
      s += `<path d="M${fy(pA[0])},${fy(pA[1])} L${fy(pB[0])},${fy(pB[1])}"
             stroke="#b6c1cd" stroke-width="1" stroke-dasharray="6 6" stroke-opacity=".5"/>`;

      // 折断符号：三道短斜线，制图上表示「到此为止，后面还有」
      for (let k = 0; k < 3; k++){
        const o = (k - 1) * 2.4;
        s += `<path d="M${fy(pE[0] + ux*o - nx*half*0.95)},${fy(pE[1] + uy*o - ny*half*0.95)}
               L${fy(pE[0] + ux*o + nx*half*0.95)},${fy(pE[1] + uy*o + ny*half*0.95)}"
               stroke="#c3ccd6" stroke-width="1.1" stroke-opacity="${(0.85 - k * 0.2).toFixed(2)}"/>`;
      }

      /* 红灯期攒下的左转车。这段队不在 404m 里，但它一样要等 66s 红灯。
         实测 24m 只放得下 3 辆，而红灯攒 6 辆 —— 多出来的必然排在未测段上，
         所以那些画成空心轮廓。这个细节本身就是「你还没量到那儿」的证据。 */
      const nH = Math.max(0, Math.min(9, Math.round(LFT.hold_n || 0)));
      const clL = CAR_L * pxPerM, cwL = CAR_W * pxPerM;
      for (let k = 0; k < nH; k++){
        const dPx = SP * (k + 0.5) * pxPerM;          // 离汇入点多远（px）
        let cx, cy, inside;
        if (dPx <= segPx){
          cx = pB[0] - ux * dPx; cy = pB[1] - uy * dPx; inside = true;
        } else {
          const e2 = dPx - segPx;
          if (e2 > EXT * 0.9) continue;
          cx = pA[0] - ux * e2; cy = pA[1] - uy * e2; inside = false;
        }
        s += `<rect x="${(-clL/2).toFixed(1)}" y="${(-cwL/2).toFixed(1)}"
               width="${clL.toFixed(1)}" height="${cwL.toFixed(1)}" rx="${(cwL*0.28).toFixed(1)}"
               fill="${inside ? '#b4552a' : '#ffffff'}"
               stroke="${inside ? '#ffffff' : '#c08a6e'}" stroke-width=".55"
               ${inside ? '' : 'stroke-dasharray="2 1.6"'}
               transform="translate(${fy(cx)},${fy(cy)}) rotate(${angL.toFixed(1)})"/>`;
      }

      // 汇入箭头：跨过路口那道缝，指着主道，就是「北上」这个动作
      const ah = Math.max(4.2, lw * 0.45);
      const tip = [pB[0] + ux * (1.0 * pxPerM), pB[1] + uy * (1.0 * pxPerM)];
      const base = [tip[0] - ux * ah * 1.9, tip[1] - uy * ah * 1.9];
      s += `<path d="M${fy(tip[0])},${fy(tip[1])}
             L${fy(base[0] + nx*ah)},${fy(base[1] + ny*ah)}
             L${fy(base[0] - nx*ah)},${fy(base[1] - ny*ah)} Z"
             fill="#b4552a" opacity=".9"/>`;

      // 标注：贴在进口右侧（那里是空的），不压主道也不压队尾游标。
      // 概览图只有 1 行 —— 那张图上这段路总共才 36px 长，堆三行会糊成一团。
      const lx = pA[0] + 7;
      const rows = [
        ['环湖大道 · 左转上岛', '#b4552a', 12, 600],
        [`${LFT.lam_left} veh/h · 占合流 ${(LFT.share_merge*100).toFixed(0)}%`, '#6b7987', 10.5, 400],
        [`左转相位用到 ${(LFT.util*100).toFixed(0)}% · 实测仅 ${LFT.span_m}m`, '#98a4b2', 10, 400],
      ].slice(0, liLbl);
      rows.forEach((r, k) => {
        s += `<text x="${fy(lx)}" y="${fy(pA[1] + k * 13.5)}"
               fill="${r[1]}" font-size="${r[2]}" font-weight="${r[3]}">${r[0]}</text>`;
      });
    }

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
             fill="#c0392b" stroke="#ffffff" stroke-width=".55"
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
             fill="#96706b" stroke="#ffffff" stroke-width=".55"
             transform="translate(${fy(x)},${fy(y)}) rotate(${ang.toFixed(1)})"/>`;
    });
    s += `</g>`;

    /* --- 行车方向箭头（合流段以北，这里不排队） --- */
    [[10, 34], [70, 94], [128, 152]].forEach(ab => {
      if (ab[1] > S_TP - 4) return;
      const a = projM(ab[0], 0), b = projM(ab[1], 0);
      if (!a || !b) return;
      s += `<path d="M${fy((a[0]+b[0])/2 - 3)},${fy(a[1] - 3.2)} l4.5,0 l0,6.4 l-4.5,0 z"
             fill="#b6c1cd" opacity=".55"/>`;
      s += `<path d="M${fy((a[0]+b[0])/2 + 1)},${fy(a[1] - 4.6)} l5.5,4.6 l-5.5,4.6 z"
             fill="#b6c1cd" opacity=".55"/>`;
    });

    /* --- 红绿灯：右侧路肩上的一个信号头 --- */
    const lg = projM(0, LANE_M + 2.6);
    if (lg){
      const r0 = cursor ? 4.6 : 7.5;
      s += `<circle cx="${fy(lg[0])}" cy="${fy(lg[1])}" r="${r0}" fill="#d33b2f" opacity=".20" filter="url(#gl-${id})"/>`;
      s += `<circle cx="${fy(lg[0])}" cy="${fy(lg[1])}" r="${cursor ? 2.4 : 3.6}"
             fill="#e8503f" stroke="#ffffff" stroke-width="1.2"/>`;
    }

    /* --- 闸门：不落杆，只画一道虚线 --- */
    const ga = projM(g.gate, -LANE_M - 1.2), gb = projM(g.gate, LANE_M + 1.2);
    if (ga && gb){
      s += `<line x1="${fy(ga[0])}" y1="${fy(ga[1])}" x2="${fy(gb[0])}" y2="${fy(gb[1])}"
             stroke="#9a6a12" stroke-width="1.2" stroke-dasharray="3 3" opacity=".7"/>`;
    }

    /* --- 断面节点：标签统一放在路带下方，两行交错避让 --- */
    const yRow = [yRow0, yRow1];
    cfg.nodes.forEach(n => {
      const p = projM(n.s, 0); if (!p) return;
      const ly = yRow[n.row];
      s += `<line x1="${fy(p[0])}" y1="${fy(p[1])}" x2="${fy(p[0])}" y2="${fy(ly - 12)}"
             stroke="${n.c}" stroke-width="1" stroke-opacity=".32"/>`;
      s += `<circle cx="${fy(p[0])}" cy="${fy(p[1])}" r="${cursor ? 3.4 : 4.6}"
             fill="${n.c}" stroke="#ffffff" stroke-width="1.4"/>`;
      s += `<text x="${fy(p[0])}" y="${ly}" font-size="12" text-anchor="${n.anc}">
             <tspan fill="${n.c}" font-weight="600">${n.t}</tspan><tspan
               fill="#6b7987" font-size="10.5" dx="6">${n.tag}</tspan></text>`;
    });

    /* --- 段长标尺 --- */
    if (ruler){
      const yR = yRuler;
      const SEG = [
        [g.tail, 0, '404 m · 排队段', '#d33b2f'],
        [0, g.split, '80 m', '#8895a4'],
        [g.split, g.gate, '43 m', '#8895a4'],
        [g.gate, g.merge, '43 m', '#8895a4'],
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
    s += `<text x="${padL}" y="${ny}" fill="#6b7785" font-size="11">岛外 · 南</text>`;
    s += `<text x="${W - padR}" y="${ny}" fill="#188038" font-size="11" text-anchor="end">岛内 · 北 →</text>`;

    /* --- 比例尺 --- */
    let barM = 10;
    [10, 20, 50, 100, 200, 500].forEach(c => {
      if (Math.abs(c*SC - 110) < Math.abs(barM*SC - 110)) barM = c;
    });
    const barPx = barM * SC, bx = padL, by = yBar;
    s += `<line x1="${bx}" y1="${by}" x2="${fy(bx+barPx)}" y2="${by}" stroke="#98a4b2" stroke-width="1.5"/>`;
    [0, barPx].forEach(dx => {
      s += `<line x1="${fy(bx+dx)}" y1="${by-4}" x2="${fy(bx+dx)}" y2="${by+4}" stroke="#98a4b2" stroke-width="1.5"/>`;
    });
    s += `<text x="${fy(bx+barPx+8)}" y="${by+4}" fill="#6b7785" font-size="10">${barM} m</text>`;
    s += `<text x="${bx}" y="${by-11}" fill="#98a4b2" font-size="9.5">等比 ${SC.toFixed(2)} px/m</text>`;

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
      const line = mk('line', { y1: y0 - 8, y2: bandBot + 8, stroke:'#9a6a12',
        'stroke-width':1.5, 'stroke-dasharray':'4 4', opacity:.8 });
      const dot = mk('circle', { cy: (y0 + bandBot) / 2, r:4.6, fill:'#9a6a12',
        stroke:'#ffffff', 'stroke-width':1.8 });
      const t1 = mk('text', { y: y0 - 30, fill:'#9a6a12', 'font-size':11.5, 'font-weight':600 });
      const t2 = mk('text', { y: y0 - 16, fill:'#8f620f', 'font-size':10.5 });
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
    // uFrom 从 −4.5 放到 −26.5：左转进口在 u=−23.8，原来整整 19m 被裁在画布外。
    // 这就是「图上没有左转车流」的真正原因 —— 不是漏画，是画布不够宽。
    uFrom: -26.5, uTo: 27.5, y0: 66, cursor: true, ruler: true, liLbl: 1,
    nodes: [
      { s:g.tail,  t:'排队末端', tag:`${D.geometry.n_vis} 车`, c:'#d33b2f', row:0, anc:'start'  },
      { s:0,       t:'红绿灯',   tag:`${D.meta.cap_nb}`, c:'#188038', row:0, anc:'middle' },
      { s:g.split, t:'分流点',   tag:'+80',    c:'#6b7987', row:1, anc:'middle' },
      { s:g.gate,  t:'闸门',     tag:'+123',   c:'#8f620f', row:0, anc:'middle' },
      { s:g.merge, t:'2 并 1',   tag:`${D.meta.mu_merge.toFixed(0)} ★`, c:'#d33b2f', row:1, anc:'end'    },
    ],
  });

  /* ---------- 下：瓶颈段放大（每辆车都看得清） ---------- */
  panel({
    id: 'planZ', label: '瓶颈段放大：红绿灯到合流点',
    W: 1000, padL: 62, padR: 62,
    sFrom: -26, sTo: g.merge, stub: 30,
    uFrom: -26.5, uTo: 28, y0: 58, cursor: false, ruler: false, liLbl: 3,
    nodes: [
      { s:-24,     t:'排队队尾方向', tag:'← 404m', c:'#d33b2f', row:0, anc:'start'  },
      { s:0,       t:'红绿灯',       tag:`${D.meta.cap_nb}`, c:'#188038', row:0, anc:'middle' },
      { s:g.split, t:'分流点',       tag:'+80',    c:'#6b7987', row:1, anc:'middle' },
      { s:g.gate,  t:'闸门不落杆',   tag:'+123',   c:'#8f620f', row:0, anc:'middle' },
      { s:g.merge, t:'2 并 1',       tag:`${D.meta.mu_merge.toFixed(0)} ★`, c:'#d33b2f', row:1, anc:'end'    },
    ],
  });

  document.getElementById('planNote').innerHTML =
    `两条车道各 ${LANE_M}m 宽、车 ${CAR_L}×${CAR_W}m，按 7m 车头间距一格格摆。<br>` +
    `<b>灯南 404m 只有一列</b>（${N_S} 辆，靠西那条道），另一条道留空 —— ` +
    `这是你实测到的样子，也正是「为什么有人想挤侧道」的原因。<br>` +
    `灯北 166m 才是双车道：主道 + 侧道一起排到 +166，共 ${D.geometry.n_vis} 辆。` +
    `侧车道在 +80 分叉、向东凸出最多 15m 再收回，就是你圈的「这是个弯路」。` +
    (D.left_in && D.left_in.known
      ? `<br><span style="color:#b4552a"><b>左下方那股橙色的流是环湖大道左转上岛的。</b></span>` +
        `它不在上面那 404m 的队伍里（那条队只装直行车），但过了灯并进同一条 166m 走廊 —— ` +
        `${D.left_in.lam_left} veh/h，占合流口 <b>${(D.left_in.share_merge*100).toFixed(0)}%</b>，` +
        `左转相位只给它 ${D.left_in.cap} 的能力、现在用到 <b>${(D.left_in.util*100).toFixed(0)}%</b>。` +
        `它只画了 <b>${D.left_in.span_m}m</b>：那是唯一两个有实测坐标的端点，再往西没量过 —— 虚线断口就是「不知道」的意思。`
      : '');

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
      // r.lk.children 是 HTMLCollection，**没有 forEach**（只有 NodeList 有）。
      // 这里必须先转数组，否则整个脚本在最后一行抛 TypeError ——
      // 页面不会白屏，俯视图也画好了，但后面所有章节（曲线、换道、逐日、
      // 脊线、对比）全停在这行之前，看起来就是「图表显示不出来」。
      // 冒烟测试用的是数组 shim，所以测不出这个错，必须真浏览器跑。
      Array.prototype.forEach.call(r.lk.children, rc => {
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