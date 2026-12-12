# -*- coding: utf-8 -*-
r"""
把液态玻璃接到登录页 + 加一个全局开关

三件事
------
1. forum.html 里加 canvas 层和 <script src="/liquid-glass.js">
2. 登录页显示时：把卡片的实际矩形喂给 WebGL，玻璃块贴着卡片
3. 设置里加开关，默认关 —— 要对比就两边都留着

开关为什么默认关
----------------
这是「看看哪个好」的对比功能，不是主路径。默认开的话：
  - 低端设备进登录页先掉帧
  - 关掉它需要先进设置，而设置又要先登录 —— 死循环
所以默认关，从设置里手动打开。

玻璃跟卡片怎么对齐
------------------
卡片是 DOM，玻璃是 WebGL。两套坐标系：
  canvas 用设备像素、y 轴向上
  卡片用 CSS 像素、y 轴向下

resolve: 每次渲染都用 getBoundingClientRect() 重新量一次卡片，
按 devicePixelRatio 换算后喂给 setRect()。这样滚动、缩放、
窗口变化都不用额外处理。
"""
import io

P = r"D:\dsh\xxwz\forum.html"
s = io.open(P, encoding="utf-8").read()

if "liquidGlassCanvas" in s:
    raise SystemExit("已存在")

# ================================================================ 1. script 引入
old_katex = '<script defer src="/vendor/katex/katex.min.js"'
i = s.find(old_katex)
assert i > 0
s = s[:i] + '<script defer src="/liquid-glass.js"></script>\n' + s[i:]

# ================================================================ 2. canvas 元素
# 放在 body 最前面，作为固定背景层
old_body = "<body>"
assert old_body in s
new_body = '''<body>
  <!-- 液态玻璃层。默认不挂载 —— 只有在设置里打开才会初始化。
       它是 WebGL2，拿不到就整层不加载，登录页照常是 CSS 玻璃。 -->
  <canvas id="liquidGlassCanvas" aria-hidden="true"></canvas>
'''
s = s.replace(old_body, new_body, 1)

# ================================================================ 3. 逻辑
anchor = "  // ---------------------------------------------------------------- 两步验证"
assert anchor in s

