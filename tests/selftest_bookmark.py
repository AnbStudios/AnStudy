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
r"""
收藏（干货夹）回归

A. 数据层：表结构 + 增删查
B. 接口：三个端点 + 鉴权 + 幂等
C. 前端：按钮、列表、空状态
D. 隐私：收藏必须是私有的
"""
import io
import json
import os
import re
import sys
import urllib.error
import urllib.request
import uuid

# 用脚本自身所在目录，别写死本机路径
import colorlog as _cl
_cl.install()
import colorlog as cl   # noqa: E402

import db              # noqa: E402
import forum as fm     # noqa: E402

ROOT = HERE
DB_SRC = io.open(os.path.join(ROOT, "db.py"), encoding="utf-8").read()
SERVE = io.open(os.path.join(ROOT, "serve.py"), encoding="utf-8").read()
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
JS = re.findall(r"<script>(.*?)</script>", HTML, re.S)[0]
CSS = HTML[HTML.find("<style>"):HTML.find("</style>")]
BASE = os.environ.get("ASS_BASE", "http://127.0.0.1:8921")
FAILS = []


def check(name, cond, extra=""):
    line = ("PASS " if cond else "FAIL ") + name + (("  " + str(extra)) if not cond else "")
    print(cl.ok(line) if cond else cl.err(line))
    if not cond:
        FAILS.append(name)


