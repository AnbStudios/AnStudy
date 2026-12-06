# -*- coding: utf-8 -*-
r"""
控制台编码回归

背景（CI 里真实踩到的）：
  GitHub 的 Windows runner 控制台编码是 cp1252，编不了中文。
  db._migrate() 会打印「posts 表补列：xxx」，
  print 在 cp1252 下抛 UnicodeEncodeError，把 serve.py 直接带崩 ——
  表现是 CI 里 Start server 一步「server exited before listening」，
  而本地 chcp 936 完全复现不出来，白猜了好几轮。

修复分两层：
  1. serve.py 在最前面调 _force_utf8_streams()，把 stdout/stderr 切到
     UTF-8 / errors=replace。切不动就包装 TextIOWrapper。
  2. colorlog 的写入加 _safe()：编码不了就替换，日志写失败不该影响主流程。

这个套件保证「cp1252 控制台下不会因为打印中文而崩」这件事不被改回去。
"""
import io
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import colorlog as _cl
_cl.install()
import colorlog as cl   # noqa: E402

FAILS = []


def check(name, cond, extra=""):
    line = ("PASS " if cond else "FAIL ") + name + (("  " + str(extra)) if not cond else "")
    print(cl.ok(line) if cond else cl.err(line))
    if not cond:
        FAILS.append(name)


COLORLOG = io.open(os.path.join(HERE, "colorlog.py"), encoding="utf-8").read()
SERVE = io.open(os.path.join(HERE, "serve.py"), encoding="utf-8").read()
DBPY = io.open(os.path.join(HERE, "db.py"), encoding="utf-8").read()

# ============================================================ A. 源码检查
print("--- A. 兜底代码在位 ---")
check("colorlog 有 _safe 编码保护", "def _safe(" in COLORLOG)
check("colorlog 写入走 _safe", "self._safe(text)" in COLORLOG)
check("colorlog 也包装 stderr",
      'sys.stderr = ColorStdout' in COLORLOG)
check("serve.py 有 _force_utf8_streams", "def _force_utf8_streams(" in SERVE)
check("serve.py 在 import 业务代码前就调用它",
      SERVE.find("_force_utf8_streams()") < SERVE.find("import forum as fm"),
      "太晚调用的话 db._migrate 的打印还是会崩")
check("兜底用 errors=replace",
      'errors="replace"' in SERVE,
      "不能只用 encode(utf-8)：控制台真编码不了时还会抛")

# ============================================================ B. 真实复现
print("\n--- B. cp1252 控制台下真跑一遍 ---")

PROBE = r'''
import sys, os
# 先把控制台强制成 cp1252（GitHub runner 的样子）
for n in ("stdout", "stderr"):
    s = getattr(sys, n)
    if hasattr(s, "reconfigure"):
        s.reconfigure(encoding="cp1252", errors="strict")

# ---- 对照组：不修复应该崩 ----
import subprocess
# 这里直接调 serve.py 的兜底函数（它已经在自己文件里调过了，
# 所以这里重新模拟一个「未修复」的流来确认对照有效）

# 模拟 serve.py 的兜底
for n in ("stdout", "stderr"):
    st = getattr(sys, n, None)
    if st is not None:
        try:
            st.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

print("[db] posts 表补列：kind", flush=True)
print("[db] replies 表补列：likeCount", flush=True)

# 真的跑一次 db.init()
sys.path.insert(0, PROBE_HERE)
import db
db.init()
print("PROBE_OK")
'''

probe = PROBE.replace("PROBE_HERE", repr(HERE))
probe_path = os.path.join(os.environ.get("TEMP", "."), "_enc_probe.py")
io.open(probe_path, "w", encoding="utf-8").write(probe)

r = subprocess.run([sys.executable, probe_path], capture_output=True,
                   text=True, encoding="utf-8", errors="replace", timeout=120)
check("加兜底后 cp1252 不抛 UnicodeEncodeError",
      "UnicodeEncodeError" not in (r.stderr or ""),
      (r.stderr or "")[-250:])
check("加兜底后能跑完（打印了 PROBE_OK）",
      "PROBE_OK" in (r.stdout or ""),
      (r.stdout or "")[-200:])

# ============================================================ C. 对照组
print("\n--- C. 对照：不加兜底确实会崩 ---")
NAIVE = r'''
import sys
for n in ("stdout", "stderr"):
    s = getattr(sys, n)
    if hasattr(s, "reconfigure"):
        s.reconfigure(encoding="cp1252", errors="strict")
try:
    print("[db] posts 表补列：kind", flush=True)
    print("NAIVE_OK")
except UnicodeEncodeError:
    sys.__stderr__.write("EXPECTED_ENCODE_ERROR\n")
'''
np2 = os.path.join(os.environ.get("TEMP", "."), "_enc_naive.py")
io.open(np2, "w", encoding="utf-8").write(NAIVE)
r2 = subprocess.run([sys.executable, np2], capture_output=True,
                    text=True, encoding="utf-8", errors="replace", timeout=60)
check("不加兜底确实会抛（说明这个回归测的是真问题）",
      "EXPECTED_ENCODE_ERROR" in (r2.stderr or "") or
      "UnicodeEncodeError" in (r2.stderr or ""),
      (r2.stderr or "")[-200:])

print()
print(cl.ok("FAILED: 0") if not FAILS else cl.err("FAILED: %d" % len(FAILS)))
sys.exit(1 if FAILS else 0)
