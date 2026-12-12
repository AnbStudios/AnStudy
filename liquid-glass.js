/* 液态玻璃 · WebGL2 折射层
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

  var VS_QUAD = [
    '#version 300 es',
    'layout(location=0) in vec2 a_pos;',
    'out vec2 v_uv;',
    'void main(){ v_uv = a_pos * 0.5 + 0.5; gl_Position = vec4(a_pos, 0.0, 1.0); }'
  ].join('\n');

var FS_COPY = [
    '#version 300 es',
    'precision highp float;',
    'in vec2 v_uv; out vec4 o_Color;',
    'uniform sampler2D u_tex;',
    'uniform vec2 u_screen;',
    'uniform vec2 u_texRes;',
    'uniform float u_cover;',
    'void main(){',
    '  vec2 uv = v_uv;',
    '  if (u_cover > 0.5) {',
    '    float sa = u_screen.x / u_screen.y;',
    '    float ta = u_texRes.x / u_texRes.y;',
    '    if (ta > sa) uv.x = (v_uv.x - 0.5) * (sa / ta) + 0.5;',
    '    else        uv.y = (v_uv.y - 0.5) * (ta / sa) + 0.5;',
    '  }',
    '  o_Color = vec4(texture(u_tex, uv).rgb, 1.0);',
    '}'
  ].join('\n');

var FS_BLUR = [
    '#version 300 es',
    'precision highp float;',
    'in vec2 v_uv; out vec4 o_Color;',
    'uniform sampler2D u_tex;',
    'uniform vec2 u_src;',
    'uniform vec2 u_dir;',
    'uniform float u_radius;',
    'void main(){',
    '  vec2 t = u_dir * u_radius / u_src;',
    '  vec4 c = texture(u_tex, v_uv) * 0.1964825501511404;',
    '  c += texture(u_tex, v_uv + t * 1.411764705882353) * 0.2969069646728344;',
    '  c += texture(u_tex, v_uv - t * 1.411764705882353) * 0.2969069646728344;',
    '  c += texture(u_tex, v_uv + t * 3.2941176470588234) * 0.09447039785044732;',
    '  c += texture(u_tex, v_uv - t * 3.2941176470588234) * 0.09447039785044732;',
    '  c += texture(u_tex, v_uv + t * 5.176470588235294) * 0.010381362401148057;',
    '  c += texture(u_tex, v_uv - t * 5.176470588235294) * 0.010381362401148057;',
    '  o_Color = c;',
    '}'
  ].join('\n');

var FS_GLASS = [
    '#version 300 es',
    'precision highp float;',
    'out vec4 o_Color;',
    '',
    'uniform vec2  u_res;',
    'uniform vec4  u_rect;',      // cx, cy, halfW, halfH（设备像素，y 向上）
    'uniform sampler2D u_blur;',
    '',
    'uniform float u_pow;',
    'uniform float u_a, u_b, u_c, u_d;',
    'uniform float u_fpow;',
    'uniform float u_noise;',
    'uniform float u_glowW, u_glowB, u_ge0, u_ge1, u_tint;',
    '',
    'const float ME = 2.718281828459045;',
    '',
    '// 超椭圆（squircle）近似有符号距离',
    'float sdSuperellipse(vec2 p, float n, float r){',
    '  vec2 pa = abs(p);',
    '  float num = pow(pa.x, n) + pow(pa.y, n) - pow(r, n);',
    '  float den = n * sqrt(pow(pa.x, 2.0 * n - 2.0) + pow(pa.y, 2.0 * n - 2.0)) + 1e-5;',
    '  return num / den;',
    '}',
    '',
    '// 折射强度曲线：边缘约 0.64，向内迅速趋近 1',
    'float fRefr(float x){ return 1.0 - u_b * pow(u_c * ME, -u_d * x - u_a); }',
    '',
    'float hash(vec2 co){ return fract(sin(dot(co, vec2(12.9898, 78.233))) * 43758.5453); }',
    '',
    'void main(){',
    '  vec2 p = (gl_FragCoord.xy - u_rect.xy) / u_rect.zw;',
    '  float d = sdSuperellipse(p, u_pow, 1.0);',
    '',
    '  float aa = max(fwidth(d), 1e-5);',
    '  float alpha = 1.0 - smoothstep(-aa, aa, d);',
    '  if (alpha <= 0.001) discard;',
    '',
    '  float dist = max(-d, 0.0);',
    '  vec2 sampleP = p * pow(fRefr(dist), u_fpow);',
    '  vec2 screenPos = u_rect.xy + sampleP * u_rect.zw;',
    '  vec2 uv = screenPos / u_res;',
    '',
    '  vec3 col = texture(u_blur, uv).rgb;',
    '  col += (hash(gl_FragCoord.xy) - 0.5) * u_noise;',
    '',
    '  float glow = sin(atan(p.y, p.x) - 0.5);',
    '  float rim = 1.0 - smoothstep(min(u_ge0, u_ge1), max(u_ge0, u_ge1), dist);',
    '  col *= 1.0 + glow * u_glowW * rim + u_glowB;',
    '  col = mix(col, col * vec3(0.90, 0.97, 1.08), u_tint);',
    '',
    '  o_Color = vec4(col, alpha);',
    '}'
  ].join('\n');

  // 报纸背景用的填充词。bgNewspaper() 靠它铺版面，
  // 搬函数时漏了这个常量 —— 运行时报 WORDS is not defined。
  var WORDS = ('light prism glass refract index surface bevel rim lens caustic edge'
      + ' layer tint blur blur sharp soft depth curve radius profile optical'
      + ' ambient sheen specular focus scatter medium clarity subtle polish')
      .split(' ');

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

        function bgNewspaper() {
        var W = 1920, H = 1200;
        var cv = document.createElement('canvas'); cv.width = W; cv.height = H;
        var c = cv.getContext('2d');
    
        c.fillStyle = '#efe9dc'; c.fillRect(0, 0, W, H);
        // 纸面颗粒
        for (var i = 0; i < 5200; i++) {
          c.fillStyle = 'rgba(0,0,0,' + (0.015 + Math.random() * 0.03) + ')';
          c.fillRect(Math.random() * W, Math.random() * H, 1.4, 1.4);
        }
    
        c.fillStyle = '#151515';
        c.font = '700 96px Georgia, "Times New Roman", serif';
        c.textAlign = 'center';
        c.fillText('THE DAILY GLASS', W / 2, 150);
    
        c.strokeStyle = '#151515';
        c.lineWidth = 4; c.beginPath(); c.moveTo(60, 60); c.lineTo(W - 60, 60); c.stroke();
        c.lineWidth = 2; c.beginPath(); c.moveTo(60, 188); c.lineTo(W - 60, 188); c.stroke();
        c.lineWidth = 1; c.beginPath(); c.moveTo(60, 198); c.lineTo(W - 60, 198); c.stroke();
    
        c.font = '15px Georgia, serif';
        c.fillStyle = '#3a3733';
        c.fillText('Wednesday, December 9, 2026   ·   Twelve Pages   ·   Price Two Dollars', W / 2, 222);
    
        var margin = 66, gutter = 26, cols = 5;
        var colW = (W - margin * 2 - gutter * (cols - 1)) / cols;
    
        c.textAlign = 'left';
        c.fillStyle = '#1c1c1c';
        c.font = '14.5px Georgia, "Times New Roman", serif';
    
        for (var col = 0; col < cols; col++) {
          var x = margin + col * (colW + gutter);
          var y = 258;
          if (col === 0) {
            // 头条
            c.fillStyle = '#111';
            c.font = '700 34px Georgia, serif';
            wrapText(c, 'The Edge That Bends Light', x, y + 30, colW, 38);
            c.font = 'italic 15px Georgia, serif';
            c.fillStyle = '#444';
            wrapText(c, 'A study of refraction along a rounded rim, and why the border looks thicker than the pane.', x, y + 118, colW, 20);
            y = 300;
            c.fillStyle = '#1c1c1c';
            c.font = '14.5px Georgia, "Times New Roman", serif';
          }
          while (y < H - 70) {
            var line = '', words = 0;
            while (true) {
              var w = WORDS[Math.floor(Math.random() * WORDS.length)];
              if (c.measureText(line + ' ' + w).width > colW || words > 40) break;
              line += (line ? ' ' : '') + w; words++;
            }
            c.fillText(line, x, y);
            y += 20;
          }
        }
    
        // 图版
        var fx = margin + colW + gutter, fy = 430, fw = colW * 2 + gutter, fh = 380;
        var g = c.createLinearGradient(fx, fy, fx + fw, fy + fh);
        g.addColorStop(0, '#1d2733'); g.addColorStop(0.55, '#7f93a8'); g.addColorStop(1, '#e8e2d6');
        c.fillStyle = g; c.fillRect(fx, fy, fw, fh);
        c.fillStyle = 'rgba(255,255,255,.86)';
        c.beginPath(); c.arc(fx + fw * 0.32, fy + fh * 0.38, 74, 0, Math.PI * 2); c.fill();
        c.fillStyle = 'rgba(15,20,28,.9)';
        c.fillRect(fx + fw * 0.55, fy + fh * 0.3, 150, 150);
        c.strokeStyle = 'rgba(0,0,0,.2)'; c.lineWidth = 1; c.strokeRect(fx + .5, fy + .5, fw - 1, fh - 1);
        c.fillStyle = '#3a3733'; c.font = 'italic 13px Georgia, serif';
        c.fillText('Fig. 1 — Total internal reflection, inverted.', fx, fy + fh + 22);
    
        return cv;
      }

    function wrapText(c, text, x, y, maxW, lh) {
        var words = text.split(' '), line = '';
        for (var i = 0; i < words.length; i++) {
          var test = line ? line + ' ' + words[i] : words[i];
          if (c.measureText(test).width > maxW && line) {
            c.fillText(line, x, y); y += lh; line = words[i];
          } else { line = test; }
        }
        if (line) c.fillText(line, x, y);
      }

    function bgCubes() {
        var W = 1920, H = 1200;
        var cv = document.createElement('canvas'); cv.width = W; cv.height = H;
        var c = cv.getContext('2d');
    
        var bgG = c.createLinearGradient(0, 0, W, H);
        bgG.addColorStop(0, '#e2dfd9'); bgG.addColorStop(0.5, '#f2f0ea'); bgG.addColorStop(1, '#dedad2');
        c.fillStyle = bgG; c.fillRect(0, 0, W, H);
    
        var hues = [354, 22, 44, 92, 168, 196, 214, 258, 288, 330];
        var cols = 10, rows = 6, pad = 48, gap = 20;
        var cw = (W - pad * 2 - gap * (cols - 1)) / cols;
        var ch = (H - pad * 2 - gap * (rows - 1)) / rows;
    
        for (var r = 0; r < rows; r++) {
          for (var k = 0; k < cols; k++) {
            var x = pad + k * (cw + gap), y = pad + r * (ch + gap);
            var hue = hues[(r * 4 + k * 3) % hues.length] + (Math.random() * 12 - 6);
            var sat = 56 + Math.random() * 24;
            var lig = 44 + Math.random() * 12;
            var base = 'hsl(' + hue.toFixed(0) + ',' + sat.toFixed(0) + '%,' + lig.toFixed(0) + '%)';
    
            c.save();
            c.shadowColor = 'rgba(28,24,18,.30)';
            c.shadowBlur = 20; c.shadowOffsetY = 9;
            c.fillStyle = base; c.fillRect(x, y, cw, ch);
            c.restore();
    
            var g = c.createLinearGradient(x, y, x, y + ch);
            g.addColorStop(0, 'rgba(255,255,255,.38)');
            g.addColorStop(0.28, 'rgba(255,255,255,.06)');
            g.addColorStop(0.75, 'rgba(0,0,0,.08)');
            g.addColorStop(1, 'rgba(0,0,0,.26)');
            c.fillStyle = g; c.fillRect(x, y, cw, ch);
    
            var gg = c.createLinearGradient(x, y, x + cw, y + ch * 0.6);
            gg.addColorStop(0, 'rgba(255,255,255,.16)');
            gg.addColorStop(1, 'rgba(255,255,255,0)');
            c.fillStyle = gg; c.fillRect(x, y, cw, ch);
    
            c.strokeStyle = 'rgba(255,255,255,.22)'; c.lineWidth = 1;
            c.strokeRect(x + .5, y + .5, cw - 1, ch - 1);
          }
        }
        return cv;
      }

    function bgLandscape() {
        var W = 1920, H = 1200;
        var cv = document.createElement('canvas'); cv.width = W; cv.height = H;
        var c = cv.getContext('2d');
    
        var sky = c.createLinearGradient(0, 0, 0, H);
        sky.addColorStop(0, '#8fb8de'); sky.addColorStop(0.45, '#cfd8e2');
        sky.addColorStop(0.62, '#f3d9b8'); sky.addColorStop(1, '#e6b98f');
        c.fillStyle = sky; c.fillRect(0, 0, W, H);
    
        var sun = c.createRadialGradient(W * 0.72, H * 0.52, 10, W * 0.72, H * 0.52, 420);
        sun.addColorStop(0, 'rgba(255,248,226,.95)');
        sun.addColorStop(0.35, 'rgba(255,226,176,.45)');
        sun.addColorStop(1, 'rgba(255,226,176,0)');
        c.fillStyle = sun; c.fillRect(0, 0, W, H);
    
        function hill(y, amp, color, step) {
          c.beginPath();
          c.moveTo(-50, H);
          for (var x = -50; x <= W + 50; x += step) {
            var yy = y - Math.sin(x * 0.0022 + amp) * 90 - Math.sin(x * 0.0009) * 60;
            c.lineTo(x, yy);
          }
          c.lineTo(W + 50, H); c.closePath();
          c.fillStyle = color; c.fill();
        }
        hill(H * 0.66, 1.2, '#a9b6a8', 26);
        hill(H * 0.76, 3.1, '#7d8f7b', 22);
        hill(H * 0.87, 0.4, '#55624f', 18);
    
        c.fillStyle = 'rgba(20,26,22,.92)';
        c.fillRect(0, H - 150, W, 150);
        for (var i = 0; i < 26; i++) {
          c.fillStyle = 'rgba(255,255,255,' + (0.04 + Math.random() * 0.12) + ')';
          c.fillRect(Math.random() * W, H - 120 + Math.random() * 90, 70 + Math.random() * 240, 2);
        }
        return cv;
      }

    function hill(y, amp, color, step) {
          c.beginPath();
          c.moveTo(-50, H);
          for (var x = -50; x <= W + 50; x += step) {
            var yy = y - Math.sin(x * 0.0022 + amp) * 90 - Math.sin(x * 0.0009) * 60;
            c.lineTo(x, yy);
          }
          c.lineTo(W + 50, H); c.closePath();
          c.fillStyle = color; c.fill();
        }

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
      // 它要的是源纹理的**尺寸**（不是倒数）：着色器里自己算 uv 偏移
      gl.uniform2f(blurP.u.u_src, sw, sh);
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
      // FS_GLASS 只采一张模糊图 —— 折射就是在这张图上做位移，
      // 不是「原图 + 模糊图」混合。所以只绑一个采样器。
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, srcTex);
      gl.uniform1i(glassP.u.u_blur, 0);

      // 卡片矩形：换成 canvas 像素坐标（y 轴翻转）
      var cx = rect.x + rect.w * 0.5;
      var cy = rect.y + rect.h * 0.5;
      // u_rect = (中心x, 中心y, 半宽, 半高)，单位是设备像素，y 轴向上。
      // canvas 的 CSS 坐标 y 向下，所以要翻一次。
      gl.uniform4f(glassP.u.u_rect,
                   cx * scale, (cssH - cy) * scale,
                   rect.w * 0.5 * scale, rect.h * 0.5 * scale);
      gl.uniform2f(glassP.u.u_res, W, H);

      gl.uniform1f(glassP.u.u_pow, P.pow);
      gl.uniform1f(glassP.u.u_fpow, P.fpow);
      // 折射曲线是四个独立标量（u_a..u_d），不是一个 vec4
      gl.uniform1f(glassP.u.u_a, P.a);
      gl.uniform1f(glassP.u.u_b, P.b);
      gl.uniform1f(glassP.u.u_c, P.c);
      gl.uniform1f(glassP.u.u_d, P.d);
      gl.uniform1f(glassP.u.u_glowW, P.glowW);
      gl.uniform1f(glassP.u.u_glowB, P.glowB);
      gl.uniform1f(glassP.u.u_ge0, P.ge0);
      gl.uniform1f(glassP.u.u_ge1, P.ge1);
      gl.uniform1f(glassP.u.u_noise, P.noise);
      gl.uniform1f(glassP.u.u_tint, P.tint);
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
