# -*- coding: utf-8 -*-
r"""
把液态玻璃接进设置页

位置：设置页第一张卡「外观」里，紧跟在主题后面。
形态：一张演示卡 + 三档切换，不改造任何现有控件。

为什么这次不会难看
------------------
上一版盖在登录表单上，两条冲突：
  玻璃溢出卡片    因为超椭圆比圆角矩形大
  报纸字糊住标签  因为卡片要够透才看得出折射

这次演示卡是一个空容器，里面只放说明文字和一块玻璃画布：
  - canvas 就是容器本身，玻璃块尺寸 = canvas 尺寸，不会溢出
  - 没有表单要读，透一点不影响
"""
import io

P = r"D:\dsh\xxwz\forum.html"
s = io.open(P, encoding="utf-8").read()

if "glassDemo" in s:
    raise SystemExit("已存在")

# ================================================================ 1. script 引入
anchor_script = '<script defer src="/vendor/katex/katex.min.js"'
i = s.find(anchor_script)
assert i > 0, "script 锚点"
s = s[:i] + '<script defer src="/liquid-glass.js"></script>\n' + s[i:]

# ================================================================ 2. 设置页演示卡
# 插在「减少动效」那一行之后
anchor_row = """      <div class="set-row">
        <div>
          <div class="set-t">减少动效</div>
          <div class="set-d">关掉扫光、弹跳等动画</div>
        </div>
        <label class="switch"><input type="checkbox" id="swReduceMotion"><span></span></label>
      </div>"""

DEMO = anchor_row + """

      <!-- 液态玻璃演示。放在设置页而不是登录页 ——
           登录页有表单要读，玻璃一透就把字糊了。
           这里是一块空展示区，玻璃可以尽情折射。 -->
      <div class="set-row glass-demo-row" style="align-items:flex-start">
        <div style="flex:1;min-width:0">
          <div class="set-t">液态玻璃</div>
          <div class="set-d">
            WebGL2 实时折射。低端设备会掉帧，拿不准就留「不启用」。
          </div>
          <div class="glass-tabs" id="glassTabs">
            <button type="button" data-g="off" class="on">不启用</button>
            <button type="button" data-g="light">轻</button>
            <button type="button" data-g="clear">透</button>
          </div>
        </div>
      </div>
      <div class="glass-demo" id="glassDemo" hidden>
        <canvas id="glassCanvas"></canvas>
        <div class="glass-demo-label" id="glassDemoLabel">液态玻璃 · 轻</div>
      </div>"""

assert anchor_row in s, "设置行锚点"
s = s.replace(anchor_row, DEMO, 1)

# ================================================================ 3. 逻辑
anchor_js = "  // ---------------------------------------------------------------- 两步验证"
assert anchor_js in s

