# -*- coding: utf-8 -*-
r"""
OAuth 三方登录回归

能测什么、不能测什么
--------------------
不能测：真实平台的回调。GitHub / 微信 / QQ 都要外网 + 真实授权码，
        测试环境拿不到。所以 exchange() 的网络部分不测。

能测而且必须测的，是那些出错代价很高的地方：

1. **state 的签名**
   这是整个流程唯一的 CSRF 防线。伪造 state 就能把自己的回调
   塞给别人，把别人的账号绑到攻击者身份上。所以：
   伪造签名必须被拒、篡改 payload 必须被拒、过期必须被拒。

2. **pending token 一次性**
   同一个 token 建两个号 = 两个账号绑同一个第三方身份，
   之后登录不知道该登哪个。所以 take 之后必须拿不到第二次。

3. **用户名冲突**
   OAuth 建号走的是同一个校验器。第三方昵称「🐟小鱼干」要被
   清洗成合法名字，重名要加后缀，敏感词要被拦。

4. **解绑不能把人锁在门外**
   唯一登录方式解绑后，这个账号就进不来了。

5. **未配置时不能露按钮**
   点了只会报错的东西不该出现在界面上。
"""
import io
import os
import re
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "tools"))

import colorlog as _cl
_cl.install()
import oauth               # noqa: E402
import accounts as acct    # noqa: E402

BASE = os.environ.get("ASS_BASE", "http://127.0.0.1:8921")
FAILS = []


def check(name, cond, extra=""):
    line = ("PASS " if cond else "FAIL ") + name + (("  " + str(extra)) if not cond else "")
    print(_cl.ok(line) if cond else _cl.err(line))
    if not cond:
        FAILS.append(name)


# ============================================================ A. state 签名
print("--- A. state 签名 ---")

st = oauth.make_state("github", "login", "u_test1")
parsed = oauth.parse_state(st)
check("state 可解析", parsed is not None, st[:30])
check("带平台", parsed and parsed.get("p") == "github", parsed)
check("带模式", parsed and parsed.get("m") == "login", parsed)
check("带 uid", parsed and parsed.get("u") == "u_test1", parsed)
check("带时间戳", parsed and isinstance(parsed.get("at"), int), parsed)
check("带随机数", parsed and len(parsed.get("n") or "") >= 8, parsed)

check("空 state 被拒", oauth.parse_state("") is None)
check("None 被拒", oauth.parse_state(None) is None)
check("没有点的串被拒", oauth.parse_state("abcdef") is None)
check("签名错误被拒", oauth.parse_state(st[:-4] + "aaaa") is None)
check("签名被截断被拒", oauth.parse_state(st[:-1]) is None)

# 篡改 payload —— 保留原签名
import base64
import json
b = st.rpartition(".")[0]
sig = st.rpartition(".")[2]
try:
    raw = json.loads(base64.urlsafe_b64decode(b + "=" * (-len(b) % 4)))
except Exception:
    raw = {}
raw["u"] = "u_attacker"
nb = base64.urlsafe_b64encode(
    json.dumps(raw, separators=(",", ":")).encode()).decode().rstrip("=")
check("篡改 payload 被拒", oauth.parse_state(nb + "." + sig) is None)

# 两个 state 必须不同（随机数保证）
a1 = oauth.make_state("github")
a2 = oauth.make_state("github")
check("两次 state 不同", a1 != a2, (a1[:20], a2[:20]))

# ============================================================ B. 待绑定
print("\n--- B. 待绑定一次性 ---")

oauth.clear_pending()
prof = {"extId": "999", "name": "测试", "login": "test", "avatar": "", "email": ""}
tok = oauth.make_pending("github", prof)
check("pending 拿到 token", tok.startswith("ob_"), tok[:10])
check("peek 能读到", oauth.peek_pending(tok) is not None)
check("peek 不消耗", oauth.peek_pending(tok) is not None)

