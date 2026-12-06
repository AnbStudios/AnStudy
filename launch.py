# -*- coding: utf-8 -*-
r"""
一键启动 AnStudy（端口固定 8921）

界面文字一律用 ASCII：中文在 cmd 批处理里容易变乱码，或者让 echo 的引号
被当成命令（之前踩过），所以这里只输出英文，中文说明在 README.md。

不会自动打开浏览器 —— 只在窗口里打印地址，要访问自己点/复制。
配合 frp 使用时直接走外网地址。
"""
import os
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
PORT = 8921
HOME = "forum.html"
HOST = "127.0.0.1"
URL = "http://%s:%d/%s" % (HOST, PORT, HOME)

# 彩色控制台输出
# 用 HERE 而不是写死的绝对路径 —— 否则别人把项目 clone 到别的位置就跑不起来
sys.path.insert(0, HERE)
import colorlog as _cl  # noqa: E402
_cl.install()


# 候选解释器：先看环境变量，再退回系统 PATH。
#
# 不再硬编码本机路径 —— 那会把用户名和目录结构带进公开仓库，
# 而且别人 clone 下来也找不到那个路径。
CANDIDATES = []

# DSH 自带的 Python（如果这个仓库正好跑在 DSH 环境里）
_env_py = os.environ.get("DSH_PYTHON") or ""
if _env_py and os.path.isfile(_env_py):
    CANDIDATES.append(_env_py)

# 仓库自己的虚拟环境
_venv = os.path.join(HERE, ".venv", "Scripts", "python.exe")
if os.path.isfile(_venv):
    CANDIDATES.append(_venv)

CANDIDATES += ["python.exe", "py.exe"]


def find_python():
    from shutil import which
    for c in CANDIDATES:
        if os.path.isabs(c):
            if os.path.isfile(c):
                return c
        else:
            w = which(c)
            if w:
                return w
    return None


def port_busy():
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(0.4)
    try:
        return s.connect_ex((HOST, PORT)) == 0
    finally:
        s.close()


def is_ours():
    """8921 上响应的确实是 AnStudy"""
    try:
        with urllib.request.urlopen("http://%s:%d/api/site" % (HOST, PORT), timeout=2) as r:
            return b'"ok": true' in r.read()
    except Exception:
        return False


def main():
    if port_busy():
        if is_ours():
            print()
            print("  AnStudy is already running.")
            print("  " + URL)
            print()
            time.sleep(1.0)
            return 0
        print()
        print("  [ERROR] Port %d is used by another program." % PORT)
        print("          frp points to this port, so it cannot be changed.")
        print("          Check who holds it:  netstat -ano | findstr :%d" % PORT)
        print()
        return 1

    py = find_python()
    if not py:
        print()
        print("  [ERROR] Python not found.")
        print()
        return 1

    print()
    print("  Starting AnStudy on port %d ..." % PORT)
    print("  Local : " + URL)
    print("  Keep this window open; type  stop  + Enter to quit.")
    print()

    # 带上 FORCE_COLOR：本机环境默认设了 NO_COLOR=1，
    # 不覆盖的话子进程日志会没颜色。
    env = dict(os.environ)
    env["FORCE_COLOR"] = "1"
    env.pop("NO_COLOR", None)
    try:
        return subprocess.call([py, os.path.join(HERE, "serve.py")], cwd=HERE, env=env)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