CODE = '''  // ---------------------------------------------------------------- 液态玻璃
  //
  // 一块放在设置页的 WebGL 玻璃展示卡。
  // 上一版我把它盖在登录表单上 —— 玻璃溢出卡片、报纸字糊住输入框，
  // 两个问题叠在一起，怎么调都难看。
  // 这里是个空展示区，没有表单要读，冲突不存在。
  //
  // 三档：不启用 / 轻（模糊强、折射弱）/ 透（折射强）

  let glassInst = null;
  let glassRaf = 0;
  let glassLastKey = '';

  const GLASS_MODES = ['off', 'light', 'clear'];
  const GLASS_PARAMS = {
    light: { radius: 2.2, iters: 2, glowW: 0.26, tint: 0.05, b: 1.6, c: 4.0, d: 5.2 },
    clear: { radius: 1.1, iters: 1, glowW: 0.34, tint: 0.08, b: 2.8, c: 6.2, d: 7.6 },
  };

  function glassMode() {
    try {
      const m = localStorage.getItem('xxwz_glass') || 'off';
      return GLASS_MODES.indexOf(m) >= 0 ? m : 'off';
    } catch (e) { return 'off'; }
  }

  function setGlassMode(mode) {
    if (GLASS_MODES.indexOf(mode) < 0) mode = 'off';
    try { localStorage.setItem('xxwz_glass', mode); } catch (e) {}

    const tabs = $('glassTabs');
    if (tabs) {
      tabs.querySelectorAll('button[data-g]').forEach(b => {
        b.classList.toggle('on', b.dataset.g === mode);
      });
    }
    const demo = $('glassDemo');
    const label = $('glassDemoLabel');
    if (label) {
      label.textContent = mode === 'off' ? '' : ('液态玻璃 · ' + (mode === 'light' ? '轻' : '透'));
    }

    if (mode === 'off') {
      stopGlass();
      if (demo) demo.hidden = true;
      return;
    }

    if (demo) demo.hidden = false;
    startGlass(mode);
  }

  function startGlass(mode) {
    const cv = $('glassCanvas');
    if (!cv || !window.LiquidGlass) return;

    if (!glassInst) {
      try {
        glassInst = window.LiquidGlass.init({ canvas: cv, bgKind: 'newspaper' });
      } catch (e) {
        glassInst = null;
        try { window.__glassErr = (e && e.message) || String(e); } catch (e2) {}
      }
      if (!glassInst) {
        const demo = $('glassDemo');
        if (demo) {
          demo.innerHTML = '<div class="glass-demo-fail">' +
            '这块设备不支持 WebGL2，液态玻璃用不了。</div>';
        }
        return;
      }
    }

    const pr = GLASS_PARAMS[mode] || GLASS_PARAMS.light;
    Object.keys(pr).forEach(k => glassInst.setParam(k, pr[k]));

    syncGlassRect();
    glassInst.start();
    loopGlass();
  }

  function stopGlass() {
    if (glassInst) glassInst.stop();
    if (glassRaf) { cancelAnimationFrame(glassRaf); glassRaf = 0; }
  }

  // 玻璃块 = canvas 本身，所以只需要把 rect 设成「整块画布」。
  // 这样永远不会溢出容器 —— 上一版的溢出正是因为我让玻璃块
  // 跟随登录卡片，而超椭圆比圆角矩形大一圈。
  function syncGlassRect() {
    if (!glassInst) return;
    const cv = $('glassCanvas');
    if (!cv) return;
    const w = cv.clientWidth, h = cv.clientHeight;
    if (!w || !h) return;
    const key = w + 'x' + h;
    if (key === glassLastKey) return;
    glassLastKey = key;
    glassInst.resize();
    glassInst.setRect({ x: 0, y: 0, w: w, h: h, r: 16 });
  }

  function loopGlass() {
    if (glassRaf) return;
    const tick = () => {
      if (!glassInst) { glassRaf = 0; return; }
      syncGlassRect();
      glassRaf = requestAnimationFrame(tick);
    };
    glassRaf = requestAnimationFrame(tick);
  }

  // 离开设置页就停 —— 不是当前可见的页面没必要占 GPU
  function stopGlassIfLeaving(view) {
    if (view !== 'settings') stopGlass();
  }

'''

s = s.replace(anchor_js, CODE + anchor_js, 1)

# ================================================================ 4. 事件
anchor_bind = "  on('btnSendCode', () => sendEmailCode());"
new_bind = """  // 液态玻璃三档切换
  (function () {
    const tabs = $('glassTabs');
    if (!tabs) return;
    tabs.querySelectorAll('button[data-g]').forEach(b => {
      b.onclick = () => setGlassMode(b.dataset.g);
    });
  })();

""" + anchor_bind
assert anchor_bind in s, "绑定锚点"
s = s.replace(anchor_bind, new_bind, 1)

# ================================================================ 5. 打开设置页时恢复
old_open = "    $('swReduceMotion').checked = !!st.reduceMotion;"
new_open = """    $('swReduceMotion').checked = !!st.reduceMotion;
    // 液态玻璃：进设置页时按记住的模式恢复
    try { setGlassMode(glassMode()); } catch (e) {}"""
assert old_open in s, "设置页锚点"
s = s.replace(old_open, new_open, 1)

# ================================================================ 6. show() 离开时停
old_show = """    state.view = v;
    // 洞察页要满宽。"""
new_show = """    state.view = v;
    // 离开设置页就把玻璃停掉，别在后台空转
    try { stopGlassIfLeaving(v); } catch (e) {}
    // 洞察页要满宽。"""
assert old_show in s, "show 锚点"
s = s.replace(old_show, new_show, 1)

# ================================================================ 7. 导出
old_exp = "    window.AnStudy.setLiquidGlass = setLiquidGlass;"
if old_exp not in s:
    # 找个已有的导出点
    m_anchor = "    window.AnStudy.openInsights = openInsights;"
    if m_anchor in s:
        s = s.replace(m_anchor,
            m_anchor + "\n    window.AnStudy.setGlassMode = setGlassMode;\n"
                      "    window.AnStudy.glassMode = glassMode;\n"
                      "    window.AnStudy.glassStatus = function () {\n"
                      "      const cv = $('glassCanvas');\n"
                      "      return { mode: glassMode(), instance: !!glassInst,\n"
                      "               w: cv ? cv.width : 0, h: cv ? cv.height : 0 };\n"
                      "    };", 1)

io.open(P, "w", encoding="utf-8", newline="\n").write(s)
print("已接进设置页")
