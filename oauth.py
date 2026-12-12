# -*- coding: utf-8 -*-
r"""
OAuth 三方登录：GitHub / 微信 / QQ

统一抽象
--------
三个平台的流程一模一样，只是端点不同：
    1. 拼授权 URL，带 state（防 CSRF）
    2. 用户在平台侧同意，回调带 code
    3. 用 code 换 access_token
    4. 用 access_token 拉用户信息
    5. 找本地账号：已绑定就直接登录，未绑定就进「补充资料」流程

差异只在第 3、4 步的字段名和协议。所以抽象成一个 provider 表，
每种平台提供 authorize_url / exchange / fetch_user 三个函数。

关键决定：回调不自动建号
------------------------
本站的用户名有约束（2-16 位、过敏感词、不能重名），
第三方昵称经常是「🐟小鱼干」这种，直接拿来建号会失败或撞车。
所以首次 OAuth 登录进入「待绑定」状态：把第三方身份暂存在短时效
token 里，让用户自己填用户名和密码。填完才真正建号。

这样也避免了一个安全问题：随便谁登个 GitHub 就自动拥有一个
叫「AnxueP」的账号。

生产环境前提（不能跳过）
------------------------
GitHub  OAuth App 自己就能建，免费，几分钟。可用。
微信     需要「网站应用」资质 + 企业主体 + 审核（约 1-2 周），
        而且要备案域名。个人开发者申请不下来。
QQ       同样需要企业主体 + 备案域名，审核更严。

代码层面三个都能跑，配置在 oauth.json 里自己填 key。
没配的平台在前端直接不显示按钮 —— 避免点了报错。
"""
import base64
import hashlib
import hmac
import io
import json
import os
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
CONF_PATH = os.path.join(HERE, "data", "oauth.json")

_lock = threading.RLock()
_pending = {}          # 待绑定状态：bindToken -> {provider, ext_id, profile, at}
PENDING_TTL = 900      # 15 分钟内必须填完资料，否则作废


# ================================================================ 配置
DEFAULTS = {
    "baseUrl": "",     # 站点对外地址，如 https://anstuy.example.com
    "github": {"clientId": "", "clientSecret": ""},
    "wechat": {"appId": "", "appSecret": ""},
    "qq": {"appId": "", "appKey": ""},
}


def load():
    """读配置。文件不存在就返回默认骨架，方便用户照着填。"""
    if not os.path.isfile(CONF_PATH):
        return dict((k, dict(v) if isinstance(v, dict) else v)
                    for k, v in DEFAULTS.items())
    try:
        with io.open(CONF_PATH, encoding="utf-8") as f:
            raw = json.load(f)
    except Exception:
        return dict((k, dict(v) if isinstance(v, dict) else v)
                    for k, v in DEFAULTS.items())
    out = dict((k, dict(v) if isinstance(v, dict) else v)
               for k, v in DEFAULTS.items())
    for k, v in (raw or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k].update(v)
        else:
            out[k] = v
    return out


def save(conf):
    os.makedirs(os.path.dirname(CONF_PATH), exist_ok=True)
    with io.open(CONF_PATH, "w", encoding="utf-8", newline="\n") as f:
        json.dump(conf, f, ensure_ascii=False, indent=2)
    return True


def enabled_providers():
    """
    哪些平台配好了。

    前端靠这个决定显示哪几个按钮 —— 没配的点了只会报错，
    不如直接不显示。
    """
    c = load()
    out = []
    g = c.get("github") or {}
    if g.get("clientId") and g.get("clientSecret"):
        out.append("github")
    w = c.get("wechat") or {}
    if w.get("appId") and w.get("appSecret"):
        out.append("wechat")
    q = c.get("qq") or {}
    if q.get("appId") and q.get("appKey"):
        out.append("qq")
    return out


def _base_url(fallback=""):
    c = load()
    b = (c.get("baseUrl") or "").rstrip("/")
    return b or (fallback or "").rstrip("/")


def redirect_uri(provider, fallback_base=""):
    return _base_url(fallback_base) + "/api/oauth/" + provider + "/callback"


# ================================================================ 各平台端点
PROVIDERS = {
    "github": {
        "name": "GitHub",
        "authorize": "https://github.com/login/oauth/authorize",
        "token": "https://github.com/login/oauth/access_token",
        "user": "https://api.github.com/user",
        "emails": "https://api.github.com/user/emails",
        "scope": "read:user user:email",
    },
    "wechat": {
        "name": "微信",
        "authorize": "https://open.weixin.qq.com/connect/qrconnect",
        "token": "https://api.weixin.qq.com/sns/oauth2/access_token",
        "user": "https://api.weixin.qq.com/sns/userinfo",
        "scope": "snsapi_login",
    },
    "qq": {
        "name": "QQ",
        "authorize": "https://graph.qq.com/oauth2.0/authorize",
        "token": "https://graph.qq.com/oauth2.0/token",
        "user": "https://graph.qq.com/user/get_user_info",
        "openid": "https://graph.qq.com/oauth2.0/me",
        "scope": "get_user_info",
    },
}