def call(method, path, body=None, token=None):
    data = None
    if body is not None:
        data = json.dumps(body).encode()
    r = urllib.request.Request(BASE + path, data=data, method=method)
    r.add_header("Content-Type", "application/json")
    if token:
        r.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(r, timeout=40) as x:
            return x.status, json.loads(x.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except Exception:
            return e.code, {}
    except Exception as e:
        return 0, {"error": str(e)}


# ============================================================ A. 数据层（静态）
print("--- A. 数据结构 ---")
check("有 bookmarks 表", "CREATE TABLE IF NOT EXISTS bookmarks" in DB_SRC)
check("复合主键防重复", re.search(
    r"CREATE TABLE IF NOT EXISTS bookmarks[\s\S]{0,300}PRIMARY KEY \(uid, postId\)",
    DB_SRC) is not None)
check("有 uid 索引（列表查询要快）", "idx_bookmarks_uid" in DB_SRC)
# 只检查真正的代码：去掉 Python 注释(#) 和 SQL 注释(--)
_db_code = "\n".join(
    l for l in DB_SRC.split("\n")
    if not l.strip().startswith("#") and not l.strip().startswith("--"))
check("posts 表不加收藏计数（私有数据）",
      "bookmarkCount" not in _db_code)
for fn in ("add_bookmark", "remove_bookmark", "is_bookmarked",
           "bookmarked_ids", "list_bookmarks", "count_bookmarks"):
    check("有函数 %s" % fn, ("def %s(" % fn) in DB_SRC)

# ============================================================ B. 接口
print("\n--- B. 接口 ---")
S = uuid.uuid4().hex[:6]
NAME = "bmr_" + S
st, r = call("POST", "/api/auth/register",
             {"name": NAME, "password": "pw123456",
              "email": NAME + "@e.com", "handle": "bmr" + S})
TOK = r.get("token")
check("注册测试账号", bool(TOK), r)

pids = []
for i in (1, 2, 3):
    st, r = call("POST", "/api/post", {
        "title": "收藏回归帖 %d" % i,
        "body": "第 %d 篇测试收藏的帖子，内容是导数的几何意义与二阶导数的应用场景。" % i,
        "category": "math", "tags": ["导数"]}, TOK)
    if r.get("ok"):
        pids.append(r["post"]["id"])
check("造出 3 篇帖子", len(pids) == 3, pids)

# 收藏
st, r = call("POST", "/api/bookmark", {"postId": pids[0], "on": True}, TOK)
check("收藏成功", st == 200 and r.get("marked") is True, (st, r))
check("返回收藏总数", r.get("count") == 1, r.get("count"))

# 幂等
st, r = call("POST", "/api/bookmark", {"postId": pids[0], "on": True}, TOK)
check("重复收藏不报错", st == 200 and r.get("marked") is True, (st, r))
check("重复收藏计数不变", r.get("count") == 1, r.get("count"))

# 再收一篇
st, r = call("POST", "/api/bookmark", {"postId": pids[1], "on": True}, TOK)
check("收藏第二篇", st == 200 and r.get("count") == 2, (st, r))

# 列表
st, r = call("GET", "/api/me/bookmarks", None, TOK)
check("列表可读", st == 200, st)
check("总数正确", r.get("total") == 2, r.get("total"))
items = r.get("items") or []
check("条目数正确", len(items) == 2, len(items))
# 倒序：后收藏的在前
if len(items) == 2:
    check("按收藏时间倒序", items[0]["id"] == pids[1], [x["id"] for x in items])
    check("带 bookmarkedAt", items[0].get("bookmarkedAt") is not None, items[0].get("bookmarkedAt"))
    check("带帖子标题", bool(items[0].get("title")), items[0].get("title"))
    check("带作者名", bool(items[0].get("name")), items[0].get("name"))

# 分页
st, r = call("GET", "/api/me/bookmarks?page=1&size=1", None, TOK)
check("分页 size 生效", len(r.get("items") or []) == 1, len(r.get("items") or []))
check("分页 total 不变", r.get("total") == 2, r.get("total"))

# 取消
st, r = call("POST", "/api/bookmark", {"postId": pids[0], "on": False}, TOK)
check("取消收藏", st == 200 and r.get("marked") is False, (st, r))
check("取消后计数减 1", r.get("count") == 1, r.get("count"))
st, r = call("POST", "/api/bookmark", {"postId": pids[0], "on": False}, TOK)
check("重复取消不报错", st == 200, (st, r))

# 错误处理
st, r = call("POST", "/api/bookmark", {"postId": "p_nonexistent", "on": True}, TOK)
check("收藏不存在的帖子 -> 404", st == 404, st)
st, r = call("POST", "/api/bookmark", {"on": True}, TOK)
check("缺 postId -> 400", st == 400, st)
st, r = call("POST", "/api/bookmark", {"postId": pids[0], "on": True}, None)
check("未登录收藏 -> 401", st == 401, st)
st, r = call("GET", "/api/me/bookmarks", None, None)
check("未登录查列表 -> 401", st == 401, st)

# ============================================================ C. 隐私
print("\n--- C. 隐私（收藏必须私有）---")
# 另一个账号看自己的收藏，应该是空的
S2 = uuid.uuid4().hex[:6]
NAME2 = "bmr2_" + S2
st, r2 = call("POST", "/api/auth/register",
              {"name": NAME2, "password": "pw123456",
               "email": NAME2 + "@e.com", "handle": "bmr2" + S2})
TOK2 = r2.get("token")
st, r = call("GET", "/api/me/bookmarks", None, TOK2)
check("别人看不到我的收藏", st == 200 and (r.get("total") or 0) == 0, r.get("total"))
# 帖子上不能泄露收藏数
st, r = call("GET", "/api/post?id=" + pids[1], None, TOK2)
check("帖子数据不含收藏数",
      r.get("post") is not None and "bookmarkCount" not in r.get("post", {}),
      list((r.get("post") or {}).keys())[:10])

# ============================================================ D. 前端
print("\n--- D. 前端 ---")
check("详情页有收藏按钮", 'id="btnBookmark"' in HTML)
check("按钮文案是「收藏」", "收藏'</button>" in HTML or ">收藏<" in HTML
      or "'收藏'" in HTML)
check("有已收藏样式", ".btn-bookmark.on" in CSS)
check("已收藏是橙色高亮", "ffb347" in CSS or "255, 179, 71" in CSS)
check("有 bookmarks 集合", "const bookmarks = new Set()" in JS)
check("有 loadBookmarks", "async function loadBookmarks" in JS)
check("有 loadMyBookmarks", "async function loadMyBookmarks" in JS)
check("收藏后有 toast 提示", "已加入干货夹" in JS)
check("失败会回滚状态", "回滚" in JS or "bookmarks.delete(state.post.id)" in JS)
check("有收藏列表容器", 'id="bmList"' in HTML)
check("有收藏数量显示", 'id="bmCount"' in HTML)
check("有分页容器", 'id="bmPager"' in HTML)
check("空状态有引导文案", "还没有收藏" in HTML or "还没有收藏" in JS)
check("列表项可点开帖子", "openPost(el.dataset.id)" in JS)
check("列表项可取消", "data-rm=" in JS)
check("个人中心加载收藏", "loadMyBookmarks(1)" in JS)
check("登录后加载收藏", "loadBookmarks()" in JS)

# 布局：section 直属 .panel 必须有内边距
check("section 直属 panel 有 padding",
      "section > .panel { padding: 16px" in CSS)
check("收藏区块显式写了 padding",
      re.search(r'class="glass panel" style="[^"]*padding:16px', HTML) is not None)

# 语法
check("JS 大括号平衡", JS.count("{") == JS.count("}"),
      (JS.count("{"), JS.count("}")))
check("CSS 大括号平衡", CSS.count("{") == CSS.count("}"),
      (CSS.count("{"), CSS.count("}")))

# ============================================================ 清理
print()
conn = db._connect()
try:
    for p in pids:
        conn.execute("DELETE FROM bookmarks WHERE postId=?", (p,))
        conn.execute("DELETE FROM replies WHERE postId=?", (p,))
        conn.execute("DELETE FROM ai_cache WHERE postId=?", (p,))
        conn.execute("DELETE FROM posts WHERE id=?", (p,))
    conn.commit()
except Exception as e:
    print("清理出错:", e)

print()
print(cl.ok("FAILED: 0") if not FAILS else cl.err("FAILED: %d" % len(FAILS)))
sys.exit(1 if FAILS else 0)
