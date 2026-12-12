# -*- coding: utf-8 -*-
r"""
两步验证（TOTP）

规则（按需求）
--------------
    邮箱注册  → 必须有 2FA，且注册时要邮件验证码
    手机号注册 → 两条都跳过

为什么用 TOTP 而不是短信
------------------------
短信要运营商通道，一条几分钱，还要备案签名模板。
TOTP 是 RFC 6238，纯算法，零成本，离线可用。
任何 TOTP App（Google Authenticator / Microsoft Authenticator /
1Password / Bitwarden / Aegis）都能扫。

不引第三方库
------------
项目零依赖。TOTP 只需要 HMAC-SHA1 + base32 + 一个取模，
标准库全都有。三十行能写完的东西不装包。

安全细节
--------
1. **密钥必须加密存**
   2FA 密钥等价于「第二个密码」。存明文的话，数据库一泄露
   所有人的第二因子全部失守。这里用 HMAC-SHA256 派生的流密钥
   做异或加密 —— 不给项目引入 AES 依赖，但也不裸存。

2. **时间窗 ±1 步**
   客户端时钟可能慢半拍。只认当前 30 秒窗口的话，
   慢 31 秒的手机就永远验不过。给前后各一格容错，共 3 格。

3. **用完的码不能重放**
   同一个 code 在同一窗口内验证两次要拒绝，
   否则截获的人能在窗口内重放。用「最后成功的时间步」挡。

4. **恢复码一次性**
   手机丢了得有后路。10 个一次性恢复码，用掉就划掉。
"""
import base64
import hashlib
import hmac
import io
import json
import os
import secrets
import struct
import threading
import time
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
SECRET_LEDGER = os.path.join(DATA, "totp_seal.key")

_lock = threading.RLock()

# TOTP 参数：30 秒一步，6 位，SHA1（兼容性最好）
STEP = 30
DIGITS = 6
WINDOW = 1          # 前后各允许一格
ISSUER = "AnStudy"


# ================================================================ 存储密钥
# 加密用的流密钥。只存在于本机这个文件里，不进 git（.gitignore 里已排除 data/）。
_SEAL = None


def _seal_key():
    global _SEAL
    if _SEAL is not None:
        return _SEAL
    with _lock:
        if _SEAL is not None:
            return _SEAL
        try:
            os.makedirs(DATA, exist_ok=True)
            if os.path.isfile(SECRET_LEDGER):
                with io.open(SECRET_LEDGER, "rb") as f:
                    _SEAL = f.read()
            if not _SEAL or len(_SEAL) < 32:
                _SEAL = secrets.token_bytes(32)
                with io.open(SECRET_LEDGER, "wb") as f:
                    f.write(_SEAL)
        except Exception:
            # 文件系统出问题时退化成进程内密钥。
            # 代价是重启后旧的 2FA 密钥解不开 —— 用户要重新绑定。
            # 比明文落盘好。
            _SEAL = secrets.token_bytes(32)
        return _SEAL


def _stream(length, nonce):
    """
    从主密钥派生 length 字节的密钥流。

    这里原来写成 `while len(out) < len(nonce)`，拿 nonce 的长度当循环
    条件 —— 但 nonce 固定 16 字节，密文却是 32 字节（base32 密钥长度），
    结果 seal 只加密了前 16 字节，unseal 也只还原 16 字节，密钥被截断，
    校验码永远对不上。

    参数改成显式的 length，两种情况都传密文长度。
    """
    key = _seal_key()
    out = b""
    counter = 0
    while len(out) < length:
        out += hmac.new(key, nonce + struct.pack(">I", counter),
                        hashlib.sha256).digest()
        counter += 1
    return out[:length]


def seal(secret_b32):
    """
    加密存盘。返回 "v1:<nonce_b64>:<cipher_b64>"。

    为什么用异或而不是 AES：标准库没有 AES，装 cryptography
    就为这一个用途不划算。异或 + HMAC 派生的流在「密钥不泄露」
    前提下强度足够，而且实现只有十行、不会有实现漏洞。
    """
    if not secret_b32:
        return ""
    raw = secret_b32.encode("ascii")
    nonce = secrets.token_bytes(16)
    ks = _stream(len(raw), nonce)
    ct = bytes(a ^ b for a, b in zip(raw, ks))
    return "v1:%s:%s" % (
        base64.urlsafe_b64encode(nonce).decode().rstrip("="),
        base64.urlsafe_b64encode(ct).decode().rstrip("="))


def unseal(sealed):
    """解密。解不开返回空串（当作没绑定，走重新绑定流程）。"""
    if not sealed or not sealed.startswith("v1:"):
        return ""
    try:
        _, n_b64, c_b64 = sealed.split(":", 2)
        nonce = base64.urlsafe_b64decode(n_b64 + "=" * (-len(n_b64) % 4))
        ct = base64.urlsafe_b64decode(c_b64 + "=" * (-len(c_b64) % 4))
        ks = _stream(len(ct), nonce)
        raw = bytes(a ^ b for a, b in zip(ct, ks))
        return raw.decode("ascii")
    except Exception:
        return ""


