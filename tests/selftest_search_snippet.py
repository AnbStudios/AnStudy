# -*- coding: utf-8 -*-
r"""
搜索命中片段回归

测的是两件事：
  1. 摘要会从命中点切，不会永远只给正文开头
  2. 命中信号（标题/次数/是否在代码块）算得对

这两件事出过错：
  - 第一版只在**清洗后**的文本里找词。搜索词整段落在代码块里时
    （代码块在清洗时被整段删掉），摘要就退回「从开头切」，
    用户看到一张不含自己搜的词的卡片。
  - 所以加了 _partial_find：完整词找不到就退到两字片段。
    再找不到才说明命中确实在代码块里，用 hitInCode 标出来。

第三种情况最容易被漏测：非搜索请求时三个字段必须都是 False/0，
否则每张卡片都会挂一个「正文命中」的徽章。
"""
import io
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "tools"))

import colorlog as _cl
_cl.install()
import db  # noqa: E402

BASE = os.environ.get("ASS_BASE", "http://127.0.0.1:8921")
FAILS = []


def check(name, cond, extra=""):
    line = ("PASS " if cond else "FAIL ") + name + (("  " + str(extra)) if not cond else "")
    print(_cl.ok(line) if cond else _cl.err(line))
    if not cond:
        FAILS.append(name)


# 直接取 serve.py 里的纯函数，不启动服务也能测
src = io.open(os.path.join(HERE, "serve.py"), encoding="utf-8").read()


def _grab(fn_name, extra_names=()):
    i = src.find("def " + fn_name)
    assert i > 0, fn_name
    j = src.find("\n# ====", i)
    if j < 0:
        j = len(src)
    ns = {"re": re}
    exec(src[i:j], ns)
    return {n: ns[n] for n in (fn_name,) + tuple(extra_names)}


_f = _grab("_excerpt", ("_cut_around", "_partial_find"))
_excerpt = _f["_excerpt"]
_h = _grab("_hit_flags", ("_hit_in_code",))
_hit_flags = _h["_hit_flags"]
_hit_in_code = _h["_hit_in_code"]


# ============================================================ A. 摘要切在命中点
print("--- A. 摘要从命中点切 ---")

BODY = ("前面的铺垫文字，和搜索无关，只是占位置。" * 20) + \
       "这里讲的是向量数据库的索引构建。" + \
       ("后面的内容也和搜索无关。" * 30)

r0 = _excerpt(BODY)
check("无搜索词时从开头切", r0.startswith("前面的铺垫"), r0[:20])
check("无搜索词长度不超过 limit", len(r0) <= 162, len(r0))

r1 = _excerpt(BODY, q="向量数据库")
check("有搜索词时命中在摘要内", "向量数据库" in r1, r1[:60])
check("命中位置靠后时前面有省略号", r1.startswith("…"), r1[:10])
check("长度仍受控", len(r1) <= 162, len(r1))
check("默认 limit 是 160 字 + 省略号", len(r1) <= 165, len(r1))

r2 = _excerpt(BODY, q="不存在的词")
check("搜不到的词退回开头切", r2 == r0, (r2[:20], r0[:20]))

# 命中在开头：不该有多余的前导省略号
r3 = _excerpt(BODY, q="前面的铺垫")
check("命中在开头时不加前导省略号", not r3.startswith("…"), r3[:10])

# 命中在结尾
r4 = _excerpt(BODY, q="后面的内容也和")
check("命中在结尾时可定位到", "后面的内容" in r4, r4[-40:])


# ============================================================ B. 代码块里的命中
print("\n--- B. 代码块内的命中 ---")

CODE_BODY = ("开头说明文字，讲讲背景。" * 8) + \
            "\n```python\nout.append(seg[-1])   # 末字单独保留\n```\n" + \
            "然后正文继续讲为什么这么写。" * 6

check("完整词在代码里时摘要找不到它",
      "末字单独保留" not in _excerpt(CODE_BODY, q="末字单独保留"),
      _excerpt(CODE_BODY, q="末字单独保留")[:40])

# 代码块里的词在清洗后一个字都不剩时，退回开头才是对的 —— 没得定位。
check("整段消失在代码里的词退回开头",
      _excerpt(CODE_BODY, q="单独保留") == _excerpt(CODE_BODY),
      "清洗后正文里没有「单独」「保留」，无处可切")

# 混合样本：词的一部分在代码里、一部分在正文里，两字片段应该能定位
MIX_BODY = ("开头铺垫文字。" * 25) + \
           "\n```python\n# 这里讲向量检索\nrun()\n```\n" + \
           "向量检索的索引构建方式很关键。" + ("后续内容。" * 20)
rm = _excerpt(MIX_BODY, q="向量检索")
check("片段定位：命中在正文时能切过去",
      "向量检索" in rm, rm[:60])
check("片段定位：确有前导省略号（不是从 0 开始的）",
      rm.startswith("…"), rm[:10])

check("_partial_find 找到长片段",
      _f["_partial_find"]("abc def ghi", "def ghi") == 4,
      _f["_partial_find"]("abc def ghi", "def ghi"))
check("_partial_find 找不到返回 -1",
      _f["_partial_find"]("abcdef", "xyz") == -1,
      _f["_partial_find"]("abcdef", "xyz"))
check("_partial_find 对短于两字的词返回 -1",
      _f["_partial_find"]("abcdef", "a") == -1,
      _f["_partial_find"]("abcdef", "a"))


