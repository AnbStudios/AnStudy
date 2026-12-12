# -*- coding: utf-8 -*-
r"""
两步验证（TOTP）回归

测什么、为什么测这些
--------------------
2FA 出错的方式和别的功能不一样 —— 出错可能把人锁在门外，
或者让第二因子形同虚设。所以重点全在边界：

1. **RFC 6238 官方向量**
   算法写错的话，用户 App 里出来的码永远对不上，
   而且现象是「输入正确验证码被拒」，很难排查。
   用 RFC 附录 B 的 6 组数据直接比对。

2. **前导零**
   HOTP 算出来是整数，000123 会变成 "123"。
   不补零时数值对、格式错，客户端输 6 位就永远验不过。
   这是实际踩过的坑。

3. **重放**
   同一个 30 秒窗口里抓到码的人，如果能在窗口内重放，
   2FA 就白做了。所以「上次成功的时间步」必须挡住。

4. **时间窗容错**
   手机时钟慢 20 秒是常态，只认当前窗口会让一部分人永远登不上。
   前后各一格，共 3 格。

5. **封存往返**
   密钥加密存盘。少加密几个字节，解出来的密钥就是残的，
   表现同样是「码永远不对」。这个 bug 也踩过。

6. **规则本身**
   邮箱注册必须 2FA、手机号注册必须跳过 —— 这是需求原话，
   要能在代码里被断言出来，而不是靠人工记得。

7. **半令牌隔离**
   半令牌代表「密码已验证」，它不能当正式 token 用，
   否则 2FA 就成了摆设。
"""
import io
import os
import sys
import time
import json
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "tools"))

import colorlog as _cl
_cl.install()
import totp                # noqa: E402
import accounts as acct    # noqa: E402

BASE = os.environ.get("ASS_BASE", "http://127.0.0.1:8921")
FAILS = []
TAG = "t_2fa_%d" % (int(time.time()) % 100000)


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
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode())
        except Exception:
            return e.code, {}
    except Exception as e:
        return 0, {"error": str(e)}


# ============================================================ A. RFC 向量
print("--- A. RFC 6238 算法向量 ---")

import base64
RFC_KEY = base64.b32encode(b"12345678901234567890").decode().rstrip("=")
VECTORS = [
    (59, "94287082"),
    (1111111109, "07081804"),
    (1111111111, "14050471"),
    (1234567890, "89005924"),
    (2000000000, "69279037"),
    (20000000000, "65353130"),
]
for ts, want8 in VECTORS:
    want6 = want8[-6:]
    got = totp.code_at(RFC_KEY, ts)
    check("T=%d 输出 %s" % (ts, want6), got == want6, got)

check("码恒为 6 位", all(len(str(totp.code_at(RFC_KEY, t))) == totp.DIGITS
                     for t, _ in VECTORS), "长度不对")
check("前导零被保留", totp.code_at(RFC_KEY, 1234567890) == "005924",
      totp.code_at(RFC_KEY, 1234567890))

# ============================================================ B. 时间窗
print("\n--- B. 时间窗与重放 ---")

sec = totp.new_secret()
now = time.time()
cur_step = int(now) // totp.STEP

c_now = totp.code_at(sec, cur_step * totp.STEP)
ok, step = totp.verify(sec, c_now, now=now)
check("当前窗口的码通过", ok, (ok, c_now))
check("返回命中的时间步", step == cur_step, (step, cur_step))

# 用同一个码再验一次，带上 lastStep
ok2, _ = totp.verify(sec, c_now, last_step=step, now=now)
check("同码重放被拒", not ok2, "重放没挡住")

# 前一个窗口的码
c_prev = totp.code_at(sec, (cur_step - 1) * totp.STEP)
ok3, _ = totp.verify(sec, c_prev, now=now)
check("上一格（时钟慢）可接受", ok3, c_prev)

# 前两个窗口应该拒绝
c_old = totp.code_at(sec, (cur_step - 2) * totp.STEP)
ok4, _ = totp.verify(sec, c_old, now=now)
check("两格之前被拒", not ok4, c_old)

