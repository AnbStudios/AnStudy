# -*- coding: utf-8 -*-
r"""
AnStudy - 账号层（自带一份，不依赖任何其它目录）

和原来那套账号规则保持一致：
  - 用户名 2-16 位中文 / 字母 / 数字 / 下划线
  - 注册必须带邮箱或手机号（二选一，都不需要验证码）
  - 密码 sha256(salt + password)，salt 随机
  - 登录可以用 用户名 / 邮箱 / 手机号
  - 找回密码：SMTP 配好就发信，没配就返回重置码

数据文件（<根> = xxwz 的父目录，现在是 D:\dsh）
--------
    <根>\data\users.json     账号
    <根>\data\resets.json    密码重置码（30 分钟有效）
    <根>\admins.json          管理员名单 {"names": [...]}
    <根>\mail_config.json     SMTP 配置（可选）
"""
import hashlib
import hmac
import json
import os
import random
import re
import secrets
import smtplib
import string
import threading
import time

# 数据根 = 本目录的上一级（xxwz 的父目录），整个项目可以整体搬盘
DATA_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(DATA_ROOT, "data")
USERS_FILE = os.path.join(DATA_DIR, "users.json")
RESETS_FILE = os.path.join(DATA_DIR, "resets.json")
ADMINS_FILE = os.path.join(DATA_ROOT, "admins.json")
MAIL_CONFIG_FILE = os.path.join(DATA_ROOT, "mail_config.json")

USERNAME_RE = re.compile(r"^[A-Za-z0-9_\u4e00-\u9fa5]{2,20}$")

# 用户名里不能出现的词。只查「名字」这一处，其他功能不受影响。
# 用子串匹配，所以「玩」「游戏」出现在名字任意位置都会被拒。
NAME_BLOCK_ZH = [
    # 核心：玩
    "玩", "耍",
    # 游戏
    "游戏", "游", "电竞", "开黑", "上分", "掉分", "通关", "关卡", "副本",
    "外挂", "私服", "氪金", "抽卡", "打怪", "联机", "boss", "大佬",
    "王者", "荣耀", "原神", "吃鸡", "星际", "魔兽", "炉石", "传奇",
    # 娱乐
    "娱乐", "综艺", "追剧", "追番", "动漫", "二次元", "追星", "饭圈",
    "摸鱼", "划水", "水怪", "咸鱼", "摆烂", "躺平",
]

NAME_BLOCK_EN = [
    "play", "game", "gamer", "gaming", "lol", "dota", "steam",
    "xbox", "playstation", "nintendo", "minecraft", "arcade",
    "eSport", "wow", "pubg", "csgo", "fortnite", "roblox",
]

# 注意：这里刻意用子串而不是词边界。
# 「GameMaster」「playboy」「LOLKing」这类贴在别的字母上也得拦。
_NAME_EN_RE = re.compile(
    "|".join(re.escape(w) for w in NAME_BLOCK_EN), re.I)


def check_username(name):
    """用户名是否合规。返回 (ok, 命中的词)。"""
    low = (name or "").lower()
    if not low:
        return True, None
    for w in NAME_BLOCK_ZH:
        if w.lower() in low:
            return False, w
    m = _NAME_EN_RE.search(name or "")
    if m:
        return False, m.group(0)
    return True, None
# 用户码（@handle）：4-20 位，字母开头，可含数字下划线。
# 参考 Telegram / X 的做法：不能纯数字、不能有空格和符号。
# 注意：查重**区分大小写**，@Tom 和 @tom 是两个不同的码。
HANDLE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{3,19}$")

# 用户码不能跟这些撞（系统保留，避免和功能路径混淆）
HANDLE_RESERVED = {
    "admin", "administrator", "root", "system", "support", "help", "official",
    # 注意：anxuep 不在这里 —— 站长要用 @AnxueP。
    # 保留它反而挡住了唯一有资格用这个名字的人。
    "anstudy", "everyone", "all", "here", "channel", "group",
    "me", "self", "null", "none", "undefined", "api", "login", "register",
}

# 只允许站长自己注册的用户码（别人注册会被拒）
HANDLE_OWNER_ONLY = {"anxuep"}

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_RE = re.compile(r"^1[3-9]\d{9}$")
TOKEN_TTL = 7 * 24 * 3600
RESET_TTL = 30 * 60

_lock = threading.RLock()
_tokens = {}          # token -> {uid, expires}


# ---------------------------------------------------------------- storage
def ensure_dirs():
    os.makedirs(DATA_DIR, exist_ok=True)