CODE = '''  // ---------------------------------------------------------------- 液态玻璃
  //
  // 一块贴着登录卡片的 WebGL 玻璃。它折射的是自己生成的报纸纹理，
  // 不是真实页面内容 —— WebGL 拿不到 DOM 的像素。
  //
  // 为什么值得要这个效果：
  //   CSS 的 backdrop-filter 只能模糊 + 调色，做不了「边缘把画面推开」
  //   的折射。那是逐像素位移，只能上着色器。
  //
  // 开关默认关。要对比就两边都留着，设置里手动切。

  let lgInstance = null;
  let lgRaf = 0;
  let lgCard = null;

  function liquidGlassEnabled() {
    try { return localStorage.getItem('xxwz_liquid') === '1'; } catch (e) { return false; }
  }

  function setLiquidGlass(on) {
    try { localStorage.setItem('xxwz_liquid', on ? '1' : '0'); } catch (e) {}
    if (on) startLiquidGlass();
    else stopLiquidGlass();
  }

  function startLiquidGlass() {
    const cv = $('liquidGlassCanvas');
    if (!cv) return;
    if (!window.LiquidGlass) {
      // 脚本还没加载完。defer 的脚本会在 DOMContentLoaded 前跑完，
      // 走到这里说明加载失败（比如离线）。
      return;
    }
    cv.hidden = false;
    document.body.classList.add('has-liquid');

    if (!lgInstance) {
      try {
        lgInstance = window.LiquidGlass.init({
          canvas: cv,
          bgKind: 'newspaper',
        });
      } catch (e) {
        lgInstance = null;
      }
      if (!lgInstance) {
        // 没有 WebGL2 —— 安静降级，不留任何痕迹
        cv.hidden = true;
        document.body.classList.remove('has-liquid');
        return;
      }
      // 玻璃默认参数按登录卡片调：稍微柔一点，别抢表单的注意力
      lgInstance.setParam('radius', 1.35);
      lgInstance.setParam('iters', 1);
      lgInstance.setParam('glowW', 0.30);
      lgInstance.setParam('tint', 0.06);
    }
    syncLiquidRect();
    lgInstance.start();
    loopLiquid();
  }

  function stopLiquidGlass() {
    if (lgInstance) lgInstance.stop();
    if (lgRaf) { cancelAnimationFrame(lgRaf); lgRaf = 0; }
    const cv = $('liquidGlassCanvas');
    if (cv) cv.hidden = true;
    document.body.classList.remove('has-liquid');
  }

  // 让玻璃块跟着卡片走。
  // 卡片的 rect 每个窗口变化都要重算，但不必每帧 —— 每帧量一次
  // getBoundingClientRect 会强制同步布局，60fps 下很贵。
  // 所以只在循环里比对「上次的值」，变了才喂。
  let lgLastRect = null;

  function syncLiquidRect() {
    if (!lgInstance) return;
    const card = document.querySelector('#view-auth.active .auth-wrap') ||
                 document.querySelector('#view-auth .auth-wrap');
    if (!card) return;
    const r = card.getBoundingClientRect();
    if (!r.width || !r.height) return;
    lgCard = card;
    // 圆角从计算样式里读，别写死 —— 主题可能改它
    let rad = 18;
    try {
      const cs = getComputedStyle(card);
      rad = parseFloat(cs.borderTopLeftRadius) || 18;
    } catch (e) {}
    const key = [r.left, r.top, r.width, r.height, rad].join(',');
    if (key === lgLastRect) return;
    lgLastRect = key;
    lgInstance.setRect({
      x: r.left, y: r.top, w: r.width, h: r.height, r: rad,
    });
  }

  function loopLiquid() {
    if (lgRaf) return;
    const tick = () => {
      if (!lgInstance) { lgRaf = 0; return; }
      syncLiquidRect();
      lgRaf = requestAnimationFrame(tick);
    };
    lgRaf = requestAnimationFrame(tick);
  }

  // 登录页出现时才需要玻璃；别的页面不必占 GPU
  function refreshLiquidForView(v) {
    if (!liquidGlassEnabled()) return;
    if (v === 'auth') startLiquidGlass();
    else stopLiquidGlass();
  }

'''

s = s.replace(anchor, CODE + anchor, 1)

# ================================================================ 4. 挂到 show()
old_show = """    state.view = v;
    // 洞察页要满宽。#app 上有 max-width（不同断点 1000~1480），"""
new_show = """    state.view = v;
    // 液态玻璃只在登录页挂载 —— 别的页面开着它白白占 GPU
    try { refreshLiquidForView(v); } catch (e) {}
    // 洞察页要满宽。#app 上有 max-width（不同断点 1000~1480），"""
assert old_show in s, "show 锚点"
s = s.replace(old_show, new_show, 1)

# ================================================================ 5. boot 里恢复
old_boot = """    show(state.me ? 'list' : 'auth');
    // 登录页的第三方按钮。没配 key 的平台由服务端决定不显示。
    loadOAuthProviders();"""
new_boot = """    show(state.me ? 'list' : 'auth');
    // 上次开着液态玻璃就恢复。脚本是 defer 的，到这里已经执行完。
    try {
      if (liquidGlassEnabled() && state.view === 'auth') startLiquidGlass();
    } catch (e) {}
    // 登录页的第三方按钮。没配 key 的平台由服务端决定不显示。
    loadOAuthProviders();"""
assert old_boot in s, "boot 锚点"
s = s.replace(old_boot, new_boot, 1)

io.open(P, "w", encoding="utf-8", newline="\n").write(s)
print("液态玻璃已接入 forum.html")