# ============================================================ C. 命中信号
print("\n--- C. 命中信号 ---")

check("标题命中", _hit_flags("死锁检测方法", "正文无关", "死锁") == (True, 0),
      _hit_flags("死锁检测方法", "正文无关", "死锁"))
check("正文命中计数", _hit_flags("标题", "锁锁锁", "锁") == (False, 3),
      _hit_flags("标题", "锁锁锁", "锁"))
check("标题正文都命中", _hit_flags("锁", "锁锁", "锁") == (True, 2),
      _hit_flags("锁", "锁锁", "锁"))
check("空查询返回 (False,0)", _hit_flags("abc", "abc", "") == (False, 0),
      _hit_flags("abc", "abc", ""))
check("大小写不敏感", _hit_flags("ABC", "abc", "abc") == (True, 1),
      _hit_flags("ABC", "abc", "abc"))

check("代码块内命中被识别",
      _hit_in_code("说明\n```\ncode_xyz\n```\n结尾", "code_xyz") is True,
      _hit_in_code("说明\n```\ncode_xyz\n```\n结尾", "code_xyz"))
check("正文命中不算代码块",
      _hit_in_code("正文里有 code_xyz 这个词", "code_xyz") is False,
      _hit_in_code("正文里有 code_xyz 这个词", "code_xyz"))
check("空查询不算代码块", _hit_in_code("abc", "") is False,
      _hit_in_code("abc", ""))


# ============================================================ D. HTTP 接口
print("\n--- D. HTTP 接口 ---")


def get(path):
    try:
        with urllib.request.urlopen(BASE + path, timeout=25) as x:
            return json.loads(x.read().decode())
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode())
        except Exception:
            return {}
    except Exception as e:
        return {"error": str(e)}


db.init()
conn = db._connect()
row = conn.execute(
    "SELECT id, title, body FROM posts ORDER BY length(body) DESC LIMIT 1").fetchone()

if row:
    body = row["body"]
    words = re.findall(r"[\u4e00-\u9fa5]{3,6}", body)
    deep = [w for w in words if body.find(w) > 300]
    kw = deep[0] if deep else (words[0] if words else "学习")

    d = get("/api/posts?q=" + urllib.parse.quote(kw))
    ps = d.get("posts", [])
    check("搜索有结果", len(ps) >= 1, len(ps))
    if ps:
        p0 = ps[0]
        check("响应带 hitTitle", "hitTitle" in p0, list(p0.keys())[:8])
        check("响应带 hitCount", "hitCount" in p0, list(p0.keys())[:8])
        check("响应带 hitInCode", "hitInCode" in p0, list(p0.keys())[:8])
        check("hitCount 是整数", isinstance(p0["hitCount"], int), type(p0["hitCount"]))
        check("hitTitle 是布尔", isinstance(p0["hitTitle"], bool), type(p0["hitTitle"]))

    # 非搜索请求：三个字段必须都是 False / 0
    d2 = get("/api/posts?size=3")
    ps2 = d2.get("posts", [])
    check("非搜索有结果", len(ps2) >= 1, len(ps2))
    for p in ps2:
        if p.get("hitTitle") or p.get("hitCount") or p.get("hitInCode"):
            check("非搜索时命中信号必须全假", False,
                  (p["title"][:20], p["hitTitle"], p["hitCount"], p["hitInCode"]))
            break
    else:
        check("非搜索时命中信号全假", True, len(ps2))

    # 摘录在搜索时确实变了
    d3 = get("/api/posts?q=" + urllib.parse.quote(kw))
    d4 = get("/api/posts?size=50")
    by_id = {p["id"]: p for p in d4.get("posts", [])}
    same_count = 0
    diff_count = 0
    for p in d3.get("posts", []):
        other = by_id.get(p["id"])
        if not other:
            continue
        if p["excerpt"] == other["excerpt"]:
            same_count += 1
        else:
            diff_count += 1
    check("搜索时摘录与不搜索时不同", diff_count >= 1,
          {"同": same_count, "异": diff_count})

# ============================================================ E. 前端
print("\n--- E. 前端 ---")


def read_page():
    h = open(os.path.join(HERE, "forum.html"), encoding="utf-8").read()
    cf = os.path.join(HERE, "style.css")
    if os.path.isfile(cf):
        h = ("<style>\n" + open(cf, encoding="utf-8").read() + "\n</style>\n") + h
    return h


HTML = read_page()
JS = re.findall(r"<script>(.*?)</script>", HTML, re.S)[0]
check("有 hitBadge 函数", "function hitBadge" in JS)
check("卡片里调用了 hitBadge", "hitBadge(p)" in JS)
check("标题命中徽章", "标题命中" in JS)
check("代码块徽章", "命中在代码块内" in JS)
check("有 .hit-badge 样式", ".hit-badge" in HTML)
check("有强命中样式", ".hit-badge.hit-strong" in HTML)
check("有代码命中样式", ".hit-badge.hit-code" in HTML)
check("JS 括号平衡", JS.count("{") == JS.count("}"))
check("CSS 括号平衡", HTML.count("{") == HTML.count("}"))

print()
print(_cl.ok("FAILED: 0") if not FAILS else _cl.err("FAILED: %d" % len(FAILS)))
sys.exit(1 if FAILS else 0)