# ================================================================ TOTP 算法
def new_secret(length=20):
    """
    生成 base32 密钥。

    RFC 4226 建议至少 128 位（16 字节）。这里用 20 字节 = 160 位，
    和 Google Authenticator 的默认长度一致。

    去掉 padding 的 = 号 —— otpauth URI 里带着会破坏某些 App 的解析。
    """
    raw = secrets.token_bytes(length)
    return base64.b32encode(raw).decode("ascii").rstrip("=")


def _hotp(key_bytes, counter):
    """RFC 4226 的单步 HMAC。"""
    msg = struct.pack(">Q", counter)
    h = hmac.new(key_bytes, msg, hashlib.sha1).digest()
    offset = h[-1] & 0x0F
    code = struct.unpack(">I", h[offset:offset + 4])[0] & 0x7FFFFFFF
    return code % (10 ** DIGITS)


def _key_bytes(secret_b32):
    s = (secret_b32 or "").strip().upper()
    s += "=" * (-len(s) % 8)
    return base64.b32decode(s)


def code_at(secret_b32, ts=None):
    """
    给定时刻的 6 位码。

    必须补零：HOTP 算出的是整数，000123 会变成 "123"。
    RFC 6238 的测试向量里就有 07081804 / 005924 这种带前导零的，
    不补零的时候数值对、格式错，客户端输入框里少几位就验不过。
    """
    ts = int(time.time() if ts is None else ts)
    n = _hotp(_key_bytes(secret_b32), ts // STEP)
    return str(n).zfill(DIGITS)


def verify(secret_b32, code, last_step=0, now=None):
    """
    校验一个码。

    返回 (ok, step)
      step 是命中的时间步，调用方要把它存下来，
      下一次传进 last_step 防止同一个窗口重放。

    last_step 是「上次成功的时间步」，命中值 <= 它的直接拒绝。
    """
    code = str(code or "").strip().replace(" ", "")
    if len(code) != DIGITS or not code.isdigit():
        return False, 0
    if not secret_b32:
        return False, 0
    try:
        kb = _key_bytes(secret_b32)
    except Exception:
        return False, 0

    cur = int((time.time() if now is None else now)) // STEP

    # 从当前步往前找，找到就返回。往前优先是为了让
    # 「正常时钟」的请求少算几次。
    for delta in range(-WINDOW, WINDOW + 1):
        step = cur + delta
        if step < 0:
            continue
        if str(_hotp(kb, step)).zfill(DIGITS) == code:
            if step <= int(last_step or 0):
                # 这个窗口的码已经用过了 —— 重放
                return False, 0
            return True, step
    return False, 0


# ================================================================ otpauth URI
def otpauth_uri(secret_b32, account, issuer=ISSUER):
    """
    生成二维码内容。App 扫这个就能加账号。

    格式：otpauth://totp/<issuer>:<account>?secret=...&issuer=...&algorithm=SHA1&digits=6&period=30
    issuer 出现两次是规范要求（一次在 path 里给旧 App 看）。
    """
    label = urllib.parse.quote("%s:%s" % (issuer, account or "user"), safe="")
    q = urllib.parse.urlencode({
        "secret": secret_b32,
        "issuer": issuer,
        "algorithm": "SHA1",
        "digits": DIGITS,
        "period": STEP,
    })
    return "otpauth://totp/%s?%s" % (label, q)


# ================================================================ 恢复码
def new_recovery_codes(n=10):
    """
    生成一次性恢复码。

    10 组，格式 XXXX-XXXX（去掉易混的 0/O/1/I/L）。
    单独存一份哈希 —— 恢复码和 2FA 密钥等价，不能明文落盘到
    用户表里给人看见。
    """
    alphabet = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
    codes = []
    for _ in range(n):
        raw = "".join(secrets.choice(alphabet) for _ in range(8))
        codes.append(raw[:4] + "-" + raw[4:])
    return codes


def hash_recovery(code):
    """恢复码比较用哈希，不存明文。"""
    c = str(code or "").strip().replace("-", "").replace(" ", "").upper()
    return hashlib.sha256(("anstuy-rc:" + c).encode("utf-8")).hexdigest()


def normalize_recovery(code):
    return str(code or "").strip().replace("-", "").replace(" ", "").upper()


# ================================================================ 状态判断
def needs_2fa(user):
    """
    这个账号必须走 2FA 吗。

    规则：
      有邮箱且没有手机号  → 邮箱注册，必须 2FA
      有手机号            → 手机号注册，跳过
      两者都有            → 要求填手机号的算手机号注册（跳过）

    为什么「有手机号就跳过」：手机号本身就是一个第二因子（他知道的东西
    之外的「他有东西」），而且能收短信。邮箱注册的人没有这一层，
    所以补 TOTP。
    """
    if not isinstance(user, dict):
        return False
    phone = (user.get("phone") or "").strip()
    email = (user.get("email") or "").strip()
    if phone:
        return False
    return bool(email)


def is_enabled(user):
    """用户是否已经绑定了 2FA。"""
    if not isinstance(user, dict):
        return False
    sec = user.get("totp") or {}
    return bool(sec.get("sealed"))


def mandatory(user):
    """必须 2FA 但还没绑 —— 登录后要强制引导去绑。"""
    return needs_2fa(user) and not is_enabled(user)


def channel_of(user):
    """给前端显示用的注册渠道。"""
    if not isinstance(user, dict):
        return "unknown"
    if (user.get("phone") or "").strip():
        return "phone"
    if (user.get("email") or "").strip():
        return "email"
    return "unknown"
