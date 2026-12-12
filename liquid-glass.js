/* 液态玻璃 · WebGL2 折射
 *
 * 从单文件 demo 改写。原版是可拖动的实验台（17 个参数、三种背景、
 * 拖动缩放），这里缩成「一块放在设置页里的展示卡」：
 * 尺寸跟着卡片走，参数固定，不可拖动。
 *
 * 为什么用 WebGL：CSS 的 backdrop-filter 只能模糊 + 调色，
 * 做不了「边缘把画面推开」的折射。那是逐像素位移，只能上着色器。
 *
 * 降级：拿不到 webgl2 就返回 null，调用方直接不挂这一层。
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

  // bgNewspaper 依赖的填充词。上一版搬函数时漏了这个常量，
  // 运行时报 WORDS is not defined，而 catch 把错误吞了 ——
  // 排查了三轮才看到。
  var WORDS = ('light prism glass refract index surface bevel rim lens caustic edge'
      + ' layer tint blur blur sharp soft depth curve radius profile optical'
      + ' ambient sheen specular focus scatter medium clarity subtle polish')
      .split(' ');

  // 参数值取自用户提供的配方（原始 demo 面板截图）。
  //
  // 逐项对照：
  //   形状      pow 1.00 / w 520 / h 400
  //   模糊噪点  iters 1 / radius 1.2 / down 0.50 / noise 0.025
  //   折射      fpow 1.00 / a 0.70 / b 2.30 / c 5.20 / d 6.90
  //   边缘高光  glowW 0.32 / glowB 0.00 / ge0 0.09 / ge1 0.00 / tint 0.05
  //
  // 注意 pow：截图上是 1.00，那是原始 demo 滑杆的下限附近（min 1.002）。
  // pow 越小越接近菱形，1.00 出来几乎是菱形不是圆角矩形。
  // 这里按截图照抄，形状不合意就改这一个数 —— 2 是椭圆，4 左右是圆角矩形。
  // 超椭圆幂次 n 分两档。
  //
  // 为什么不是一个固定值：n 决定圆角在整体尺寸里的占比。
  // 小元素（按钮、滑块）用 2.37 时曲率和高度接近，看起来才圆润；
  // 同一个 2.37 套到大卡片上会显得过圆，像胶囊。
  // 大元素要 3.45，才能让圆角不随尺寸外扩。
  //
  // 所以这里按矩形的短边自动选：短边 < 320px 算小元素。
  var POW_SMALL = 2.37;   // 按钮、滑块
  var POW_LARGE = 3.45;   // 卡片、面板、背景
  var POW_SMALL_MAX = 320;

  var P = {
    pow: POW_LARGE,       // 当前生效值，setRect 时按尺寸重算
    autoPow: true,        // false 时用 P.pow 的固定值
    iters: 1,
    radius: 1.2,
    down: 0.50,
    noise: 0.025,
    fpow: 1.00,
    a: 0.70, b: 2.30, c: 5.20, d: 6.90,
    glowW: 0.32,
    glowB: 0.00,
    ge0: 0.09, ge1: 0.00,
    tint: 0.05
  };

  function init(opts) {
    var canvas = opts.canvas;
    var gl = canvas.getContext('webgl2', {
      alpha: true, antialias: false, depth: false, stencil: false,
      premultipliedAlpha: true, powerPreference: 'low-power'
    });
    if (!gl) return null;

    var rect = { x: 0, y: 0, w: 400, h: 260, r: 16 };
    var cssW = 1, cssH = 1, scale = 1;
    var running = true;
    var rafId = 0;
    var bgKind = opts.bgKind || 'newspaper';
    var lastErr = '';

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
      lastErr = e.message;
      try { console.warn('[liquid-glass]', lastErr); } catch (e2) {}
      return null;
    }

    var vbo = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, vbo);
    gl.bufferData(gl.ARRAY_BUFFER,
                  new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    var vao = gl.createVertexArray();
    gl.bindVertexArray(vao);
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);

    function drawQuad() { gl.drawArrays(gl.TRIANGLES, 0, 3); }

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

    // 低频渐变背景。折射在高频内容（密集文字）上会挤成斑块，
    // 低频大色块才好看 —— 这也是各家液态玻璃演示都用壁纸的原因。
    function bgGradient() {
      var W = 1600, H = 1000;
      var cv = document.createElement('canvas');
      cv.width = W; cv.height = H;
      var c = cv.getContext('2d');
      var g = c.createLinearGradient(0, 0, W, H);
      g.addColorStop(0.00, '#2a1f4d');
      g.addColorStop(0.28, '#3b2f73');
      g.addColorStop(0.52, '#1d4a6e');
      g.addColorStop(0.76, '#266b66');
      g.addColorStop(1.00, '#3d2f5c');
      c.fillStyle = g;
      c.fillRect(0, 0, W, H);

      // 几团柔和光晕，给折射一点层次
      var blobs = [
        [W * 0.18, H * 0.22, 420, 'rgba(120, 170, 255, .55)'],
        [W * 0.78, H * 0.30, 380, 'rgba(255, 140, 200, .42)'],
        [W * 0.55, H * 0.82, 460, 'rgba(90, 240, 210, .38)'],
        [W * 0.90, H * 0.86, 300, 'rgba(255, 190, 110, .30)'],
      ];
      for (var i = 0; i < blobs.length; i++) {
        var b = blobs[i];
        var rg = c.createRadialGradient(b[0], b[1], 0, b[0], b[1], b[2]);
        rg.addColorStop(0, b[3]);
        rg.addColorStop(1, 'rgba(0,0,0,0)');
        c.fillStyle = rg;
        c.fillRect(b[0] - b[2], b[1] - b[2], b[2] * 2, b[2] * 2);
      }
      return cv;
    }

    var bgCache = {};

    function buildBackground(kind) {
      if (bgCache[kind]) return bgCache[kind];
      var cv = kind === 'gradient' ? bgGradient()
             : kind === 'cubes' ? bgCubes()
             : kind === 'landscape' ? bgLandscape()
             : bgNewspaper();
      bgCache[kind] = uploadCanvas(cv);
      return bgCache[kind];
    }

    var bg = buildBackground(bgKind);
    var scene = makeTarget(2, 2);
    var blurA = makeTarget(2, 2);
    var blurB = makeTarget(2, 2);

    function resize() {
      var cw = canvas.clientWidth || 2;
      var ch = canvas.clientHeight || 2;
      var s = Math.min(window.devicePixelRatio || 1, 2);
      var maxPixels = 2000000;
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
      gl.uniform2f(blurP.u.u_src, sw, sh);
      gl.uniform1f(blurP.u.u_radius, P.radius);
      gl.uniform2f(blurP.u.u_dir, dx, dy);
      drawQuad();
    }

    function render() {
      var W = canvas.width, H = canvas.height;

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

      var srcTex = scene.tex, srcW = scene.w, srcH = scene.h;
      gl.useProgram(blurP.p);
      gl.uniform1i(blurP.u.u_tex, 0);
      gl.uniform1f(blurP.u.u_radius, P.radius);
      for (var i = 0; i < P.iters; i++) {
        blurStep(blurA, srcTex, srcW, srcH, 1, 0);
        blurStep(blurB, blurA.tex, blurA.w, blurA.h, 0, 1);
        srcTex = blurB.tex; srcW = blurB.w; srcH = blurB.h;
      }

      gl.bindFramebuffer(gl.FRAMEBUFFER, null);
      gl.viewport(0, 0, W, H);
      gl.clearColor(0, 0, 0, 0);
      gl.clear(gl.COLOR_BUFFER_BIT);
      gl.enable(gl.BLEND);
      gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);

      gl.useProgram(glassP.p);
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, srcTex);
      gl.uniform1i(glassP.u.u_blur, 0);

      var cx = rect.x + rect.w * 0.5;
      var cy = rect.y + rect.h * 0.5;
      gl.uniform4f(glassP.u.u_rect,
                   cx * scale, (cssH - cy) * scale,
                   rect.w * 0.5 * scale, rect.h * 0.5 * scale);
      gl.uniform2f(glassP.u.u_res, W, H);

      gl.uniform1f(glassP.u.u_pow, P.pow);
      gl.uniform1f(glassP.u.u_fpow, P.fpow);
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

    var lastT = 0;

    function frame(t) {
      if (!running) return;
      lastT = t;
      try { render(); } catch (e) {
        lastErr = e.message;
        running = false;
        return;
      }
      rafId = requestAnimationFrame(frame);
    }

    function start() {
      if (rafId) return;
      running = true;
      rafId = requestAnimationFrame(frame);
    }

    function stop() {
      running = false;
      if (rafId) cancelAnimationFrame(rafId);
      rafId = 0;
    }

    resize();
    start();

    return {
      setRect: function (r) {
        rect.x = r.x; rect.y = r.y;
        rect.w = r.w; rect.h = r.h;
        if (r.r != null) rect.r = r.r;
        // 按短边挑幂次。用短边而不是宽度，因为细长的容器
        //（比如 712×198 的条）宽度很大，用宽度会误判成大元素。
        if (P.autoPow) {
          var shortSide = Math.min(rect.w, rect.h);
          P.pow = shortSide < POW_SMALL_MAX ? POW_SMALL : POW_LARGE;
        }
      },
      setAutoPow: function (on) { P.autoPow = !!on; },
      setPow: function (n) { P.autoPow = false; P.pow = n; },
      getPow: function () { return P.pow; },
      setParam: function (k, v) {
        if (P[k] == null) return;
        P[k] = v;
        if (k === 'down' || k === 'radius') rebuildBlurTargets();
      },
      start: start,
      stop: stop,
      resize: resize,
      error: function () { return lastErr; },
      destroy: function () {
        stop();
        dropTarget(scene); dropTarget(blurA); dropTarget(blurB);
        try { gl.getExtension('WEBGL_lose_context').loseContext(); } catch (e) {}
      }
    };
  }

  global.LiquidGlass = {
    init: init,
    POW_SMALL: POW_SMALL,
    POW_LARGE: POW_LARGE,
  };
})(window);
