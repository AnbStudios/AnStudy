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
积分商店回归

重点盯三件容易坏的事：
  1. 扣分和发货必须同事务 —— 扣了分没发货，用户会炸
  2. 限购 / 余额不足必须拒绝，不能绕过
  3. 商店置顶到期要自动失效（没有定时任务，靠懒过期）
"""
import io
import os
import re
import sys
import time
import colorlog as _cl
_cl.install()
import colorlog as cl   # noqa: E402

FAILS = []


def check(name, cond, extra=""):
    line = ("PASS " if cond else "FAIL ") + name + (("  " + str(extra)) if not cond else "")
    print(cl.ok(line) if cond else cl.err(line))
    if not cond:
        FAILS.append(name)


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
SERVE = io.open(os.path.join(HERE, "serve.py"), encoding="utf-8").read()
DBPY = io.open(os.path.join(HERE, "db.py"), encoding="utf-8").read()

# ============================================================ A. 目录
print("--- A. 商品目录 ---")
try:
    import db
    cat = db.shop_catalog()
    check("目录非空", len(cat) >= 5, len(cat))

    ids = [i["id"] for i in cat]
    check("id 不重复", len(set(ids)) == len(ids), ids)

    for it in cat:
        for k in ("id", "icon", "name", "desc", "price", "kind"):
            if k not in it:
                check("商品 %s 有 %s" % (it.get("id"), k), False, list(it))
        check("商品 %s 价格 > 0" % it["id"], it["price"] > 0, it["price"])
        check("商品 %s 有说明" % it["id"], len(it.get("desc") or "") > 4, it.get("desc"))

    # 价格锚点：签到一天约 5-15 分，一个番茄 20 分
    # 最便宜的不该低于 20（否则随手就买了，失去意义）
    prices = sorted(i["price"] for i in cat)
    check("最低价 >= 20 分", prices[0] >= 20, prices[0])
    check("有 100 分以内的日抛商品", any(p <= 100 for p in prices), prices)
    check("有 400 分以上的稀有商品", any(p >= 400 for p in prices), prices)

    # 下架的理由要留在代码里
    check("rename 已下架且写明原因", '"id": "rename"' not in DBPY,
          "改名本身免费，没有真实作用，不该卖")
except Exception as e:
    check("商店数据层可用", False, str(e)[:150])

# ============================================================ B. 购买逻辑
print("\n--- B. 购买 ---")
try:
    U = "u_shopsuite"
    db.shop_catalog(U)   # 触发建表
    conn = db._connect()
    for t in ("shop_purchases", "balances", "points_ledger", "checkin_bonus"):
        try:
            conn.execute("DELETE FROM %s WHERE uid=?" % t, (U,))
        except Exception:
            pass
    conn.commit()

    # 余额 0
    ok, err = db.shop_buy(U, "glow")
    check("余额 0 时买被拒", ok is False and "积分不够" in str(err), err)

    # 不存在的商品
    ok, err = db.shop_buy(U, "nonexistent")
    check("买不存在的商品被拒", ok is False, err)

    # 给钱
    db.add_points(U, 1000, "test", "商店测试")
    check("余额 1000", db.balance(U) == 1000, db.balance(U))

    ok, r = db.shop_buy(U, "glow")
    check("余额够就能买", ok is True, r)
    check("扣了 80 分", db.balance(U) == 920, db.balance(U))
    check("发货了（持有 1 张）", db.shop_owned(U).get("glow") == 1,
          db.shop_owned(U))

    # 流水必须记 balance（变动后余额），不是 delta
    led = db.ledger(U, 5)
    shop_rows = [x for x in led if x["reason"] == "shop"]
    check("购买记了流水", len(shop_rows) == 1, len(shop_rows))
    if shop_rows:
        check("流水 delta 是负的", shop_rows[0]["delta"] == -80, shop_rows[0]["delta"])
        check("流水 balance 是变动后余额",
              shop_rows[0]["balance"] == 920, shop_rows[0]["balance"])

    # 每日限购（glow max_per_day = 2）
    ok, r = db.shop_buy(U, "glow")
    check("第二次还能买", ok is True, r)
    ok, err = db.shop_buy(U, "glow")
    check("超过每日限购被拒", ok is False and "今天" in str(err), err)

    # 用券
    ok, err = db.shop_consume(U, "glow")
    check("能用掉一张", ok is True, err)
    check("用掉后剩 1", db.shop_owned(U).get("glow") == 1, db.shop_owned(U))
    db.shop_consume(U, "glow")
    ok, err = db.shop_consume(U, "glow")
    check("没券了再用被拒", ok is False, err)

    # 永久商品
    db.add_points(U, 500, "test", "商店测试")
    ok, r = db.shop_buy(U, "badge_curator")
    check("能买永久商品", ok is True, r)
    ok, err = db.shop_buy(U, "badge_curator")
    check("永久商品不能重复买", ok is False and "已经有" in str(err), err)

    for t in ("shop_purchases", "balances", "points_ledger", "checkin_bonus"):
        try:
            conn.execute("DELETE FROM %s WHERE uid=?" % t, (U,))
        except Exception:
            pass
    conn.commit()
except Exception as e:
    check("购买流程可用", False, str(e)[:150])

# ============================================================ C. 事务安全
print("\n--- C. 事务安全 ---")
check("购买用 BEGIN IMMEDIATE", "BEGIN IMMEDIATE" in DBPY)
# 关键：扣分和发货必须在同一个 try 里，异常就 ROLLBACK
i_buy = DBPY.find("def shop_buy(")
i_next = DBPY.find("\ndef ", i_buy + 5)
body = DBPY[i_buy:i_next]
# 注意：shop_purchases 第一次出现是在「已拥有检查」的 SELECT 里，
# 所以要找**写入**（INSERT/UPDATE）的位置，不是第一次出现的位置
i_deduct = body.find("UPDATE balances")
i_grant = max(body.find("INSERT OR REPLACE INTO shop_purchases"),
              body.find("INSERT INTO shop_purchases"))
i_commit = body.find("COMMIT")
check("扣分在发货之前", 0 <= i_deduct < i_grant, (i_deduct, i_grant))
check("发货在 COMMIT 之前", 0 <= i_grant < i_commit, (i_grant, i_commit))
check("同一个事务里，共用一个 COMMIT", body.count("COMMIT") == 1, body.count("COMMIT"))
check("异常会回滚", "except Exception" in body and "ROLLBACK" in body)

# ============================================================ D. 置顶
print("\n--- D. 置顶 ---")
check("posts 有 pinnedUntil 字段", '"pinnedUntil"' in DBPY)
check("有 set_pin_until", "def set_pin_until" in DBPY)
check("有懒过期 expire_pins", "def expire_pins" in DBPY)
check("list_posts 会调 expire_pins", "expire_pins()" in DBPY)
# 排序要把商店置顶也算进去
check("排序含 pinnedUntil",
      "pinned OR pinnedUntil>0" in DBPY,
      "否则买了置顶但列表里看不出置顶")
# 列表接口要把 pinned 合并
check("接口合并 pinned 字段",
      'int(p.get("pinnedUntil") or 0) > 0' in SERVE)
check("接口返回 pinnedUntil", '"pinnedUntil"' in SERVE)

# 懒过期真能清
try:
    conn = db._connect()
    pid = "p_shop_suite_pin"
    conn.execute("DELETE FROM posts WHERE id=?", (pid,))
    conn.execute(
        "INSERT INTO posts (id, uid, name, title, body, category, tags, "
        "createdAt, updatedAt, lastReplyAt, pinnedUntil) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (pid, "u_x", "x", "过期待测", "b", "math", "[]",
         int(time.time()*1000), int(time.time()*1000), int(time.time()*1000),
         int(time.time()*1000) - 5000))
    conn.commit()
    n = db.expire_pins()
    row = conn.execute("SELECT pinnedUntil FROM posts WHERE id=?", (pid,)).fetchone()
    check("过期置顶被清掉", row and row["pinnedUntil"] == 0,
          row["pinnedUntil"] if row else None)
    conn.execute("DELETE FROM posts WHERE id=?", (pid,))
    conn.commit()
except Exception as e:
    check("懒过期可用", False, str(e)[:120])

# ============================================================ E. 双倍签到
print("\n--- E. 双倍签到 ---")
check("有 set_checkin_bonus", "def set_checkin_bonus" in DBPY)
check("有 pop_checkin_bonus", "def pop_checkin_bonus" in DBPY)
check("签到读取倍率", "pop_checkin_bonus(uid)" in DBPY)
try:
    U2 = "u_shopbonus"
    db.set_checkin_bonus(U2, 2)
    m1 = db.pop_checkin_bonus(U2)
    m2 = db.pop_checkin_bonus(U2)
    check("倍率能设置并读出", m1 == 2, m1)
    check("读出后即消耗（第二次为 1）", m2 == 1, m2)
    conn = db._connect()
    conn.execute("DELETE FROM checkin_bonus WHERE uid=?", (U2,))
    conn.commit()
except Exception as e:
    check("倍率机制可用", False, str(e)[:120])

# ============================================================ F. 接口 + 前端
print("\n--- F. 接口与前端 ---")
for route in ("/api/shop/items", "/api/shop/buy", "/api/shop/use"):
    check("有接口 %s" % route, route in SERVE)

check("匿名也能看目录", 'self.headers.get("Authorization")' in SERVE)

check("有商店视图", 'id="view-shop"' in HTML)
# views 列表现在写成 ['...', 'shop', 'memory']，
# 所以不能匹配 "'shop']" —— 用正则找数组里是否含 shop
import re as _re
_m = _re.search(r"\[\s*'auth'.*?\]\.forEach", HTML, _re.S)
check("shop 在 views 列表里",
      bool(_m) and "'shop'" in _m.group(0),
      (_m.group(0)[:120] if _m else "没找到 views 数组"))
check("有商店入口按钮", 'id="btnOpenShop"' in HTML)
check("有开放函数", "function openShop" in JS)
check("有渲染函数", "function renderShop" in JS)
check("有购买函数", "function buyShopItem" in JS)
check("有余额显示", 'id="shopBalance"' in HTML)
check("有道具面板", 'id="shopOwnedPanel"' in HTML)
check("有商店样式", ".shop-grid" in CSS)
check("已售罄会灰显", ".shop-item.soldout" in CSS)

# 前端要能显示「积分不够」而不是让用户点了才知道
check("积分不够时按钮禁用", "canAfford" in JS)
check("已购显示持有数量", "持有 " in JS)

# ============================================================ G. 站长免单
print("\n--- G. 站长免单 ---")
check("db 有 set_owner_resolver", "def set_owner_resolver" in DBPY)
check("db 有 is_owner_uid", "def is_owner_uid" in DBPY)
# 不能硬编码用户名 —— 站长是配置项
check("没写死 AnxueP", "AnxueP" not in DBPY,
      "站长判定要读 owner_name()，不能烧进代码")
check("serve 注入 resolver", "_install_owner_resolver" in SERVE)
check("注入在 main 里调用", "    _install_owner_resolver()" in SERVE)

try:
    U = "u_shop_owner"
    db.shop_catalog(U)
    conn = db._connect()
    for t in ("shop_purchases", "balances", "points_ledger"):
        conn.execute("DELETE FROM %s WHERE uid=?" % t, (U,))
    conn.commit()
    db.add_points(U, 0, "test", "清零")

    # 装一个只认 U 的 resolver
    db.set_owner_resolver(lambda x: x == U)
    check("is_owner_uid 认得出", db.is_owner_uid(U) is True)
    check("别人不算站长", db.is_owner_uid("u_other") is False)

    before = db.balance(U)
    ok, r = db.shop_buy(U, "glow")
    check("站长余额 0 也能买", ok is True, r)
    check("返回 free=True", ok and r.get("free") is True, r)
    check("余额不变", db.balance(U) == before, (db.balance(U), before))
    check("道具还是拿到了", db.shop_owned(U).get("glow") == 1, db.shop_owned(U))

    # 但每日限购仍然生效（免费 ≠ 不限量）
    db.shop_buy(U, "glow")
    ok, err = db.shop_buy(U, "glow")
    check("站长也要受限购约束", ok is False, err)

    # 非站长仍然被余额拦
    db.set_owner_resolver(lambda x: False)
    ok, err = db.shop_buy("u_shop_poor2", "glow")
    check("普通用户余额不够被拒", ok is False and "积分不够" in str(err), err)

    for t in ("shop_purchases", "balances", "points_ledger"):
        conn.execute("DELETE FROM %s WHERE uid IN (?,?)" % t, (U, "u_shop_poor2"))
    conn.commit()
    db.set_owner_resolver(None)
except Exception as e:
    check("站长免单可用", False, str(e)[:150])

# ============================================================ H. 主页商店
print("\n--- H. 商店在主页 ---")
check("主页有商店面板", 'id="shopListHome"' in HTML)
check("有主页余额", 'id="shopBalanceHome"' in HTML)
check("有查看全部按钮", 'id="btnShopAll"' in HTML)
check("有主页商店渲染", "function loadShopHome" in JS)
check("进主页会刷新商店", "loadShopHome()" in JS)
check("有紧凑行样式", ".shop-row" in CSS)
check("接口返回 isOwner", '"isOwner"' in SERVE or "isOwner=" in SERVE)

print()
print(cl.ok("FAILED: 0") if not FAILS else cl.err("FAILED: %d" % len(FAILS)))
sys.exit(1 if FAILS else 0)
