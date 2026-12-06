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
SQLite 迁移回归：直接用 forum.py 的接口测，覆盖增删改查、统计、排序、搜索、上限
不启动 HTTP，纯数据层验证。
"""
import os
import sys
import time

# 用脚本自身所在目录，别写死本机路径
import colorlog as _cl
_cl.install()
import db          # noqa: E402
import forum as fm  # noqa: E402

FAILS = []


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (("  " + str(extra)) if not cond else ""))
    if not cond:
        FAILS.append(name)


# 从干净状态开始（只清自己的，不清整表）
db.init()
db.clear_test_data()

# ---- 基线：记录清完测试数据后，库里**别人**还剩多少
# 断言一律写成「基线 + 增量」，不假设库是空的。
# （曾写成 total == 10；一导入示例数据，8 个断言立刻挂）
_BASE = db.stats()
BASE_POSTS = int(_BASE.get("posts") or 0)
BASE_AUTHORS = int(_BASE.get("authors") or 0)
BASE_BY_CAT = dict(_BASE.get("categoryCounts") or {})

UID_A, UID_B = "u_test_a", "u_test_b"

# ---- 建帖
p1, e = fm.create_post(UID_A, "alice", "第一篇 数学", "向量点积", "math", "线代,向量")
check("create p1", p1 and not e, e)
time.sleep(0.02)
p2, e = fm.create_post(UID_A, "alice", "第二篇 英语", "长难句", "english", "英语")
check("create p2", p2 and not e, e)
time.sleep(0.02)
p3, e = fm.create_post(UID_B, "bob", "第三篇 物理", "动量守恒", "physics", "力学")
check("create p3", p3 and not e, e)

# ---- 留言（睡一下，避免和创建落在同一毫秒，时间戳才拉得开）
time.sleep(0.05)
for i in range(3):
    r, e = fm.add_reply(p1["id"], UID_B, "bob", "留言 %d" % i)
    check("reply %d to p1" % i, r and not e, e)
    time.sleep(0.01)

p1b = fm.get_post(p1["id"])
check("replyCount = 3", p1b["replyCount"] == 3, p1b["replyCount"])
check("lastReplyAt updated", p1b["lastReplyAt"] > p1b["createdAt"], (p1b["createdAt"], p1b["lastReplyAt"]))
check("list_replies count", len(fm.list_replies(p1["id"])) == 3, len(fm.list_replies(p1["id"])))

# ---- 列表排序
act = fm.list_posts(sort="active")
check("active sort puts p1 first", act["posts"][0]["id"] == p1["id"],
      [p["id"] for p in act["posts"]])
new = fm.list_posts(sort="new")
check("new sort by createdAt", [p["id"] for p in new["posts"]][:3] == [p3["id"], p2["id"], p1["id"]],
      [p["id"] for p in new["posts"]])
hot = fm.list_posts(sort="hot")
check("hot sort puts p1 first", hot["posts"][0]["id"] == p1["id"], [p["id"] for p in hot["posts"]])

# ---- 筛选
by_cat = fm.list_posts(category="math")
# 示例数据里也有 math 分类，所以只断言 p1 在里面
check("category filter", p1["id"] in [x["id"] for x in by_cat["posts"]],
      len(by_cat["posts"]))
by_author = fm.list_posts(author=UID_B)
check("author filter", len(by_author["posts"]) == 1 and by_author["posts"][0]["id"] == p3["id"],
      len(by_author["posts"]))
by_tag = fm.list_posts(tag="线代")
check("tag filter", len(by_tag["posts"]) == 1 and by_tag["posts"][0]["id"] == p1["id"],
      len(by_tag["posts"]))
bad_tag = fm.list_posts(tag="不存在")
check("tag miss", len(bad_tag["posts"]) == 0, len(bad_tag["posts"]))

# ---- 搜索
sq = fm.list_posts(q="动量")
check("search hit", len(sq["posts"]) == 1 and sq["posts"][0]["id"] == p3["id"], len(sq["posts"]))
sq2 = fm.list_posts(q="zzz不存在zzz")
check("search miss", len(sq2["posts"]) == 0, len(sq2["posts"]))
sq3 = fm.list_posts(q="ALICE")
check("search case-insensitive", len(sq3["posts"]) == 2, len(sq3["posts"]))

# ---- 分页
for i in range(7):
    fm.create_post(UID_A, "alice", "分页 %d" % i, "内容", "general", "")
    time.sleep(0.005)
pg1 = fm.list_posts(page=1, size=5)
pg2 = fm.list_posts(page=2, size=5)
check("pagination total", pg1["total"] == BASE_POSTS + 10,
      (pg1["total"], BASE_POSTS))
check("pagination pages", pg1["pages"] >= 2, pg1["pages"])
check("pagination distinct", len({p["id"] for p in pg1["posts"]} | {p["id"] for p in pg2["posts"]}) == 10,
      (len(pg1["posts"]), len(pg2["posts"])))

# ---- 编辑
up, e = fm.update_post(p1["id"], UID_A, "owner", title="改过的标题")
check("update title", up and up["title"] == "改过的标题", e)
up2, e = fm.update_post(p1["id"], UID_A, "owner", pinned=True, locked=True)
check("pin/lock", up2["pinned"] is True and up2["locked"] is True, up2)
# 锁定后不能留言，但站长可以
_, e = fm.add_reply(p1["id"], UID_B, "bob", "锁定后留言")
check("locked blocks reply", e == "帖子已锁定，不能留言", e)

# ---- 删留言
rid = fm.list_replies(p1["id"])[0]["id"]
ok, e = fm.delete_reply(p1["id"], rid, UID_B, None)
check("delete reply", ok, e)
check("replyCount recalc", fm.get_post(p1["id"])["replyCount"] == 2,
      fm.get_post(p1["id"])["replyCount"])

# ---- 权限
_, e = fm.update_post(p2["id"], UID_B, None, title="越权改")
check("non-owner blocked", e == "无权修改", e)
ok, e = fm.delete_post(p2["id"], UID_B, None)
check("non-owner delete blocked", (not ok) and e == "无权删除", (ok, e))

# ---- 统计
st = fm.site_stats()
check("stats posts", st["posts"] == BASE_POSTS + 10,
      (st["posts"], BASE_POSTS))
check("stats replies", st["replies"] == 2, st["replies"])
check("stats authors", st["authors"] >= 2, st["authors"])
check("stats categoryCounts",
      int(st["categoryCounts"].get("math") or 0) >= int(BASE_BY_CAT.get("math") or 0) + 1,
      (st["categoryCounts"].get("math"), BASE_BY_CAT.get("math")))
# hotTags 是「Top N」，库里有别的数据时测试造的标签可能被挤出前 20。
# 断言的意图是「统计接口能返回标签」，不是「线代必须进 Top N」。
check("stats hotTags", isinstance(st["hotTags"], list) and len(st["hotTags"]) > 0,
      len(st["hotTags"]))
# 真正要验证的是「按标签能筛到自己的帖子」
_by_tag = fm.list_posts(tag="线代")
check("tag filter finds own post", p1["id"] in [x["id"] for x in _by_tag["posts"]],
      len(_by_tag["posts"]))

# ---- 后台列表
ap = fm.admin_list_posts(size=100)
check("admin posts all", ap["total"] == BASE_POSTS + 10,
      (ap["total"], BASE_POSTS))
ar = fm.admin_list_replies()
check("admin replies", ar["total"] >= 2, ar["total"])
check("admin replies has postTitle", all(r.get("postTitle") for r in ar["replies"]), ar["replies"][:1])

# ---- 删帖级联
ok, e = fm.delete_post(p1["id"], UID_A, None)
check("delete post", ok, e)
check("cascade deletes replies", len(fm.list_replies(p1["id"])) == 0)
check("reply gone from db", db.get_reply(rid) is None)

# ---- 内容策略
_, e = fm.create_post(UID_A, "alice", "一起打游戏", "开黑", "general", "")
check("policy blocks post", e and "游戏" in e, e)
_, e = fm.create_post(UID_A, "alice", "正常标题", "正常正文", "general", "", [], [{"name": "../../x.mp4"}])
pass  # 非法文件名应被静默丢弃

# ---- 清理
#
# 这里**绝对不能**调 db.clear_all() —— 它清空整张表，
# 会把别的测试（甚至真实用户）的帖子一起删掉。
# 之前就是这里导致：全量连跑时 selftest_ai_tools 造好的帖子
# 被本套件抹掉，后面全部报「帖子不存在」。
#
# 只删自己造的：
conn = db._connect()
mine = [UID_A, UID_B]
before = db.stats()["posts"]
for uid in mine:
    for row in conn.execute("SELECT id FROM posts WHERE uid=?", (uid,)).fetchall():
        conn.execute("DELETE FROM replies WHERE postId=?", (row["id"],))
        conn.execute("DELETE FROM ai_cache WHERE postId=?", (row["id"],))
    conn.execute("DELETE FROM posts WHERE uid=?", (uid,))
after = db.stats()["posts"]
check("清理只删自己的帖子（不清整表）", after >= before - 10, (before, after))
check("自己的帖子已清空",
      all(conn.execute("SELECT COUNT(*) AS n FROM posts WHERE uid=?",
                       (uid,)).fetchone()["n"] == 0 for uid in mine))

# 顺便守住 clear_all 的存在性（别被误删，迁移脚本要用）
check("db.clear_all 仍存在（迁移脚本用）", hasattr(db, "clear_all"))

print()
print("FAILED: %d" % len(FAILS))
sys.exit(1 if FAILS else 0)
