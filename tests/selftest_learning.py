# -*- coding: utf-8 -*-
r"""
学习仪表盘回归

测三件事：
  1. 掌握度分档的边界（interval 0 / 1 / 20 / 21 / 100 落在哪一档）
  2. 趋势按天补 0（没有记录的日子也要返回）
  3. 弱点榜的门槛（复习 1 次的卡不参与排序）

这三条都是容易被后续改动悄悄改坏的地方：
  - 阈值改错一个数，整个仪表盘的分档就错了
  - 趋势漏补 0，折线会错位
  - 弱点榜不设门槛，刚加的新卡会霸榜
"""
import io
import json
import os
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
import testenv as te      # noqa: E402

BASE = os.environ.get("ASS_BASE", "http://127.0.0.1:8921")
FAILS = []
TAG = uuid.uuid4().hex[:8]
UID = "u_dash_" + TAG
NAME = "dsh_" + TAG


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


def cleanup():
    c = db._connect()
    c.execute("DELETE FROM word_cards WHERE uid=?", (UID,))
    c.execute("DELETE FROM text_cards WHERE uid=?", (UID,))
    c.execute("DELETE FROM flashcards WHERE uid=?", (UID,))
    c.execute("DELETE FROM review_logs WHERE uid=?", (UID,))
    with acct._lock:
        users = acct.load_users()
        users.pop(UID, None)
        acct.save_users(users)


db.init()
cleanup()
conn = db._connect()
now = int(time.time() * 1000)

# ============================================================ A. 分档边界
print("--- A. 掌握度分档 ---")

cases = [(0, "new"), (1, "learning"), (20, "learning"),
         (21, "mastered"), (100, "mastered")]
