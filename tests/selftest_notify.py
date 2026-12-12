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
"""测试新接口：赞踩 / 通知 / 积分 / 签到 / @提及"""
import os
import io
import json
import sys
import urllib.error
import urllib.request
import uuid

# 用脚本自身所在目录，别写死本机路径
import colorlog as _cl
_cl.install()
import colorlog as cl   # noqa: E402

BASE = "http://127.0.0.1:8921"
RES = []


def check(name, cond, extra=""):
    line = ("PASS " if cond else "FAIL ") + name + (("  " + str(extra)) if not cond else "")
    print(cl.ok(line) if cond else cl.err(line))
    if not cond:
        RES.append(name)


def call(m, p, b=None, t=None):
    d = json.dumps(b).encode() if b is not None else None
    r = urllib.request.Request(BASE + p, data=d, method=m)
    r.add_header("Content-Type", "application/json")
    if t:
        r.add_header("Authorization", "Bearer " + t)
    try:
        with urllib.request.urlopen(r, timeout=60) as x:
            return x.status, json.loads(x.read())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read())
        except Exception:
            return e.code, {}


S = uuid.uuid4().hex[:6]
A = "nt_a_" + S
B = "nt_b_" + S

# ============================================================ 准备账号
st, ra = call("POST", "/api/auth/register", {
    "name": A, "password": "pw123456", "phone": "13843048003", "handle": "nta" + S})
TA = ra.get("token")
st, rb = call("POST", "/api/auth/register", {
    "name": B, "password": "pw123456", "phone": "13843048004", "handle": "ntb" + S})
TB = rb.get("token")
check("两个账号注册成功", bool(TA and TB), (ra.get("error"), rb.get("error")))

UIDA = (call("GET", "/api/auth/me", t=TA)[1].get("user") or {}).get("id")
UIDB = (call("GET", "/api/auth/me", t=TB)[1].get("user") or {}).get("id")

# ============================================================ A 发帖 @B
print("\n--- A 发帖 @B ---")
st, r = call("POST", "/api/post", {
    "title": "关于导数的疑问", "body": "请问 @%s 这道题怎么做？二阶导数是什么意思" % B,
    "category": "math", "tags": ["导数"]}, TA)
PID = (r.get("post") or {}).get("id")
check("A 发帖成功", r.get("ok") is True, r.get("error"))

# B 应该收到通知
st, rn = call("GET", "/api/notifications", t=TB)
items = rn.get("items") or []
check("B 收到 @ 通知", len(items) >= 1, len(items))
if items:
    n = items[0]
    check("通知类型是 mention", n.get("type") == "mention", n.get("type"))
    check("通知里有发件人", n.get("fromName") == A, n.get("fromName"))
    check("通知里有帖子标题", "导数" in (n.get("postTitle") or ""), n.get("postTitle"))
    check("通知未读", int(n.get("readAt") or 0) == 0, n.get("readAt"))

st, ru = call("GET", "/api/notifications/unread", t=TB)
check("B 未读数 = 1", ru.get("unread") == 1, ru)

# A 自己不该有通知
st, ra2 = call("GET", "/api/notifications/unread", t=TA)
check("A 没有通知（自己发的）", ra2.get("unread") == 0, ra2)

# ============================================================ B 回复 A 的帖子
print("\n--- B 回复（A 应收到 reply 通知）---")
st, r = call("POST", "/api/replies", {"id": PID, "body": "这个我知道，导数是变化率"}, TB)
RID = (r.get("reply") or {}).get("id")
check("B 回复成功", r.get("ok") is True, r.get("error"))

st, ra3 = call("GET", "/api/notifications", t=TA)
alist = ra3.get("items") or []
check("A 收到「回复了你的帖子」", any(x.get("type") == "reply" for x in alist),
      [x.get("type") for x in alist])