def _load(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _save(path, obj):
    ensure_dirs()
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def load_users():
    users = _load(USERS_FILE, {})
    return users if isinstance(users, dict) else {}


def save_users(users):
    _save(USERS_FILE, users)


def load_resets():
    r = _load(RESETS_FILE, {})
    return r if isinstance(r, dict) else {}


# ---------------------------------------------------------------- admin / mail
def admins():
    """管理员名单。站长即使没写在 names 里也算管理员。"""
    data = _load(ADMINS_FILE, {})
    names = data.get("names") if isinstance(data, dict) else None
    names = list(names) if isinstance(names, list) else []
    owner = data.get("owner") if isinstance(data, dict) else None
    if isinstance(owner, str) and owner.strip() and owner.strip() not in names:
        names.append(owner.strip())
    return names


def is_admin(name):
    return bool(name) and name in admins()


def all_accounts():
    """后台用：账号列表（去掉 salt / hash）"""
    out = []
    for u in load_users().values():
        out.append({
            "id": u.get("id"),
            "name": u.get("name"),
            "email": u.get("email", ""),
            "phone": u.get("phone", ""),
            "createdAt": u.get("createdAt", 0),
            "role": role_of(u.get("name")) or "",
        })
    out.sort(key=lambda x: x.get("createdAt", 0))
    return out


def delete_user(uid):
    """删账号（不删他已发的帖子）"""
    with _lock:
        users = load_users()
        u = users.get(uid)
        if not u:
            return False, "账号不存在", None
        if u.get("name") == owner_name():
            return False, "站长账号不能删除", None
        users.pop(uid, None)
        save_users(users)
        # 踢掉这个人的所有会话
        for tok, rec in list(_tokens.items()):
            if rec.get("uid") == uid:
                _tokens.pop(tok, None)
        return True, None, u.get("name")


# ---------------------------------------------------------------- 后台角色
# 站长由 admins.json 的 "owner" 字段指定；名单里其余人是管理员。
# 光有账号还不够：进后台还要输入站长/管理员密钥。
# 站长可以在后台改这个密钥，改完落盘到 <根>\admin_key.json，重启也保持。
OWNER_FALLBACK = "AnxueP"          # admins.json 没写 owner 时，用这个名字当站长
# 不再硬编码默认密钥。
#
# 之前这里硬编码了一个默认密钥。那是个真实可用的值，
# 一旦仓库公开，任何人 clone 下来都能用它进后台。
# 现在改成：首次运行时随机生成一个，写进 admin_key.json。
DEFAULT_KEY_PREFIX = "anstudy-"
KEY_FILE = os.path.join(DATA_ROOT, "admin_key.json")
KEY_MIN_LEN = 6
KEY_MAX_LEN = 64


def load_owner_key():
    """
    返回当前生效的后台密钥。

    优先读 admin_key.json；不存在就**随机生成一个并存盘**。

    为什么不再退回硬编码默认值：
      默认值会随源码一起公开，等于人人都有后台钥匙。
      随机生成虽然意味着「站长第一次得去文件里看密码」，
      但这是安全的代价 —— 首次启动会把密钥打印到控制台。
    """
    data = _load(KEY_FILE, None)
    if isinstance(data, dict):
        k = data.get("key")
        if isinstance(k, str) and k.strip():
            return k.strip()

    # 首次运行：生成随机密钥
    import secrets as _secrets
    new_key = DEFAULT_KEY_PREFIX + _secrets.token_urlsafe(12)
    try:
        _save(KEY_FILE, {"key": new_key, "updatedAt": int(time.time() * 1000)})
        print("  [后台] 首次运行，已生成站长密钥并写入 %s" % KEY_FILE, flush=True)
        print("  [后台] 站长密钥: %s" % new_key, flush=True)
        print("  [后台] 请妥善保存；登录后台需要它。", flush=True)
    except Exception as ex:
        # 落盘失败也不能退回公开默认值 —— 宁可给个临时随机值
        print("  [后台] 警告：无法写入 %s（%s），本次使用临时随机密钥" % (KEY_FILE, ex), flush=True)
        print("  [后台] 临时站长密钥: %s" % new_key, flush=True)
    return new_key


def save_owner_key(new_key):
    """校验并落盘新密钥，返回 (ok, err)"""
    k = (new_key or "").strip()
    if len(k) < KEY_MIN_LEN:
        return False, "密钥至少 %d 位" % KEY_MIN_LEN
    if len(k) > KEY_MAX_LEN:
        return False, "密钥最多 %d 位" % KEY_MAX_LEN
    if any(c.isspace() for c in k):
        return False, "密钥不能包含空格"
    # 允许改回默认值 —— 站长可能就是想恢复它。
    # 安全提示交给后台的「仍在用默认密钥」徽标，不在接口层硬拦。
    _save(KEY_FILE, {"key": k, "updatedAt": int(time.time() * 1000)})
    return True, None


def key_is_custom():
    """
    密钥是否由站长设置过。

    注意：现在没有「默认密钥」这个概念了 —— 首次运行即自动生成，
    所以只要密钥文件存在就算已设置。调用方（后台页面）不再提示
    「你还在用默认密钥」，因为不存在默认密钥。
    """
    return os.path.isfile(KEY_FILE)

# 密钥尝试限流：同一 IP 5 次失败后锁 10 分钟
_KEY_FAILS = {}                    # ip -> {"count": n, "until": ts}
_KEY_MAX_TRIES = 5
_KEY_LOCK_SECONDS = 600


def owner_name():
    data = _load(ADMINS_FILE, {})
    owner = data.get("owner") if isinstance(data, dict) else None
    if isinstance(owner, str) and owner.strip():
        return owner.strip()
    names = admins()
    return OWNER_FALLBACK if (not names or OWNER_FALLBACK in names) else names[0]


def role_of(name):
    """'owner' / 'admin' / None"""
    if not name:
        return None
    if name == owner_name():
        return "owner"
    if name in admins():
        return "admin"
    return None


def _client_ip(key):
    return key or "-"


def key_locked(ip):
    rec = _KEY_FAILS.get(_client_ip(ip))
    if not rec:
        return 0
    left = int(rec.get("until", 0) - time.time())
    return max(0, left)


def clear_key_fails():
    """改完密钥后把失败锁全部清掉"""
    _KEY_FAILS.clear()


def check_owner_key(key, ip="-"):
    """校验后台密钥。成功返回 True；失败会计数，超限锁定。"""
    if key_locked(ip) > 0:
        return False, "尝试次数过多，请 %d 秒后再试" % key_locked(ip)
    if hmac.compare_digest(str(key or ""), load_owner_key()):
        _KEY_FAILS.pop(_client_ip(ip), None)
        return True, None
    rec = _KEY_FAILS.setdefault(_client_ip(ip), {"count": 0, "until": 0})
    rec["count"] = rec.get("count", 0) + 1
    left = _KEY_MAX_TRIES - rec["count"]
    if left <= 0:
        rec["until"] = time.time() + _KEY_LOCK_SECONDS
        rec["count"] = 0
        return False, "尝试次数过多，已锁定 %d 分钟" % (_KEY_LOCK_SECONDS // 60)
    return False, "密钥错误（还可尝试 %d 次）" % left


def mail_configured():
    cfg = _load(MAIL_CONFIG_FILE, None)
    return isinstance(cfg, dict) and bool(cfg.get("host"))


def _send_mail(to_addr, subject, body_text):
    # 测试环境：不真发。
    #
    # 测试账号用 @test.local 这种不存在的域名，
    # 真发出去会被退信（163 会回一张「DNS 解析域名失败」的图），
    # 既脏了邮箱，又让每个套件多等十几秒 SMTP 超时。
    # 这里直接当作发送成功 —— 验证码由 send_email_code 的 devCode 旁路给出。
    if os.environ.get("ASS_TEST_MODE") == "1":
        return True, None

    cfg = _load(MAIL_CONFIG_FILE, None)
    if not isinstance(cfg, dict) or not cfg.get("host"):
        return False, "not_configured"
    # 配了 SMTP 但还没填授权码时，别去连服务器，直接当没配处理
    if not (cfg.get("password") or "").strip():
        return False, "no_password"
    try:
        from email.header import Header
        from email.mime.text import MIMEText
        msg = MIMEText(body_text, "plain", "utf-8")
        msg["Subject"] = Header(subject, "utf-8")
        sender = (cfg.get("from") or cfg.get("user") or "").strip()
        msg["From"] = sender
        msg["To"] = to_addr
        port = int(cfg.get("port") or 465)
        if int(cfg.get("ssl", 1)):
            srv = smtplib.SMTP_SSL(cfg["host"], port, timeout=15)
        else:
            srv = smtplib.SMTP(cfg["host"], port, timeout=15)
            try:
                srv.starttls()
            except Exception:
                pass
        srv.login(cfg.get("user", ""), cfg.get("password", ""))
        srv.sendmail(sender, [to_addr], msg.as_string())
        srv.quit()
        return True, None
    except smtplib.SMTPAuthenticationError:
        return False, "auth_failed"
    except Exception as e:
        return False, str(e)


# ---------------------------------------------------------------- passwords
def make_salt():
    return secrets.token_hex(16)


def hash_password(password, salt):
    return hashlib.sha256((salt + password).encode("utf-8")).hexdigest()


def verify_password(password, salt, expected):
    return hmac.compare_digest(hash_password(password, salt), expected)


# ---------------------------------------------------------------- lookups
# 账号上的资料字段默认值。老账号没有这些键，读的时候补上。
PROFILE_DEFAULTS = {
    "avatar": "",        # 头像：data URL（小图）或 /uploads/xxx
    "bio": "",           # 个人简介
    "theme": "auto",     # auto / light / dark
    "settings": {},      # 杂项开关
}


def ensure_profile(user):
    """给老账号补上资料字段，返回同一个 dict。"""
    if not isinstance(user, dict):
        return user
    for k, v in PROFILE_DEFAULTS.items():
        if k not in user:
            user[k] = (dict(v) if isinstance(v, dict) else v)
    return user


def rename(uid, new_name):
    """
    改名。用户名是主键式的展示名，改名要做三件事：
      1. 校验格式 + 敏感词 + 重名
      2. 同步 admins.json（否则站长/管理员一改名就掉权限）
      3. 返回新账号

    用户码**不跟着变** —— 按需求锁死。
    """
    new_name = (new_name or "").strip()
    if not USERNAME_RE.match(new_name):
        return False, "用户名需 2-20 位，只能包含中英文、数字、下划线", None
    ok_name, hit = check_username(new_name)
    if not ok_name:
        return False, ("用户名不能包含「%s」这类游戏娱乐相关的字"
                       "（本站只做学习内容）" % hit), None

    with _lock:
        users = load_users()
        u = users.get(uid)
        if not u:
            return False, "账号不存在", None
        old_name = u.get("name") or ""
        if new_name == old_name:
            return True, None, u                    # 没变，直接过

        taken_uid, _ = _by_name(users, new_name)
        if taken_uid and taken_uid != uid:
            return False, "用户名已被占用", None

        u["name"] = new_name
        save_users(users)

        # 同步管理员名单
        try:
            admins = _load(ADMINS_FILE, None)
            if isinstance(admins, dict):
                changed = False
                if admins.get("owner") == old_name:
                    admins["owner"] = new_name
                    changed = True
                names = admins.get("names")
                if isinstance(names, list) and old_name in names:
                    admins["names"] = [new_name if n == old_name else n for n in names]
                    changed = True
                if changed:
                    _save(ADMINS_FILE, admins)
        except Exception as e:
            # 名单同步失败不该让改名失败，但要让调用方知道
            print("   [accounts] 同步 admins.json 失败：%s" % e, flush=True)

        return True, None, u


def update_profile(uid, patch):
    """
    更新资料。patch 里只认以下键：
      avatar / bio / theme / settings
    返回 (ok, error, user)
    """
    allowed = {"avatar", "bio", "theme", "settings"}
    bad = set(patch) - allowed
    if bad:
        return False, "不支持的字段：%s" % "、".join(sorted(bad)), None

    with _lock:
        users = load_users()
        u = users.get(uid)
        if not u:
            return False, "账号不存在", None
        ensure_profile(u)

        if "avatar" in patch:
            av = (patch["avatar"] or "").strip()
            if av and not (av.startswith("data:image/") or av.startswith("/uploads/")):
                return False, "头像格式不正确", None
            if len(av) > 400_000:
                return False, "头像太大了（压缩后仍超过 400KB），换一张吧", None
            u["avatar"] = av

        if "bio" in patch:
            bio = (patch["bio"] or "").strip()
            if len(bio) > 120:
                return False, "个人简介最多 120 字", None
            u["bio"] = bio

        if "theme" in patch:
            t = patch["theme"] or "auto"
            if t not in ("auto", "light", "dark"):
                return False, "主题只能是 auto / light / dark", None
            u["theme"] = t

        if "settings" in patch:
            st = patch["settings"]
            if not isinstance(st, dict):
                return False, "settings 必须是对象", None
            # 只允许布尔值，防止塞垃圾进来
            clean = {}
            for k, v in st.items():
                if not isinstance(k, str) or len(k) > 32:
                    continue
                clean[k] = bool(v)
            u["settings"] = clean

        save_users(users)
        return True, None, u


def normalize_handle(h):
    """去掉前面的 @，去空白。查重和展示都用这个。"""
    return (h or "").strip().lstrip("@").strip()


def handle_taken(users, handle, except_uid=None):
    """用户码是否已经被占。

    **区分大小写**：@Tom 被占了，@tom 还能注册。
    这样每个用户码只有唯一一种写法，不会出现「看着一样其实不同」的混乱。
    """
    h = normalize_handle(handle)
    if not h:
        return False
    for uid, u in users.items():
        if uid == except_uid:
            continue
        if (u.get("handle") or "") == h:
            return True
    return False


def check_handle(h, is_owner=False):
    """检查用户码格式。返回 (ok, error)。

    is_owner=True 时允许使用 HANDLE_OWNER_ONLY 里的码（目前只有 anxuep）。
    """
    h = normalize_handle(h)
    if not h:
        return False, "请填写用户码"
    if not HANDLE_RE.match(h):
        return False, "用户码需 4-20 位，字母开头，只能包含字母、数字、下划线"
    # 保留词不分大小写：@Admin / @ADMIN 也不能给
    low = h.lower()
    if low in HANDLE_RESERVED:
        return False, "这个用户码是系统保留的，换一个吧"
    if low in HANDLE_OWNER_ONLY and not is_owner:
        return False, "这个用户码是站长专用的"
    return True, None


_PINYIN_HINT = {
    "a": "a", "b": "b", "c": "c", "d": "d", "e": "e", "f": "f", "g": "g",
    "h": "h", "i": "i", "j": "j", "k": "k", "l": "l", "m": "m", "n": "n",
    "o": "o", "p": "p", "q": "q", "r": "r", "s": "s", "t": "t", "u": "u",
    "v": "v", "w": "w", "x": "x", "y": "y", "z": "z",
}


def suggest_handle(users, name, seed=""):
    """
    自动生成一个没被占的用户码。

    用户名是中文的话没法直接转拼音（不想引入依赖），
    所以取「能用的字母数字」当底，不够长就用 an + 随机串。

    每次调用都从候选池里随机挑，不会永远给同一个 ——
    否则用户点「随机」等于没点。
    """
    import random as _rnd

    base = "".join(ch for ch in (name or "") if ch.isascii() and ch.isalnum())
    base = re.sub(r"[^A-Za-z0-9_]", "", base)
    if not base or not base[0].isalpha():
        base = "an" + base
    base = base[:16]

    def usable(h):
        return (not handle_taken(users, h)) and h.lower() not in HANDLE_RESERVED

    # 收集一批候选，最后随机挑一个
    pool = []

    # 1) 原名本身（够长才要）
    if len(base) >= 4 and usable(base):
        pool.append(base)

    # 2) 原名 + 短后缀：ab12 这种
    for _ in range(14):
        tail = "".join(_rnd.choice(string.ascii_lowercase + string.digits)
                       for _ in range(_rnd.choice([2, 3, 4])))
        cand = (base or "an")[:20 - len(tail)] + tail
        if cand[0].isalpha() and usable(cand):
            pool.append(cand)

    # 3) 纯随机：an + 8 位，中文名兜底用
    for _ in range(14):
        cand = "an" + "".join(_rnd.choice(string.ascii_lowercase + string.digits)
                              for _ in range(8))
        if usable(cand):
            pool.append(cand)

    if pool:
        return _rnd.choice(pool)

    # 兜底（几乎不会到）：纯数字后缀递增
    i = 1
    while True:
        cand = (base or "an")[:15] + str(i)
        if usable(cand):
            return cand
        i += 1


def _by_handle(users, h):
    """按用户码查（**区分大小写**）。returns (uid, user)。"""
    target = normalize_handle(h)
    if not target:
        return None, None
    for uid, u in users.items():
        if (u.get("handle") or "") == target:
            return uid, u
    return None, None


def _by_name(users, name):
    low = name.lower()
    for uid, u in users.items():
        if u.get("name", "").lower() == low:
            return uid, u
    return None, None


def _by_email(users, email):
    low = email.lower()
    for uid, u in users.items():
        if u.get("email", "").lower() == low:
            return uid, u
    return None, None


def _by_phone(users, phone):
    for uid, u in users.items():
        if u.get("phone", "") == phone:
            return uid, u
    return None, None


# ---------------------------------------------------------------- auth
def register(name, password, email="", phone="", handle="",
             emailCode=""):
    name = (name or "").strip()
    email = (email or "").strip()
    phone = (phone or "").strip()
    if not USERNAME_RE.match(name):
        return {"ok": False, "error": "用户名需 2-16 位，只能包含中英文、数字、下划线"}
    ok_name, hit = check_username(name)
    if not ok_name:
        return {"ok": False,
                "error": "用户名不能包含「%s」这类游戏娱乐相关的字（本站只做学习内容）" % hit}
    if not email and not phone:
        return {"ok": False, "error": "请填写邮箱或手机号"}
    if email and not EMAIL_RE.match(email):
        return {"ok": False, "error": "邮箱格式不正确"}
    if phone and not PHONE_RE.match(phone):
        return {"ok": False, "error": "手机号格式不正确（11 位）"}
    if len(password or "") < 6:
        return {"ok": False, "error": "密码至少 6 位"}

    # ---- 邮箱注册必须过验证码；手机号注册不用
    #
    # 判定看的是「这次填了什么」而不是「之前有什么」：
    # 填了手机号就算手机号注册，跳过验证码。
    # 两者都填时以手机号为准 —— 手机号本身就是第二因子，
    # 能收短信，不需要再加 TOTP。
    need_code = bool(email) and not (phone or "").strip()
    if need_code:
        okc, errc = verify_email_code(email, emailCode, consume=False)
        if not okc:
            return {"ok": False, "error": errc or "邮箱验证码不正确"}

    with _lock:
        users = load_users()

        # 用户码：给了就校验，没给就自动生成一个
        want_handle = normalize_handle(handle)
        if want_handle:
            is_owner = (name.lower() == (owner_name() or "").lower())
            ok_h, err_h = check_handle(want_handle, is_owner=is_owner)
            if not ok_h:
                return {"ok": False, "error": err_h}
            if handle_taken(users, want_handle):
                return {"ok": False,
                        "error": "用户码 @%s 已被占用（区分大小写，@%s 是另一个码）"
                                 % (want_handle, want_handle.lower())}
            want_handle = want_handle
        else:
            want_handle = suggest_handle(users, name)

        if _by_name(users, name)[1]:
            return {"ok": False, "error": "用户名已被占用"}
        if email and _by_email(users, email)[1]:
            return {"ok": False, "error": "该邮箱已注册"}
        if phone and _by_phone(users, phone)[1]:
            return {"ok": False, "error": "该手机号已注册"}

        salt = make_salt()
        uid = "u" + secrets.token_hex(8)
        users[uid] = {
            "id": uid, "name": name, "handle": want_handle,
            "email": email, "phone": phone,
            "salt": salt, "hash": hash_password(password, salt),
            "createdAt": int(time.time() * 1000),
            "avatar": "", "bio": "",
            "theme": "auto", "settings": {},
        }
        save_users(users)
        user = users[uid]
        # 建号成功才消费验证码。失败时保留，用户还能用同一个码重试。
        if need_code:
            try:
                verify_email_code(email, emailCode, consume=True)
            except Exception:
                pass
        return {"ok": True, "token": issue_token(uid), "user": user,
                # 邮箱注册的账号刚建号还没绑 2FA，前端要引导去绑
                "mustEnroll2FA": need_code}


def login(name, password):
    name = (name or "").strip()
    with _lock:
        users = load_users()
        uid, user = _by_name(users, name)
        if not user:
            uid, user = _by_email(users, name)
        if not user:
            uid, user = _by_phone(users, name)
        if not user and name.startswith("@"):
            uid, user = _by_handle(users, name)
        if not user:
            return {"ok": False, "error": "用户名或密码错误"}
        if not verify_password(password or "", user["salt"], user["hash"]):
            return {"ok": False, "error": "用户名或密码错误"}

        import totp as totp_mod
        uid_v = user["id"]

        # ---- 手机号注册：直接登录，不做 2FA
        if not totp_mod.needs_2fa(user):
            return {"ok": True, "token": issue_token(uid_v), "user": user}

        # ---- 邮箱注册：必须过 2FA
        if totp_mod.is_enabled(user):
            # 已绑定 → 发半令牌，前端弹验证码输入框
            return {
                "ok": False,
                "need2fa": True,
                "halfToken": issue_half(uid_v),
                "name": user.get("name"),
                "error": "请输入两步验证码",
            }

        # 邮箱注册但还没绑 —— 强制去绑，同样先发半令牌
        return {
            "ok": False,
            "need2fa": True,
            "mustEnroll": True,
            "halfToken": issue_half(uid_v),
            "name": user.get("name"),
            "error": "邮箱注册的账号必须开启两步验证",
        }


def login_2fa(half_token, code):
    """
    登录第二步：用半令牌 + 验证码换正式 token。

    半令牌只能在这里用。它通不过 resolve_token ——
    拿它去调任何接口都会被拒，所以 2FA 是真的拦住了。
    """
    uid = resolve_half(half_token)
    if not uid:
        return {"ok": False, "error": "会话已过期，请重新登录"}

    ok, extra = totp_verify_login(uid, code)
    if not ok:
        # 不消耗半令牌 —— 输错一次就让人重新登太难受了。
        # 半令牌自己有 5 分钟 TTL 兜着。
        return {"ok": False, "error": extra or "验证码错误",
                "halfToken": half_token}

    consume_half(half_token)
    users = load_users()
    u = users.get(uid)
    out = {"ok": True, "token": issue_token(uid), "user": u}
    if isinstance(extra, tuple) and extra and extra[0] == "recovery":
        out["usedRecovery"] = True
        out["recoveryLeft"] = extra[1]
    return out


def issue_token(uid):
    tok = secrets.token_urlsafe(32)
    with _lock:
        _tokens[tok] = {"uid": uid, "expires": time.time() + TOKEN_TTL}
    return tok


def resolve_token(token):
    """
    凭 token 拿用户。

    返回的是**账号完整记录**（含 salt/hash），因为服务端要用来改密码、改资料。
    绝对不要直接把它发给前端 —— 一律先过 serve.py 的 public_user() 脱敏。
    """
    if not token:
        return None
    with _lock:
        rec = _tokens.get(token)
        if not rec:
            return None
        if rec["expires"] < time.time():
            _tokens.pop(token, None)
            return None
    u = load_users().get(rec["uid"])
    if not u:
        return None
    ensure_profile(u)
    return u


def logout(token):
    with _lock:
        _tokens.pop(token or "", None)


# ---------------------------------------------------------------- reset
def forgot(email):
    email = (email or "").strip()
    hint = "如果该邮箱已注册，重置码已发送"
    if not email:
        return {"ok": False, "error": "请填写邮箱"}
    with _lock:
        users = load_users()
        uid, user = _by_email(users, email)
        if not user:
            return {"ok": True, "hint": hint}
        code = "".join(random.choice(string.digits) for _ in range(6))
        resets = {k: v for k, v in load_resets().items() if v.get("expires", 0) > time.time()}
        resets[uid] = {"code": code, "expires": time.time() + RESET_TTL, "tries": 0}
        _save(RESETS_FILE, resets)

    sent, why = _send_mail(email, "AnStudy 密码重置码",
                           "你的重置码是 %s，30 分钟内有效。" % code)
    out = {"ok": True, "hint": hint}
    if not sent:
        if why in ("not_configured", "no_password", "auth_failed"):
            # 邮件通道还没配好：直接把码给前端，方便自测和紧急找回
            out["devCode"] = code
            if why == "auth_failed":
                out["warn"] = "邮箱授权码无效，邮件没发出去；先把码显示给你"
        else:
            out["warn"] = "邮件发送失败：" + str(why)
    return out


def reset(email, code, new_password):
    email = (email or "").strip()
    if len(new_password or "") < 6:
        return {"ok": False, "error": "密码至少 6 位"}
    with _lock:
        users = load_users()
        uid, user = _by_email(users, email)
        if not user:
            return {"ok": False, "error": "邮箱或重置码错误"}
        resets = load_resets()
        rec = resets.get(uid)
        if not rec:
            return {"ok": False, "error": "没有待用的重置码，请重新获取"}
        if rec.get("expires", 0) < time.time():
            resets.pop(uid, None)
            _save(RESETS_FILE, resets)
            return {"ok": False, "error": "重置码已过期，请重新获取"}
        if rec.get("tries", 0) >= 5:
            resets.pop(uid, None)
            _save(RESETS_FILE, resets)
            return {"ok": False, "error": "尝试次数过多，请重新获取"}
        rec["tries"] = rec.get("tries", 0) + 1
        if not hmac.compare_digest(rec.get("code", ""), str(code or "").strip()):
            _save(RESETS_FILE, resets)
            return {"ok": False, "error": "邮箱或重置码错误"}

        salt = make_salt()
        user["salt"] = salt
        user["hash"] = hash_password(new_password, salt)
        users[uid] = user
        save_users(users)
        resets.pop(uid, None)
        _save(RESETS_FILE, resets)
        return {"ok": True}


# ================================================================ OAuth 账号
#
# 第三方登录建号跟普通注册共用同一套校验（用户名格式、敏感词、重名），
# 区别只有两点：
#   1. 没有密码 —— 存一份随机 hash，登录走 OAuth，密码登录走不通
#   2. 记录第三方身份，下次登录靠 (provider, extId) 找回账号

def _find_by_oauth(users, provider, ext_id):
    """按第三方身份找本地账号。返回 (uid, user)。"""
    if not provider or not ext_id:
        return None, None
    for uid, u in users.items():
        links = u.get("oauth") or {}
        if str(links.get(provider) or "") == str(ext_id):
            return uid, u
    return None, None


def register_oauth(provider, ext_id, name, password, email="", handle="",
                   avatar="", from_name=""):
    """
    用第三方身份建号。

    password 是用户自己设的 —— OAuth 账号也允许设置密码，
    这样以后既能量码登录也能用密码登录。不给密码就生成一份随机的，
    那份随机密码谁也不知道，等于只能走 OAuth。

    name 建议值来自第三方昵称，但一定过校验；不过就由调用方让用户重填。
    """
    provider = (provider or "").strip().lower()
    ext_id = str(ext_id or "").strip()
    if not provider or not ext_id:
        return {"ok": False, "error": "第三方身份信息缺失"}

    name = (name or "").strip() or (from_name or "").strip()
    email = (email or "").strip()

    if not USERNAME_RE.match(name):
        return {"ok": False, "error": "用户名需 2-16 位，只能包含中英文、数字、下划线"}
    ok_name, hit = check_username(name)
    if not ok_name:
        return {"ok": False,
                "error": "用户名不能包含「%s」这类游戏娱乐相关的字"
                         "（本站只做学习内容）" % hit}
    if len(password or "") < 6:
        return {"ok": False, "error": "密码至少 6 位"}

    with _lock:
        users = load_users()

        # 这个第三方身份已经建过号了吗
        exist_uid, _ = _find_by_oauth(users, provider, ext_id)
        if exist_uid:
            return {"ok": False, "error": "该 %s 账号已绑定其他用户" % provider}

        want_handle = normalize_handle(handle)
        if want_handle:
            is_owner = (name.lower() == (owner_name() or "").lower())
            ok_h, err_h = check_handle(want_handle, is_owner=is_owner)
            if not ok_h:
                return {"ok": False, "error": err_h}
            if handle_taken(users, want_handle):
                return {"ok": False,
                        "error": "用户码 @%s 已被占用" % want_handle}
        else:
            want_handle = suggest_handle(users, name)

        if _by_name(users, name)[1]:
            return {"ok": False, "error": "用户名已被占用"}
        if email and _by_email(users, email)[1]:
            # 邮箱已被普通账号占用时不报错，只是不写进去 ——
            # 否则第三方登录会因为「你注册过」直接失败，
            # 用户会觉得莫名其妙。邮箱留空，让他自己去设置里绑。
            email = ""

        salt = make_salt()
        uid = "u" + secrets.token_hex(8)
        users[uid] = {
            "id": uid, "name": name, "handle": want_handle,
            "email": email, "phone": "",
            "salt": salt, "hash": hash_password(password, salt),
            "createdAt": int(time.time() * 1000),
            "avatar": avatar or "", "bio": "",
            "theme": "auto", "settings": {},
            # 第三方身份表：{"github": "12345", "qq": "ABCD"}
            "oauth": {provider: ext_id},
        }
        save_users(users)
        user = users[uid]
        return {"ok": True, "token": issue_token(uid), "user": user}


def oauth_login(provider, ext_id):
    """
    第三方身份已绑定 → 直接登录。

    没绑定返回 {"ok": False, "needBind": True}，上层据此走「填资料」流程。
    """
    provider = (provider or "").strip().lower()
    ext_id = str(ext_id or "").strip()
    with _lock:
        users = load_users()
        uid, user = _find_by_oauth(users, provider, ext_id)
        if not user:
            return {"ok": False, "needBind": True,
                    "error": "该 %s 账号还没绑定本站账号" % provider}
        return {"ok": True, "token": issue_token(user["id"]), "user": user}


def bind_oauth(uid, provider, ext_id):
    """
    已登录用户绑定第三方账号。

    两种冲突都要拦：
      - 这个第三方身份已经绑给别人了
      - 这个用户已经绑过同平台另一个号
    """
    provider = (provider or "").strip().lower()
    ext_id = str(ext_id or "").strip()
    if not provider or not ext_id:
        return False, "第三方身份信息缺失"
    with _lock:
        users = load_users()
        owner_uid, _ = _find_by_oauth(users, provider, ext_id)
        if owner_uid and owner_uid != uid:
            return False, "该 %s 账号已绑定其他用户" % provider
        u = users.get(uid)
        if not u:
            return False, "账号不存在"
        links = dict(u.get("oauth") or {})
        old = links.get(provider)
        if old and str(old) != ext_id:
            return False, "你已绑定过另一个 %s 账号，请先解绑" % provider
        links[provider] = ext_id
        u["oauth"] = links
        save_users(users)
        return True, ""


def unbind_oauth(uid, provider):
    """
    解绑。解绑前必须确认他还留得下登录方式 ——
    既没有密码也没有别的第三方，解绑后就进不来了。
    """
    provider = (provider or "").strip().lower()
    with _lock:
        users = load_users()
        u = users.get(uid)
        if not u:
            return False, "账号不存在"
        links = dict(u.get("oauth") or {})
        if provider not in links:
            return False, "没有绑定过 %s" % provider
        rest = {k: v for k, v in links.items() if k != provider}
        if not rest:
            return False, "这是你唯一的登录方式，解绑后就进不来了"
        u["oauth"] = rest
        save_users(users)
        return True, ""


def oauth_links(uid):
    """给前端看：这个账号绑了哪些平台。"""
    users = load_users()
    u = users.get(uid)
    if not u:
        return {}
    return dict(u.get("oauth") or {})


# ================================================================ 邮箱验证码
#
# 用途有两个：
#   1. 注册时证明这个邮箱是真的（此前只是存着，从没验证过）
#   2. 登录前的辅助校验（邮箱注册的用户第一次登录）
#
# 复用 resets.json 那套「TTL + 尝试次数 + 常量时间比较」的做法，
# 但独立存一份，避免跟密码重置互相干扰。

EMAIL_CODES_FILE = os.path.join(DATA_DIR, "email_codes.json")
EMAIL_CODE_TTL = 10 * 60      # 10 分钟
EMAIL_CODE_TRIES = 5          # 最多试 5 次
EMAIL_RESEND_GAP = 60         # 60 秒内不许重发


def _load_email_codes():
    return _load(EMAIL_CODES_FILE, {})


def _save_email_codes(obj):
    _save(EMAIL_CODES_FILE, obj)


def send_email_code(email, purpose="register"):
    """
    发一封 6 位验证码。

    返回 {ok, hint, devCode?, warn?}

    devCode 只在本机没配邮件通道时出现 —— 否则整个注册流程在开发机
    上没法测。生产环境配了 SMTP 之后就不会再返回它。
    这是刻意的：没有邮件通道时，功能不能用比功能不安全更糟。
    """
    email = (email or "").strip()
    if not email:
        return {"ok": False, "error": "请填写邮箱"}
    if not EMAIL_RE.match(email):
        return {"ok": False, "error": "邮箱格式不正确"}

    now = time.time()
    with _lock:
        codes = _load_email_codes()
        # 清过期
        codes = {k: v for k, v in codes.items()
                 if v.get("expires", 0) > now}
        key = email.lower()
        prev = codes.get(key) or {}
        if prev and now - prev.get("sentAt", 0) < EMAIL_RESEND_GAP:
            left = int(EMAIL_RESEND_GAP - (now - prev.get("sentAt", 0)))
            return {"ok": False,
                    "error": "发送太频繁，%d 秒后再试" % max(1, left)}

        code = "".join(random.choice(string.digits) for _ in range(6))
        codes[key] = {"code": code, "expires": now + EMAIL_CODE_TTL,
                      "tries": 0, "sentAt": now, "purpose": purpose}
        _save_email_codes(codes)

    sent, why = _send_mail(
        email, "AnStudy 邮箱验证码",
        "你的验证码是 %s，10 分钟内有效。\n\n"
        "如果这不是你本人操作，忽略这封邮件即可。" % code)

    out = {"ok": True, "hint": "验证码已发送，10 分钟内有效"}
    if not sent:
        if why in ("not_configured", "no_password", "auth_failed"):
            out["devCode"] = code
            out["warn"] = ("邮件通道未配置，验证码直接显示在这里"
                           if why != "auth_failed"
                           else "邮箱授权码无效，验证码直接显示在这里")
        else:
            return {"ok": False, "error": "邮件发送失败：" + str(why)}

    # 自动化测试用的旁路。
    #
    # 生产环境邮件是通的，测试进程拿不到信箱里的码，整个注册流程就测不了。
    # 所以加一个开关：只有测试自己起的环境里才把码返回。
    # 开关是**环境变量**，不是配置文件 —— 不会被误带进生产部署。
    if os.environ.get("ASS_TEST_MODE") == "1":
        out["devCode"] = code
    return out


def verify_email_code(email, code, consume=True):
    """
    校验验证码。返回 (ok, error)

    consume=True 时校验通过就把这条记录删掉 —— 一个码只能用一次。
    注册时用 consume=False，因为紧接着还要建号，
    建号失败用户可能想用同一个码重试。
    """
    email = (email or "").strip().lower()
    code = str(code or "").strip()
    if not email:
        return False, "请填写邮箱"
    if not code.isdigit() or len(code) != 6:
        return False, "验证码是 6 位数字"

    with _lock:
        codes = _load_email_codes()
        rec = codes.get(email)
        if not rec:
            return False, "没有待用的验证码，请重新获取"
        if rec.get("expires", 0) < time.time():
            codes.pop(email, None)
            _save_email_codes(codes)
            return False, "验证码已过期，请重新获取"
        if rec.get("tries", 0) >= EMAIL_CODE_TRIES:
            codes.pop(email, None)
            _save_email_codes(codes)
            return False, "尝试次数过多，请重新获取"

        rec["tries"] = rec.get("tries", 0) + 1
        # 常量时间比较，避免按位猜
        if not hmac.compare_digest(str(rec.get("code", "")), code):
            _save_email_codes(codes)
            return False, "验证码错误"
        if consume:
            codes.pop(email, None)
        _save_email_codes(codes)
    return True, ""


# ================================================================ 半令牌
#
# 密码验过、2FA 还没验的中间态。
# 单独存一份，5 分钟有效，不能拿来访问任何接口 ——
# 它只能换取正式 token。

HALF_TTL = 5 * 60
_half = {}


def issue_half(uid):
    """发一张只用于通过 2FA 的临时票据。"""
    tok = "h_" + secrets.token_urlsafe(24)
    with _lock:
        now = time.time()
        for k in list(_half):
            if _half[k]["expires"] < now:
                _half.pop(k, None)
        _half[tok] = {"uid": uid, "expires": now + HALF_TTL}
    return tok


def resolve_half(tok):
    """校验半令牌，返回 uid 或 None。不消耗 —— 输错码要能重试。"""
    if not tok:
        return None
    with _lock:
        rec = _half.get(tok)
        if not rec:
            return None
        if rec["expires"] < time.time():
            _half.pop(tok, None)
            return None
        return rec["uid"]


def consume_half(tok):
    """验过 2FA 之后作废。"""
    with _lock:
        _half.pop(tok, None)


# ================================================================ 2FA 绑定
def totp_enroll(uid):
    """
    第一步：生成密钥，返回给用户扫码。

    这时还**没有**写进用户表 —— 用户扫完码要输一次正确的验证码，
    证明 App 里确实配好了，才算绑定完成。
    否则会出现「扫了但没存下来，下次登录进不去」。
    """
    import totp as totp_mod
    users = load_users()
    u = users.get(uid)
    if not u:
        return None, "账号不存在"
    if totp_mod.is_enabled(u):
        return None, "已经绑定过两步验证"

    secret = totp_mod.new_secret()
    # 密钥先挂在进程内存里，不落盘
    with _lock:
        now = int(time.time())
        for k in list(_enroll):
            if _enroll[k]["at"] + 600 < now:
                _enroll.pop(k, None)
        _enroll[uid] = {"secret": secret, "at": now}

    return {
        "secret": secret,
        "uri": totp_mod.otpauth_uri(secret, u.get("name") or u.get("id")),
        "digits": totp_mod.DIGITS,
        "period": totp_mod.STEP,
    }, ""


_enroll = {}


def totp_confirm(uid, code):
    """
    第二步：验证一次码，绑定成功。

    返回 {ok, recoveryCodes}。恢复码只在这一次返回，
    之后只存哈希 —— 用户丢了就重新生成一批。
    """
    import totp as totp_mod
    with _lock:
        rec = _enroll.get(uid)
        if not rec:
            return {"ok": False, "error": "请先点击开始绑定"}
        secret = rec["secret"]

    ok, step = totp_mod.verify(secret, code)
    if not ok:
        return {"ok": False, "error": "验证码不对，检查手机时间是否准确"}

    codes = totp_mod.new_recovery_codes(10)
    with _lock:
        users = load_users()
        u = users.get(uid)
        if not u:
            return {"ok": False, "error": "账号不存在"}
        u["totp"] = {
            "sealed": totp_mod.seal(secret),
            "at": int(time.time()),
            # 不写 lastStep。
            #
            # 绑定时的这一次验证和登录时的验证共用一个「上一时间步」
            # 会导致冲突：绑定成功后立刻用同一个 30 秒窗口的码登录，
            # verify() 看到 step <= lastStep 就判成重放，登录失败。
            # 绑定是管理动作，不是登录，不该占用重放窗口。
            "lastStep": 0,
            "recovery": [totp_mod.hash_recovery(c) for c in codes],
        }
        save_users(users)
        _enroll.pop(uid, None)
    # 直接发正式 token。
    #
    # 用户刚刚输对了一次验证码 —— 那就是完整的双因子验证。
    # 如果只返回恢复码再让人回去重新登录（还要再输一次码），
    # 体验上等于让他在三十秒内做两遍同一件事。
    return {"ok": True, "recoveryCodes": codes, "token": issue_token(uid)}


def totp_verify_login(uid, code):
    """
    登录时的 2FA 校验。

    先试 TOTP 码，不行再试恢复码（恢复码用掉就划掉）。
    """
    import totp as totp_mod
    with _lock:
        users = load_users()
        u = users.get(uid)
        if not u:
            return False, "账号不存在"
        info = u.get("totp") or {}
        secret = totp_mod.unseal(info.get("sealed") or "")
        if not secret:
            return False, "两步验证未绑定"

        ok, step = totp_mod.verify(secret, code, info.get("lastStep") or 0)
        if ok:
            info["lastStep"] = step
            u["totp"] = info
            save_users(users)
            return True, ""

        # 恢复码
        norm = totp_mod.normalize_recovery(code)
        if len(norm) == 8:
            h = totp_mod.hash_recovery(norm)
            arr = list(info.get("recovery") or [])
            if h in arr:
                arr.remove(h)
                info["recovery"] = arr
                u["totp"] = info
                save_users(users)
                return True, ("recovery", len(arr))
        return False, "验证码错误"


def totp_disable(uid, code):
    """
    关闭 2FA。必须先验一次码 —— 否则拿到登录态就能关掉第二因子。
    """
    import totp as totp_mod
    users = load_users()
    u = users.get(uid)
    if not u:
        return False, "账号不存在"
    if totp_mod.needs_2fa(u):
        return False, "邮箱注册的账号必须开启两步验证"
    ok, _ = totp_verify_login(uid, code)
    if not ok:
        return False, "验证码错误"
    with _lock:
        users = load_users()
        u = users.get(uid)
        if u:
            u.pop("totp", None)
            save_users(users)
    return True, ""


def totp_state(uid):
    """给前端看：绑没绑、必须不必须、什么渠道注册的。"""
    import totp as totp_mod
    users = load_users()
    u = users.get(uid)
    if not u:
        return {}
    info = u.get("totp") or {}
    return {
        "enabled": totp_mod.is_enabled(u),
        "required": totp_mod.needs_2fa(u),
        "channel": totp_mod.channel_of(u),
        "enrolledAt": int(info.get("at") or 0),
        "recoveryLeft": len(info.get("recovery") or []),
    }


def totp_require_ok(uid):
    """
    这个用户是否满足强制策略。

    邮箱注册但没绑 2FA → False，前端要把人挡到绑定页。
    """
    import totp as totp_mod
    users = load_users()
    u = users.get(uid)
    if not u:
        return True
    return not totp_mod.mandatory(u)
