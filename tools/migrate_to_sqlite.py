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
从旧的 JSON 文件迁移到 SQLite（幂等，可重复运行）

用法：
    python migrate_to_sqlite.py           # 迁移，完成后把 json 备份成 .migrated
    python migrate_to_sqlite.py --dry     # 只看会迁多少条，不写库
"""
import io
import json
import os
import sys
import time

sys.path.insert(0, HERE)
import colorlog as _cl
_cl.install()

import db          # noqa: E402

DATA_DIR = os.path.join(HERE, "data")
POSTS_FILE = os.path.join(DATA_DIR, "posts.json")
REPLIES_FILE = os.path.join(DATA_DIR, "replies.json")


def load_json(path):
    try:
        with io.open(path, "r", encoding="utf-8") as f:
            v = json.load(f)
        return v if isinstance(v, dict) else {}
    except Exception:
        return {}


def now_ms():
    return int(time.time() * 1000)


def normalize_media(raw, url_prefix="/uploads/"):
    """旧数据里的 images/videos 可能缺 url 字段，补齐"""
    out = []
    if not isinstance(raw, list):
        return out
    for m in raw:
        if isinstance(m, str):
            out.append({"name": m, "url": url_prefix + m, "w": 0, "h": 0})
        elif isinstance(m, dict):
            name = m.get("name") or ""
            d = dict(m)
            d.setdefault("url", url_prefix + name if name else "")
            d.setdefault("w", 0)
            d.setdefault("h", 0)
            out.append(d)
    return out


def main():
    dry = "--dry" in sys.argv
    db.init()

    posts = load_json(POSTS_FILE)
    replies = load_json(REPLIES_FILE)

    print("旧数据：posts.json %d 条，replies.json %d 组" % (len(posts), len(replies)))
    if not posts and not replies:
        print("没有需要迁移的数据。")
        return 0

    exist_posts = {p["id"] for p in db.all_posts()}
    exist_replies = set()
    for p in db.all_posts():
        for r in db.list_replies(p["id"]):
            exist_replies.add(r["id"])

    n_posts = n_replies = skipped = 0

    if dry:
        for pid, p in posts.items():
            if pid in exist_posts:
                skipped += 1
            else:
                n_posts += 1
        for pid, arr in replies.items():
            if not isinstance(arr, list):
                continue
            for r in arr:
                if r.get("id") in exist_replies:
                    skipped += 1
                else:
                    n_replies += 1
        print("将写入：帖子 %d 条，留言 %d 条，跳过已存在 %d 条" % (n_posts, n_replies, skipped))
        return 0

    # ---- 帖
    for pid, p in posts.items():
        if pid in exist_posts:
            skipped += 1
            continue
        ts = int(p.get("createdAt") or now_ms())
        row = {
            "id": pid,
            "title": (p.get("title") or "（无标题）")[:80],
            "body": p.get("body") or "",
            "category": p.get("category") or "general",
            "tags": p.get("tags") if isinstance(p.get("tags"), list) else [],
            "images": normalize_media(p.get("images")),
            "videos": normalize_media(p.get("videos")),
            "uid": p.get("uid") or "",
            "name": p.get("name") or "",
            "createdAt": ts,
            "updatedAt": int(p.get("updatedAt") or ts),
            "lastReplyAt": int(p.get("lastReplyAt") or ts),
            "replyCount": 0,          # 稍后按实际留言重算
            "pinned": 1 if p.get("pinned") else 0,
            "locked": 1 if p.get("locked") else 0,
        }
        db.insert_post(row)
        n_posts += 1

    # ---- 留言
    for pid, arr in replies.items():
        if not isinstance(arr, list):
            continue
        for r in arr:
            rid = r.get("id")
            if not rid or rid in exist_replies:
                skipped += 1
                continue
            item = {
                "id": rid,
                "postId": pid,
                "uid": r.get("uid") or "",
                "name": r.get("name") or "",
                "body": r.get("body") or "",
                "images": normalize_media(r.get("images")),
                "videos": normalize_media(r.get("videos")),
                "createdAt": int(r.get("createdAt") or now_ms()),
            }
            db.insert_reply(item)
            exist_replies.add(rid)
            n_replies += 1

    # ---- 重算每篇的留言数
    for pid in posts.keys():
        if pid in exist_posts:
            continue
        db.refresh_reply_stats(pid)

    print("已写入：帖子 %d 条，留言 %d 条，跳过 %d 条" % (n_posts, n_replies, skipped))

    # ---- 备份旧文件，避免下次重复迁移
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for path in (POSTS_FILE, REPLIES_FILE):
        if os.path.isfile(path):
            bak = path + ".migrated-" + stamp
            os.replace(path, bak)
            print("旧文件已备份为：" + os.path.basename(bak))

    st = db.stats()
    print("库内现有：帖子 %d，留言 %d" % (st["posts"], st["replies"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
