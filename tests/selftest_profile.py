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
"""个人中心 + 设置 回归"""
import json
import os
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


S = uuid.uuid4().hex[:6]
NAME = "prof_" + S
creds = []
st, r = call("POST", "/api/auth/register",
             {"name": NAME, "password": "pw123456", "email": NAME + "@e.com",
              "handle": "prof" + S})
TOK = r.get("token")
creds.append(NAME)
check("注册", r.get("ok"), r)
UID = (r.get("user") or {}).get("id")
ORIG_HANDLE = (r.get("user") or {}).get("handle")

# 再注册一个账号，专门用来占「已被使用」的名字。
# 不能硬编码 AnxueP —— 那是本机账号，CI 里不存在，
# 改名不会被拒，后面一串断言全挂。
TAKEN = "taken_" + S
st2, r2 = call("POST", "/api/auth/register",
               {"name": TAKEN, "password": "pw123456",
                "email": TAKEN + "@e.com", "handle": "tkn" + S})
creds.append(TAKEN)

# ============================================================ A. 资料字段
print("\n--- A. 资料字段 ---")
st, r = call("GET", "/api/auth/me", token=TOK)
u = r.get("user") or {}
check("有 avatar 字段", "avatar" in u, list(u))
check("avatar 默认空", u.get("avatar") == "", u.get("avatar"))
check("有 bio 字段", "bio" in u)
check("有 theme 字段", u.get("theme") == "auto", u.get("theme"))
check("有 settings", isinstance(u.get("settings"), dict), u.get("settings"))
check("有 createdAt", bool(u.get("createdAt")), u.get("createdAt"))

# ============================================================ B. 改资料
print("\n--- B. 修改资料 ---")
st, r = call("POST", "/api/me/profile",
             {"bio": "我在准备考研，多多指教"}, token=TOK)
check("改简介成功", r.get("ok"), r)
check("简介已保存", (r.get("user") or {}).get("bio") == "我在准备考研，多多指教",
      (r.get("user") or {}).get("bio"))

st, r = call("POST", "/api/me/profile", {"bio": "长" * 121}, token=TOK)
check("简介超 120 字被拒", not r.get("ok"), r)

st, r = call("POST", "/api/me/profile", {"bio": "长" * 120}, token=TOK)
check("简介正好 120 字可以", r.get("ok"), r.get("error"))

# 头像
TINY = ("data:image/jpeg;base64,"
        "/9j/4AAQSkZJRgABAQEAYABgAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0a"
        "HBwgJC4nICIsIxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/wAALCAABAAEBAREA/8QAFAABAAAAAAAA"
        "AAAAAAAAAAAACf/EABQQAQAAAAAAAAAAAAAAAAAAAAD/2gAIAQEAAD8AKp//2Q==")
st, r = call("POST", "/api/me/profile", {"avatar": TINY}, token=TOK)
check("设置头像成功", r.get("ok"), r)
check("头像已保存", (r.get("user") or {}).get("avatar") == TINY)

st, r = call("POST", "/api/me/profile", {"avatar": "javascript:alert(1)"}, token=TOK)
check("非法头像被拒", not r.get("ok"), r)

st, r = call("POST", "/api/me/profile", {"avatar": "http://evil.com/a.png"}, token=TOK)
check("外链头像被拒", not r.get("ok"), r)

st, r = call("POST", "/api/me/profile", {"avatar": "data:image/png;base64," + "A" * 500000}, token=TOK)
check("超大头像被拒", not r.get("ok"), r)

# 主题
for t in ("light", "dark", "auto"):
    st, r = call("POST", "/api/me/profile", {"theme": t}, token=TOK)
    check("主题 %s 可以" % t, r.get("ok"), r)
st, r = call("POST", "/api/me/profile", {"theme": "rainbow"}, token=TOK)
check("非法主题被拒", not r.get("ok"), r)

# 设置
st, r = call("POST", "/api/me/profile",
             {"settings": {"compact": True, "reduceMotion": False}}, token=TOK)
check("保存设置成功", r.get("ok"), r)
check("设置值正确", (r.get("user") or {}).get("settings") == {"compact": True, "reduceMotion": False},
      (r.get("user") or {}).get("settings"))

st, r = call("POST", "/api/me/profile", {"settings": {"x": "不是布尔"}}, token=TOK)
check("设置被强制成布尔", r.get("ok") and (r.get("user") or {}).get("settings") == {"x": True},
      (r.get("user") or {}).get("settings"))

# 不支持的字段
st, r = call("POST", "/api/me/profile", {"handle": "hack"}, token=TOK)
check("不能通过 profile 改用户码", not r.get("ok"), r)
st, r = call("POST", "/api/me/profile", {"role": "admin"}, token=TOK)
check("不能改角色", not r.get("ok"), r)

st, r = call("POST", "/api/me/profile", {"bio": "x"})
check("未登录不能改", st == 401, st)

# ============================================================ C. 改名
print("\n--- C. 改名 ---")
NEWNAME = "改名" + S
st, r = call("POST", "/api/me/rename", {"name": NEWNAME}, token=TOK)
check("中文名可以", r.get("ok"), r)
check("名字已变", (r.get("user") or {}).get("name") == NEWNAME, (r.get("user") or {}).get("name"))
creds.append(NEWNAME)
check("改名后用户码不变", (r.get("user") or {}).get("handle") == ORIG_HANDLE,
      (r.get("user") or {}).get("handle"))

