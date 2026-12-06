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
"""用户名违禁词回归：带「玩」等游戏娱乐字的名字不能注册，其他正常"""
import json
import os
import sys
import urllib.error
import urllib.request
import uuid

import colorlog as _cl
_cl.install()
BASE = os.environ.get("ASS_BASE", "http://127.0.0.1:8921")
FAILS = []

import accounts as acct   # noqa: E402


def call(method, path, body=None, token=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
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


# ============================================================ 单元：判定函数
print("--- 单元测试 ---")
BLOCK = ["玩玩", "玩家小王", "打游戏", "好好玩耍", "GameMaster", "playboy",
         "game_lord", "LOLKing", "摸鱼达人", "PUBG", "dota王", "娱乐至上"]
ALLOW = ["AnxueP", "小明", "学习的小王", "数学爱好者", "考研党", "AnxuePiPad",
         "student2026", "闲鱼", "清北冲刺", "读书人"]

for n in BLOCK:
    ok, hit = acct.check_username(n)
    check("拒绝 [%s]" % n, ok is False, hit)

for n in ALLOW:
    ok, hit = acct.check_username(n)
    check("放行 [%s]" % n, ok is True, hit)

# ============================================================ HTTP：真实注册
print("\n--- 接口测试 ---")
suffix = uuid.uuid4().hex[:6]

# 带「玩」的名字注册失败
st, r = call("POST", "/api/auth/register",
             {"name": "玩游戏的" + suffix, "password": "pw123456", "email": "w" + suffix + "@e.com"})
check("注册被拒（含「玩」）", st == 400 and not r.get("ok"), (st, r))
check("错误信息说明了原因", "游戏娱乐" in (r.get("error") or ""), r.get("error"))

# 英文游戏词也拒
st, r = call("POST", "/api/auth/register",
             {"name": "game" + suffix, "password": "pw123456", "email": "g" + suffix + "@e.com"})
check("注册被拒（含 game）", st == 400, (st, r))

# 正常名字能注册
good = "学习" + suffix
st, r = call("POST", "/api/auth/register",
             {"name": good, "password": "pw123456", "email": "ok" + suffix + "@e.com"})
check("正常用户名可注册", st == 200 and r.get("ok"), (st, r))
tok = r.get("token")

# 被拒的名字不应该留在库里
users = acct.load_users()
names = [v.get("name") for v in users.values()]
check("违规名字没入库", not any("玩" in n for n in names), names)
check("正常名字已入库", good in names, names)

# 登录照旧
st, r = call("POST", "/api/auth/login", {"name": good, "password": "pw123456"})
check("新账号可登录", st == 200 and r.get("ok"), (st, r))

# 清理这个测试账号
if tok:
    import db
    db.init()
    with acct._lock:
        u = acct.load_users()
        for k, v in list(u.items()):
            if v.get("name") == good:
                u.pop(k)
        acct.save_users(u)

print()
print("FAILED: %d" % len(FAILS))
sys.exit(1 if FAILS else 0)
