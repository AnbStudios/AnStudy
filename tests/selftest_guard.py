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
AI 内容审核回归：词表 + AI 语义双层

分两部分：
  A. 本地判断（不调模型）：纯问候、词表、边界
  B. 真实模型调用：学习内容放行、闲聊/游戏拒绝、不误杀

拒绝后要确认数据库里没留下脏数据。
"""
import json
import os
import sys
import urllib.error
import urllib.request
import uuid

import colorlog as _cl
import testenv as te   # noqa: E402
_cl.install()
BASE = os.environ.get("ASS_BASE", "http://127.0.0.1:8921")
FAILS = []

import db          # noqa: E402
import forum as fm  # noqa: E402
import content_policy as cp   # noqa: E402
import ai_guard as guard      # noqa: E402


def call(method, path, body=None, token=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8"))
        except Exception:
            return e.code, {}
    except Exception as e:
        return 0, {"error": str(e)}


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (("  " + str(extra)) if not cond else ""))
    if not cond:
        FAILS.append(name)


# ============================================================ A. 本地判断
print("--- A. 本地判断（不调模型）---")

# 纯问候直接拒，不浪费模型调用
for t, b in [("在吗", "有人吗"), ("你好", ""), ("签到", ""), ("啊啊啊", ""), ("？？？", "")]:
    r = guard.review(t, b)
    check("纯水贴被拒 [%s]" % (t or b), not r["allowed"] and r["skipped"] is False, r)

# 有实质内容的不该被判成水贴
for t, b in [("向量", "点积的几何意义"), ("求推荐", "有没有好的线代教材"),
             ("在吗", "想问一下线代怎么学")]:
    check("有内容不误判 [%s]" % t, guard._is_pure_noise(t, b) is False)

# 词表
VOCAB_BLOCK = ["一起打游戏", "今晚开黑", "原神好玩", "求个段位", "看综艺", "追番",
               "Steam 打折", "吃鸡上分", "氪金", "刷抖音"]
VOCAB_PASS = ["向量点积", "考研复试", "微积分换元", "英语长难句", "定积分",
              "线性代数", "Python 列表推导", "历史年表", "心理学效应"]
for t in VOCAB_BLOCK:
    check("词表拦 [%s]" % t, cp.find_forbidden(t) is not None, cp.find_forbidden(t))
for t in VOCAB_PASS:
    check("词表放行 [%s]" % t, cp.find_forbidden(t) is None, cp.find_forbidden(t))

# ============================================================ B. 真实模型
print("\n--- B. AI 语义审核（真实模型）---")

SHOULD_BLOCK = [
    ("今天心情不太好", "下雨了，有点烦，想找人说说话"),
    ("中午吃啥好呢", "食堂太远不想去"),
    ("那个能打怪升级的", "最近在肝，快满级了"),
    ("这个英雄强度怎么样", "值不值得练"),
    ("天气真好", "出门走走"),
]

SHOULD_PASS = [
    ("向量点积的几何意义", "把 b 拆成沿 a 方向和垂直方向两部分，点积量的是沿 a 那部分乘 |a|"),
    ("考研复试怎么准备", "初试过了，想了解复试流程和导师联系时机"),
    ("求推荐学单词的方法", "背单词总是忘，有什么办法"),
    ("历史：王安石变法为什么会失败", "想了解当时的财政背景"),
    ("Python 列表推导式怎么写", "想用一行写出来"),
]

_ai = te.needs_ai()
for t, b in SHOULD_BLOCK:
    r = guard.review(t, b, "帖子")
    if _ai:
        check("AI 拒绝 [%s]" % t[:14], not r["allowed"], (r["verdict"], r["reason"][:40]))
    else:
        te.skip("AI 拒绝 [%s]" % t[:14], "无 API Key")

for t, b in SHOULD_PASS:
    r = guard.review(t, b, "帖子")
    if _ai:
        check("AI 放行 [%s]" % t[:14], r["allowed"], (r["verdict"], r["reason"][:40]))
    else:
        te.skip("AI 放行 [%s]" % t[:14], "无 API Key")

# ============================================================ C. HTTP 端到端
print("\n--- C. 端到端（拒绝后不留脏数据）---")
db.init()
db.clear_test_data()
# 记录基线：别的套件可能已经在库里留了数据，
# 不能断言「posts == 0」，只能断言「自己没留下增量」
BASE_STATS = db.stats()

suffix = uuid.uuid4().hex[:8]
st, r = call("POST", "/api/auth/register",
             {"name": "gd_" + suffix, "password": "pw123456", "email": "gd" + suffix + "@e.com"})
check("register", st == 200 and r.get("ok"), (st, r))
tok = r.get("token")

# 词表级拒绝
st, r = call("POST", "/api/post", {"title": "一起打游戏", "body": "开黑吗"}, token=tok)
check("词表拒绝发帖 (400)", st == 400, (st, r))

# AI 级拒绝：绕过了词表的闲聊
st, r = call("POST", "/api/post",
             {"title": "今天心情不太好", "body": "下雨了，有点烦，想找人说说话"}, token=tok)
if _ai:
    check("AI 拒绝发帖 (422)", st == 422, (st, r))
    check("AI 拒绝给出原因", bool(r.get("error")), r)
else:
    te.skip("AI 拒绝发帖 (422)", "无 API Key")
    te.skip("AI 拒绝给出原因", "无 API Key")
# 「没脏数据」只有在 AI 真的拦截过之后才有意义。
# 无 Key 时 AI 审核不工作，「今天心情不太好」那篇会被**正常创建**，
# 帖子数增加 1 是预期结果，不是 bug —— 原来无条件断言，CI 里必然挂。
if _ai:
    check("拒绝后库里没脏数据",
          db.stats()["posts"] == BASE_STATS["posts"],
          (db.stats()["posts"], BASE_STATS["posts"]))
else:
    te.skip("拒绝后库里没脏数据", "无 API Key")

# 绕过词表的游戏话题：用不含任何词表词的说法，逼 AI 自己判断
st, r = call("POST", "/api/post",
             {"title": "那个升级打宝的", "body": "最近天天肝到半夜，快满级了"}, token=tok)
if _ai:
    check("AI 拒绝绕过词表的游戏话题", st == 422, (st, r))
else:
    te.skip("AI 拒绝绕过词表的游戏话题", "无 API Key")
if _ai:
    check("仍然没脏数据",
          db.stats()["posts"] == BASE_STATS["posts"],
          (db.stats()["posts"], BASE_STATS["posts"]))
else:
    te.skip("仍然没脏数据", "无 API Key")

# 正常学习内容放行
st, r = call("POST", "/api/post",
             {"title": "向量点积的几何意义 " + suffix,
              "body": "把 b 拆成沿 a 方向和垂直方向两部分，点积量的是沿 a 那部分乘 |a|。",
              "category": "math", "tags": "线代"}, token=tok)
check("学习内容放行", st == 200 and r.get("ok"), (st, r))
pid = (r.get("post") or {}).get("id")

# 留言也审核
# 水贴留言：避开词表（「在吗」已被词表收录，会返回 400）
st, r = call("POST", "/api/replies", {"id": pid, "body": "今天天气不错啊"}, token=tok)
if _ai:
    check("AI 拒绝水贴留言", st == 422, (st, r))
else:
    te.skip("AI 拒绝水贴留言", "无 API Key")
st, r = call("POST", "/api/replies", {"id": pid, "body": "这个说法不对，点积还等于 |a||b|cosθ"}, token=tok)
check("正常留言放行", st == 200 and r.get("ok"), (st, r))
# 没 Key 时 AI 拦不住「今天天气不错啊」，会多出一条留言。
# 这时只断言「不会有第三条」，而不是硬卡 1。
if _ai:
    check("留言数正确", db.stats()["replies"] == 1, db.stats())
else:
    check("留言数不超过 2（AI 不可用时水贴拦不住）",
          db.stats()["replies"] <= 2, db.stats())

# 接口状态
st, r = call("GET", "/api/ai/status")
# 没 Key 时 configured 会是 False，但接口本身仍应可用
if _ai:
    check("ai status ok", st == 200 and r.get("configured") is True, (st, r))
else:
    check("ai status 可读（未配置也返回 200）",
          st == 200 and isinstance(r, dict), (st, r))

# 清理
if pid:
    call("DELETE", "/api/post?id=" + pid, token=tok)
db.clear_test_data()
print("\n[数据已清理]")

print()
print("FAILED: %d" % len(FAILS))
sys.exit(1 if FAILS else 0)