# 格式不对的输入
check("空码被拒", not totp.verify(sec, "")[0])
check("5 位被拒", not totp.verify(sec, "12345")[0])
check("7 位被拒", not totp.verify(sec, "1234567")[0])
check("含字母被拒", not totp.verify(sec, "12345a")[0])
check("空密钥被拒", not totp.verify("", c_now)[0])
check("码里的空格被容忍", totp.verify(sec, c_now[:3] + " " + c_now[3:], now=now)[0])

# ============================================================ C. 封存
print("\n--- C. 密钥封存 ---")

for i in range(5):
    s1 = totp.new_secret()
    sealed = totp.seal(s1)
    back = totp.unseal(sealed)
    if back != s1:
        check("第 %d 次封存往返一致" % (i + 1), False, (s1, back))
        break
else:
    check("5 次封存往返全部一致", True)

s1 = totp.new_secret()
check("封存后带前缀", totp.seal(s1).startswith("v1:"), totp.seal(s1)[:10])
check("两次封存结果不同（有随机 nonce）",
      totp.seal(s1) != totp.seal(s1), "nonce 固定了")
check("空密钥封存为空串", totp.seal("") == "", totp.seal(""))
check("空串解封为空串", totp.unseal("") == "", totp.unseal(""))
check("坏数据解封为空串", totp.unseal("garbage") == "", totp.unseal("garbage"))
check("截断数据解封为空串", totp.unseal("v1:abc") == "", totp.unseal("v1:abc"))

# ============================================================ D. 恢复码
print("\n--- D. 恢复码 ---")

codes = totp.new_recovery_codes(10)
check("生成 10 个", len(codes) == 10, len(codes))
check("格式 XXXX-XXXX", all(len(c) == 9 and c[4] == "-" for c in codes), codes[:2])
check("全部不同", len(set(codes)) == 10, len(set(codes)))
check("不含易混字符 0O1IL",
      not any(ch in "0O1IL" for c in codes for ch in c.replace("-", "")),
      [c for c in codes if any(ch in "0O1IL" for ch in c)])

h1 = totp.hash_recovery(codes[0])
h2 = totp.hash_recovery(codes[0].replace("-", "").lower())
check("哈希与格式无关", h1 == h2, (h1[:12], h2[:12]))
check("不同码哈希不同", totp.hash_recovery(codes[0]) != totp.hash_recovery(codes[1]))

# ============================================================ E. 规则
print("\n--- E. 渠道规则 ---")

check("邮箱用户必须 2FA", totp.needs_2fa({"email": "a@b.c", "phone": ""}), )
check("手机用户不需要 2FA", not totp.needs_2fa({"email": "", "phone": "13900000000"}))
check("两者都有算手机号", not totp.needs_2fa({"email": "a@b.c", "phone": "13900000000"}))
check("都没有不需要", not totp.needs_2fa({"email": "", "phone": ""}))
check("空用户对象不需要", not totp.needs_2fa({}))

check("未绑定不算 enabled", not totp.is_enabled({"email": "a@b.c"}))
check("有 sealed 才算 enabled",
      totp.is_enabled({"email": "a@b.c", "totp": {"sealed": "v1:x:y"}}))
check("邮箱未绑 = 强制", totp.mandatory({"email": "a@b.c"}))
check("邮箱已绑 = 不强制",
      not totp.mandatory({"email": "a@b.c", "totp": {"sealed": "v1:x:y"}}))
check("手机号不强制", not totp.mandatory({"phone": "13977777777"}))

check("渠道识别 email", totp.channel_of({"email": "a@b.c"}) == "email")
check("渠道识别 phone", totp.channel_of({"phone": "13977777777"}) == "phone")
check("渠道识别 unknown", totp.channel_of({}) == "unknown")

# ============================================================ F. 端到端
print("\n--- F. 端到端（HTTP）---")


def cleanup(names):
    for uid, u in list(acct.load_users().items()):
        if u.get("name") in names:
            acct.delete_user(uid)


cleanup([TAG + "_e", TAG + "_p"])
acct._save_email_codes({})