# ============================================================ 赞踩
print("\n--- 赞踩 ---")
st, r = call("POST", "/api/reply/vote", {"replyId": RID, "vote": 1}, TA)
check("A 点赞", r.get("ok") and r.get("like") == 1, r)
st, r = call("POST", "/api/reply/vote", {"replyId": RID, "vote": 1}, TB)
check("B 给自己点赞", r.get("ok") and r.get("like") == 2, r)
st, r = call("POST", "/api/reply/vote", {"replyId": RID, "vote": -1}, TA)
check("A 改成踩", r.get("ok") and r.get("like") == 1 and r.get("dislike") == 1, r)
st, r = call("POST", "/api/reply/vote", {"replyId": RID, "vote": 0}, TA)
check("A 取消", r.get("ok") and r.get("dislike") == 0, r)

st, r = call("GET", "/api/replies?id=" + PID, t=TA)
reply = (r.get("replies") or [{}])[0]
check("读回复带赞数", "likeCount" in reply, list(reply.keys()))
check("赞数是 1", int(reply.get("likeCount") or 0) == 1, reply.get("likeCount"))

st, r = call("POST", "/api/reply/vote", {"replyId": "r_nonexistent", "vote": 1}, TA)
check("不存在的回复被拒", not r.get("ok"), r)
st, r = call("POST", "/api/reply/vote", {"replyId": RID, "vote": 5}, TA)
check("非法 vote 被拒", not r.get("ok"), r)

# ============================================================ 通知已读
print("\n--- 通知已读 ---")
st, r = call("POST", "/api/notifications/read", {}, TB)
check("B 全部已读", r.get("ok"), r)
st, r = call("GET", "/api/notifications/unread", t=TB)
check("已读后未读为 0", r.get("unread") == 0, r)

# ============================================================ 积分
print("\n--- 积分 ---")
st, r = call("GET", "/api/points", t=TA)
check("初始积分 0", r.get("balance") == 0, r)

# ============================================================ 签到
print("\n--- 签到 ---")
st, r = call("GET", "/api/checkin", t=TA)
check("签到状态可读", r.get("ok") and r.get("checked") is False, r)
st, r = call("POST", "/api/checkin", {}, TA)
check("签到成功", r.get("ok") and r.get("points") == 5, r)
st, r = call("POST", "/api/checkin", {}, TA)
check("重复签到不重复给分", r.get("already") is True and r.get("points") == 0, r)
st, r = call("GET", "/api/points", t=TA)
check("积分到账 5", r.get("balance") == 5, r)
check("有积分流水", len(r.get("ledger") or []) >= 1, r.get("ledger"))

# ============================================================ 发光特效（积分不够）
print("\n--- 发光特效 ---")
st, r = call("POST", "/api/points/glow", {"postId": PID}, TA)
check("积分不够被拒", not r.get("ok"), r)

# ============================================================ 任务
print("\n--- 任务 ---")
st, r = call("POST", "/api/tasks", {"title": "求高数作业", "body": "第3题", "reward": 10}, TA)
check("积分不够发布任务被拒", not r.get("ok"), r)

st, r = call("GET", "/api/tasks", t=TA)
check("任务列表可读", r.get("ok"), r)

# ============================================================ 清理
import accounts as acct
import db as dbm
users = acct.load_users()
for uid, u in list(users.items()):
    if u.get("name") in (A, B):
        users.pop(uid)
acct.save_users(users)
c = dbm._connect()
for t, col in (("notifications", "uid"), ("points_ledger", "uid"),
               ("balances", "uid"), ("checkins", "uid"), ("tasks", "uid")):
    for uid in (UIDA, UIDB):
        if uid:
            c.execute("DELETE FROM %s WHERE %s=?" % (t, col), (uid,))
if RID:
    c.execute("DELETE FROM reply_votes WHERE replyId=?", (RID,))
    c.execute("DELETE FROM replies WHERE id=?", (RID,))
if PID:
    c.execute("DELETE FROM posts WHERE id=?", (PID,))

print()
print(cl.ok("FAILED: 0") if not RES else cl.err("FAILED: %d" % len(RES)))
sys.exit(1 if RES else 0)
