# -*- coding: utf-8 -*-
r"""
学习提醒回归

重点测幂等 —— 这个功能出过一次真实故障：
  notifications.createdAt 存的是**秒**，而卡片表的 next_review_at 存**毫秒**。
  按毫秒算 day_start 之后，createdAt >= day_start 恒为假，
  于是每次调用都插一条新通知，通知列表被刷屏。

所以这里的断言集中在：
  1. 一天只发一条（连调 5 次仍然 1 条）
  2. 没有到期卡片就不发
  3. 到期统计准确（三种卡片分开算）
  4. 通知内容带得出数字和分类
  5. 点进去的 link 指向记忆页
"""
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import uuid

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "tools"))

import colorlog as _cl
_cl.install()
import db                 # noqa: E402
import accounts as acct   # noqa: E402

BASE = os.environ.get("ASS_BASE", "http://127.0.0.1:8921")
FAILS = []
TAG = uuid.uuid4().hex[:8]
UID = "u_rem_" + TAG
NAME = "rem_" + TAG


def check(name, cond, extra=""):
    line = ("PASS " if cond else "FAIL ") + name + (("  " + str(extra)) if not cond else "")
    print(_cl.ok(line) if cond else _cl.err(line))
    if not cond:
        FAILS.append(name)


def call(method, path, body=None, token=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode())
        except Exception:
            return e.code, {}
    except Exception as e:
        return 0, {"error": str(e)}


def cleanup(uids):
    c = db._connect()
    for u in uids:
        c.execute("DELETE FROM word_cards WHERE uid=?", (u,))
        c.execute("DELETE FROM text_cards WHERE uid=?", (u,))
        c.execute("DELETE FROM flashcards WHERE uid=?", (u,))
        c.execute("DELETE FROM notifications WHERE uid=?", (u,))
        c.execute("DELETE FROM review_logs WHERE uid=?", (u,))
    with acct._lock:
        users = acct.load_users()
        for u in uids:
            users.pop(u, None)
        acct.save_users(users)


db.init()
conn = db._connect()
cleanup([UID])
now_ms = int(time.time() * 1000)

# ============================================================ A. 到期统计
print("--- A. 到期统计 ---")

check("没有卡片时到期为 0",
      db.due_summary(UID)["due"] == 0, db.due_summary(UID))