st, r = call("POST", "/api/me/rename", {"name": ""}, token=TOK)
check("空名字被拒", not r.get("ok"), r)
st, r = call("POST", "/api/me/rename", {"name": "a"}, token=TOK)
check("1 个字被拒", not r.get("ok"), r)
st, r = call("POST", "/api/me/rename", {"name": "玩" * 5}, token=TOK)
check("含禁词被拒", not r.get("ok"), r)
check("禁词提示说明了原因", "游戏" in (r.get("error") or "") or "学习" in (r.get("error") or ""),
      r.get("error"))
st, r = call("POST", "/api/me/rename", {"name": TAKEN}, token=TOK)
check("重名被拒", not r.get("ok"), r)
st, r = call("POST", "/api/me/rename", {"name": "ab" * 11}, token=TOK)
check("超 20 位被拒", not r.get("ok"), r)

# 用新名字能登录
st, r = call("POST", "/api/auth/login", {"name": NEWNAME, "password": "pw123456"})
check("能用新名字登录", r.get("ok"), r)
st, r = call("POST", "/api/auth/login", {"name": NAME, "password": "pw123456"})
check("旧名字登不进", not r.get("ok"), r)
# 用户码还能登
st, r = call("POST", "/api/auth/login", {"name": "@" + ORIG_HANDLE, "password": "pw123456"})
check("用户码仍能登录", r.get("ok"), r)

# ============================================================ D. 用户码锁死
print("\n--- D. 用户码改不了 ---")
st, r = call("POST", "/api/me/handle", {"handle": "newhandle" + S}, token=TOK)
check("带 token 改用户码被拒", not r.get("ok") or st == 404,
      (st, r.get("error")))
st, r = call("GET", "/api/auth/me", token=TOK)
check("用户码确实没变", (r.get("user") or {}).get("handle") == ORIG_HANDLE,
      (r.get("user") or {}).get("handle"))

# ============================================================ E. 改密码
print("\n--- E. 改密码 ---")
st, r = call("POST", "/api/me/password",
             {"current": "wrong", "new": "newpw123"}, token=TOK)
check("当前密码错被拒", not r.get("ok"), r)
st, r = call("POST", "/api/me/password",
             {"current": "pw123456", "new": "123"}, token=TOK)
check("新密码太短被拒", not r.get("ok"), r)
st, r = call("POST", "/api/me/password",
             {"current": "pw123456", "new": "pw123456"}, token=TOK)
check("新旧相同被拒", not r.get("ok"), r)
st, r = call("POST", "/api/me/password",
             {"current": "pw123456", "new": "newpw123"}, token=TOK)
check("改密码成功", r.get("ok"), r)
st, r = call("POST", "/api/auth/login", {"name": NEWNAME, "password": "newpw123"})
check("新密码能登录", r.get("ok"), r)
st, r = call("POST", "/api/auth/login", {"name": NEWNAME, "password": "pw123456"})
check("旧密码登不进", not r.get("ok"), r)

# ============================================================ F. 统计
print("\n--- F. 我的数据 ---")
st, r = call("GET", "/api/me/stats", token=TOK)
check("研究接口可用", r.get("ok"), r)
check("有 postCount", "postCount" in r, r)
check("有 replyCount", "replyCount" in r, r)
st, r = call("GET", "/api/me/stats")
check("未登录被拒", st == 401, st)

# ============================================================ G. 前端
print("\n--- G. 前端 ---")
for vid in ("view-profile", "view-settings"):
    check("有 %s 视图" % vid, 'id="%s"' % vid in HTML)
for eid in ("pfAvatar", "pfRename", "pfBio", "pfHandleLocked", "btnSaveProfile",
            "btnChangePw", "btnPickAvatar", "pfAvatarFile"):
    check("个人中心有 %s" % eid, 'id="%s"' % eid in HTML)
for eid in ("segTheme", "swReduceMotion", "swCompact", "swShowContact",
            "btnGoProfile", "btnLogout2"):
    check("设置有 %s" % eid, 'id="%s"' % eid in HTML)
check("顶栏头像可点击", 'id="btnMyProfile"' in HTML)
check("更多菜单有个人中心", "mmProfile" in HTML)
check("更多菜单有设置", "mmSettings" in HTML)
check("show() 认得 profile", "'profile'" in HTML.split("function show(")[1][:600])
check("show() 认得 settings", "'settings'" in HTML.split("function show(")[1][:600])
check("头像是圆形裁剪", "border-radius: 50%" in HTML)
check("头像压缩到 256", "const S = 256" in HTML)
check("有简介字数限制", "maxlength=\"120\"" in HTML)
check("用户码显示锁定标记", "lock-tag" in HTML)
check("有改密码入口", "/api/me/password" in HTML)
check("主题存本地", "anstudy.theme" in HTML)
check("侧栏卡片用真实类名 panel glass", "panel glass" in HTML and "side-card" not in HTML)
check("个人中心工具栏不贴顶栏", "#view-profile > .toolbar" in HTML)
check("顶栏头像显示头像图", "state.me.avatar" in HTML)
check("头像为圆形", ".av-big" in HTML)

check("系统主题变化只影响 auto",
      "matchMedia('(prefers-color-scheme: dark)').addEventListener" in HTML
      and "currentTheme() === 'auto'" in HTML)

# ============================================================ 清理
users = acct.load_users()
for uid, u in list(users.items()):
    if u.get("name") in creds:
        users.pop(uid)
acct.save_users(users)

print()
print("FAILED: %d" % len(FAILS))
sys.exit(1 if FAILS else 0)
