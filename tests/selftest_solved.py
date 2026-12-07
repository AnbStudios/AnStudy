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
「已解决」标记回归

核心要点：
  1. 只有楼主能采纳（别人的判断不算数）
  2. 不能跨帖采纳（防伪造）
  3. 采纳后列表和详情都要显示 [已解决]
  4. 可以取消采纳
"""
import io
import json
import os
import re
import sys
import urllib.error
import urllib.request
import uuid
import colorlog as _cl
_cl.install()
import colorlog as cl   # noqa: E402

import db              # noqa: E402
import forum as fm     # noqa: E402
import accounts as acct  # noqa: E402

DB_SRC = io.open(os.path.join(HERE, "db.py"), encoding="utf-8").read()
SERVE = io.open(os.path.join(HERE, "serve.py"), encoding="utf-8").read()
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
BASE = os.environ.get("ASS_BASE", "http://127.0.0.1:8921")
FAILS = []


def check(name, cond, extra=""):
    line = ("PASS " if cond else "FAIL ") + name + (("  " + str(extra)) if not cond else "")
    print(cl.ok(line) if cond else cl.err(line))
    if not cond:
        FAILS.append(name)


def call(method, path, body=None, token=None):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(BASE + path, data=data, method=method)
    r.add_header("Content-Type", "application/json")
    if token:
        r.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(r, timeout=40) as x:
            return x.status, json.loads(x.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except Exception:
            return e.code, {}
    except Exception as e:
        return 0, {"error": str(e)}


# ============================================================ A. 结构
print("--- A. 数据结构 ---")
for col in ("kind", "acceptedReplyId", "solvedAt"):
    check("posts 有 %s 列" % col, '"%s"' % col in DB_SRC)
check("kind 有默认值", "TEXT NOT NULL DEFAULT 'discuss'" in DB_SRC)
check("迁移列表包含新列", "_POST_SOLVE" in DB_SRC)
check("采纳校验留言归属", "这条留言不属于这个帖子" in DB_SRC)
check("采纳校验楼主", "只有楼主能采纳答案" in DB_SRC)
for fn in ("accept_reply", "unaccept_reply", "is_solved"):
    check("有函数 %s" % fn, ("def %s(" % fn) in DB_SRC)
check("列表接口带 kind", '"kind": p.get("kind")' in SERVE)
check("列表接口带 solvedAt", '"solvedAt": int(p.get("solvedAt")' in SERVE)

# ============================================================ B. 接口
print("\n--- B. 接口 ---")
S = uuid.uuid4().hex[:6]
NA, NB = "soA_" + S, "soB_" + S
st, ra = call("POST", "/api/auth/register",
              {"name": NA, "password": "pw123456",
               "email": NA + "@e.com", "handle": "soa" + S})
st, rb = call("POST", "/api/auth/register",
              {"name": NB, "password": "pw123456",
               "email": NB + "@e.com", "handle": "sob" + S})
TA, TB = ra.get("token"), rb.get("token")
check("注册两个账号", bool(TA) and bool(TB), (bool(TA), bool(TB)))

# 提问帖
st, r = call("POST", "/api/post", {
    "title": "为什么导数是切线斜率？",
    "body": "理解不了导数的几何意义，为什么它表示切线斜率而不是割线斜率？求解释。",
    "category": "math", "tags": ["导数"], "kind": "question"}, TA)
check("发提问帖", st == 200 and r.get("ok"), (st, r))
QPID = (r.get("post") or {}).get("id")
check("提问帖 kind=question", (r.get("post") or {}).get("kind") == "question",
      (r.get("post") or {}).get("kind"))

# 讨论帖（对照）
st, r = call("POST", "/api/post", {
    "title": "导数学习笔记整理",
    "body": "整理今天学的导数知识点：定义、几何意义、求导法则、常见函数的导数。",
    "category": "math", "tags": ["笔记"]}, TA)
DPID = (r.get("post") or {}).get("id")
check("不传 kind 默认 discuss",
      (r.get("post") or {}).get("kind") == "discuss",
      (r.get("post") or {}).get("kind"))

# 别人回答
st, r = call("POST", "/api/replies", {
    "id": QPID, "body": "因为导数是差商的极限，几何上就是割线斜率在 Δx→0 时的极限。"}, TB)
RID = None
if r.get("ok"):
    RID = (r.get("reply") or {}).get("id")
    if not RID and r.get("replies"):
        RID = r["replies"][-1]["id"]
check("别人能回答", bool(RID), RID)

# 非楼主采纳
st, r = call("POST", "/api/post/accept", {"postId": QPID, "replyId": RID}, TB)
check("非楼主采纳 -> 403", st == 403, (st, r.get("error")))

# 楼主采纳
st, r = call("POST", "/api/post/accept", {"postId": QPID, "replyId": RID}, TA)
check("楼主采纳成功", st == 200 and r.get("ok"), (st, r))
check("返回 solvedAt", int(r.get("solvedAt") or 0) > 0, r.get("solvedAt"))

# 详情状态
st, r = call("GET", "/api/post?id=" + QPID, None, TA)
p = r.get("post") or {}
check("详情里 solvedAt 有值", int(p.get("solvedAt") or 0) > 0, p.get("solvedAt"))
check("详情里 acceptedReplyId 正确", p.get("acceptedReplyId") == RID, p.get("acceptedReplyId"))

# 跨帖采纳
st, r = call("POST", "/api/post/accept", {"postId": DPID, "replyId": RID}, TA)
check("跨帖采纳 -> 400", st == 400, (st, r.get("error")))

# 列表接口带字段
st, r = call("GET", "/api/posts?size=50", None, TA)
posts = {x["id"]: x for x in (r.get("posts") or [])}
if QPID in posts:
    check("列表带 kind", posts[QPID].get("kind") == "question", posts[QPID].get("kind"))
    check("列表带 solvedAt", int(posts[QPID].get("solvedAt") or 0) > 0,
          posts[QPID].get("solvedAt"))
else:
    check("列表能找到提问帖", False, list(posts.keys())[:3])

# 取消采纳
st, r = call("POST", "/api/post/unaccept", {"postId": QPID}, TA)
check("取消采纳成功", st == 200 and r.get("ok"), (st, r))
st, r = call("GET", "/api/post?id=" + QPID, None, TA)
check("取消后 solvedAt 归零", int((r.get("post") or {}).get("solvedAt") or 0) == 0,
      (r.get("post") or {}).get("solvedAt"))

# 非楼主取消
st, r = call("POST", "/api/post/unaccept", {"postId": QPID}, TB)
check("非楼主取消 -> 403", st == 403, (st, r.get("error") if isinstance(r, dict) else r))

# 未登录
st, r = call("POST", "/api/post/accept", {"postId": QPID, "replyId": RID}, None)
check("未登录采纳 -> 401", st == 401, st)

# ============================================================ C. 前端
print("\n--- C. 前端 ---")
check("有已解决标签样式", ".tag-solved" in CSS)
check("有提问标签样式", ".tag-question" in CSS)
check("已解决是绿色", "47,158,106" in CSS or "#1f8a5a" in CSS)
check("被采纳留言有高亮", ".reply.accepted" in CSS)
check("有已采纳徽章", ".accepted-badge" in CSS)
check("有已解决横幅", ".solved-banner" in CSS)
check("发帖有类型选择", 'id="cmpKindPick"' in HTML)
check("有「讨论」选项", 'data-kind="discuss"' in HTML)
check("有「提问」选项", 'data-kind="question"' in HTML)
check("列表卡片渲染标签", "tag-solved" in JS and "tag-question" in JS)
check("详情标题渲染标签", "p.solvedAt ? '<span class=\"tag-solved\">" in JS)
check("有采纳函数", "async function acceptReply" in JS)
check("有绑定采纳按钮", "function bindAcceptButtons" in JS)
check("提交带上 kind", "kind: composeKind" in JS)
check("只有楼主看到采纳按钮", "p.uid === state.me.id" in JS)
check("只有提问帖能采纳", "p.kind !== 'question'" in JS or "p.kind === 'question'" in JS)
check("换采纳前会确认", "已经采纳过别的回答" in JS)

check("JS 大括号平衡", JS.count("{") == JS.count("}"),
      (JS.count("{"), JS.count("}")))
check("CSS 大括号平衡", CSS.count("{") == CSS.count("}"),
      (CSS.count("{"), CSS.count("}")))

# ============================================================ 清理
conn = db._connect()
for pid in (QPID, DPID):
    if not pid:
        continue
    conn.execute("DELETE FROM replies WHERE postId=?", (pid,))
    conn.execute("DELETE FROM ai_cache WHERE postId=?", (pid,))
    conn.execute("DELETE FROM posts WHERE id=?", (pid,))
users = acct.load_users()
for uid, u in list(users.items()):
    if u.get("name") in (NA, NB):
        users.pop(uid)
acct.save_users(users)
conn.commit()

print()
print(cl.ok("FAILED: 0") if not FAILS else cl.err("FAILED: %d" % len(FAILS)))
sys.exit(1 if FAILS else 0)