# 造：2 张单词到期、1 张课文到期、1 张错题未到期
def add_word(cid, next_ms):
    conn.execute(
        "INSERT INTO word_cards (id,uid,word,phonetic,pos,meaning,example,book,"
        "next_review_at,interval,ease_factor,reps,lapses,createdAt,lastReviewedAt)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (cid, UID, cid, "", "", "m", "", "测试", next_ms, 0, 2.5, 0, 0, now_ms, now_ms))


def add_text(cid, next_ms):
    conn.execute(
        "INSERT INTO text_cards (id,uid,subject,grade,title,body,author,hint,"
        "next_review_at,interval,ease_factor,reps,lapses,createdAt,lastReviewedAt)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (cid, UID, "语文", "", cid, "正文", "", "", next_ms, 0, 2.5, 0, 0, now_ms, now_ms))


add_word("rw1", now_ms - 5000)
add_word("rw2", now_ms - 1000)
add_text("rt1", now_ms - 2000)
# 未到期的
conn.execute(
    "INSERT INTO flashcards (id,uid,question,answer,sourcePostId,next_review_at,"
    "interval,ease_factor,reps,lapses,createdAt,lastReviewedAt)"
    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
    ("rf1", UID, "问题", "答案", "", now_ms + 86400000, 0, 2.5, 0, 0, now_ms, now_ms))

ds = db.due_summary(UID)
check("单词到期 2", ds["word"] == 2, ds)
check("课文到期 1", ds["text"] == 1, ds)
check("错题未到期不计入", ds["flash"] == 0, ds)
check("合计 3", ds["due"] == 3, ds)

# ============================================================ B. 幂等（重点）
print("\n--- B. 幂等 ---")

conn.execute("DELETE FROM notifications WHERE uid=?", (UID,))

sent1, c1 = db.ensure_study_reminder(UID)
check("第一次发出去", sent1 is True, (sent1, c1))

for i in range(5):
    sent, _ = db.ensure_study_reminder(UID)
    if sent:
        check("第 %d 次重复仍发（幂等失效）" % (i + 2), False)
        break
else:
    check("连调 6 次只发 1 条", True)

n = conn.execute(
    "SELECT COUNT(*) FROM notifications WHERE uid=? AND type='study'",
    (UID,)).fetchone()[0]
check("库里确实只有 1 条", n == 1, n)

row = conn.execute(
    "SELECT text, link FROM notifications WHERE uid=? AND type='study'",
    (UID,)).fetchone()
check("通知文字带总数", "3" in row["text"], row["text"])
check("通知文字带分类", "单词" in row["text"] and "课文" in row["text"], row["text"])
check("link 指向记忆页", row["link"] == "memory", row["link"])

# 时间单位自检：createdAt 必须是秒级（10 位），不是毫秒级（13 位）
created = conn.execute(
    "SELECT createdAt FROM notifications WHERE uid=? AND type='study'",
    (UID,)).fetchone()["createdAt"]
check("createdAt 是秒级时间戳", 9 <= len(str(created)) <= 10, created)

# ============================================================ C. 没有到期不发
print("\n--- C. 没有到期卡片时不发 ---")

UID2 = UID + "_2"
cleanup([UID2])
conn.execute("DELETE FROM notifications WHERE uid=?", (UID2,))
sent, counts = db.ensure_study_reminder(UID2)
check("空账号不发", sent is False, (sent, counts))
check("空账号到期为 0", counts.get("total") == 0, counts)

# 只有未到期的卡也不发
conn.execute(
    "INSERT INTO flashcards (id,uid,question,answer,sourcePostId,next_review_at,"
    "interval,ease_factor,reps,lapses,createdAt,lastReviewedAt)"
    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
    ("rf2", UID2, "q", "a", "", now_ms + 86400000, 0, 2.5, 0, 0, now_ms, now_ms))
sent2, _ = db.ensure_study_reminder(UID2)
check("只有未来到期的卡不发", sent2 is False, sent2)

# ============================================================ D. HTTP
print("\n--- D. HTTP 接口 ---")

st_r, res = call("POST", "/api/auth/register",
                 {"name": NAME, "password": "pw123456", "email": NAME + "@e.com"})
if st_r == 200 and res.get("ok"):
    TOK = res["token"]
    HTTP_UID = (res.get("user") or {}).get("id") or ""
    # 把卡片挪到真账号名下
    if HTTP_UID:
        for t in ("word_cards", "text_cards", "flashcards"):
            conn.execute("UPDATE %s SET uid=? WHERE uid=?" % t, (HTTP_UID, UID))
        conn.execute("DELETE FROM notifications WHERE uid=?", (HTTP_UID,))

        st, d = call("GET", "/api/notifications", token=TOK)
        check("拉通知 200", st == 200 and d.get("ok"), (st, d.get("error")))
        check("带 due 字段", isinstance(d.get("due"), dict), d.get("due"))
        check("due 里有到期数", (d.get("due") or {}).get("due") == 3, d.get("due"))

        study = [x for x in (d.get("items") or []) if x.get("type") == "study"]
        check("通知列表里有 study 类型", len(study) == 1, len(study))

        st2, d2 = call("GET", "/api/notifications", token=TOK)
        study2 = [x for x in (d2.get("items") or []) if x.get("type") == "study"]
        check("再拉一次仍然是 1 条", len(study2) == 1, len(study2))
    cleanup([HTTP_UID])
else:
    check("HTTP 注册成功", False, (st_r, res.get("error")))

st, d = call("GET", "/api/notifications")
check("未登录 401", st == 401, st)

# ============================================================ E. 前端
print("\n--- E. 前端 ---")


def read_page():
    root = HERE
    h = open(os.path.join(root, "forum.html"), encoding="utf-8").read()
    cf = os.path.join(root, "style.css")
    if os.path.isfile(cf):
        h = ("<style>\n" + open(cf, encoding="utf-8").read() + "\n</style>\n") + h
    return h


HTML = read_page()
JS = re.findall(r"<script>(.*?)</script>", HTML, re.S)[0]
check("NOTICE_TYPE 有 study", "study: '学习提醒'" in JS)
check("点通知能跳记忆页", "link === 'memory'" in JS)
check("JS 括号平衡", JS.count("{") == JS.count("}"))

# ============================================================ 收尾
cleanup([UID, UID2])
print("\n[测试数据已清理]")
print()
print(_cl.ok("FAILED: 0") if not FAILS else _cl.err("FAILED: %d" % len(FAILS)))
sys.exit(1 if FAILS else 0)
