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
番茄钟专注回归

重点验证「防作弊」—— 这是这个功能能不能成立的根本。
如果前端能随便报时长，这个功能就只是个刷分按钮。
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
import datetime
import colorlog as _cl
_cl.install()
import colorlog as cl   # noqa: E402

import db              # noqa: E402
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
check("有 focus_sessions 表", "CREATE TABLE IF NOT EXISTS focus_sessions" in DB_SRC)
check("存 startedAt（服务端时间）", "startedAt INTEGER NOT NULL" in DB_SRC)
check("存 day（本地时区）", "day       TEXT NOT NULL" in DB_SRC)
check("有 dailyCap 概念", "FOCUS_DAILY_CAP" in DB_SRC)
check("满 25 分钟才给分", "FOCUS_MIN_MINUTES = 25" in DB_SRC)
check("一次 20 分", "FOCUS_POINTS = 20" in DB_SRC)
for fn in ("focus_start", "focus_finish", "focus_today",
           "focus_week", "focus_has_running"):
    check("有函数 %s" % fn, ("def %s(" % fn) in DB_SRC)

# ============================================================ B. 防作弊（核心）
print("\n--- B. 防作弊 ---")
# 前端不能直接传 minutes
check("finish 接口不收 minutes 参数",
      'body.get("minutes")' not in SERVE)
# 时长计算在 db.py 的 focus_finish 里（服务端侧）
check("服务端自己算时长", "elapsed_ms = now - int(row" in DB_SRC)

# 真实测试
db.init()
U = "u_pomo_selftest"
today = datetime.datetime.now().strftime("%Y-%m-%d")
conn = db._connect()
conn.execute("DELETE FROM focus_sessions WHERE uid=?", (U,))
conn.execute("DELETE FROM balances WHERE uid=?", (U,))
conn.execute("DELETE FROM points_ledger WHERE uid=?", (U,))
conn.commit()


def aged_session(minutes_ago):
    """造一个「minutes_ago 分钟前开始」的番茄（模拟时间流逝）"""
    ok, r = db.focus_start(U)
    sid = r["sessionId"]
    c = db._connect()
    c.execute("UPDATE focus_sessions SET startedAt=? WHERE id=?",
              (int(time.time() * 1000) - minutes_ago * 60 * 1000, sid))
    c.commit()
    return sid


# 不满 25 分钟
sid = aged_session(5)
ok, r = db.focus_finish(U, sid, today)
check("5 分钟 -> 不算完成", r.get("done") is False, r)
check("5 分钟 -> 不给分", r.get("points") == 0, r.get("points"))

# 正好 25 分钟
sid = aged_session(25)
ok, r = db.focus_finish(U, sid, today)
check("25 分钟 -> 算完成", r.get("done") is True, r)
check("25 分钟 -> 给 20 分", r.get("points") == 20, r.get("points"))
check("返回余额", r.get("balance") == 20, r.get("balance"))

# 重复结束
ok, r = db.focus_finish(U, sid, today)
check("重复结束被拒", ok is False, r)

# 每日上限
conn.execute("DELETE FROM focus_sessions WHERE uid=?", (U,))
conn.execute("DELETE FROM balances WHERE uid=?", (U,))
conn.execute("DELETE FROM points_ledger WHERE uid=?", (U,))
conn.commit()
capped_at = None
for i in range(db.FOCUS_DAILY_CAP + 2):
    sid = aged_session(30)
    ok, r = db.focus_finish(U, sid, today)
    if r.get("capped"):
        capped_at = i
        break
check("有每日上限", capped_at is not None, capped_at)
check("上限就是 FOCUS_DAILY_CAP", capped_at == db.FOCUS_DAILY_CAP, capped_at)

# 开新番茄会作废旧记录
conn.execute("DELETE FROM focus_sessions WHERE uid=?", (U,))
conn.commit()
ok, r1 = db.focus_start(U)
ok, r2 = db.focus_start(U)
run = db.focus_has_running(U)
check("开新番茄作废旧记录", run and run["sessionId"] == r2["sessionId"], run)
row = db._connect().execute(
    "SELECT endedAt FROM focus_sessions WHERE id=?", (r1["sessionId"],)).fetchone()
check("旧记录已标记结束", int(row["endedAt"]) > 0, row["endedAt"])

# ============================================================ C. 统计
print("\n--- C. 统计 ---")
conn.execute("DELETE FROM focus_sessions WHERE uid=?", (U,))
conn.commit()
sid = aged_session(26)
db.focus_finish(U, sid, today)
t = db.focus_today(U, today)
check("今日统计有分钟数", t["minutes"] >= 26, t)
check("今日统计有积分", t["points"] == 20, t)
check("今日统计有番茄数", t["sessions"] == 1, t)

week_days = [(datetime.date.today() - datetime.timedelta(days=i)).strftime("%Y-%m-%d")
             for i in range(6, -1, -1)]
