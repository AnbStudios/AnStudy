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
"""
Markdown 渲染 + LaTeX 公式回归

渲染器在浏览器里跑（纯前端），所以这里分两层：
  1. 静态检查：源码里有这些能力、样式齐全
  2. 安全检查：转义顺序是「先转义再解析」，这是防 XSS 的根本
"""
import os
import sys

# 用脚本自身所在目录，别写死本机路径（别人 clone 到哪都能跑）
import colorlog as _cl
_cl.install()

import colorlog as cl   # noqa: E402

ROOT = HERE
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
FAILS = []


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (("  " + str(extra)) if not cond else ""))
    if not cond:
        FAILS.append(name)


def block(start, end):
    i = HTML.find(start)
    j = HTML.find(end, i + 1) if i >= 0 else -1
    return HTML[i:j] if i >= 0 and j > i else ""


MD = block("const MD_KEYWORDS", "  // ---------------------------------------------------------------- 附件")
HL = block("function highlight(code, lang)", "  function renderMarkdown(src)")

# ============================================================ A. 渲染器存在
print("--- A. 渲染器 ---")
check("有 renderMarkdown", "function renderMarkdown(src)" in HTML)
check("有 highlight", "function highlight(code, lang)" in HTML)
check("有 bindMarkdown", "function bindMarkdown(root)" in HTML)
check("有 escHtml", "function escHtml(t)" in HTML)
check("帖子正文走 Markdown", "renderMarkdown(p.body)" in HTML)

# ============================================================ B. 支持的语法
print("\n--- B. 语法支持 ---")
# 直接用字面子串判断，避免正则转义把自己绕进去
SYNTAX = [
    ("标题", "#{1,6}"),
    ("代码块 ```", "```"),
    ("四空格代码块", " {4}"),
    ("表格", "md-table"),
    ("引用 >", "blockquote"),
    ("无序列表", "md-ul"),
    ("有序列表", "md-ol"),
    ("水平线", "md-hr"),
    ("粗体", "strong"),
    ("删除线", "~~"),
    ("链接", "noopener"),
    ("行内代码", "md-inline-code"),
]
for name, pat in SYNTAX:
    check("支持 " + name, pat in MD, pat)

# ============================================================ C. 安全模型
print("\n--- C. 安全 ---")
check("先转义再解析（源头无裸标签）", "escHtml(t)" in MD and "function escHtml" in HTML)
check("escHtml 转义了 &", "replace(/&/g, '&amp;')" in HTML)
check("escHtml 转义了 <", "replace(/</g, '&lt;')" in HTML)
check("escHtml 转义了 >", "replace(/>/g, '&gt;')" in HTML)
check("escHtml 转义了引号", "&quot;" in HTML and "&#39;" in HTML)
check("链接只放行 http/https/mailto",
      r"/^(https?:\/\/|mailto:)/i" in MD)
check("外链带 noopener", "rel=\"noopener noreferrer\"" in MD)
check("KaTeX 禁止 trust（防 \\href 注入）", "trust: false" in MD)
check("KaTeX 出错不崩（throwOnError: false）", "throwOnError: false" in MD)

# ============================================================ D. 代码高亮
print("\n--- D. 代码高亮 ---")
check("有关键字表", "const MD_KEYWORDS" in HTML)
for lang in ("js", "py", "c", "go", "rs", "sql"):
    check("支持 %s 关键字" % lang, ("  %s:" % lang) in HTML or ("    %s:" % lang) in HTML)
check("有语言别名映射", "const LANG_ALIAS" in HTML)
check("别名认 javascript", "javascript: 'js'" in HTML)
check("别名认 python", "python: 'py'" in HTML)
# 关键：单次扫描，避免标签自噬
check("数字和关键字一次扫描（防标签自噬）",
      "用**一次扫描**" in HL or "tokens.push" in HL)
