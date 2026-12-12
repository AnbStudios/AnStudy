# -*- coding: utf-8 -*-
r"""
把 WebGL 液态玻璃嵌进 AnStudy 登录页

做法
----
不是把 demo 原样塞进去，而是把它拆成两半：

  渲染层   WebGL2 canvas，铺在登录页背景，只画「一块玻璃」
  内容层   现有的 auth-wrap 表单，一个像素都不动

关键是把两者对齐：玻璃块的中心 = 卡片中心，尺寸 = 卡片尺寸。
用 ResizeObserver 盯着卡片，量完通过 window.__liquidGlass.setRect()
喂给 WebGL 那边。

为什么不直接把整个 demo 搬进来
------------------------------
demo 自带背景选择、17 个参数、拖动交互 —— 那是给做效果的人用的。
放进论坛需要的只是「一块会折射的玻璃」，参数固定、不可拖动、
跟着卡片走。留 3 个参数就够了（模糊、折射强度、边缘高光）。

降级
----
WebGL2 拿不到就整层不加载，登录页照常是原来的 CSS 玻璃。
不能让一个视觉效果把登录弄坏。
"""
import io
import os
import re

SRC = r"D:\.shots\liquid.html"
ROOT = r"D:\dsh\xxwz"

demo = io.open(SRC, encoding="utf-8").read()
js = re.search(r"<script[^>]*>([\s\S]*?)</script>", demo).group(1)
css = re.search(r"<style>([\s\S]*?)</style>", demo).group(1)

# ================================================================ 1. 抽着色器
# 用到的程序：VS_QUAD / FS_COPY / FS_BLUR / FS_GLASS
keep = ["VS_QUAD", "FS_COPY", "FS_BLUR", "FS_GLASS"]
progs = {}
for name in keep:
    m = re.search(r"var\s+%s\s*=\s*\[([\s\S]*?)\]\.join\('\\n'\);" % name, js)
    if m:
        progs[name] = m.group(0)

missing = [k for k in keep if k not in progs]
if missing:
    raise SystemExit("抽取失败，缺: %s" % missing)

shader_block = "\n\n".join(progs[k] for k in keep)

OUT = os.path.join(ROOT, "liquid-glass.js")

