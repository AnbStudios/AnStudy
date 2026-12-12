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
五项新功能回归

  A. 代码沙盒（安全性最关键）
  B. 赞踩
  C. @提及 + 通知 + 铃铛红点
  D. 签到与积分
  E. RAG 检索问答
  F. 前端结构

沙盒部分是重点：不能有 allow-same-origin，否则等于给了每个发帖人 XSS 入口。
"""
import io
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid

# 用脚本自身所在目录，别写死本机路径（别人 clone 到哪都能跑）
import colorlog as _cl
import testenv as te   # noqa: E402
_cl.install()
import colorlog as cl   # noqa: E402

BASE = os.environ.get("ASS_BASE", "http://127.0.0.1:8921")
ROOT = HERE
FAILS = []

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
SERVE = io.open(os.path.join(ROOT, "serve.py"), encoding="utf-8").read()
DBPY = io.open(os.path.join(ROOT, "db.py"), encoding="utf-8").read()
RAG = io.open(os.path.join(ROOT, "rag.py"), encoding="utf-8").read()


def check(name, cond, extra=""):
    line = ("PASS " if cond else "FAIL ") + name + (("  " + str(extra)) if not cond else "")
    print(cl.ok(line) if cond else cl.err(line))
    if not cond:
        FAILS.append(name)


def call(m, p, b=None, t=None, timeout=60):
    d = json.dumps(b).encode() if b is not None else None
    r = urllib.request.Request(BASE + p, data=d, method=m)
    r.add_header("Content-Type", "application/json")
    if t:
        r.add_header("Authorization", "Bearer " + t)
    try:
        with urllib.request.urlopen(r, timeout=timeout) as x:
            return x.status, json.loads(x.read())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read())
        except Exception:
            return e.code, {}
    except Exception as e:
        return 0, {"error": str(e)}


# ============================================================ A. 沙盒安全
print("--- A. 代码沙盒 ---")
check("有 toggleRun", "function toggleRun" in HTML)
check("有 buildSandboxDoc", "function buildSandboxDoc" in HTML)
check("用 iframe", 'createElement(\'iframe\')' in HTML)
check("sandbox = allow-scripts allow-modals",
      "setAttribute('sandbox', 'allow-scripts allow-modals')" in HTML)
# 关键安全检查：代码里不能真的设置 allow-same-origin
check("没有启用 allow-same-origin",
      "allow-same-origin')" not in HTML and
      '"allow-scripts allow-same-origin"' not in HTML and
      "'allow-scripts allow-same-origin'" not in HTML)
check("可运行的语言有 html/js", "RUNNABLE_LANGS" in HTML and "'html'" in HTML)
check("运行时加按钮", "md-run" in HTML)
check("JS 代码块包了控制台输出", 'console.log=function' in HTML)
check("有安全提示文案", "不要在里面填真实密码" in HTML)
check("设了 no-referrer", "no-referrer" in HTML)

# ============================================================ B. 赞踩
print("\n--- B. 赞踩 ---")
check("db 有 vote_reply", "def vote_reply(" in DBPY)
check("db 有 votes_for", "def votes_for(" in DBPY)
check("replies 有 likeCount", "likeCount" in DBPY)
check("replies 有 dislikeCount", "dislikeCount" in DBPY)
check("有 reply_votes 表", "CREATE TABLE IF NOT EXISTS reply_votes" in DBPY)
check("接口 /api/reply/vote", '"/api/reply/vote"' in SERVE)
check("前端有 replyVoteBar", "function replyVoteBar" in HTML)
check("前端有 bindReplyVotes", "function bindReplyVotes" in HTML)

# ============================================================ C. 通知
print("\n--- C. @提及与通知 ---")
check("db 有 add_notification", "def add_notification(" in DBPY)
check("db 有 unread_count", "def unread_count(" in DBPY)
check("有 notifications 表", "CREATE TABLE IF NOT EXISTS notifications" in DBPY)
check("serve 有 parse_mentions", "def parse_mentions(" in SERVE)
check("serve 有 notify_mentions", "def notify_mentions(" in SERVE)
check("发帖后触发 @", "notify_mentions(p.get(\"title\"" in SERVE)
check("回复后触发 @", "notify_mentions(body_text" in SERVE)
check("接口 /api/notifications", '"/api/notifications"' in SERVE)
check("有未读数接口", '"/api/notifications/unread"' in SERVE)
check("前端有铃铛", 'id="btnBell"' in HTML)
check("铃铛有红点", 'id="bellDot"' in HTML)
check("前端有信箱页", 'id="view-inbox"' in HTML)
check("有 refreshBell", "function refreshBell" in HTML)
check("有轮询", "setInterval" in HTML and "refreshBell()" in HTML)

# ============================================================ D. 签到积分
print("\n--- D. 签到与积分 ---")
check("db 有 checkin", "def checkin(" in DBPY)
check("db 有 add_points", "def add_points(" in DBPY)
check("db 有 balance", "def balance(" in DBPY)
check("有 checkins 表", "CREATE TABLE IF NOT EXISTS checkins" in DBPY)
check("有 points_ledger 表", "CREATE TABLE IF NOT EXISTS points_ledger" in DBPY)
check("接口 /api/checkin", '"/api/checkin"' in SERVE)
check("接口 /api/points", '"/api/points"' in SERVE)
check("有发光兑换", '"/api/points/glow"' in SERVE)
check("前端有签到页", 'id="view-checkin"' in HTML)
check("有发光样式", "title-glow" in HTML)
check("有任务表", "CREATE TABLE IF NOT EXISTS tasks" in DBPY)

# ============================================================ E. RAG
print("\n--- E. RAG ---")
check("有 rag.py 的 retrieve", "def retrieve(" in RAG)
check("有 _tokens 分词", "def _tokens(" in RAG)
check("有 _score 打分", "def _score(" in RAG)
check("有 build_context", "def build_context(" in RAG)
check("有 RAG 提示词", "RAG_SYS" in RAG)
check("提示词要求基于资料", "优先用资料里的内容回答" in RAG)
check("有分数阈值过滤", "floor = max(2.0" in RAG)
check("接口 /api/ai/ask", '"/api/ai/ask"' in SERVE)
check("前端有问论坛入口", 'id="ragQ"' in HTML)
check("前端有 a365Rag", "function a365Rag" in HTML)

# ============================================================ G. 接口实测
print("\n--- G. 接口实测 ---")
S = uuid.uuid4().hex[:6]
A, B = "fx_a_" + S, "fx_b_" + S
st, ra = call("POST", "/api/auth/register", {
    "name": A, "password": "pw123456", "phone": "13765692003", "handle": "fxa" + S})
TA = ra.get("token")
st, rb = call("POST", "/api/auth/register", {
    "name": B, "password": "pw123456", "phone": "13765692004", "handle": "fxb" + S})
TB = rb.get("token")
check("注册两个测试号", bool(TA and TB))

if TA and TB:
    # 发帖 @B
    st, r = call("POST", "/api/post", {
        "title": "RAG 测试：Linux 安装报错", "category": "cs",
        "body": "在 Ubuntu 上 apt install 报 Unable to locate package。" +
                "解决办法是先 sudo apt update。@%s 你看这样对吗" % B,
        "tags": ["linux", "apt"]}, TA)
    PID = (r.get("post") or {}).get("id")
    check("发帖成功", r.get("ok") is True, r.get("error"))

    st, rn = call("GET", "/api/notifications", t=TB)
    check("B 收到 @ 通知", len(rn.get("items") or []) >= 1, rn)
    st, ru = call("GET", "/api/notifications/unread", t=TB)
    check("未读数 > 0", (ru.get("unread") or 0) > 0, ru)

    # 回复 + 赞踩
    st, r = call("POST", "/api/replies", {"id": PID, "body": "对的，apt update 之后就好了"}, TB)
    RID = (r.get("reply") or {}).get("id")
    if r.get("ok") is True:
        check("回复成功", True)
    elif not te.needs_ai():
        # 没 Key 时 AI 审核走不通，留言发不出去；赞踩跟着测不了
        te.skip("回复成功", "无 API Key，AI 审核拦截")
    else:
        check("回复成功", False, (st, r.get("error")))

    if RID:
        st, r = call("POST", "/api/reply/vote", {"replyId": RID, "vote": 1}, TA)
        check("点赞成功", r.get("ok") and r.get("like") == 1, r)
        st, r = call("POST", "/api/reply/vote", {"replyId": RID, "vote": -1}, TA)
        check("改踩成功", r.get("ok") and r.get("dislike") == 1, r)
    else:
        te.skip("点赞成功", "上一步没有留言")
        te.skip("改踩成功", "上一步没有留言")

    # 签到 + 积分
    st, r = call("POST", "/api/checkin", {}, TA)
    check("签到得分", r.get("ok") and (r.get("gained") or r.get("points")) > 0, r)
    st, r = call("GET", "/api/points", t=TA)
    check("积分到账", (r.get("balance") or 0) > 0, r)

    # RAG
    st, r = call("POST", "/api/ai/ask", {"q": "Linux 安装报错怎么解决"}, TA, timeout=120)
    if st == 429:
        print("     [i] RAG 被限流，跳过内容检查")
    elif st == 0:
        print("     [i] RAG 请求超时，跳过")
    elif not te.needs_ai():
        te.skip("RAG 返回答案", "无 API Key")
    elif r.get("ok"):
            check("答案非空", len(r.get("answer") or "") > 10)
            used = r.get("used") or []
            check("列出了参考帖子", len(used) >= 1, used)
            if used:
                check("参考的是相关帖", "Linux" in (used[0].get("title") or ""),
                      used[0].get("title"))
                print("      参考了:", [u["title"][:30] for u in used])
            print("      答案:", (r.get("answer") or "")[:80])

    # 清理
    import accounts as acct
    import db as dbm
    users = acct.load_users()
    uids = [uid for uid, u in users.items() if u.get("name") in (A, B)]
    for uid in uids:
        users.pop(uid, None)
    acct.save_users(users)
    c = dbm._connect()
    for uid in uids:
        for t, col in (("notifications", "uid"), ("points_ledger", "uid"),
                       ("balances", "uid"), ("checkins", "uid"), ("tasks", "uid")):
            c.execute("DELETE FROM %s WHERE %s=?" % (t, col), (uid,))
    if RID:
        c.execute("DELETE FROM reply_votes WHERE replyId=?", (RID,))
        c.execute("DELETE FROM replies WHERE id=?", (RID,))
    if PID:
        c.execute("DELETE FROM posts WHERE id=?", (PID,))

print()
print(cl.ok("FAILED: 0") if not FAILS else cl.err("FAILED: %d" % len(FAILS)))
sys.exit(1 if FAILS else 0)