# F1 邮箱注册：必须带验证码
st, d = call("POST", "/api/auth/register",
             {"name": TAG + "_e", "password": "pw123456",
              "email": TAG + "@test.local"})
check("邮箱注册缺验证码被拒", st == 400 and not d.get("ok"), (st, d.get("error")))

# F2 发码
st, d = call("POST", "/api/auth/emailcode", {"email": TAG + "@test.local"})
check("发验证码 200", st == 200 and d.get("ok"), (st, d.get("error")))
ecode = d.get("devCode")
if not ecode:
    rec = acct._load_email_codes().get((TAG + "@test.local").lower()) or {}
    ecode = rec.get("code")
check("拿到验证码", bool(ecode), ecode)

# F3 错误验证码被拒
st, d = call("POST", "/api/auth/register",
             {"name": TAG + "_e", "password": "pw123456",
              "email": TAG + "@test.local", "emailCode": "000000"})
check("错误验证码被拒", st == 400 and not d.get("ok"), (st, d.get("error")))

# F4 正确验证码注册
st, d = call("POST", "/api/auth/register",
             {"name": TAG + "_e", "password": "pw123456",
              "email": TAG + "@test.local", "emailCode": ecode})
check("带码注册成功", st == 200 and d.get("ok"), (st, d.get("error")))
check("返回 mustEnroll2FA", d.get("mustEnroll2FA") is True, d.get("mustEnroll2FA"))

# F5 登录要 2FA
st, d = call("POST", "/api/auth/login",
             {"name": TAG + "_e", "password": "pw123456"})
check("邮箱登录返回 need2fa", st == 200 and d.get("need2fa") is True,
      (st, d.get("need2fa")))
check("带 mustEnroll", d.get("mustEnroll") is True, d.get("mustEnroll"))
check("不下发正式 token", not d.get("token"), d.get("token"))
ht = d.get("halfToken")
check("有半令牌", bool(ht), ht)

# F6 半令牌不能当正式 token
st, d = call("GET", "/api/me/2fa", token=ht)
check("半令牌访问接口被拒", st == 401, st)

# F7 绑定
st, d = call("POST", "/api/me/2fa/enroll", {"halfToken": ht})
check("开始绑定 200", st == 200 and d.get("secret"), (st, d.get("error")))
secret = d.get("secret")
check("返回 otpauth URI",
      (d.get("uri") or "").startswith("otpauth://totp/"), d.get("uri"))
check("URI 带 secret", "secret=" in (d.get("uri") or ""), d.get("uri"))

st, d = call("POST", "/api/me/2fa/confirm",
             {"halfToken": ht, "code": "000000"})
check("错误码确认失败", st == 400 and not d.get("ok"), (st, d.get("error")))

st, d = call("POST", "/api/me/2fa/confirm",
             {"halfToken": ht, "code": totp.code_at(secret)})
check("正确码确认成功", st == 200 and d.get("ok"), (st, d.get("error")))
recs = d.get("recoveryCodes") or []
check("返回 10 个恢复码", len(recs) == 10, len(recs))

# F8 再登录：只差验证码
st, d = call("POST", "/api/auth/login",
             {"name": TAG + "_e", "password": "pw123456"})
check("已绑后 need2fa 仍为真", d.get("need2fa") is True, d.get("need2fa"))
check("已绑后 mustEnroll 为假", not d.get("mustEnroll"), d.get("mustEnroll"))
ht2 = d.get("halfToken")

st, d = call("POST", "/api/auth/login2fa",
             {"halfToken": ht2, "code": "000000"})
check("2FA 错误码被拒", st == 401 and not d.get("ok"), (st, d.get("error")))
check("返回 halfToken 可重试", bool(d.get("halfToken")), d.get("halfToken"))

st, d = call("POST", "/api/auth/login2fa",
             {"halfToken": ht2, "code": totp.code_at(secret)})
check("2FA 正确码登录成功", st == 200 and d.get("ok"), (st, d.get("error")))
tok = d.get("token")
check("下发正式 token", bool(tok), tok)