for iv, want in cases:
    cid = "dash_%s_%d" % (TAG, iv)
    conn.execute(
        "INSERT INTO word_cards (id,uid,word,phonetic,pos,meaning,example,book,"
        "next_review_at,interval,ease_factor,reps,lapses,createdAt,lastReviewedAt)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (cid, UID, "w%d" % iv, "", "", "m", "", "测试词书", now, iv, 2.5, 1, 0, now, now))

lv = db.learning_levels(UID)
check("interval=0 归待学", lv["word"]["new"] == 1, lv["word"])
check("interval=1 归学习中", lv["word"]["learning"] == 2, lv["word"])
check("interval=21 归已掌握", lv["word"]["mastered"] == 2, lv["word"])
check("总数 5", lv["word"]["total"] == 5, lv["word"])
check("all 汇总一致",
      lv["all"]["total"] == 5 and lv["all"]["mastered"] == 2, lv["all"])

# ============================================================ B. 趋势补 0
print("\n--- B. 趋势补 0 ---")

today_ms = int(time.time() * 1000)
conn.execute(
    "INSERT INTO review_logs (id,uid,kind,cardId,quality,correct,interval,createdAt)"
    " VALUES (?,?,?,?,?,?,?,?)",
    ("dash_r_" + TAG, UID, "word", "dash_%s_21" % TAG, 4, 1, 21, today_ms))

tr = db.learning_trend(UID, 7)
check("返回 7 天", len(tr) == 7, len(tr))
check("日期连续递增",
      all(tr[i]["date"] < tr[i + 1]["date"] for i in range(len(tr) - 1)))
check("今天有记录", tr[-1]["count"] == 1, tr[-1])
check("没记录的日子补 0", tr[0]["count"] == 0, tr[0])
check("正确数也带出来", tr[-1]["correct"] == 1, tr[-1])

tr0 = db.learning_trend(UID, 1)
check("days=1 只返回今天", len(tr0) == 1 and tr0[0]["date"] == tr[-1]["date"], tr0)

# ============================================================ C. 弱点门槛
print("\n--- C. 弱点榜门槛 ---")

# 一张卡复习 1 次且错，另一张复习 3 次错 2 次
for i, (cid, corrects) in enumerate([
        ("bad1", [0]), ("bad2", [0, 1, 0])]):
    cid_full = "dash_%s_%s" % (TAG, cid)
    conn.execute(
        "INSERT INTO word_cards (id,uid,word,phonetic,pos,meaning,example,book,"
        "next_review_at,interval,ease_factor,reps,lapses,createdAt,lastReviewedAt)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (cid_full, UID, cid, "", "", "m", "", "测试词书", now, 1, 2.5, 1, 0, now, now))
    for k, ok in enumerate(corrects):
        conn.execute(
            "INSERT INTO review_logs (id,uid,kind,cardId,quality,correct,interval,createdAt)"
            " VALUES (?,?,?,?,?,?,?,?)",
            ("dash_w_%s_%s_%d" % (TAG, cid, k), UID, "word", cid_full,
             4 if ok else 2, ok, 1, today_ms + k))

wk = db.learning_weak(UID)
labels = [w["label"] for w in wk]
check("复习 1 次的卡不进弱点榜", "bad1" not in labels, labels)
check("复习 3 次的卡进榜", "bad2" in labels, labels)
if "bad2" in labels:
    row = [w for w in wk if w["label"] == "bad2"][0]
    check("错误率算对（1/3≈33.3%）", abs(row["rate"] - 33.3) < 0.2, row)
    check("复习次数正确", row["reviews"] == 3, row)
    check("正确数正确", row["correct"] == 1, row)

# ============================================================ D. 学科拆解
print("\n--- D. 学科拆解 ---")

subj = db.learning_subjects(UID)
names = [x["name"] for x in subj]
check("单词按词书归类", any("测试词书" in n for n in names), names)
for x in subj:
    expect = (round(x["mastered"] * 100.0 / x["total"], 1) if x["total"] else 0)
    check("百分比算对 · " + x["name"], abs(x["pct"] - expect) < 0.01, (x["pct"], expect))

# ============================================================ E. 接口
print("\n--- E. HTTP 接口 ---")

# token 存在服务进程内存里（accounts._tokens 是个 dict），
# 测试进程自己签发的 token 服务端不认。
# 所以必须走 HTTP 注册，拿服务端签发的那一个。
st_r, res = call("POST", "/api/auth/register",
                 {"name": NAME, "password": "pw123456",
                  "email": NAME + "@e.com"})
if st_r == 200 and res.get("ok"):
    TOK = res["token"]
    REAL_UID = (res.get("user") or {}).get("id") or UID
    conn.execute("UPDATE word_cards SET uid=? WHERE uid=?", (REAL_UID, UID))
    conn.execute("UPDATE review_logs SET uid=? WHERE uid=?", (REAL_UID, UID))
    UID = REAL_UID

    st, d = call("GET", "/api/learning", token=TOK)
    check("接口 200", st == 200 and d.get("ok"), (st, d.get("error")))
    if d.get("ok"):
        for k in ("levels", "trend", "weak", "streak", "subjects", "overview"):
            check("返回字段 " + k, k in d, list(d.keys()))

    st, d = call("GET", "/api/learning?days=7", token=TOK)
    check("days=7 生效", len(d.get("trend") or []) == 7, len(d.get("trend") or []))

    st, d = call("GET", "/api/learning?days=9999", token=TOK)
    check("days 上限夹到 180", len(d.get("trend") or []) == 180, len(d.get("trend") or []))

    st, d = call("GET", "/api/learning?days=abc", token=TOK)
    check("非法 days 不崩", st == 200 and d.get("ok"), (st, d.get("error")))

    # 不是自己 uid 的数据不该混进来
    d1 = db.learning_dashboard(UID)
    check("仪表盘只算自己的卡",
          d1["levels"]["all"]["total"] == 7, d1["levels"]["all"])
else:
    te.skip("HTTP 接口测试", "注册失败：" + str(res.get("error"))[:40])

st, d = call("GET", "/api/learning")
check("未登录 401", st == 401, st)

# ============================================================ F. 前端
print("\n--- F. 前端 ---")


def read_page():
    root = HERE
    h = open(os.path.join(root, "forum.html"), encoding="utf-8").read()
    cf = os.path.join(root, "style.css")
    if os.path.isfile(cf):
        h = ("<style>\n" + open(cf, encoding="utf-8").read() + "\n</style>\n") + h
    return h


HTML = read_page()
CSS = HTML[HTML.find("<style>"):HTML.find("</style>")]
JS = __import__("re").findall(r"<script>(.*?)</script>", HTML, __import__("re").S)[0]

check("有 view-learning", 'id="view-learning"' in HTML)
check("show 列表含 learning", "'learning'" in HTML.split("].forEach")[0][-200:])
check("有 openLearning", "function openLearning(" in JS)
check("有 drawTrend", "function drawTrend(" in JS)
check("有 canvas", 'id="learnChart"' in HTML)
check("有趋势折线样式", "#learnChart" in CSS)
check("有掌握度条样式", ".learn-bar" in CSS)
check("有弱点样式", ".learn-weak-row" in CSS)
check("入口按钮已绑定", "on('btnOpenLearning'" in JS)
check("范围切换已绑定", "on('learnRange'" in JS)
check("JS 括号平衡", JS.count("{") == JS.count("}"))
check("CSS 括号平衡", CSS.count("{") == CSS.count("}"))

# ============================================================ 收尾
cleanup()
print("\n[测试数据已清理]")
print()
print(_cl.ok("FAILED: 0") if not FAILS else _cl.err("FAILED: %d" % len(FAILS)))
sys.exit(1 if FAILS else 0)