w = db.focus_week(U, week_days)
check("本周统计有 7 天", len(w["days"]) == 7, len(w["days"]))
check("本周总分钟正确", w["totalMinutes"] >= 26, w["totalMinutes"])
check("本周今天有数据", w["byDay"].get(today, {}).get("minutes", 0) >= 26, w["byDay"].get(today))

# ============================================================ D. 接口
print("\n--- D. 接口 ---")
S = uuid.uuid4().hex[:6]
NAME = "pt_" + S
st, r = call("POST", "/api/auth/register",
             {"name": NAME, "password": "pw123456",
              "email": NAME + "@e.com", "handle": "pt" + S})
TOK = r.get("token")
check("注册测试账号", bool(TOK), r)

st, r = call("POST", "/api/focus/start", {"target": 25}, TOK)
check("start 接口可用", st == 200 and bool(r.get("sessionId")), st)
SID = r.get("sessionId")
check("start 返回 points 提示", r.get("points") == 20, r.get("points"))

st, r = call("GET", "/api/focus/stats", None, TOK)
check("stats 接口可用", st == 200, st)
check("stats 含 today", "today" in r, list(r.keys())[:6])
check("stats 含 week", "week" in r)
check("stats 含 running", r.get("running") is not None, r.get("running"))
check("stats 含 config", (r.get("config") or {}).get("minutes") == 25, r.get("config"))

st, r = call("POST", "/api/focus/finish", {"sessionId": SID}, TOK)
check("立刻结束不给分", r.get("done") is False and r.get("points") == 0, r)

st, r = call("POST", "/api/focus/start", {}, None)
check("未登录 start -> 401", st == 401, st)
st, r = call("GET", "/api/focus/stats", None, None)
check("未登录 stats -> 401", st == 401, st)
st, r = call("POST", "/api/focus/finish", {"sessionId": "f_fake"}, TOK)
check("伪造 sessionId -> 404", st == 404, st)

# ============================================================ E. 前端
print("\n--- E. 前端 ---")
check("有番茄钟面板", 'id="pomoBox"' in HTML)
# 圆环已经换成植物生长图（种子 -> 嫩芽 -> 植株 -> 结果）。
# 断言跟着改：检查植物容器而不是已经不存在的 pomoRing。
check("有植物生长图", 'id="pomoPlant"' in HTML)
check("植物是 SVG", "pl-stem" in HTML)
check("有倒计时", 'id="pomoTime"' in HTML)
check("有开始按钮", 'id="btnPomoStart"' in HTML)
check("有放弃按钮", 'id="btnPomoStop"' in HTML)
check("本周专注显示", 'id="pfFocusWeek"' in HTML)
check("今日专注显示", 'id="pfFocusToday"' in HTML)
check("7 天柱子容器", 'id="focusWeekBars"' in HTML)
# 进度不再是圆环填充，而是植物长大。
# 检查生长靠 stroke-dashoffset 画出来（比缩放像真植物）。
check("植物用 dashoffset 生长", "stroke-dashoffset" in CSS)
check("有生长阶段", "PLANT_STAGES" in HTML)
check("有运行中样式", ".pomo.running" in CSS)
check("有 pomoTick", "function pomoTick" in JS)
check("有 pomoStart", "async function pomoStart" in JS)
check("有 pomoFinish", "async function pomoFinish" in JS)
check("有 loadFocusStats", "async function loadFocusStats" in JS)
check("倒计时以服务端时间为准",
      "Date.now() - pomo.startedAt" in JS)
check("刷新能恢复计时", "r.running && !pomo.sid" in JS)
check("切走有提醒", "visibilitychange" in JS)
check("放弃前要确认", "确定放弃" in JS)
check("完成有 toast", "积分" in JS)

check("JS 大括号平衡", JS.count("{") == JS.count("}"),
      (JS.count("{"), JS.count("}")))
check("CSS 大括号平衡", CSS.count("{") == CSS.count("}"),
      (CSS.count("{"), CSS.count("}")))

# ============================================================ 清理
conn = db._connect()
for uid in (U,):
    conn.execute("DELETE FROM focus_sessions WHERE uid=?", (uid,))
    conn.execute("DELETE FROM balances WHERE uid=?", (uid,))
    conn.execute("DELETE FROM points_ledger WHERE uid=?", (uid,))
users = acct.load_users()
for uid, u in list(users.items()):
    if u.get("name") == NAME:
        conn.execute("DELETE FROM focus_sessions WHERE uid=?", (uid,))
        conn.execute("DELETE FROM balances WHERE uid=?", (uid,))
        conn.execute("DELETE FROM points_ledger WHERE uid=?", (uid,))
        users.pop(uid)
acct.save_users(users)
conn.commit()

print()
print(cl.ok("FAILED: 0") if not FAILS else cl.err("FAILED: %d" % len(FAILS)))
sys.exit(1 if FAILS else 0)