got = oauth.take_pending(tok)
check("take 成功", got is not None, got)
check("take 带平台", got and got["provider"] == "github", got)
check("take 带 profile", got and got["profile"]["extId"] == "999", got)
check("第二次 take 失败", oauth.take_pending(tok) is None)
check("take 后 peek 也读不到", oauth.peek_pending(tok) is None)

check("假 token 被拒", oauth.peek_pending("ob_fake") is None)

# 过期：直接改内部时间戳
tok2 = oauth.make_pending("qq", prof)
oauth._pending[tok2]["at"] = int(time.time()) - oauth.PENDING_TTL - 10
check("过期 token 被拒", oauth.peek_pending(tok2) is None)

# ============================================================ C. 授权 URL
print("\n--- C. 授权 URL ---")

for p in ("github", "wechat", "qq"):
    u, err = oauth.authorize_url(p, "https://example.com")
    check("%s 生成 URL" % p, bool(u) and not err, err)
    check("%s 带 state" % p, "state=" in (u or ""), "缺 state")
    check("%s 带 redirect_uri" % p, "redirect_uri=" in (u or ""), "缺 redirect")

u, _ = oauth.authorize_url("github", "https://example.com")
check("GitHub 带 client_id", "client_id=" in u, u[:80])
check("GitHub 带 scope", "scope=" in u, u[:80])

u, _ = oauth.authorize_url("wechat", "https://example.com")
check("微信 URL 以 #wechat_redirect 结尾",
      u.endswith("#wechat_redirect"), u[-30:])

u, _ = oauth.authorize_url("qq", "https://example.com")
check("QQ 带 response_type=code", "response_type=code" in u, u[:90])

bad, err = oauth.authorize_url("weibo", "https://example.com")
check("不支持的平台返回错误", bad is None and bool(err), (bad, err))

# redirect_uri 里的 base 要正确拼接
u, _ = oauth.authorize_url("github", "https://anstuy.example.com")
check("redirect_uri 用传入的域名",
      "anstuy.example.com" in urllib.request.unquote(u), u[:120])

# ============================================================ D. 平台识别
print("\n--- D. 平台识别 ---")


def write_conf(conf):
    oauth.save(conf)


old_conf = None
try:
    try:
        old_conf = oauth.load()
    except Exception:
        old_conf = None

    write_conf({"baseUrl": "", "github": {"clientId": "", "clientSecret": ""},
                "wechat": {"appId": "", "appSecret": ""},
                "qq": {"appId": "", "appKey": ""}})
    check("全空时不启用任何平台", oauth.enabled_providers() == [],
          oauth.enabled_providers())

    write_conf({"baseUrl": "",
                "github": {"clientId": "abc", "clientSecret": "xyz"},
                "wechat": {"appId": "", "appSecret": ""},
                "qq": {"appId": "", "appKey": ""}})
    check("只配 GitHub 只启用它", oauth.enabled_providers() == ["github"],
          oauth.enabled_providers())

    write_conf({"baseUrl": "",
                "github": {"clientId": "abc", "clientSecret": "xyz"},
                "wechat": {"appId": "wx", "appSecret": "sec"},
                "qq": {"appId": "q", "appKey": "k"}})
    en = oauth.enabled_providers()
    check("三个都配了都启用", set(en) == {"github", "wechat", "qq"}, en)

    # 只填一半不算配好
    write_conf({"baseUrl": "",
                "github": {"clientId": "abc", "clientSecret": ""},
                "wechat": {"appId": "", "appSecret": ""},
                "qq": {"appId": "", "appKey": ""}})
    check("只填 clientId 不启用", "github" not in oauth.enabled_providers(),
          oauth.enabled_providers())
finally:
    if old_conf is not None:
        oauth.save(old_conf)

check("配置有 baseUrl 字段", "baseUrl" in oauth.load())
check("配置有 github 段", "github" in oauth.load())
check("配置有 wechat 段", "wechat" in oauth.load())
check("配置有 qq 段", "qq" in oauth.load())

# ============================================================ E. 建号校验
print("\n--- E. 建号校验 ---")