# ================================================================ state
def _sign(payload):
    """
    给 state 签名。

    state 要能自证真伪：一来防 CSRF（别人伪造回调把账号绑到攻击者身上），
    二来带上发起时间和来源，回调时能校验时效。
    用 HMAC + 进程内的密钥，重启后旧 state 失效 —— 本来就是一次性的。
    """
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    b = base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii").rstrip("=")
    sig = hmac.new(_STATE_KEY, b.encode("ascii"), hashlib.sha256).hexdigest()[:16]
    return b + "." + sig


_STATE_KEY = secrets.token_bytes(32)


def _verify(state):
    if not state or "." not in state:
        return None
    b, _, sig = state.rpartition(".")
    want = hmac.new(_STATE_KEY, b.encode("ascii"), hashlib.sha256).hexdigest()[:16]
    if not hmac.compare_digest(sig, want):
        return None
    try:
        pad = "=" * (-len(b) % 4)
        raw = base64.urlsafe_b64decode(b + pad).decode("utf-8")
        data = json.loads(raw)
    except Exception:
        return None
    if int(data.get("at", 0)) + PENDING_TTL < int(time.time()):
        return None
    return data


def make_state(provider, mode="login", uid=""):
    """
    mode: login（登录）| bind（已登录用户绑定第三方，未实现，留位）
    """
    return _sign({"p": provider, "m": mode, "u": uid,
                  "at": int(time.time()), "n": secrets.token_hex(8)})


def parse_state(state):
    return _verify(state)


# ================================================================ 授权 URL
def authorize_url(provider, fallback_base="", mode="login", uid=""):
    p = PROVIDERS.get(provider)
    if not p:
        return None, "不支持的平台"
    c = load()
    state = make_state(provider, mode, uid)
    ru = redirect_uri(provider, fallback_base)

    if provider == "github":
        q = {
            "client_id": (c["github"] or {}).get("clientId", ""),
            "redirect_uri": ru,
            "scope": p["scope"],
            "state": state,
            "allow_signup": "true",
        }
    elif provider == "wechat":
        q = {
            "appid": (c["wechat"] or {}).get("appId", ""),
            "redirect_uri": ru,
            "response_type": "code",
            "scope": p["scope"],
            "state": state,
        }
        # 微信要求 URL 结尾带 #wechat_redirect
        return p["authorize"] + "?" + urllib.parse.urlencode(q) + "#wechat_redirect", ""
    else:  # qq
        q = {
            "response_type": "code",
            "client_id": (c["qq"] or {}).get("appId", ""),
            "redirect_uri": ru,
            "state": state,
            "scope": p["scope"],
        }
    return p["authorize"] + "?" + urllib.parse.urlencode(q), ""


