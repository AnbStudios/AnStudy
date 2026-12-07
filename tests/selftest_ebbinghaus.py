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
艾宾浩斯记忆回归（背单词 + 课文背诵）

重点：
  1. 必须复用同一个 SM-2 引擎 —— 三套算法等于三份 bug
  2. 单词卡和课文卡字段不同，不能硬塞进 flashcards
  3. 复习必须写 review_logs，否则「今天复习了几个」永远算不出来
  4. 去重：同一词书里同名单词不该加两次
"""
import io
import os
import re
import sys
import time
import colorlog as _cl
_cl.install()
import colorlog as cl   # noqa: E402

FAILS = []


def check(name, cond, extra=""):
    line = ("PASS " if cond else "FAIL ") + name + (("  " + str(extra)) if not cond else "")
    print(cl.ok(line) if cond else cl.err(line))
    if not cond:
        FAILS.append(name)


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
SERVE = io.open(os.path.join(HERE, "serve.py"), encoding="utf-8").read()
DBPY = io.open(os.path.join(HERE, "db.py"), encoding="utf-8").read()

# ============================================================ A. 表结构
print("--- A. 表结构 ---")
try:
    import db
    db.init()
    conn = db._connect()
    for tbl in ("word_cards", "text_cards", "review_logs"):
        ok = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
            (tbl,)).fetchone() is not None
        check("有 %s 表" % tbl, ok)

    wcols = {r[1] for r in conn.execute("PRAGMA table_info(word_cards)")}
    for c in ("word", "phonetic", "pos", "meaning", "example", "book",
              "next_review_at", "interval", "ease_factor"):
        check("word_cards 有 %s" % c, c in wcols)

    tcols = {r[1] for r in conn.execute("PRAGMA table_info(text_cards)")}
    for c in ("subject", "grade", "title", "body", "author", "hint",
              "next_review_at", "interval", "ease_factor"):
        check("text_cards 有 %s" % c, c in tcols)
except Exception as e:
    check("记忆表可用", False, str(e)[:150])

# ============================================================ B. 复用同一个引擎
print("\n--- B. 复用 SM-2 ---")
# 关键：单词和课文都调 sm2，不是各写一套
check("单词卡走 sm2", "word_cards" in DBPY and "_ebbinghaus_review" in DBPY)
check("课文卡走同一个入口", "text_cards" in DBPY)
# 两个 review 函数都只是表名不同
check("word_review 是个薄封装",
      re.search(r"def word_review\([^)]*\):\s*\n\s*return _ebbinghaus_review\(",
                DBPY) is not None)
check("text_review 是个薄封装",
      re.search(r"def text_review\([^)]*\):\s*\n\s*return _ebbinghaus_review\(",
                DBPY) is not None)

# 算法阶梯本身（艾宾浩斯曲线的实现）
try:
    iv, ef, rp = 0, 2.5, 0
    seq = []
    for _ in range(4):
        iv, ef, rp, _ok = db.sm2(iv, ef, rp, 4)
        seq.append(iv)
    check("间隔阶梯 1/6/15/38", seq == [1, 6, 15, 38], seq)
    iv2, _, rp2, ok2 = db.sm2(38, 2.5, 4, 2)
    check("答错重置为 1 天", iv2 == 1, iv2)
    check("答错 reps 归零", rp2 == 0, rp2)
except Exception as e:
    check("sm2 可用", False, str(e)[:120])

# ============================================================ C. 单词
print("\n--- C. 背单词 ---")
try:
    U = "u_eb_suite"
    for t in ("word_cards", "text_cards", "review_logs"):
        conn.execute("DELETE FROM %s WHERE uid=?" % t, (U,))
    conn.commit()

    ok, r = db.word_add(U, "abandon", "v. 放弃", "/əˈbændən/", "v.", "ex", "考研")
    check("能加单词", ok is True, r)
    ok, r = db.word_add(U, "abandon", "x", book="考研")
    check("同词书重复被识别", ok and r.get("duplicate") is True, r)
    ok, r = db.word_add(U, "abandon", "放弃", book="四级")
    check("不同词书可以同名", ok and not r.get("duplicate"), r)

    ok, err = db.word_add(U, "", "释义")
    check("空单词被拒", ok is False, err)
    ok, err = db.word_add(U, "word", "")
    check("空释义被拒", ok is False, err)

    # 批量导入
    added, skipped, errs = db.word_bulk_add(
        U, "derive | v. 源于 | /dɪˈraɪv/ | v.\n# 注释\n坏行\nvague | adj. 模糊", "考研")
    check("批量导入计数正确", added == 2, added)
    check("坏行被报错", len(errs) == 1, errs)
    check("注释被跳过", skipped == 0, skipped)

    st = db.word_stats(U)
    check("统计总数正确", st["total"] == 4, st)
    check("新卡全部待复习", st["due"] == 4, st)

    # 复习
    cards = db.word_list(U, due_only=True, limit=1)
    cid = cards[0]["id"]
    ok, r = db.word_review(U, cid, 4)
    check("复习成功", ok is True, r)
    check("间隔变 1 天", r["interval"] == 1, r["interval"])
    ok, r = db.word_review(U, cid, 4)
    check("第二次间隔 6 天", r["interval"] == 6, r["interval"])
    ok, err = db.word_review(U, "nope", 4)
    check("不存在的卡被拒", ok is False, err)

    # review_logs 必须写
    n = conn.execute(
        "SELECT COUNT(*) FROM review_logs WHERE uid=? AND kind='word'",
        (U,)).fetchone()[0]
    check("复习写了 review_logs", n >= 2, n)
except Exception as e:
    check("单词流程可用", False, str(e)[:150])

# ============================================================ D. 课文
print("\n--- D. 课文背诵 ---")
try:
    ok, r = db.text_add(U, "赤壁赋", "壬戌之秋，七月既望。", "chinese", "高一上", "苏轼")
    check("能加语文课文", ok is True, r)
    ok, r = db.text_add(U, "The Road Not Taken", "Two roads diverged", "english", "高一", "Frost")
    check("能加英语课文", ok is True, r)
    ok, r = db.text_add(U, "赤壁赋", "x")
    check("同名重复被识别", ok and r.get("duplicate") is True, r)
    ok, err = db.text_add(U, "标题", "")
    check("空正文被拒", ok is False, err)

    st = db.text_stats(U)
    check("课文统计正确", st["total"] == 2, st)

    zh = db.text_list(U, subject="chinese")
    en = db.text_list(U, subject="english")
    check("按科目筛选（语文）", len(zh) == 1, len(zh))
    check("按科目筛选（英语）", len(en) == 1, len(en))

    tid = db.text_list(U, due_only=True, limit=1)[0]["id"]
    ok, r = db.text_review(U, tid, 4)
    check("课文复习成功", ok is True, r)
    n = conn.execute(
        "SELECT COUNT(*) FROM review_logs WHERE uid=? AND kind='text'",
        (U,)).fetchone()[0]
    check("课文复习也写日志", n >= 1, n)
except Exception as e:
    check("课文流程可用", False, str(e)[:150])

# ============================================================ E. 合并概览
print("\n--- E. 合并概览 ---")
try:
    ov = db.memory_overview(U)
    check("概览含三种卡", all(k in ov for k in ("word", "text", "flash")))
    check("due 是三者之和",
          ov["due"] == ov["word"]["due"] + ov["text"]["due"] + ov["flash"]["due"],
          ov["due"])
    check("total 是三者之和",
          ov["total"] == ov["word"]["total"] + ov["text"]["total"] + ov["flash"]["total"],
          ov["total"])
    check("有今日复习数", "reviewedToday" in ov)
    check("有正确率", "accuracy" in ov)

    for t in ("word_cards", "text_cards", "review_logs"):
        conn.execute("DELETE FROM %s WHERE uid=?" % t, (U,))
    conn.commit()
except Exception as e:
    check("概览可用", False, str(e)[:150])

# ============================================================ F. 接口
print("\n--- F. 接口 ---")
for route in ("/api/word/add", "/api/word/bulk", "/api/word/review",
              "/api/word/delete", "/api/word/list",
              "/api/text/add", "/api/text/review", "/api/text/delete",
              "/api/text/list", "/api/memory/overview"):
    check("有接口 %s" % route, route in SERVE)

# ============================================================ G. 前端
print("\n--- G. 前端 ---")
check("有记忆视图", 'id="view-memory"' in HTML)
import re as _re
_m = _re.search(r"\[\s*'auth'.*?\]\.forEach", HTML, _re.S)
check("memory 在 views 列表",
      bool(_m) and "'memory'" in _m.group(0),
      (_m.group(0)[:120] if _m else "没找到 views 数组"))
check("个人中心有入口", 'id="btnOpenMemory"' in HTML)
check("有两个标签", 'data-tab="word"' in HTML and 'data-tab="text"' in HTML)
check("有这个打开函数", "function openMemory" in JS)
check("有渲染卡片", "function renderMemCard" in JS)
check("有复习函数", "function memReview" in JS)
check("有批量导入", 'id="memBulkText"' in HTML)
check("有单词样式", ".mem-word" in CSS)
check("有课文样式", ".mem-text-body" in CSS)
# 没看答案不给打分
check("未揭示时不显示打分按钮", "mem.revealed" in JS)
check("揭示前显示提示", "点一下看释义" in JS or "点一下看原文" in JS)

print()
print(cl.ok("FAILED: 0") if not FAILS else cl.err("FAILED: %d" % len(FAILS)))
sys.exit(1 if FAILS else 0)
