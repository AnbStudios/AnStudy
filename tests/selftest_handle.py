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
用户码（@handle）回归

格式参考 Telegram / X：@ + 4-20 位，字母开头，字母数字下划线。
"""
import json
import os
import re
import sys
import urllib.error
import urllib.request
import uuid

# 用脚本自身所在目录，别写死本机路径（别人 clone 到哪都能跑）
import colorlog as _cl
_cl.install()
BASE = os.environ.get("ASS_BASE", "http://127.0.0.1:8921")
FAILS = []

import accounts as acct   # noqa: E402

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


def call(method, path, body=None, token=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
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


S = uuid.uuid4().hex[:8]
creds = []


_mk_seq = [0]


def mkuser(name, handle=None):
    # 手机号必须唯一 —— 同一个号第二次注册会被拒。
    # mkuser 在一次运行里被调用十几次，所以每次递增。
    _mk_seq[0] += 1
    phone = "136%08d" % (_mk_seq[0] + int(S[:4], 16) % 100000)
    body = {"name": name, "password": "pw123456", "phone": phone}
    if handle is not None:
        body["handle"] = handle
    st, r = call("POST", "/api/auth/register", body)
    if r.get("ok"):
        creds.append(name)
    return st, r


# ============================================================ A. 格式校验
print("--- A. 格式校验 ---")
ok, err = acct.check_handle("ab")           # 太短
check("2 位被拒", not ok, err)
ok, err = acct.check_handle("abc")          # 3 位
check("3 位被拒", not ok, err)
ok, err = acct.check_handle("abcd")
check("4 位通过", ok, err)
ok, err = acct.check_handle("a" * 20)
check("20 位通过", ok, err)
ok, err = acct.check_handle("a" * 21)
check("21 位被拒", not ok, err)
ok, err = acct.check_handle("1abcd")
check("数字开头被拒", not ok, err)
ok, err = acct.check_handle("_abcd")
check("下划线开头被拒", not ok, err)
ok, err = acct.check_handle("ab-cd")
check("连字符被拒", not ok, err)
ok, err = acct.check_handle("ab cd")
check("空格被拒", not ok, err)
ok, err = acct.check_handle("ab中文")
check("中文被拒", not ok, err)
ok, err = acct.check_handle("abc_123")
check("数字下划线可用", ok, err)
ok, err = acct.check_handle("@tommy")
check("@前缀自动去掉", ok and acct.normalize_handle("@tommy") == "tommy", err)

# 保留词
for w in ("admin", "root", "system", "ADMIN", "Admin"):
    ok, err = acct.check_handle(w)
    check("保留词 %s 被拒" % w, not ok, err)

# 站长专用码
ok, err = acct.check_handle("anxuep")
check("anxuep 普通用户不能用", not ok, err)
ok, err = acct.check_handle("AnxueP", is_owner=True)
check("anxuep 站长可以用", ok, err)
ok, err = acct.check_handle("AnxueP")
check("AnxueP 非站长被拒", not ok, err)
ok, err = acct.check_handle("admin", is_owner=True)
check("站长也不能用 admin", not ok, err)

# ============================================================ B. 注册
print("\n--- B. 注册与唯一性 ---")
h1 = "tom" + S
st, r = mkuser("u_" + S, h1)
check("带用户码注册成功", r.get("ok"), r)
check("返回的用户码正确", (r.get("user") or {}).get("handle") == h1,
      (r.get("user") or {}).get("handle"))
tok1 = r.get("token")

# 重复
st, r = mkuser("u2_" + S, h1)
check("重复用户码被拒", not r.get("ok"), r)
check("提示说了被占用", "占用" in (r.get("error") or ""), r.get("error"))

# 大小写敏感：大写是另一个码，可以注册
st, r = mkuser("u3_" + S, h1.upper())
check("大写是另一个码，能注册", r.get("ok"), r)
h_upper = (r.get("user") or {}).get("handle")
check("大写码原样保留", h_upper == h1.upper(), h_upper)
if r.get("ok"):
    creds.append("u3_" + S)

# 格式错误
st, r = mkuser("u4_" + S, "123")
check("太短被拒", not r.get("ok"), r)
st, r = mkuser("u5_" + S, "9zzz")
check("数字开头被拒", not r.get("ok"), r)

# 不给用户码：自动生成
st, r = mkuser("zhaoliu" + S)
check("不填也能注册", r.get("ok"), r)
auto = (r.get("user") or {}).get("handle") or ""
check("自动生成了用户码", bool(auto), auto)
check("自动的符合格式", bool(re.match(r"^[A-Za-z][A-Za-z0-9_]{3,19}$", auto)), auto)
tok_auto = r.get("token")

# 中文名自动生成
st, r = mkuser("张三" + S[-4:])
check("中文名注册成功", r.get("ok"), r)
auto_cn = (r.get("user") or {}).get("handle") or ""
check("中文名的用户码合法", bool(re.match(r"^[A-Za-z][A-Za-z0-9_]{3,19}$", auto_cn)), auto_cn)

# ============================================================ C. 查重接口
print("\n--- C. 查重接口 ---")
st, r = call("POST", "/api/auth/checkhandle", {"handle": h1})
check("已占用 -> 不可用", r.get("ok") and r.get("available") is False, r)
st, r = call("POST", "/api/auth/checkhandle", {"handle": "free" + S})
check("没占用 -> 可用", r.get("ok") and r.get("available") is True, r)
st, r = call("POST", "/api/auth/checkhandle", {"handle": "ab"})
check("格式错 -> 不可用", r.get("ok") and r.get("available") is False, r)
st, r = call("POST", "/api/auth/checkhandle", {"handle": ""})
check("空值 -> 不可用", r.get("ok") and r.get("available") is False, r)
# 大小写：大写版本已经被上面注册了，所以不可用；小写原版仍不可用
st, r = call("POST", "/api/auth/checkhandle", {"handle": h1.upper()})
check("大写码已被别人注册", r.get("available") is False, r)
# 造一个只有小写的码，验证大写版本可用（大小写敏感的核心断言）
st, r = mkuser("case_" + S, "lowercase" + S.lower()[:4])
check("小写码注册成功", r.get("ok"), r)
st, r = call("POST", "/api/auth/checkhandle",
             {"handle": ("lowercase" + S.lower()[:4]).upper()})
check("小写被占时大写仍可用", r.get("available") is True, r)

# ============================================================ D. 建议接口
print("\n--- D. 自动建议 ---")
st, r = call("POST", "/api/auth/suggest", {"name": "wangwu" + S})
sug = r.get("handle") or ""
check("建议非空", bool(sug), r)
check("建议合法", bool(re.match(r"^[A-Za-z][A-Za-z0-9_]{3,19}$", sug)), sug)
st, r2 = call("POST", "/api/auth/suggest", {"name": "wangwu" + S})
check("多次建议不重复", (r2.get("handle") or "") != sug, (sug, r2.get("handle")))

# ============================================================ E. 用 @码 登录
print("\n--- E. @码 登录 ---")
st, r = call("POST", "/api/auth/login", {"name": "@" + h1, "password": "pw123456"})
check("用 @码 能登录", r.get("ok"), r)
if r.get("ok"):
    check("登录到同一个人", (r.get("user") or {}).get("handle") == h1, r.get("user"))

# 不加 @ 直接用码登录：应该失败（用户名是 u_xxx）
st, r = call("POST", "/api/auth/login", {"name": h1, "password": "pw123456"})
check("不加 @ 不能登录", not r.get("ok"), r)

# 大小写不对，登不进。
# 坑：h1.swapcase() 不行 —— 那个大写码上面已经被 u3_xxx 注册了，
# 用它会真的登进另一个人的账号，看起来像"bug"，其实是两个不同的码。
# 这里用一个确定没人注册的写法：首字母大写、其余不动后的变体。
mixed = h1[0].upper() + h1[1:]
if mixed == h1:                     # h1 本来就首字母大写的话
    mixed = h1[0].lower() + h1[1:]  # 改成小写
st, r = call("POST", "/api/auth/login", {"name": "@" + mixed, "password": "pw123456"})
check("大小写不对登不进去", not r.get("ok"), r)
st, r = call("POST", "/api/auth/login", {"name": "@" + h1, "password": "pw123456"})
check("大小写正确能登进去", r.get("ok"), r)

# ============================================================ F. 用户码锁定
print("\n--- F. 用户码不可修改 ---")
# 需求：用户码注册后不能改，所以这些接口应该全部拒绝
st, r = call("POST", "/api/me/handle", {"handle": "renamed" + S}, token=tok1)
check("改用户码被拒绝", not r.get("ok"), r)
check("拒绝原因是不能改", "不能修改" in (r.get("error") or ""), r.get("error"))
check("HTTP 状态是 403", st == 403, st)

st, r = call("GET", "/api/auth/me", token=tok1)
check("用户码没被改掉", (r.get("user") or {}).get("handle") == h1,
      (r.get("user") or {}).get("handle"))

st, r = call("POST", "/api/me/handle", {"handle": "x" * 8})
check("未登录也进不去", st == 401, st)

# 走 profile 接口也改不了
st, r = call("POST", "/api/me/profile", {"handle": "hack" + S}, token=tok1)
check("profile 接口改不了用户码", not r.get("ok"), r)

st, r = call("GET", "/api/auth/me", token=tok1)
check("用户码仍然不变", (r.get("user") or {}).get("handle") == h1,
      (r.get("user") or {}).get("handle"))

# 用户码照常唯一占用
st, r = call("POST", "/api/auth/checkhandle", {"handle": h1})
check("原用户码仍被自己占着", r.get("available") is False, r)

# ============================================================ G. 前端
print("\n--- G. 前端 ---")
check("注册页有用户码输入框", 'id="authHandle"' in HTML)
check("有 @ 前缀装饰", 'class="at"' in HTML)
check("有随机按钮", 'id="btnSuggestHandle"' in HTML)
check("有提示元素", 'id="handleHint"' in HTML)
check("有实时查重函数", "checkHandleAsync" in HTML)
check("有随机生成函数", "suggestHandle" in HTML)
check("提交时带 handle", "body = { name, password: pass, handle }" in HTML)
check("顶栏显示@码", "uhandle" in HTML)
check("输入时过滤非法字符", "replace(/[^A-Za-z0-9_]/g, '')" in HTML)
check("有防抖", "clearTimeout(handleTimer)" in HTML)
check("有丢弃过期结果", "mySeq !== handleSeq" in HTML)
check("登录用 @码 的说明", "用户码" in HTML)

fmt = re.search(r"HANDLE_RE = re\.compile\(r\"\^([^\"]+)\$?\"?\)", "" or "")
check("后端正则一致", "A-Za-z][A-Za-z0-9_]{3,19}" in open(
    os.path.join(HERE, 'accounts.py'), encoding="utf-8").read())

# ============================================================ 清理
users = acct.load_users()
for uid, u in list(users.items()):
    if u.get("name") in creds:
        users.pop(uid)
acct.save_users(users)

print()
print("FAILED: %d" % len(FAILS))
sys.exit(1 if FAILS else 0)