# ================================================================ HTTP
def _get(url, headers=None, timeout=20):
    req = urllib.request.Request(url)
    req.add_header("User-Agent", "AnStudy-OAuth/1.0")
    req.add_header("Accept", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def _post(url, data, headers=None, timeout=20):
    body = data.encode("utf-8") if isinstance(data, str) else data
    req = urllib.request.Request(url, data=body, method="POST")
    req.add_header("User-Agent", "AnStudy-OAuth/1.0")
    req.add_header("Accept", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


# ================================================================ 交换
def exchange(provider, code, fallback_base=""):
    """
    用 code 换用户信息。

    返回 (ok, data, error)
      data = {extId, name, avatar, email}

    三个平台的返回格式差别很大，全在这里吸收掉，
    上层拿到的永远是同一个结构。
    """
    p = PROVIDERS.get(provider)
    if not p:
        return False, None, "不支持的平台"
    c = load()
    ru = redirect_uri(provider, fallback_base)
    try:
        if provider == "github":
            tok = json.loads(_post(
                p["token"],
                urllib.parse.urlencode({
                    "client_id": (c["github"] or {}).get("clientId", ""),
                    "client_secret": (c["github"] or {}).get("clientSecret", ""),
                    "code": code, "redirect_uri": ru,
                }),
                {"Content-Type": "application/x-www-form-urlencoded"}))
            at = tok.get("access_token")
            if not at:
                return False, None, "GitHub 未返回 access_token：%s" % (
                    tok.get("error_description") or tok.get("error") or "未知")
            u = json.loads(_get(p["user"], {"Authorization": "Bearer " + at}))
            email = u.get("email") or ""
            if not email:
                # 邮箱可能是私有的，单独拉一次 /user/emails
                try:
                    ems = json.loads(_get(p["emails"],
                                          {"Authorization": "Bearer " + at}))
                    for e in ems:
                        if e.get("primary") and e.get("verified"):
                            email = e.get("email") or ""
                            break
                except Exception:
                    pass
            return True, {
                "extId": str(u.get("id") or ""),
                "name": u.get("name") or u.get("login") or "",
                "login": u.get("login") or "",
                "avatar": u.get("avatar_url") or "",
                "email": email,
            }, ""

        if provider == "wechat":
            q = urllib.parse.urlencode({
                "appid": (c["wechat"] or {}).get("appId", ""),
                "secret": (c["wechat"] or {}).get("appSecret", ""),
                "code": code, "grant_type": "authorization_code",
            })
            tok = json.loads(_get(p["token"] + "?" + q))
            at = tok.get("access_token")
            oid = tok.get("openid")
            if not at or not oid:
                return False, None, "微信未返回 token：%s" % (
                    tok.get("errmsg") or tok.get("errcode") or "未知")
            q2 = urllib.parse.urlencode({
                "access_token": at, "openid": oid, "lang": "zh_CN"})
            u = json.loads(_get(p["user"] + "?" + q2))
            if u.get("errcode"):
                return False, None, "微信取用户信息失败：%s" % u.get("errmsg")
            return True, {
                "extId": oid,
                # 微信昵称可能是表情或生僻字，这里只做透传，校验在上层
                "name": u.get("nickname") or "",
                "login": "",
                "avatar": u.get("headimgurl") or "",
                "email": "",
                "unionId": u.get("unionid") or "",
            }, ""

        # qq
        q = urllib.parse.urlencode({
            "grant_type": "authorization_code",
            "client_id": (c["qq"] or {}).get("appId", ""),
            "client_secret": (c["qq"] or {}).get("appKey", ""),
            "code": code, "redirect_uri": ru, "fmt": "json",
        })
        raw = _get(p["token"] + "?" + q)
        try:
            tok = json.loads(raw)
        except Exception:
            # QQ 偶尔返回 form 格式
            tok = dict(urllib.parse.parse_qsl(raw))
        at = tok.get("access_token")
        if not at:
            return False, None, "QQ 未返回 access_token：%s" % (
                tok.get("error_description") or raw[:120])
        # 先拿 openid
        me = _get(p["openid"] + "?" + urllib.parse.urlencode({"access_token": at}))
        # 返回是 callback( {...} ); 这种 JSONP
        s0, s1 = me.find("{"), me.rfind("}")
        if s0 < 0 or s1 < 0:
            return False, None, "QQ 未返回 openid"
        me = json.loads(me[s0:s1 + 1])
        oid = me.get("openid")
        if not oid:
            return False, None, "QQ openid 为空"
        q3 = urllib.parse.urlencode({
            "access_token": at,
            "oauth_consumer_key": (c["qq"] or {}).get("appId", ""),
            "openid": oid, "format": "json",
        })
        u = json.loads(_get(p["user"] + "?" + q3))
        if str(u.get("ret", 0)) != "0":
            return False, None, "QQ 取用户信息失败：%s" % u.get("msg")
        return True, {
            "extId": oid,
            "name": u.get("nickname") or "",
            "login": "",
            "avatar": u.get("figureurl_qq_2") or u.get("figureurl_qq_1") or "",
            "email": "",
        }, ""

    except urllib.error.HTTPError as e:
        return False, None, "平台返回 %s" % e.code
    except Exception as e:
        return False, None, "请求失败：%s" % str(e)[:80]


# ================================================================ 待绑定
def make_pending(provider, profile):
    """回调成功后先挂起，等用户填完用户名密码再建号。"""
    with _lock:
        # 顺手清掉过期的
        now = int(time.time())
        for k in list(_pending):
            if _pending[k]["at"] + PENDING_TTL < now:
                _pending.pop(k, None)
        tok = "ob_" + secrets.token_urlsafe(24)
        _pending[tok] = {
            "provider": provider,
            "profile": profile,
            "at": now,
        }
        return tok


def peek_pending(tok):
    with _lock:
        item = _pending.get(tok)
        if not item:
            return None
        if item["at"] + PENDING_TTL < int(time.time()):
            _pending.pop(tok, None)
            return None
        return dict(item)


def take_pending(tok):
    """取走并从表里删掉 —— 一次性，防止同一个 token 建两个号。"""
    with _lock:
        item = _pending.pop(tok, None)
        if not item:
            return None
        if item["at"] + PENDING_TTL < int(time.time()):
            return None
        return dict(item)


def clear_pending():
    """测试用。"""
    with _lock:
        _pending.clear()