# F9 正式 token 可用
st, d = call("GET", "/api/me/2fa", token=tok)
check("正式 token 能查状态", st == 200 and d.get("ok"), (st, d.get("error")))
check("状态显示已启用", d.get("enabled") is True, d.get("enabled"))
check("状态显示必需", d.get("required") is True, d.get("required"))
check("渠道是 email", d.get("channel") == "email", d.get("channel"))

# F10 恢复码
st, d = call("POST", "/api/auth/login",
             {"name": TAG + "_e", "password": "pw123456"})
st, d = call("POST", "/api/auth/login2fa",
             {"halfToken": d.get("halfToken"), "code": recs[0]})
check("恢复码能登录", st == 200 and d.get("ok"), (st, d.get("error")))
check("标记用了恢复码", d.get("usedRecovery") is True, d.get("usedRecovery"))
check("恢复码减少", d.get("recoveryLeft") == 9, d.get("recoveryLeft"))

# F11 恢复码不能复用
st, d = call("POST", "/api/auth/login",
             {"name": TAG + "_e", "password": "pw123456"})
st, d = call("POST", "/api/auth/login2fa",
             {"halfToken": d.get("halfToken"), "code": recs[0]})
check("恢复码不能复用", st == 401 and not d.get("ok"), (st, d.get("error")))

# F12 手机号注册：全跳过
st, d = call("POST", "/api/auth/register",
             {"name": TAG + "_p", "password": "pw123456",
              "phone": "139%08d" % (int(time.time()) % 100000000)})
check("手机号注册免验证码", st == 200 and d.get("ok"), (st, d.get("error")))
check("手机号不需要绑 2FA", not d.get("mustEnroll2FA"), d.get("mustEnroll2FA"))
st, d = call("POST", "/api/auth/login",
             {"name": TAG + "_p", "password": "pw123456"})
check("手机号直接登录", st == 200 and d.get("ok"), (st, d.get("error")))
check("手机号没有 need2fa", not d.get("need2fa"), d.get("need2fa"))
check("手机号拿到正式 token", bool(d.get("token")), d.get("token"))

# ============================================================ G. 前端
print("\n--- G. 前端 ---")


def read_page():
    h = open(os.path.join(HERE, "forum.html"), encoding="utf-8").read()
    cf = os.path.join(HERE, "style.css")
    if os.path.isfile(cf):
        h = ("<style>\n" + open(cf, encoding="utf-8").read() + "\n</style>\n") + h
    return h


HTML = read_page()
import re
JS = re.findall(r"<script>(.*?)</script>", HTML, re.S)[0]

check("有 2FA 输入视图", 'id="view-twofa"' in HTML, "未找到")
check("有验证码输入框", 'id="twofaCode"' in HTML, "未找到")
check("有绑定视图", 'id="view-twofaEnroll"' in HTML, "未找到")
check("有恢复码视图", 'id="view-recovery"' in HTML, "未找到")
check("有二维码渲染函数", "function qrSvg" in JS, "未找到")
check("视图列表含 twofa 或 2fa",
      "'twofa'" in JS or "'2fa'" in JS or "twofa" in JS, "未找到")
check("有提交 2FA 的函数",
      "login2fa" in JS or "submit2FA" in JS or "do2FA" in JS, "未找到")
check("处理 need2fa", "showTwoFA" in JS and "need2fa" in JS, "未找到")
check("有倒计时重发", "重新发送" in JS, "未找到")
check("有 emailcode 调用", "auth/emailcode" in JS, "未找到")
check("有恢复码展示", "recoveryCodes" in JS or "恢复码" in JS, "未找到")
check("JS 括号平衡", JS.count("{") == JS.count("}"))
check("CSS 括号平衡", HTML.count("{") == HTML.count("}"))

# ============================================================ 收尾
cleanup([TAG + "_e", TAG + "_p"])
print("\n[测试数据已清理]")
print()
print(_cl.ok("FAILED: 0") if not FAILS else _cl.err("FAILED: %d" % len(FAILS)))
sys.exit(1 if FAILS else 0)