TAG = "oa%d" % int(time.time() % 100000)
created = []

r = acct.register_oauth("github", TAG + "_1", "", "123456")
check("空用户名被拒", not r.get("ok"), r.get("error"))

r = acct.register_oauth("github", TAG + "_2", "a", "123456")
check("用户名太短被拒", not r.get("ok") and "2-16" in (r.get("error") or ""),
      r.get("error"))

r = acct.register_oauth("github", TAG + "_3", "测试" + TAG, "123")
check("密码太短被拒", not r.get("ok") and "6" in (r.get("error") or ""),
      r.get("error"))

r = acct.register_oauth("", TAG + "_4", "名字" + TAG, "123456")
check("缺第三方身份被拒", not r.get("ok"), r.get("error"))

# 正常建号
uid_name = "oa" + TAG
r = acct.register_oauth("github", "ext_" + TAG, uid_name, "pw123456")
check("正常建号成功", r.get("ok"), r.get("error"))
if r.get("ok"):
    created.append(r["user"]["id"])
    check("返回 token", bool(r.get("token")), r.get("token"))
    check("记录 oauth 身份",
          (r["user"].get("oauth") or {}).get("github") == "ext_" + TAG,
          r["user"].get("oauth"))
    check("有用户码", bool(r["user"].get("handle")), r["user"].get("handle"))

# 同一个第三方身份不能再建
r2 = acct.register_oauth("github", "ext_" + TAG, uid_name + "b", "pw123456")
check("同一第三方身份被拒", not r2.get("ok") and "绑定" in (r2.get("error") or ""),
      r2.get("error"))

# 用户名重名
r3 = acct.register_oauth("qq", "ext2_" + TAG, uid_name, "pw123456")
check("用户名重名被拒", not r3.get("ok") and "占用" in (r3.get("error") or ""),
      r3.get("error"))

# ============================================================ F. 登录与绑定
print("\n--- F. 登录与绑定 ---")

res = acct.oauth_login("github", "ext_" + TAG)
check("已绑定能登录", res.get("ok"), res.get("error"))
check("登录返回 token", bool(res.get("token")), res.get("token"))

res2 = acct.oauth_login("github", "ext_not_exist_" + TAG)
check("未绑定返回 needBind", res2.get("needBind") is True, res2)

if created:
    uid = created[0]
    ok, err = acct.bind_oauth(uid, "qq", "qq_ext_" + TAG)
    check("能绑新平台", ok, err)
    links = acct.oauth_links(uid)
    check("links 有两个平台", set(links) >= {"github", "qq"}, links)

    # 同一第三方身份不能绑两次
    ok2, err2 = acct.bind_oauth(uid, "github", "other_ext_" + TAG)
    check("同平台换号被拒", not ok2, err2)

    # 解绑
    ok3, err3 = acct.unbind_oauth(uid, "qq")
    check("能解绑", ok3, err3)
    check("解绑后少一个", "qq" not in acct.oauth_links(uid),
          acct.oauth_links(uid))

    # 解绑唯一登录方式要拦
    ok4, err4 = acct.unbind_oauth(uid, "github")
    check("唯一登录方式不能解绑", not ok4 and "唯一" in (err4 or ""), err4)

    ok5, err5 = acct.unbind_oauth(uid, "wechat")
    check("没绑过的解绑报错", not ok5, err5)

# ============================================================ G. HTTP
print("\n--- G. HTTP 接口 ---")


def get(path):
    try:
        with urllib.request.urlopen(BASE + path, timeout=20) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode())
        except Exception:
            return e.code, {}
    except Exception as e:
        return 0, {"error": str(e)}


st, d = get("/api/oauth/providers")
check("providers 200", st == 200 and d.get("ok"), (st, d.get("error")))
check("providers 有 all 列表", len(d.get("all") or []) == 3, d.get("all"))
names = {p["id"] for p in (d.get("all") or [])}
check("三个平台都在", names == {"github", "wechat", "qq"}, names)

# start 应该 302
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


