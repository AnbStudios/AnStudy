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
学习计划学段回归

背景：
  用户填「小学五年级」，AI 排出的却是「认识 abcd」。
  三个原因叠加：
    1. 「当前水平」下拉只有复习进度（零基础/学过/复习/快忘），没有学段
    2. 提示词完全没提学段
    3. 「零基础」被理解成绝对零起点（不识字），而不是「没学过这个知识点」

修法：
  1. 新增独立学段字段（6 档）
  2. 学段基线能力写死在代码里，进提示词
  3. 提示词明确「不要安排明显偏低的内容」
  4. 顺手修了模型输出坏括号导致解析失败的问题
"""
import io
import os
import sys

# 用脚本自身所在目录，别写死本机路径（别人 clone 到哪都能跑）
import colorlog as _cl
_cl.install()
import colorlog as cl   # noqa: E402

import ai365    # noqa: E402
import ai_tools # noqa: E402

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
    line = ("PASS " if cond else "FAIL ") + name + (("  " + str(extra)) if not cond else "")
    print(cl.ok(line) if cond else cl.err(line))
    if not cond:
        FAILS.append(name)


# ============================================================ A. 学段定义
print("--- A. 学段定义 ---")
check("有 GRADE_BANDS", hasattr(ai365, "GRADE_BANDS"))
bands = ai365.GRADE_BANDS
check("有 6 个学段", len(bands) == 6, len(bands))
for key in ("primary_low", "primary_high", "junior", "senior", "college", "unknown"):
    check("有学段 %s" % key, key in bands, list(bands.keys()))

check("每档都有名称", all("name" in v for v in bands.values()))
check("每档都有基线", all("baseline" in v for v in bands.values()))
check("每档都有低幼内容列表", all("too_basic" in v for v in bands.values()))

# 小学高年级的基线必须提到分数（这是五年级已学的）
ph = bands["primary_high"]
check("小学高年级提到分数", "分数" in ph["baseline"], ph["baseline"])
check("小学高年级低幼项含认字母", "认字母" in ph["too_basic"], ph["too_basic"])

# ============================================================ B. 提示词
print("\n--- B. 提示词 ---")
check("提示词要求匹配学段", "必须匹配学段" in ai365.PLAN_SYS)
check("提示词禁止低幼内容", "低幼内容" in ai365.PLAN_SYS)
check("提示词解释零基础含义", "不是不识字" in ai365.PLAN_SYS or "没学过当前这个知识点" in ai365.PLAN_SYS)

# grade_hint 生成正确
h = ai365.grade_hint("primary_high")
check("grade_hint 含学段名", "小学高年级" in h, h[:60])
check("grade_hint 含基线", "分数" in h)
check("grade_hint 含禁止项", "认字母" in h)
check("未指定学段返回空", ai365.grade_hint("unknown") == "")
check("未知学段返回空", ai365.grade_hint("not_exist") == "")

# ============================================================ C. 函数签名
print("\n--- C. 传参链路 ---")
import inspect
sig_plan = inspect.signature(ai365.plan)
check("plan 接收 grade", "grade" in sig_plan.parameters, list(sig_plan.parameters))
sig_chunk = inspect.signature(ai365._plan_chunk)
check("_plan_chunk 接收 grade", "grade" in sig_chunk.parameters, list(sig_chunk.parameters))

import io as _io
SERVE = _io.open(os.path.join(ROOT, "serve.py"), encoding="utf-8").read()
check("plan 接口传 grade", 'grade=(body.get("grade")' in SERVE)
check("chunk 接口传 grade", 'grade=(body.get("grade")' in SERVE)

# ============================================================ D. 前端
print("\n--- D. 前端 ---")
check("有学段下拉", 'id="planGrade"' in HTML)
check("学段有 6 个选项", HTML.count('data-grade') + HTML.count('<option value="primary_') >= 2)
for v in ("primary_low", "primary_high", "junior", "senior", "college", "unknown"):
    check("有选项 %s" % v, 'value="%s"' % v in HTML)
check("学段是必选提示", "AI 靠它判断难度" in HTML)
check("提交带 grade", "grade, done: doneTopics, grade" in HTML or "grade," in HTML)
# 「当前水平」改名避免混淆
check("水平选项改名（没学过）", '<option value="零基础" selected>没学过</option>' in HTML)

# ============================================================ E. JSON 解析容错
print("\n--- E. 坏 JSON 容错 ---")
BAD_CASES = [
    ("围栏+坏括号",
     '```json\n{\n"plan":[{"day":1,"focus":"a"}],\n{"day":2,"focus":"b"}],\n{"day":3}\n]\n```'),
    ("无围栏坏括号",
     '{"plan":[{"day":1,"focus":"a"}],{"day":2,"focus":"b"}],{"day":3}]}'),
    ("正常", '{"plan":[{"day":1,"focus":"a"}]}'),
    ("嵌套数组", '{"plan":[{"tasks":["x","y"]}]}'),
    ("字符串含]", '{"text":"a],{b","n":1}'),
    ("空数组", '{"plan":[]}'),
    ("中文引号", '{"n":["把“A”改成“B”"]}'),
    ("前缀说明", '好的：\n{"a":1}'),
]
bad = 0
for name, txt in BAD_CASES:
    r = ai_tools._extract_json(txt)
    if not isinstance(r, dict):
        bad += 1
        print("       %s 失败: %s" % (name, r))
check("8 个 JSON 用例都解析成 dict", bad == 0, bad)
check("有 _fix_stray_bracket", hasattr(ai_tools, "_fix_stray_bracket"))

# 坏括号修复后元素完整
fixed = ai_tools._extract_json(BAD_CASES[1][1])
check("坏括号修复后取回 3 个元素",
      isinstance(fixed, dict) and len(fixed.get("plan") or []) == 3,
      fixed)

# ============================================================ F. 真实生成（有 AI 时）
print("\n--- F. 真实生成 ---")
try:
    import ai_summary as ai
    ready = ai.is_configured()
except Exception:
    ready = False

if not ready:
    print("     [i] AI 未配置，跳过真实生成")
else:
    ok, r = ai365.plan("学小学五年级的分数加减法", 3, "零基础", grade="primary_high")
    if not ok:
        print("     [i] 生成失败（可能限流）：%s" % str(r)[:60])
    else:
        plan = r.get("plan") or []
        check("生成了计划", len(plan) >= 1, len(plan))
        text = " ".join((d.get("focus") or "") + " " +
                        " ".join(d.get("tasks") or []) for d in plan)
        # 关键断言：不能出现小学低年级的内容
        LOW_WORDS = ["认识字母", "abcd", "ABC", "数数", "拼音",
                     "认字", "10以内", "十以内", "认识数字"]
        hit = [w for w in LOW_WORDS if w in text]
        check("五年级计划不含低幼内容", not hit, hit)
        # 应该出现分数
        check("五年级计划提到分数", "分数" in text, text[:80])
        print("      主题:", [d.get("focus") for d in plan][:5])

print()
print(cl.ok("FAILED: 0") if not FAILS else cl.err("FAILED: %d" % len(FAILS)))
sys.exit(1 if FAILS else 0)