MODULE = '''/* 液态玻璃 · WebGL2 折射层
 *
 * 从单文件 demo 改写而来。原版是个可拖动的实验台（17 个参数、
 * 三种背景、拖动缩放），这里只留「一块贴着登录卡片的玻璃」：
 * 位置和尺寸由外部 setRect() 喂进来，参数固定。
 *
 * 为什么要 WebGL：CSS 的 backdrop-filter 只能模糊 + 调色，
 * 做不了「折射位移」——玻璃边缘把背后内容推开的那种效果。
 * 折射要逐像素算，只能上着色器。
 *
 * 降级：拿不到 webgl2 就返回 null，调用方直接不挂这一层。
 * 视觉效果不能影响登录本身。
 */
(function (global) {
  'use strict';

  __SHADERS__

  var P = {
    pow: 3.0,           // 超椭圆幂次：越大越接近方形
    iters: 1,           // 模糊迭代次数
    radius: 1.2,        // 模糊半径
    down: 0.5,          // 模糊降采样倍率
    noise: 0.06,        // 噪声，抵消色带
    fpow: 1.0,
    a: 0.70, b: 2.30, c: 5.20, d: 6.90,   // 折射曲线四段
    glowW: 0.32,        // 边缘高光宽度
    glowB: 0.00,
    ge0: 0.06, ge1: 0.00,
    tint: 0.05
  };

  function init(opts) {
    var canvas = opts.canvas;
    var gl = canvas.getContext('webgl2', {
      alpha: true, antialias: false, depth: false, stencil: false,
      premultipliedAlpha: true, preserveDrawingBuffer: false,
      powerPreference: 'low-power'
    });
    if (!gl) return null;

    var rect = { x: 0, y: 0, w: 400, h: 500, r: 28 };
    var cssW = 1, cssH = 1, scale = 1;
    var running = true;
    var bgKind = opts.bgKind || 'newspaper';

    // ---------------- 着色器编译
    function compile(type, src) {
      var sh = gl.createShader(type);
      gl.shaderSource(sh, src);
      gl.compileShader(sh);
      if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
        var log = gl.getShaderInfoLog(sh);
        gl.deleteShader(sh);
        throw new Error('shader: ' + log);
      }
      return sh;
    }

    function program(vs, fs) {
      var p = gl.createProgram();
      gl.attachShader(p, compile(gl.VERTEX_SHADER, vs));
      gl.attachShader(p, compile(gl.FRAGMENT_SHADER, fs));
      gl.linkProgram(p);
      if (!gl.getProgramParameter(p, gl.LINK_STATUS)) {
        throw new Error('link: ' + gl.getProgramInfoLog(p));
      }
      var u = {};
      var n = gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS);
      for (var i = 0; i < n; i++) {
        var info = gl.getActiveUniform(p, i);
        u[info.name] = gl.getUniformLocation(p, info.name);
      }
      return { p: p, u: u };
    }

    var copyP, blurP, glassP;
    try {
      copyP = program(VS_QUAD, FS_COPY);
      blurP = program(VS_QUAD, FS_BLUR);
      glassP = program(VS_QUAD, FS_GLASS);
    } catch (e) {
      try { console.warn('[liquid-glass]', e.message); } catch (e2) {}
      return null;
    }

    // ---------------- 全屏四边形
    var vbo = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, vbo);
    gl.bufferData(gl.ARRAY_BUFFER,
                  new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    var vao = gl.createVertexArray();
    gl.bindVertexArray(vao);
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);

    function drawQuad() { gl.drawArrays(gl.TRIANGLES, 0, 3); }

    // ---------------- 渲染目标
    function makeTarget(w, h) {
      w = Math.max(1, Math.round(w));
      h = Math.max(1, Math.round(h));
      var tex = gl.createTexture();
      gl.bindTexture(gl.TEXTURE_2D, tex);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, w, h, 0,
                    gl.RGBA, gl.UNSIGNED_BYTE, null);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      var fb = gl.createFramebuffer();
      gl.bindFramebuffer(gl.FRAMEBUFFER, fb);
      gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0,
                              gl.TEXTURE_2D, tex, 0);
      return { fb: fb, tex: tex, w: w, h: h };
    }

    function dropTarget(t) {
      if (!t) return;
      try { gl.deleteFramebuffer(t.fb); gl.deleteTexture(t.tex); } catch (e) {}
    }

    // ---------------- 背景纹理
    function uploadCanvas(cv) {
      var tex = gl.createTexture();
      gl.bindTexture(gl.TEXTURE_2D, tex);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA,
                    gl.UNSIGNED_BYTE, cv);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      return { tex: tex, w: cv.width, h: cv.height };
    }

    __BGFUNCS__

    var bgCache = {};

    function buildBackground(kind) {
      if (bgCache[kind]) return bgCache[kind];
      var cv = kind === 'cubes' ? bgCubes()
             : kind === 'landscape' ? bgLandscape()
             : bgNewspaper();
      bgCache[kind] = uploadCanvas(cv);
      return bgCache[kind];
    }

    var bg = buildBackground(bgKind);
    var scene = makeTarget(2, 2);
    var blurA = makeTarget(2, 2);
    var blurB = makeTarget(2, 2);

    // ---------------- 尺寸
    function resize() {
      var cw = canvas.clientWidth || window.innerWidth;
      var ch = canvas.clientHeight || window.innerHeight;
      var s = Math.min(window.devicePixelRatio || 1, 2);
      // 上限 300 万像素：4K 屏全屏跑着色器会把低端 GPU 拖死
      var maxPixels = 3000000;
      if (cw * ch * s * s > maxPixels) s = Math.sqrt(maxPixels / (cw * ch));
      cssW = cw; cssH = ch; scale = s;
      canvas.width = Math.max(1, Math.round(cw * s));
      canvas.height = Math.max(1, Math.round(ch * s));
      dropTarget(scene);
      scene = makeTarget(canvas.width, canvas.height);
      rebuildBlurTargets();
    }

    function rebuildBlurTargets() {
      var w = Math.max(1, Math.round(canvas.width * P.down));
      var h = Math.max(1, Math.round(canvas.height * P.down));
      dropTarget(blurA); dropTarget(blurB);
      blurA = makeTarget(w, h);
      blurB = makeTarget(w, h);
    }

    function blurStep(dst, srcTex, sw, sh, dx, dy) {
      gl.bindFramebuffer(gl.FRAMEBUFFER, dst.fb);
      gl.viewport(0, 0, dst.w, dst.h);
      gl.useProgram(blurP.p);
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, srcTex);
      gl.uniform1i(blurP.u.u_tex, 0);
      gl.uniform2f(blurP.u.u_texel, 1 / sw, 1 / sh);
      gl.uniform1f(blurP.u.u_radius, P.radius);
      gl.uniform2f(blurP.u.u_dir, dx, dy);
      drawQuad();
    }

    // ---------------- 主渲染
    function render() {
      var W = canvas.width, H = canvas.height;

      // 1. 背景 → 场景（cover 铺满）
      gl.bindFramebuffer(gl.FRAMEBUFFER, scene.fb);
      gl.viewport(0, 0, scene.w, scene.h);
      gl.disable(gl.BLEND);
      gl.useProgram(copyP.p);
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, bg.tex);
      gl.uniform1i(copyP.u.u_tex, 0);
      gl.uniform1f(copyP.u.u_cover, 1);
      gl.uniform2f(copyP.u.u_screen, scene.w, scene.h);
      gl.uniform2f(copyP.u.u_texRes, bg.w, bg.h);
      drawQuad();

      // 2. 可分离高斯
      var srcTex = scene.tex, srcW = scene.w, srcH = scene.h;
      gl.useProgram(blurP.p);
      gl.uniform1i(blurP.u.u_tex, 0);
      gl.uniform1f(blurP.u.u_radius, P.radius);
      for (var i = 0; i < P.iters; i++) {
        blurStep(blurA, srcTex, srcW, srcH, 1, 0);
        blurStep(blurB, blurA.tex, blurA.w, blurA.h, 0, 1);
        srcTex = blurB.tex; srcW = blurB.w; srcH = blurB.h;
      }

      // 3. 玻璃 → 默认帧缓冲
      gl.bindFramebuffer(gl.FRAMEBUFFER, null);
      gl.viewport(0, 0, W, H);
      gl.clearColor(0, 0, 0, 0);
      gl.clear(gl.COLOR_BUFFER_BIT);
      gl.enable(gl.BLEND);
      gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);

      gl.useProgram(glassP.p);
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, scene.tex);
      gl.uniform1i(glassP.u.u_scene, 0);
      gl.activeTexture(gl.TEXTURE1);
      gl.bindTexture(gl.TEXTURE_2D, srcTex);
      gl.uniform1i(glassP.u.u_blur, 1);

      // 卡片矩形：换成 canvas 像素坐标（y 轴翻转）
      var cx = rect.x + rect.w * 0.5;
      var cy = rect.y + rect.h * 0.5;
      gl.uniform4f(glassP.u.u_rect,
                   cx * scale, (cssH - cy) * scale,
                   rect.w * 0.5 * scale, rect.h * 0.5 * scale);
      gl.uniform1f(glassP.u.u_round, rect.r * scale);
      gl.uniform2f(glassP.u.u_res, W, H);

      gl.uniform1f(glassP.u.u_pow, P.pow);
      gl.uniform1f(glassP.u.u_fpow, P.fpow);
      gl.uniform4f(glassP.u.u_refr, P.a, P.b, P.c, P.d);
      gl.uniform1f(glassP.u.u_glowW, P.glowW);
      gl.uniform1f(glassP.u.u_glowB, P.glowB);
      gl.uniform2f(glassP.u.u_glowE, P.ge0, P.ge1);
      gl.uniform1f(glassP.u.u_noise, P.noise);
      gl.uniform1f(glassP.u.u_tint, P.tint);
      gl.uniform1f(glassP.u.u_time, (performance.now() % 100000) / 1000);
      drawQuad();
    }

    // ---------------- 循环
    var lastT = 0, fpsAcc = 0, fpsN = 0, rafId = 0;

    function frame(t) {
      if (!running) return;
      var dt = t - lastT; lastT = t;
      fpsAcc += dt; fpsN++;
      try { render(); } catch (e) { stop(); return; }
      rafId = requestAnimationFrame(frame);
    }

    function start() {
      if (rafId) return;
      running = true;
      lastT = performance.now();
      rafId = requestAnimationFrame(frame);
    }

    function stop() {
      running = false;
      if (rafId) cancelAnimationFrame(rafId);
      rafId = 0;
    }

    // ---------------- 对外
    resize();
    start();

    var ro = null;
    if (global.ResizeObserver) {
      ro = new ResizeObserver(function () { resize(); });
      ro.observe(canvas);
    } else {
      global.addEventListener('resize', resize);
    }

    return {
      setRect: function (r) {
        rect.x = r.x; rect.y = r.y;
        rect.w = r.w; rect.h = r.h;
        if (r.r != null) rect.r = r.r;
      },
      setParam: function (k, v) {
        if (P[k] == null) return;
        P[k] = v;
        if (k === 'down' || k === 'radius') rebuildBlurTargets();
      },
      getParams: function () {
        var o = {}; for (var k in P) o[k] = P[k]; return o;
      },
      start: start,
      stop: stop,
      resize: resize,
      destroy: function () {
        stop();
        if (ro) ro.disconnect();
        else global.removeEventListener('resize', resize);
        dropTarget(scene); dropTarget(blurA); dropTarget(blurB);
        try { gl.getExtension('WEBGL_lose_context').loseContext(); } catch (e) {}
      }
    };
  }

  global.LiquidGlass = { init: init };
})(window);
'''

# 把背景生成函数从 demo 里原样搬过来（bgNewspaper / wrapText / bgCubes
# / bgLandscape / hill）
bg_names = ["bgNewspaper", "wrapText", "bgCubes", "bgLandscape", "hill"]
chunks = []
for fn in bg_names:
    i = js.find("function " + fn)
    if i < 0:
        raise SystemExit("缺函数: " + fn)
    depth = 0; started = False; j = i
    while j < len(js):
        if js[j] == "{": depth += 1; started = True
        elif js[j] == "}":
            depth -= 1
            if started and depth == 0:
                j += 1; break
        j += 1
    chunks.append(js[i:j])

bg_block = "\n\n".join("    " + c.replace("\n", "\n    ") for c in chunks)

out = (MODULE.replace("__SHADERS__", shader_block)
            .replace("__BGFUNCS__", bg_block))
io.open(OUT, "w", encoding="utf-8", newline="\n").write(out)
print("已生成 %s（%d 行 / %.1f KB）" %
      (OUT, len(out.split("\n")), len(out) / 1024))
