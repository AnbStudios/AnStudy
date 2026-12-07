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
后台运行日志回归

覆盖两层：
  1. colorlog 的环形缓冲（收集、分级、增量、上限、清空）
  2. 后台日志接口与前端（权限、级别过滤、UI 元素）

配色规则（用户指定）：绿=200/2xx/PASS，黄=4xx/Warning，红=5xx/Traceback，白=普通信息
"""
import os
import sys
import time
import uuid

# 用脚本自身所在目录，别写死本机路径（别人 clone 到哪都能跑）
import colorlog as _cl
_cl.install()

import colorlog as cl   # noqa: E402

BASE = os.environ.get("ASS_BASE", "http://127.0.0.1:8921")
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
SERVE = open(os.path.join(HERE, 'serve.py'), encoding="utf-8").read()


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (("  " + str(extra)) if not cond else ""))
    if not cond:
        FAILS.append(name)


# ============================================================ A. 缓冲区基本行为
print("--- A. 日志缓冲区 ---")
cl.clear()
base = cl.stats()["lastSeq"]

cl.push('[http] "GET /a HTTP/1.1" 200 -')
cl.push('Warning: 缓存未命中')
cl.push('Error: 数据库连不上')
cl.push('普通系统日志')

items = cl.tail(50)
mine = [x for x in items if x["seq"] > base]
check("收到了 4 条", len(mine) == 4, len(mine))
levels = [x["level"] for x in mine]
check("200 判为 ok", levels[0] == "ok", levels)
check("Warning 判为 warn", levels[1] == "warn", levels)
check("Error 判为 error", levels[2] == "error", levels)
check("普通信息判为 info", levels[3] == "info", levels)

check("每条都有 seq", all(isinstance(x["seq"], int) for x in mine), mine[:1])
check("每条都有时间戳", all(x["at"] > 0 for x in mine), mine[:1])
check("存储的是纯文本（无转义码）",
      all("\033[" not in x["text"] for x in mine), mine[:1])

# 级别过滤
only_warn = cl.tail(100, level="warn")
check("按级别过滤取到 warn",
      all(x["level"] == "warn" for x in only_warn) and len(only_warn) >= 1,
      [x["level"] for x in only_warn])
only_err = cl.tail(100, level="error")
check("按级别过滤取到 error", all(x["level"] == "error" for x in only_err),
      [x["level"] for x in only_err])

# 增量
#
# 注意：check() 里的 print 会被 install() 收进缓冲区，
# 所以不能假设「after_seq 之后只有我们 push 的那一条」。
# 这里只断言：我们推的那条在里面，且更早的都不在。
last = mine[-1]["seq"]
cl.push("又一条普通日志")
inc = cl.tail(100, after_seq=last)
texts = [x["text"] for x in inc]
check("增量包含新推的那条", "又一条普通日志" in texts, texts[:3])
check("增量不含旧数据", all(x["seq"] > last for x in inc), [x["seq"] for x in inc][:5])

# limit
#
# 同样的问题：check() 的 print 会插进缓冲区。
# 这里不打印，只在最后一次性断言，避免自我污染。
cl.clear()
for i in range(30):
    cl.push("测试行 %d" % i)
_n10 = len(cl.tail(limit=10))
_tail3 = [x["text"] for x in cl.tail(limit=3)]
_last_is_29 = any(t.endswith("测试行 29") for t in _tail3)
check("limit 生效", _n10 == 10, _n10)
check("limit 取的是最新的", _last_is_29, _tail3)

# 空行不入库
cl.clear()
before = cl.stats()["total"]
cl.push("")
cl.push("   ")
cl.push("\n")
check("空白行不记录", cl.stats()["total"] == before, cl.stats()["total"])

# 上限
cl.clear()
for i in range(cl.LOG_MAX + 120):
    cl.push("填充 %d" % i)
_total = cl.stats()["total"]
_newest = cl.tail(limit=1)[0]["text"]
check("环形缓冲不超上限", _total <= cl.LOG_MAX, _total)
check("保留的是最新的", _newest.endswith(str(cl.LOG_MAX + 119)), _newest)

# 清空
cl.clear()
check("清空后为空", cl.stats()["total"] == 0, cl.stats())

# ============================================================ B. 后端接口
print("\n--- B. 后端接口 ---")


def call(method, path, body=None, token=None, admin=None):
    import json as _j
    import urllib.error
    import urllib.request
    data = _j.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    if admin:
        req.add_header("X-Admin-Token", admin)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, _j.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            return e.code, _j.loads(e.read().decode("utf-8"))
        except Exception:
            return e.code, {}
    except Exception as e:
        return 0, {"error": str(e)}


S = uuid.uuid4().hex[:6]
NAME = "lgt_" + S
st, r = call("POST", "/api/auth/register",
             {"name": NAME, "password": "pw123456",
              "email": NAME + "@e.com", "handle": "lg" + S})
TOK = r.get("token")
check("注册普通测试账号", bool(TOK), r)

st, r = call("GET", "/api/admin/logs")
check("未登录读日志被拒", st == 401, st)
st, r = call("GET", "/api/admin/logs", token=TOK)
check("普通用户读日志被拒", st == 401, st)

st, r = call("POST", "/api/admin/logs/clear", {}, token=TOK)
check("普通用户清空日志被拒", st == 401, st)

# ============================================================ C. 前端
print("\n--- C. 前端 ---")
check("后台有运行日志标签", 'data-tab="logs"' in HTML)
check("有日志面板", 'id="panel-logs"' in HTML)
for eid in ("lgTotal", "lgOk", "lgWarn", "lgErr", "lgLevels",
            "lgAuto", "btnLogRefresh", "btnLogClear", "logBox", "logFoot"):
    check("有 %s" % eid, 'id="%s"' % eid in HTML)
for fn in ("adminLogs", "paintLogs", "paintLogStats", "startLogTimer",
           "stopLogTimer", "clearLogs", "logTime"):
    check("有 %s 函数" % fn, "function " + fn in HTML)

check("adminTab 认得 logs", "'logs'" in HTML.split("function adminTab")[1][:400])
check("打开日志标签会拉数据",
      "if (tab === 'logs')" in HTML and "adminLogs(true)" in HTML)
check("离开日志标签停掉轮询", "if (tab !== 'logs') stopLogTimer();" in HTML)

# 级别配色与终端规则一致
check("正常行绿色", ".log-line.ok .x" in HTML)
check("警告行黄色", ".log-line.warn .x" in HTML)
check("错误行红色", ".log-line.error .x" in HTML)
check("普通行白色", ".log-line.info .x" in HTML)
check("左侧有色条", "box-shadow: inset 3px 0 0" in HTML)
check("深色模式单独调色", "body.ui-dark .log-line.ok .x" in HTML)
check("手机端有适配", 'body[data-layout="phone"] .log-box' in HTML)

# 后端
check("serve.py 有日志接口", '"/api/admin/logs"' in SERVE)
check("serve.py 有清空接口", '"/api/admin/logs/clear"' in SERVE)
check("接口需要后台鉴权", "_require_admin" in SERVE.split('"/api/admin/logs"')[1][:300])
check("有级别参数校验", 'level not in ("all", "ok", "warn", "error", "info")' in SERVE)
check("有增量参数 after", 'q.get("after")' in SERVE)
check("limit 有上限", "min(limit, 800)" in SERVE)

# install() 必须总是收集（控制台无颜色时也要收）
check("install 不依赖是否上色", "use_color = _supports_color()" in
      open(os.path.join(HERE, 'colorlog.py'), encoding="utf-8").read())

# ============================================================ 清理
users = __import__("accounts").load_users()
for uid, u in list(users.items()):
    if u.get("name") == NAME:
        users.pop(uid)
__import__("accounts").save_users(users)

print()
print("FAILED: %d" % len(FAILS))
sys.exit(1 if FAILS else 0)
