# -*- coding: utf-8 -*-
# --- 路径引导（重构时自动插入）---
# 测试已从根目录移到 tests/，但测试里大量用 `os.path.join(HERE, "forum.html")`
# 这种写法。这里把 HERE 重新定义成**仓库根**，
# 覆盖下面原有的 `HERE = dirname(__file__)` —— 原代码一行不用改。
import os as _os
import sys as _sys
HERE = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
_sys.path.insert(0, HERE)                              # colorlog / db / ...
_sys.path.insert(0, _os.path.join(HERE, "tools"))      # testenv
# --- 引导结束 ---
r"""
代码高亮回归

重点：
  1. hljs 是本地内置的（不能依赖 CDN）
  2. token 配色是彩色的（不是白底黑字）
  3. 所有渲染函数都在（之前误删过 renderMarkdown 导致白屏）
"""
import io
import os
import re
import sys
import colorlog as _cl
_cl.install()
import colorlog as cl   # noqa: E402

# 读 forum.html + style.css（CSS 已拆成独立文件）
def READ_PAGE():
    import os as _o
    _root = _o.path.dirname(_o.path.dirname(_o.path.abspath(__file__)))
    _h = open(_o.path.join(_root, 'forum.html'), encoding='utf-8').read()
    _c = _o.path.join(_root, 'style.css')
    # CSS 必须拼在**最前面**：测试普遍用
    #   CSS = HTML[HTML.find("<style>"):HTML.find("</style>")]
    # 取「第一个 style 块」。forum.html 拆出 CSS 后还留着一个 <style>，
    # 但那是 JS 字符串里的沙盒 iframe 样式。拼在末尾的话 find 拿到的就是那个，
    # 所有样式断言都会失败。
    if _o.path.isfile(_c):
        _h = ('<style>\n' + open(_c, encoding='utf-8').read() + '\n</style>\n') + _h
    return _h

HTML = READ_PAGE()
JS = re.findall(r"<script>(.*?)</script>", HTML, re.S)[0]
CSS = HTML[HTML.find("<style>"):HTML.find("</style>")]
HLJS = os.path.join(HERE, "vendor", "highlight", "highlight.min.js")
FAILS = []


def check(name, cond, extra=""):
    line = ("PASS " if cond else "FAIL ") + name + (("  " + str(extra)) if not cond else "")
    print(cl.ok(line) if cond else cl.err(line))
    if not cond:
        FAILS.append(name)


# ============================================================ A. 资源
print("--- A. highlight.js 资源 ---")
check("hljs 文件存在", os.path.isfile(HLJS), HLJS)
if os.path.isfile(HLJS):
    size = os.path.getsize(HLJS)
    check("hljs 大小合理（>100KB）", size > 100 * 1024, size)
    src = io.open(HLJS, encoding="utf-8").read()
    check("是 v11", "Highlight.js v11" in src, src[:60])
    check("是浏览器全局格式", src.startswith("/*!") or "var hljs=" in src[:400])
    check("含 30+ 语言", src.count("registerLanguage") >= 30 or "grmr_" in src)

check("页面引入了 hljs", '/vendor/highlight/highlight.min.js' in HTML)
check("用 defer 加载（不阻塞首屏）",
      re.search(r'<script defer src="/vendor/highlight/highlight\.min\.js"', HTML) is not None)
check("没有走 CDN", "cdn.jsdelivr" not in HTML and "unpkg.com" not in HTML)

# ============================================================ B. 配色
print("\n--- B. 暗色配色 ---")
# 代码块容器不能是浅色
# 页面里有多条 .md-code 规则（聊天区那条只有 margin），
# 要检查的是带 background 的那条
blocks = re.findall(r"\.md-code \{[^}]*\}", CSS)
with_bg = [b for b in blocks if "background" in b]
check("md-code 有背景规则", len(with_bg) >= 1, len(blocks))
if with_bg:
    first = with_bg[0]
    check("代码块是暗色底", "#1a1d27" in first or "#14171f" in first, first[:150])
    check("不再用浅色底", "rgba(246,249,255" not in first, first[:150])

# pre 文字必须是浅色（深色字在黑底上看不见）
pres = re.findall(r"\.md-code pre \{[^}]*\}", CSS)
dark_pre = [p for p in pres if "color:" in p]
if dark_pre:
    # 最后一条生效
    last = dark_pre[-1]
    check("pre 文字是浅色", "#d6deeb" in last or "#dfe7f5" in last, last[:150])
    check("pre 不用 var(--ink)（那是深色）", "var(--ink)" not in last, last[:150])

# token 配色
TOKENS = ["hljs-keyword", "hljs-string", "hljs-number",
          "hljs-comment", "hljs-function", "hljs-title"]
for t in TOKENS:
    check("有 .%s 配色" % t, ("." + t) in CSS)
# 颜色得是彩色，不是灰阶
check("关键字是紫色", "c792ea" in CSS)
check("字符串是绿色", "c3e88d" in CSS)
check("数字是橙色", "f78c6c" in CSS)
check("函数名是蓝色", "82aaff" in CSS)

# ============================================================ C. 逻辑（关键：别误删函数）
print("\n--- C. 渲染函数完整性 ---")
MUST_HAVE = ["highlight", "highlightWithHljs", "renderMarkdown", "inline",
             "closeLists", "mathHTML_", "katexReady",
             "buildSandboxDoc", "toggleRun"]
for fn in MUST_HAVE:
    check("函数 %s 存在" % fn, ("function %s(" % fn) in JS)

check("JS 大括号平衡", JS.count("{") == JS.count("}"),
      (JS.count("{"), JS.count("}")))
check("CSS 大括号平衡", CSS.count("{") == CSS.count("}"),
      (CSS.count("{"), CSS.count("}")))

# ============================================================ D. 高亮逻辑
print("\n--- D. 高亮逻辑 ---")
check("有语言别名映射", "HLJS_ALIAS" in JS)
check("c++ 映射到 cpp", "'c++': 'cpp'" in JS)
check("html 映射到 xml", "'html': 'xml'" in JS)
check("py 映射到 python", "'py': 'python'" in JS)
check("走 hljs 主路径", "highlightWithHljs" in JS)
check("保留手写兜底", "LANG_ALIAS" in JS and "MD_KEYWORDS" in JS)
check("hljs 加载完会补色", "hljsready" in JS)
check("补色有幂等标记", "hljsDone" in JS)
check("未知语言不报错（有 try/catch）",
      "catch (e) { return null; }" in JS or "catch (e) {}" in JS)
check("核心关键字还在（兜底要用）", "MD_KEYWORDS" in JS)

print()
print(cl.ok("FAILED: 0") if not FAILS else cl.err("FAILED: %d" % len(FAILS)))
sys.exit(1 if FAILS else 0)