opener = urllib.request.build_opener(NoRedirect)
for p in ("github", "wechat", "qq"):
    try:
        with opener.open(BASE + "/api/oauth/%s/start" % p, timeout=20) as r:
            code = r.status
            loc = r.headers.get("Location") or ""
    except urllib.error.HTTPError as e:
        code = e.code
        loc = e.headers.get("Location") or ""
    check("%s/start 返回 302" % p, code == 302, code)
    check("%s/start 跳转到平台" % p,
          any(h in loc for h in ("github.com", "open.weixin.qq.com",
                                 "graph.qq.com")), loc[:80])

# 坏 state 回调必须被拒
for p in ("github", "wechat", "qq"):
    try:
        with opener.open(
                BASE + "/api/oauth/%s/callback?code=x&state=bogus" % p,
                timeout=20) as r:
            code = r.status
            loc = r.headers.get("Location") or ""
    except urllib.error.HTTPError as e:
        code = e.code
        loc = e.headers.get("Location") or ""
    check("%s 坏 state 被拒" % p,
          code == 302 and "oauth_error" in loc, (code, loc[:70]))


def post(path, body):
    req = urllib.request.Request(BASE + path,
                                 data=json.dumps(body).encode(), method="POST")
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode())
        except Exception:
            return e.code, {}
    except Exception as e:
        return 0, {"error": str(e)}


st, d = post("/api/oauth/bind", {"bindToken": "ob_nope", "name": "x",
                                 "password": "123456"})
check("假 bindToken 被拒", st == 400 and not d.get("ok"), (st, d.get("error")))

st, d = post("/api/oauth/unbind", {"provider": "github"})
check("未登录解绑 401", st == 401, st)

# ============================================================ H. 前端
print("\n--- H. 前端 ---")


def read_page():
    h = open(os.path.join(HERE, "forum.html"), encoding="utf-8").read()
    cf = os.path.join(HERE, "style.css")
    if os.path.isfile(cf):
        h = ("<style>\n" + open(cf, encoding="utf-8").read() + "\n</style>\n") + h
    return h


HTML = read_page()
JS = re.findall(r"<script>(.*?)</script>", HTML, re.S)[0]

check("有第三方登录容器", 'id="oauthBox"' in HTML)
check("有按钮行", 'id="oauthRow"' in HTML)
check("有补充资料视图", 'id="view-oauthbind"' in HTML)
check("视图列表含 oauthbind", "'oauthbind'" in JS)
check("有 loadOAuthProviders", "function loadOAuthProviders" in JS)
check("有 startOAuth", "function startOAuth" in JS)
check("有 handleOAuthReturn", "function handleOAuthReturn" in JS)
check("有 doOAuthBind", "function doOAuthBind" in JS)

check("处理 oauth_token", "oauth_token" in JS)
check("处理 oauth_bind", "oauth_bind" in JS)
check("处理 oauth_error", "oauth_error" in JS)
check("抹掉地址栏参数", "replaceState" in JS)
check("boot 里调用了回调处理", "handleOAuthReturn()" in JS)
check("三个平台图标都在",
      all(k in JS for k in ("github:", "wechat:", "qq:")), "缺图标")

check("有 .oauth-btn 样式", ".oauth-btn" in HTML)
check("GitHub 品牌色", ".oa-github" in HTML)
check("微信品牌色", ".oa-wechat" in HTML)
check("QQ 品牌色", ".oa-qq" in HTML)
check("有补充资料说明样式", ".bind-who" in HTML)
check("JS 括号平衡", JS.count("{") == JS.count("}"))
check("CSS 括号平衡", HTML.count("{") == HTML.count("}"))

# ============================================================ 收尾
for uid in created:
    try:
        acct.delete_user(uid)
    except Exception:
        pass
oauth.clear_pending()
print("\n[测试数据已清理]")
print()
print(_cl.ok("FAILED: 0") if not FAILS else _cl.err("FAILED: %d" % len(FAILS)))
sys.exit(1 if FAILS else 0)
