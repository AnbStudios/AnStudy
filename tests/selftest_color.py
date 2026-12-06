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
控制台配色回归

配色规则（用户指定）：
    绿 —— 200 / 2xx、PASS、Success
    黄 —— Warning、404、429、4xx
    红 —— Error、500、Traceback、5xx
    白 —— 普通信息、系统日志、时间戳
"""
import os
import sys

# 用脚本自身所在目录，别写死本机路径（别人 clone 到哪都能跑）
import colorlog as cl  # noqa: E402

FAILS = []
CODES = {cl.GREEN: "绿", cl.YELLOW: "黄", cl.RED: "红", cl.WHITE: "白"}


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (("  " + str(extra)) if not cond else ""))
    if not cond:
        FAILS.append(name)


def got_color(line):
    """返回一行文本会被染成什么颜色名。"""
    return CODES.get(cl.pick_color_for(line), "?")


# ============================================================ A. 绿色
print("--- A. 正常结果 = 绿 ---")
for text in ("200 OK",
             '[http] "GET /api/site HTTP/1.1" 200 -',
             "PASS 注册成功",
             "Success: done",
             "201 Created",
             "FAILED: 0"):
    check("绿 %-42s" % text[:42], got_color(text) == "绿", got_color(text))

# ============================================================ B. 黄色
print("\n--- B. 警告 = 黄 ---")
for text in ("Warning: cache miss",
             '[http] "GET /x HTTP/1.1" 404 -',
             "429 Too Many Requests",
             "403 Forbidden",
             "400 Bad Request",
             "[http] \"POST /api/post HTTP/1.1\" 401 -"):
    check("黄 %-42s" % text[:42], got_color(text) == "黄", got_color(text))

# ============================================================ C. 红色
print("\n--- C. 错误 = 红 ---")
for text in ("Error: boom",
             '[http] "POST /x HTTP/1.1" 500 -',
             "Traceback (most recent call last):",
             "502 Bad Gateway",
             "FAILED: 3",
             "Exception in thread"):
    check("红 %-42s" % text[:42], got_color(text) == "红", got_color(text))

# ============================================================ D. 白色
print("\n--- D. 普通信息 = 白 ---")
for text in ("普通信息",
             "[db] 已连接",
             "2026-11-30T21:00:00 系统启动",
             "Loading config...",
             ""):
    check("白 %-42s" % text[:42], got_color(text) == "白", got_color(text))

# ============================================================ E. 边界
print("\n--- E. 边界 ---")
# 时间戳里的数字不能被当成状态码
check("时间戳里的 200 不算状态码",
      got_color("2026-11-30T21:00:00") == "白", got_color("2026-11-30T21:00:00"))
# HTTP 行末尾的状态码优先（路径里可能夹数字）
check("取行尾状态码",
      got_color('[http] "GET /v2/api HTTP/1.1" 404 -') == "黄",
      got_color('[http] "GET /v2/api HTTP/1.1" 404 -'))
check("500 不会被路径数字干扰",
      got_color('[http] "POST /api/v2/x HTTP/1.1" 500 -') == "红",
      got_color('[http] "POST /api/v2/x HTTP/1.1" 500 -'))
# 关键词优先于状态码
check("同时有 404 和 Error 时取红",
      got_color("Error 404") == "红", got_color("Error 404"))
check("Warning 优先于 200",
      got_color("Warning: retried 200") == "黄", got_color("Warning: retried 200"))

# ============================================================ F. 环境开关
print("\n--- F. 颜色开关 ---")
_old_env = {k: os.environ.get(k) for k in ("NO_COLOR", "FORCE_COLOR")}

os.environ["FORCE_COLOR"] = "1"
os.environ.pop("NO_COLOR", None)
cl._enabled = None
check("FORCE_COLOR 能强制开色", cl._supports_color() is True)

os.environ.pop("FORCE_COLOR", None)
os.environ["NO_COLOR"] = "1"
cl._enabled = None
check("NO_COLOR 能关色", cl._supports_color() is False)

os.environ["FORCE_COLOR"] = "1"
os.environ["NO_COLOR"] = "1"
cl._enabled = None
check("同时设时 FORCE_COLOR 优先", cl._supports_color() is True)

# 还原
for k, v in _old_env.items():
    if v is None:
        os.environ.pop(k, None)
    else:
        os.environ[k] = v
cl._enabled = None

# ============================================================ G. 实际产出
print("\n--- G. 真的带上转义码 ---")
os.environ["FORCE_COLOR"] = "1"
cl._enabled = None
green = cl.ok("测试")
yellow = cl.warn("测试")
red = cl.err("测试")
white = cl.info("测试")
check("ok() 带绿码", green.startswith(cl.GREEN) and green.endswith(cl.RESET),
      repr(green[:8]))
check("warn() 带黄码", yellow.startswith(cl.YELLOW), repr(yellow[:8]))
check("err() 带红码", red.startswith(cl.RED), repr(red[:8]))
check("info() 带白码", white.startswith(cl.WHITE), repr(white[:8]))
check("status_code 200 绿", cl.status_code(200).startswith(cl.GREEN))
check("status_code 404 黄", cl.status_code(404).startswith(cl.YELLOW))
check("status_code 500 红", cl.status_code(500).startswith(cl.RED))

# 关色后应该没有转义码
os.environ.pop("FORCE_COLOR", None)
os.environ["NO_COLOR"] = "1"
cl._enabled = None
check("关色后无转义码", "\033[" not in cl.ok("测试"), repr(cl.ok("测试")))

# 还原环境
os.environ.pop("NO_COLOR", None)
cl._enabled = None

# ============================================================ H. 接入情况
print("\n--- H. 各文件已接入 ---")
SERVE = open(os.path.join(HERE, 'serve.py'), encoding="utf-8").read()
check("serve.py 用了 colorlog", "import colorlog as cl" in SERVE)
check("serve.py 安装了着色", "cl.install()" in SERVE)
check("HTTP 日志按状态码上色", "cl.http_line" in SERVE)

import glob
scripts = [p for p in glob.glob(os.path.join(HERE, 'selftest*.py'))]
not_wired = []
for p in scripts:
    src = open(p, encoding="utf-8").read()
    if "colorlog" not in src:
        not_wired.append(os.path.basename(p))
check("所有 selftest 都接入了着色", not not_wired, not_wired)

LAUNCH = open(os.path.join(HERE, 'launch.py'), encoding="utf-8").read()
check("launch.py 给子进程带 FORCE_COLOR", 'env["FORCE_COLOR"] = "1"' in LAUNCH)

print()
print("FAILED: %d" % len(FAILS))
sys.exit(1 if FAILS else 0)