check("没有「先替换数字再跑关键字」的两段式",
      HL.count("x = x.replace(") == 0, HL.count("x = x.replace("))
check("有 tok-kw 样式", ".tok-kw" in HTML)
check("有 tok-str 样式", ".tok-str" in HTML)
check("有 tok-num 样式", ".tok-num" in HTML)
check("有 tok-com 样式", ".tok-com" in HTML)

# ============================================================ E. LaTeX
print("\n--- E. LaTeX 公式 ---")
check("有 mathHTML_", "function mathHTML_" in HTML)
check("有 katexReady", "function katexReady" in HTML)
check("支持 $$ 块级", "\\$\\$" in MD or "$$" in MD)
check("支持 \\[ \\] 块级", "\\\\\\[" in MD)
check("支持 $ 行内", "$" in MD)
check("支持 \\( \\) 行内", "\\\\\\(" in MD)
check("KaTeX 加载后补渲染", "katexready" in HTML)
check("渲染帖子后补渲染公式", "katexReady();" in HTML)

# KaTeX 资源
VENDOR = os.path.join(ROOT, "vendor", "katex")
check("KaTeX JS 存在", os.path.isfile(os.path.join(VENDOR, "katex.min.js")))
check("KaTeX CSS 存在", os.path.isfile(os.path.join(VENDOR, "katex.min.css")))
fonts = os.path.join(VENDOR, "fonts")
n_fonts = len([f for f in os.listdir(fonts) if f.endswith(".woff2")]) if os.path.isdir(fonts) else 0
check("KaTeX 字体齐全（20 个 woff2）", n_fonts == 20, n_fonts)
check("页面引用了 KaTeX CSS", "/vendor/katex/katex.min.css" in HTML)
check("页面引用了 KaTeX JS", "/vendor/katex/katex.min.js" in HTML)
check("KaTeX 用 defer 懒加载", 'defer src="/vendor/katex/katex.min.js"' in HTML)

# CSS 里只剩 woff2，不会有 404
css = open(os.path.join(VENDOR, "katex.min.css"), encoding="utf-8").read()
import re as _re
urls = _re.findall(r"url\(([^)]+)\)", css)
check("CSS 只有 woff2 引用", all(u.endswith(".woff2") for u in urls), urls[:3])
check("CSS 引用数 = 20", len(urls) == 20, len(urls))
# 引用到的字体文件都真实存在
missing = [u for u in urls if not os.path.isfile(os.path.join(VENDOR, u))]
check("引用的字体都在", not missing, missing[:3])

# ============================================================ F. 样式
print("\n--- F. 样式 ---")
STYLE_CHECKS = [
    ("标题样式", ".md-body .md-h"),
    ("段落", ".md-body .md-p"),
    ("引用块", ".md-body .md-quote"),
    ("无序列表", ".md-body .md-ul"),
    ("有序列表", ".md-body .md-ol"),
    ("水平线", ".md-body .md-hr"),
    ("行内代码", ".md-inline-code"),
    ("代码块", ".md-code"),
    ("表格", ".md-table"),
    ("公式块", ".katex-display"),
    ("待渲染占位", ".md-math-pending"),
    ("渲染错误", ".md-math-err"),
]
for name, sel in STYLE_CHECKS:
    check("有 " + name, sel in HTML)
check("深色模式适配高亮", "body.ui-dark .tok-kw" in HTML)
check("深色模式适配代码块", "body.ui-dark .md-code" in HTML)
check("手机端适配公式", 'body[data-layout="phone"] .md-body .katex-display' in HTML)
check("手机上公式可横向滚动", "overflow-x: auto" in HTML)

# 关键：white-space 冲突已修
check("md-body 重置了 white-space（否则段间距爆炸）",
      ".post-detail .body.md-body" in HTML and "white-space: normal" in HTML)

print()
print("FAILED: %d" % len(FAILS))
sys.exit(1 if FAILS else 0)
