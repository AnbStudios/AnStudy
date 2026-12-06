# -*- coding: utf-8 -*-
"""
AnStudy - SQLite 数据访问层

所有读写都走这里。用 WAL 模式 + 读写分离连接池，写入不会阻塞读取。

表结构
------
posts    帖子（images/videos 以 JSON 文本存在同一条记录里）
replies  留言（同上）
索引     覆盖「按分类筛 / 按作者筛 / 按时间排序 / 全文搜索」四条主路径

为什么不用 JSON 文件
--------------------
json 方案每次写都要整份重新序列化 + 落盘。帖子到几千条时，一次留言就要
重写整个 replies.json（MB 级），并发写入还会互相覆盖。SQLite 单条 INSERT
是常数级的，而且自带事务和索引。
"""
import json
import os
import sqlite3
import threading
import secrets
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "data")
DB_FILE = os.path.join(DATA_DIR, "forum.db")

# 每个线程一个连接（sqlite3 连接不是线程安全的）
_local = threading.local()
_write_lock = threading.RLock()
_init_lock = threading.Lock()
_initialized = False

SCHEMA = """
CREATE TABLE IF NOT EXISTS posts (
    id            TEXT PRIMARY KEY,
    title         TEXT NOT NULL,
    body          TEXT NOT NULL DEFAULT '',
    category      TEXT NOT NULL DEFAULT 'general',
    tags          TEXT NOT NULL DEFAULT '[]',
    images        TEXT NOT NULL DEFAULT '[]',
    videos        TEXT NOT NULL DEFAULT '[]',
    -- 任意附件：[{name, orig, size, mime}]，name 是落盘的随机文件名
    files         TEXT NOT NULL DEFAULT '[]',
    uid           TEXT NOT NULL,
    name          TEXT NOT NULL,
    createdAt     INTEGER NOT NULL,
    updatedAt     INTEGER NOT NULL,
    lastReplyAt   INTEGER NOT NULL,
    replyCount    INTEGER NOT NULL DEFAULT 0,
    pinned        INTEGER NOT NULL DEFAULT 0,
    locked        INTEGER NOT NULL DEFAULT 0,
    -- AI 摘要缓存（空字符串 = 还没总结过）
    aiSummary     TEXT NOT NULL DEFAULT '',
    aiModel       TEXT NOT NULL DEFAULT '',
    aiAt          INTEGER NOT NULL DEFAULT 0,
    -- 生成摘要时的内容指纹，内容一变就失效
    aiFingerprint TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS replies (
    id         TEXT PRIMARY KEY,
    postId     TEXT NOT NULL,
    uid        TEXT NOT NULL,
    name       TEXT NOT NULL,
    body       TEXT NOT NULL DEFAULT '',
    images     TEXT NOT NULL DEFAULT '[]',
    videos     TEXT NOT NULL DEFAULT '[]',
    createdAt  INTEGER NOT NULL
);

-- AI 工具结果缓存（出题 / 学习卡 / 相关推荐 / 关键词）
-- 一次调用要几秒，同一篇帖子反复点不该反复调模型。
-- key 由「工具名 + 帖子 id + 内容指纹」组成，内容一改自动失效。
CREATE TABLE IF NOT EXISTS ai_cache (
    ckey      TEXT PRIMARY KEY,
    tool      TEXT NOT NULL,
    postId    TEXT NOT NULL DEFAULT '',
    payload   TEXT NOT NULL,
    model     TEXT NOT NULL DEFAULT '',
    createdAt INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_posts_category   ON posts(category);
CREATE INDEX IF NOT EXISTS idx_posts_uid        ON posts(uid);
CREATE INDEX IF NOT EXISTS idx_posts_sort       ON posts(pinned DESC, lastReplyAt DESC);
CREATE INDEX IF NOT EXISTS idx_posts_created    ON posts(createdAt DESC);
CREATE INDEX IF NOT EXISTS idx_replies_post     ON replies(postId, createdAt);

-- AI 助手会话
CREATE TABLE IF NOT EXISTS chat_sessions (
    id        TEXT PRIMARY KEY,
    uid       TEXT NOT NULL,
    title     TEXT NOT NULL DEFAULT '',
    createdAt INTEGER NOT NULL,
    updatedAt INTEGER NOT NULL,
    msgCount  INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS chat_messages (
    id        TEXT PRIMARY KEY,
    sessionId TEXT NOT NULL,
    role      TEXT NOT NULL,
    content   TEXT NOT NULL,
    createdAt INTEGER NOT NULL,
    seq       INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_chat_sessions_uid ON chat_sessions(uid, updatedAt DESC);
CREATE INDEX IF NOT EXISTS idx_chat_messages_sid ON chat_messages(sessionId, seq);

CREATE TABLE IF NOT EXISTS notifications (
    id        TEXT PRIMARY KEY,
    uid       TEXT NOT NULL,          -- 收通知的人
    type      TEXT NOT NULL,          -- mention / reply / like / system
    fromUid   TEXT NOT NULL DEFAULT '',
    fromName  TEXT NOT NULL DEFAULT '',   -- 快照，对方改名后仍可读
    postId    TEXT NOT NULL DEFAULT '',
    postTitle TEXT NOT NULL DEFAULT '',   -- 快照
    replyId   TEXT NOT NULL DEFAULT '',
    text      TEXT NOT NULL DEFAULT '',   -- 直接展示的一句话
    link      TEXT NOT NULL DEFAULT '',   -- 前端跳转用的 hash
    readAt    INTEGER NOT NULL DEFAULT 0, -- 0 = 未读
    createdAt INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS reply_votes (
    replyId  TEXT NOT NULL,
    uid      TEXT NOT NULL,
    vote     INTEGER NOT NULL,        -- 1 赞 / -1 踩
    createdAt INTEGER NOT NULL,
    PRIMARY KEY (replyId, uid)
);

-- 个人书签（干货夹）
--
-- 收藏是私有数据：别人看不到你存了什么。
-- 所以 posts 表不加 bookmarkCount，不对外暴露收藏数。
-- (uid, postId) 复合主键天然防重复收藏。
CREATE TABLE IF NOT EXISTS bookmarks (
    uid       TEXT NOT NULL,
    postId    TEXT NOT NULL,
    createdAt INTEGER NOT NULL,
    PRIMARY KEY (uid, postId)
);
CREATE INDEX IF NOT EXISTS idx_bookmarks_uid
    ON bookmarks(uid, createdAt DESC);

CREATE TABLE IF NOT EXISTS points_ledger (
    id        TEXT PRIMARY KEY,
    uid       TEXT NOT NULL,
    delta     INTEGER NOT NULL,       -- 正数加，负数扣
    reason    TEXT NOT NULL,          -- checkin / spend_glow / task ...
    note      TEXT NOT NULL DEFAULT '',
    balance   INTEGER NOT NULL,       -- 这笔之后的余额，便于对账
    createdAt INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS checkins (
    uid       TEXT NOT NULL,
    day       TEXT NOT NULL,          -- YYYY-MM-DD（本地时区）
    streak    INTEGER NOT NULL DEFAULT 1,
    createdAt INTEGER NOT NULL,
    PRIMARY KEY (uid, day)
);

-- 番茄钟专注记录
--
-- 为什么存 startedAt 而不是让前端报时长：
--   前端报什么都不可信。开始时间记在服务端，
--   结束时用 now - startedAt 算真实经过的时长。
--
-- day 按本地时区存，周统计时直接按字符串比大小（YYYY-MM-DD 可排序）。
CREATE TABLE IF NOT EXISTS focus_sessions (
    id        TEXT PRIMARY KEY,
    uid       TEXT NOT NULL,
    startedAt INTEGER NOT NULL,       -- 服务端时间戳（毫秒）
    endedAt   INTEGER NOT NULL DEFAULT 0,
    minutes   INTEGER NOT NULL DEFAULT 0,   -- 实际专注分钟数
    target    INTEGER NOT NULL DEFAULT 25,  -- 目标时长，默认一个番茄
    day       TEXT NOT NULL DEFAULT '',     -- YYYY-MM-DD（本地时区）
    points    INTEGER NOT NULL DEFAULT 0,   -- 本次拿到的积分
    done      INTEGER NOT NULL DEFAULT 0    -- 1=完成，0=中途放弃
);
CREATE INDEX IF NOT EXISTS idx_focus_uid_day
    ON focus_sessions(uid, day, done);

CREATE TABLE IF NOT EXISTS tasks (
    id        TEXT PRIMARY KEY,
    uid       TEXT NOT NULL,          -- 发布任务的人
    title     TEXT NOT NULL DEFAULT '',
    body      TEXT NOT NULL DEFAULT '',
    reward    INTEGER NOT NULL DEFAULT 0,   -- 悬赏积分
    status    TEXT NOT NULL DEFAULT 'open', -- open / taken / done / cancelled
    takerUid  TEXT NOT NULL DEFAULT '',
    takerName TEXT NOT NULL DEFAULT '',
    result    TEXT NOT NULL DEFAULT '',
    createdAt INTEGER NOT NULL,
    updatedAt INTEGER NOT NULL
);

-- 全量重建时用的版本号，见 meta
CREATE TABLE IF NOT EXISTS meta (
    k TEXT PRIMARY KEY,
    v TEXT
);
"""


# 老库升级：缺哪个列就补哪个（CREATE TABLE IF NOT EXISTS 不会改已有表）
_PENDING_COLUMNS = [
    ("files", "TEXT NOT NULL DEFAULT '[]'"),
    ("aiSummary", "TEXT NOT NULL DEFAULT ''"),
    ("aiModel", "TEXT NOT NULL DEFAULT ''"),
    ("aiAt", "INTEGER NOT NULL DEFAULT 0"),
    ("aiFingerprint", "TEXT NOT NULL DEFAULT ''"),
]

# replies 的列（赞踩 + 发光特效）
#   likeCount / dislikeCount：直接存计数，读的时候不用聚合
#   glowUntil：帖子标题发光到期时间（用积分兑换的特效）
_REPLY_PENDING = [
    ("likeCount", "INTEGER NOT NULL DEFAULT 0"),
    ("dislikeCount", "INTEGER NOT NULL DEFAULT 0"),
]

# posts 的发光特效（回复也可以有，但主要用帖子）
_POST_GLOW = [
    ("glowUntil", "INTEGER NOT NULL DEFAULT 0"),
]

# 帖子类型与采纳（「已解决」标签）
#   kind             discuss / question
#   acceptedReplyId  被采纳的留言 id（空 = 未采纳）
#   solvedAt         采纳时间（0 = 未解决）
_POST_SOLVE = [
    ("kind", "TEXT NOT NULL DEFAULT 'discuss'"),
    ("acceptedReplyId", "TEXT NOT NULL DEFAULT ''"),
    ("solvedAt", "INTEGER NOT NULL DEFAULT 0"),
]

# chat_messages 的列（老库也要补）
_CHAT_PENDING = [
    ("seq", "INTEGER NOT NULL DEFAULT 0"),
]


def _migrate(conn):
    have = {r["name"] for r in conn.execute("PRAGMA table_info(posts)").fetchall()}
    for name, decl in _PENDING_COLUMNS + _POST_GLOW + _POST_SOLVE:
        if name not in have:
            conn.execute("ALTER TABLE posts ADD COLUMN %s %s" % (name, decl))
            print("   [db] posts 表补列：%s" % name, flush=True)

    # replies：赞踩计数
    rhave = {r["name"] for r in conn.execute("PRAGMA table_info(replies)").fetchall()}
    for name, decl in _REPLY_PENDING:
        if name not in rhave:
            conn.execute("ALTER TABLE replies ADD COLUMN %s %s" % (name, decl))
            print("   [db] replies 表补列：%s" % name, flush=True)

    # chat_messages：补 seq 并按时间回填，保证老数据也有确定顺序
    chat_cols = {r["name"] for r in conn.execute("PRAGMA table_info(chat_messages)").fetchall()}
    if chat_cols and "seq" not in chat_cols:
        conn.execute("ALTER TABLE chat_messages ADD COLUMN seq INTEGER NOT NULL DEFAULT 0")
        # 按会话分组、按时间+rowid 回填连续序号
        rows = conn.execute(
            "SELECT id, sessionId FROM chat_messages ORDER BY sessionId, createdAt, rowid"
        ).fetchall()
        n, cur = 0, None
        for r in rows:
            if r["sessionId"] != cur:
                cur, n = r["sessionId"], 0
            n += 1
            conn.execute("UPDATE chat_messages SET seq=? WHERE id=?", (n, r["id"]))
        print("   [db] chat_messages 补列：seq（已回填 %d 条）" % len(rows), flush=True)


# 搜索用的索引：title/body/tags 一起搜，用 LIKE 就够（几千条量级）
SEARCH_COLS = "title || char(10) || body || char(10) || tags || char(10) || name"


def _connect():
    """取当前线程的连接（没有就建一个）"""
    conn = getattr(_local, "conn", None)
    if conn is not None:
        return conn
    os.makedirs(DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_FILE, timeout=15, isolation_level=None)
    conn.row_factory = sqlite3.Row
    # WAL：读不阻塞写；NORMAL 同步模式在 WAL 下足够安全
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=15000")
    _local.conn = conn
    return conn


def init():
    """建表 + 建索引，幂等；进程内只跑一次"""
    global _initialized
    if _initialized:
        return
    with _init_lock:
        if _initialized:
            return
        conn = _connect()
        conn.executescript(SCHEMA)
        _migrate(conn)
        _initialized = True


# ---------------------------------------------------------------- 序列化辅助
def _loads(text, default):
    if not text:
        return default
    try:
        v = json.loads(text)
        return v if isinstance(v, (list, dict)) else default
    except Exception:
        return default


def _dumps(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


POST_FIELDS = ("id", "title", "body", "category", "tags", "images", "videos",
               "files",
               "uid", "name", "createdAt", "updatedAt", "lastReplyAt",
               "replyCount", "pinned", "locked",
               "aiSummary", "aiModel", "aiAt", "aiFingerprint",
               # 帖子类型与采纳（「已解决」标签）
               "kind", "acceptedReplyId", "solvedAt")

JSON_FIELDS = ("tags", "images", "videos", "files")
BOOL_FIELDS = ("pinned", "locked")


def _row_to_post(row):
    d = dict(row)
    for k in JSON_FIELDS:
        d[k] = _loads(d.get(k), [])
    for k in BOOL_FIELDS:
        d[k] = bool(d.get(k))
    return d


def _row_to_reply(row):
    d = dict(row)
    for k in ("images", "videos"):
        d[k] = _loads(d.get(k), [])
    return d


# ---------------------------------------------------------------- 帖子
# 插入时这些字段可以缺省
FIELD_DEFAULT = {
    "aiSummary": "", "aiModel": "", "aiAt": 0, "aiFingerprint": "",
    "tags": [], "images": [], "videos": [], "files": [],
    "pinned": False, "locked": False, "replyCount": 0, "body": "",
}


def _field_value(p, f):
    if f in p:
        v = p[f]
    else:
        v = FIELD_DEFAULT.get(f)
        if v is None:
            raise KeyError(f)
    if f in JSON_FIELDS:
        return _dumps(v)
    if f in BOOL_FIELDS:
        return 1 if v else 0
    return v


def insert_post(p):
    init()
    with _write_lock:
        conn = _connect()
        conn.execute(
            "INSERT INTO posts (%s) VALUES (%s)" % (
                ",".join(POST_FIELDS), ",".join("?" * len(POST_FIELDS))),
            tuple(_field_value(p, f) for f in POST_FIELDS))


def get_post(pid):
    init()
    row = _connect().execute("SELECT * FROM posts WHERE id=?", (pid,)).fetchone()
    return _row_to_post(row) if row else None


def update_post_row(pid, fields):
    """按字段增量更新，没传的字段不动"""
    if not fields:
        return
    init()
    cols = [f for f in fields if f in POST_FIELDS and f != "id"]
    if not cols:
        return
    vals = []
    for f in cols:
        v = fields[f]
        vals.append(_dumps(v) if f in JSON_FIELDS else
                    (1 if v else 0) if f in BOOL_FIELDS else v)
    vals.append(pid)
    with _write_lock:
        _connect().execute(
            "UPDATE posts SET %s WHERE id=?" % ",".join("%s=?" % c for c in cols),
            tuple(vals))


def delete_post_row(pid):
    init()
    with _write_lock:
        conn = _connect()
        conn.execute("DELETE FROM replies WHERE postId=?", (pid,))
        conn.execute("DELETE FROM posts WHERE id=?", (pid,))


def list_posts(q="", category="", tag="", author="", page=1, size=20, sort="active"):
    """返回 {posts, total, page, pages, size}，列表页用（不带 images/videos 全文）"""
    init()
    where, args = [], []
    if category and category != "all":
        where.append("category=?")
        args.append(category)
    if author:
        where.append("(uid=? OR lower(name)=?)")
        args += [author, author.lower()]
    if tag:
        # tags 存成 JSON 数组，用 LIKE 粗筛后在 Python 里精筛
        where.append("lower(tags) LIKE ?")
        args.append('%"' + tag.lower() + '"%')
    if q:
        where.append("lower(%s) LIKE ?" % SEARCH_COLS)
        args.append("%" + q.lower() + "%")

    w = ("WHERE " + " AND ".join(where)) if where else ""
    if sort == "new":
        order = "ORDER BY createdAt DESC"
    elif sort == "hot":
        order = "ORDER BY pinned DESC, replyCount DESC, createdAt DESC"
    else:
        order = "ORDER BY pinned DESC, lastReplyAt DESC"

    conn = _connect()
    total = conn.execute("SELECT COUNT(*) FROM posts %s" % w, tuple(args)).fetchone()[0]

    try:
        size = max(1, min(50, int(size)))
    except (TypeError, ValueError):
        size = 20
    try:
        page = max(1, int(page))
    except (TypeError, ValueError):
        page = 1
    pages = max(1, (total + size - 1) // size)
    page = min(page, pages)
    offset = (page - 1) * size

    rows = conn.execute(
        "SELECT * FROM posts %s %s LIMIT ? OFFSET ?" % (w, order),
        tuple(args + [size, offset])).fetchall()
    items = [_row_to_post(r) for r in rows]

    # tags 精筛（LIKE 只能粗筛，避免 "ai" 命中 "gain"）
    if tag:
        tl = tag.lower()
        items = [p for p in items if tl in [t.lower() for t in p["tags"]]]
        total = len(items)

    return {"posts": items, "total": total, "page": page, "pages": pages, "size": size}


def all_posts():
    """后台用：全部帖子，带正文"""
    init()
    rows = _connect().execute("SELECT * FROM posts ORDER BY createdAt DESC").fetchall()
    return [_row_to_post(r) for r in rows]


# ---------------------------------------------------------------- 留言
def insert_reply(r):
    init()
    cols = ("id", "postId", "uid", "name", "body", "images", "videos", "createdAt")
    with _write_lock:
        _connect().execute(
            "INSERT INTO replies (%s) VALUES (%s)" % (",".join(cols), ",".join("?" * len(cols))),
            tuple(_dumps(r[c]) if c in ("images", "videos") else r[c] for c in cols))


def list_replies(pid):
    init()
    rows = _connect().execute(
        "SELECT * FROM replies WHERE postId=? ORDER BY createdAt ASC", (pid,)).fetchall()
    return [_row_to_reply(r) for r in rows]


def get_reply(rid):
    init()
    row = _connect().execute("SELECT * FROM replies WHERE id=?", (rid,)).fetchone()
    return _row_to_reply(row) if row else None


# ---------------------------------------------------------------- AI 缓存
def ai_cache_get(ckey):
    init()
    row = _connect().execute(
        "SELECT payload, model, createdAt FROM ai_cache WHERE ckey=?", (ckey,)).fetchone()
    if not row:
        return None
    try:
        return {"data": json.loads(row["payload"]),
                "model": row["model"], "at": row["createdAt"]}
    except Exception:
        return None


def ai_cache_put(ckey, tool, post_id, data, model=""):
    init()
    with _write_lock:
        _connect().execute(
            "INSERT INTO ai_cache (ckey, tool, postId, payload, model, createdAt) "
            "VALUES (?,?,?,?,?,?) "
            "ON CONFLICT(ckey) DO UPDATE SET payload=excluded.payload, "
            "model=excluded.model, createdAt=excluded.createdAt",
            (ckey, tool, post_id or "", json.dumps(data, ensure_ascii=False),
             model or "", int(time.time() * 1000)))


def ai_cache_drop_post(post_id):
    """帖子内容变了，把它的 AI 缓存全清掉。"""
    init()
    with _write_lock:
        _connect().execute("DELETE FROM ai_cache WHERE postId=?", (post_id,))


def ai_cache_stats():
    init()
    row = _connect().execute(
        "SELECT COUNT(*) AS n, MIN(createdAt) AS oldest FROM ai_cache").fetchone()
    return {"count": row["n"] if row else 0,
            "oldest": row["oldest"] if row else 0}


def delete_chat_message(mid):
    init()
    with _write_lock:
        _connect().execute("DELETE FROM chat_messages WHERE id=?", (mid,))


def delete_reply_row(rid):
    init()
    with _write_lock:
        _connect().execute("DELETE FROM replies WHERE id=?", (rid,))


def count_replies(pid):
    init()
    return _connect().execute(
        "SELECT COUNT(*) FROM replies WHERE postId=?", (pid,)).fetchone()[0]


def refresh_reply_stats(pid):
    """重算 replyCount / lastReplyAt"""
    init()
    row = _connect().execute(
        "SELECT COUNT(*) AS n, MAX(createdAt) AS last FROM replies WHERE postId=?",
        (pid,)).fetchone()
    n = row["n"] or 0
    last = row["last"]
    with _write_lock:
        conn = _connect()
        if last is not None:
            conn.execute("UPDATE posts SET replyCount=?, lastReplyAt=? WHERE id=?",
                         (n, last, pid))
        else:
            conn.execute(
                "UPDATE posts SET replyCount=0, lastReplyAt=createdAt WHERE id=?", (pid,))


def all_replies_with_post():
    """后台用：所有留言 + 所属帖子标题"""
    init()
    rows = _connect().execute(
        "SELECT r.*, p.title AS postTitle FROM replies r "
        "LEFT JOIN posts p ON p.id = r.postId "
        "ORDER BY r.createdAt DESC").fetchall()
    out = []
    for r in rows:
        d = _row_to_reply(r)
        d["postTitle"] = r["postTitle"] or "（帖子已删除）"
        out.append(d)
    return out


# ---------------------------------------------------------------- AI 摘要缓存
def save_ai_summary(pid, text, model, fingerprint):
    init()
    with _write_lock:
        _connect().execute(
            "UPDATE posts SET aiSummary=?, aiModel=?, aiAt=?, aiFingerprint=? WHERE id=?",
            (text or "", model or "", int(time.time() * 1000), fingerprint or "", pid))


def get_ai_summary(pid, fingerprint):
    '''返回缓存的摘要；指纹不匹配（内容改过）就当没有'''
    init()
    row = _connect().execute(
        "SELECT aiSummary, aiModel, aiAt, aiFingerprint FROM posts WHERE id=?",
        (pid,)).fetchone()
    if not row:
        return None
    if not row["aiSummary"]:
        return None
    if (row["aiFingerprint"] or "") != (fingerprint or ""):
        return None          # 内容变了，旧摘要作废
    return {"text": row["aiSummary"], "model": row["aiModel"], "at": row["aiAt"]}


def clear_ai_summary(pid):
    init()
    with _write_lock:
        _connect().execute(
            "UPDATE posts SET aiSummary='', aiModel='', aiAt=0, aiFingerprint='' WHERE id=?",
            (pid,))


def ai_cache_stats():
    '''缓存命中统计，后台用'''
    init()
    row = _connect().execute(
        "SELECT COUNT(*) AS total, "
        "SUM(CASE WHEN aiSummary != '' THEN 1 ELSE 0 END) AS cached "
        "FROM posts").fetchone()
    total = row["total"] or 0
    cached = row["cached"] or 0
    return {"total": total, "cached": cached, "missing": total - cached}


# ---------------------------------------------------------------- AI 助手会话
def create_session(sid, uid, title=""):
    init()
    now = int(time.time() * 1000)
    with _write_lock:
        _connect().execute(
            "INSERT INTO chat_sessions (id, uid, title, createdAt, updatedAt, msgCount) "
            "VALUES (?,?,?,?,?,0)", (sid, uid, title or "", now, now))


def get_session(sid, uid=None):
    init()
    if uid:
        row = _connect().execute(
            "SELECT * FROM chat_sessions WHERE id=? AND uid=?", (sid, uid)).fetchone()
    else:
        row = _connect().execute(
            "SELECT * FROM chat_sessions WHERE id=?", (sid,)).fetchone()
    return dict(row) if row else None


def list_sessions(uid, limit=30):
    init()
    rows = _connect().execute(
        "SELECT * FROM chat_sessions WHERE uid=? ORDER BY updatedAt DESC LIMIT ?",
        (uid, limit)).fetchall()
    return [dict(r) for r in rows]


def touch_session(sid, title=None):
    """更新时间和条数，标题只在第一次有消息时写"""
    init()
    now = int(time.time() * 1000)
    with _write_lock:
        conn = _connect()
        if title:
            conn.execute(
                "UPDATE chat_sessions SET updatedAt=?, title=?, "
                "msgCount=(SELECT COUNT(*) FROM chat_messages WHERE sessionId=?) WHERE id=?",
                (now, title, sid, sid))
        else:
            conn.execute(
                "UPDATE chat_sessions SET updatedAt=?, "
                "msgCount=(SELECT COUNT(*) FROM chat_messages WHERE sessionId=?) WHERE id=?",
                (now, sid, sid))


def delete_session(sid, uid=None):
    init()
    with _write_lock:
        conn = _connect()
        if uid:
            row = conn.execute(
                "SELECT id FROM chat_sessions WHERE id=? AND uid=?", (sid, uid)).fetchone()
            if not row:
                return False
        conn.execute("DELETE FROM chat_messages WHERE sessionId=?", (sid,))
        conn.execute("DELETE FROM chat_sessions WHERE id=?", (sid,))
    return True


def insert_chat_message(mid, sid, role, content):
    """seq 在会话内自增。时间戳同毫秒会重复，顺序必须靠 seq。"""
    init()
    with _write_lock:
        conn = _connect()
        row = conn.execute(
            "SELECT COALESCE(MAX(seq), 0) + 1 AS n FROM chat_messages WHERE sessionId=?",
            (sid,)).fetchone()
        conn.execute(
            "INSERT INTO chat_messages (id, sessionId, role, content, createdAt, seq) "
            "VALUES (?,?,?,?,?,?)",
            (mid, sid, role, content, int(time.time() * 1000), row["n"] if row else 1))


def list_chat_messages(sid, limit=None):
    """按时间正序返回，给模型的历史只取最近 limit 条"""
    init()
    if limit:
        rows = _connect().execute(
            "SELECT * FROM chat_messages WHERE sessionId=? "
            "ORDER BY seq DESC LIMIT ?", (sid, limit)).fetchall()
        rows = list(reversed(rows))
    else:
        rows = _connect().execute(
            "SELECT * FROM chat_messages WHERE sessionId=? ORDER BY seq ASC",
            (sid,)).fetchall()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------- 统计
def stats():
    init()
    conn = _connect()
    posts = conn.execute("SELECT COUNT(*) FROM posts").fetchone()[0]
    replies = conn.execute("SELECT COUNT(*) FROM replies").fetchone()[0]
    authors = conn.execute("SELECT COUNT(DISTINCT uid) FROM posts").fetchone()[0]
    week_ago = int(time.time() * 1000) - 7 * 24 * 3600 * 1000
    active = conn.execute(
        "SELECT COUNT(*) FROM posts WHERE lastReplyAt >= ?", (week_ago,)).fetchone()[0]
    imgs = vids = 0
    for r in conn.execute("SELECT images, videos FROM posts").fetchall():
        imgs += len(_loads(r["images"], []))
        vids += len(_loads(r["videos"], []))
    return {"posts": posts, "replies": replies, "authors": authors,
            "activeWeek": active, "images": imgs, "videos": vids}


def category_counts():
    init()
    rows = _connect().execute(
        "SELECT category, COUNT(*) AS n FROM posts GROUP BY category").fetchall()
    return {r["category"]: r["n"] for r in rows}


def hot_tags(limit=20):
    init()
    counts = {}
    for r in _connect().execute("SELECT tags FROM posts").fetchall():
        for t in _loads(r["tags"], []):
            counts[t] = counts.get(t, 0) + 1
    return sorted(counts.items(), key=lambda kv: kv[1], reverse=True)[:limit]


def all_media_names():
    """所有被引用的图片/视频文件名，用于清理孤儿文件"""
    init()
    used = set()
    conn = _connect()
    for row in conn.execute("SELECT images, videos FROM posts").fetchall():
        for k in ("images", "videos"):
            for m in _loads(row[k], []):
                used.add(m.get("name"))
    for row in conn.execute("SELECT images, videos FROM replies").fetchall():
        for k in ("images", "videos"):
            for m in _loads(row[k], []):
                used.add(m.get("name"))
    used.discard(None)
    return used


# 已知测试账号前缀（和 cleanup_test_data.py 保持一致）
TEST_NAME_PREFIXES = (
    "t_", "p_", "pol_", "n_", "ow_", "img_", "vid_", "key_", "aic_", "gd_",
    "e2e", "own_", "ui_", "sec_", "dbg", "tmx", "ph", "tut_", "hist_",
    "prof_", "shows", "sw", "sz", "sp", "cc", "uit", "uic", "ait_", "fl_",
    "fa", "lg_", "pf_", "md_", "a365", "dy_", "pv_", "st_", "ss_", "nt_",
    "dg_", "ib_", "mt_", "rt_", "fx_", "c101_", "gr_", "op_", "wb_", "wv_",
    "wdbg_", "bl_", "bla", "blb", "ic_", "alice", "bob", "u_test_", "u_aitest",
    "cacheuser", "bm_", "bm2_", "bmr_", "bmr2_", "bmw_", "dbg",
    "soltest", "bms_", "bma_", "soA_", "soB_", "sa_", "sb_",
)


def clear_test_data(extra_prefixes=()):
    """
    只删测试账号发的帖子，**绝不清整表**。

    为什么不能直接用 clear_all()：
      它删整张表。测试拿它当清理，每次跑测试都会抹掉真实用户的帖子。
      这和「按非 AnxueP 白名单删账号」是同一类错误。

    返回删掉的条数。
    """
    conn = _connect()
    prefixes = tuple(TEST_NAME_PREFIXES) + tuple(extra_prefixes)
    rows = conn.execute("SELECT id, uid, name FROM posts").fetchall()
    n = 0
    for r in rows:
        uid = (r["uid"] or "")
        nm = (r["name"] or "")
        hit = (any(uid.startswith(x) for x in prefixes) or
               any(nm.startswith(x) for x in prefixes))
        if not hit:
            continue
        conn.execute("DELETE FROM replies WHERE postId=?", (r["id"],))
        conn.execute("DELETE FROM ai_cache WHERE postId=?", (r["id"],))
        conn.execute("DELETE FROM posts WHERE id=?", (r["id"],))
        n += 1
    return n


def clear_all():
    """清空所有表。**只有迁移脚本能用**。

    测试套件禁止调用 —— 它会抹掉真实用户的数据。
    测试请用 clear_test_data()。
    """
    init()
    with _write_lock:
        conn = _connect()
        n_posts = conn.execute("SELECT COUNT(*) FROM posts").fetchone()[0]
        n_replies = conn.execute("SELECT COUNT(*) FROM replies").fetchone()[0]
        conn.execute("DELETE FROM replies")
        conn.execute("DELETE FROM posts")
    return {"posts": n_posts, "replies": n_replies}


# ================================================================ 赞踩
# ---------------------------------------------------------------- 书签


def add_bookmark(uid, postId):
    """
    收藏一篇帖子。返回 (ok, 状态)。

    幂等：已经收藏过就返回 True + "已收藏"，不报错。
    为什么不报错：用户连点两下不该看到红色错误提示。
    """
    if not uid or not postId:
        return False, "参数缺失"
    conn = _connect()
    # 先确认帖子存在 —— 防止收藏一个已删除的帖子（之后列表里出现空条目）
    row = conn.execute("SELECT id FROM posts WHERE id=?", (postId,)).fetchone()
    if not row:
        return False, "帖子不存在"
    try:
        conn.execute(
            "INSERT OR IGNORE INTO bookmarks (uid, postId, createdAt) VALUES (?,?,?)",
            (uid, postId, int(time.time() * 1000)))
        conn.commit()
        return True, "已收藏"
    except sqlite3.Error as e:
        return False, "收藏失败：%s" % e


def remove_bookmark(uid, postId):
    """取消收藏。幂等：没收藏过也返回成功。"""
    if not uid or not postId:
        return False, "参数缺失"
    conn = _connect()
    conn.execute("DELETE FROM bookmarks WHERE uid=? AND postId=?", (uid, postId))
    conn.commit()
    return True, "已取消收藏"


def is_bookmarked(uid, postId):
    """某人是否收藏了某帖"""
    if not uid or not postId:
        return False
    conn = _connect()
    row = conn.execute(
        "SELECT 1 FROM bookmarks WHERE uid=? AND postId=?", (uid, postId)).fetchone()
    return row is not None


def bookmarked_ids(uid):
    """某人收藏的所有帖子 id，用于批量标记按钮状态"""
    if not uid:
        return set()
    conn = _connect()
    rows = conn.execute(
        "SELECT postId FROM bookmarks WHERE uid=?", (uid,)).fetchall()
    return {r["postId"] for r in rows}


def list_bookmarks(uid, limit=50, offset=0):
    """
    某人的收藏列表，按收藏时间倒序。

    返回 [{post..., bookmarkedAt}]。
    用 JOIN 拿帖子信息，已经删掉的帖子自动排除（JOIN 不上）。
    """
    if not uid:
        return []
    conn = _connect()
    rows = conn.execute(
        """
        SELECT p.*, b.createdAt AS bookmarkedAt
          FROM bookmarks b
          JOIN posts p ON p.id = b.postId
         WHERE b.uid = ?
         ORDER BY b.createdAt DESC
         LIMIT ? OFFSET ?
        """, (uid, int(limit), int(offset))).fetchall()
    return [dict(r) for r in rows]


def count_bookmarks(uid):
    """收藏总数（分页用）"""
    if not uid:
        return 0
    conn = _connect()
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM bookmarks WHERE uid=?", (uid,)).fetchone()
    return int(row["n"] or 0)


def vote_reply(replyId, uid, vote):
    """
    给回复投赞成/反对。vote: 1 赞，-1 踩，0 取消。

    返回 (ok, 结果 dict 或错误)。

    规则：
      - 同一个人只能有一个态度，换态度时改 vote，取消时删记录
      - 计数和投票记录在同一个事务里更新，不会出现「记录有但计数没加」

    为什么要单独存投票记录：
      likeCount 字段只是缓存，真正的「谁投过」在这里。
      没有它的话，用户点一下赞就能无限刷新计数。
    """
    if vote not in (1, -1, 0):
        return False, "vote 只能是 1 / -1 / 0"
    conn = _connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT likeCount, dislikeCount FROM replies WHERE id=?",
                           (replyId,)).fetchone()
        if not row:
            conn.execute("ROLLBACK")
            return False, "回复不存在"
        like = int(row["likeCount"] or 0)
        dis = int(row["dislikeCount"] or 0)

        old = conn.execute(
            "SELECT vote FROM reply_votes WHERE replyId=? AND uid=?",
            (replyId, uid)).fetchone()
        old_v = int(old["vote"]) if old else 0

        if old_v == vote:
            # 状态没变，直接返回（幂等）
            conn.execute("COMMIT")
            return True, {"like": like, "dislike": dis, "my": vote}

        # 先撤掉旧票
        if old_v == 1:
            like = max(0, like - 1)
        elif old_v == -1:
            dis = max(0, dis - 1)

        # 再记新票
        if vote == 1:
            like += 1
        elif vote == -1:
            dis += 1

        if vote == 0:
            conn.execute("DELETE FROM reply_votes WHERE replyId=? AND uid=?",
                         (replyId, uid))
        elif old_v == 0:
            conn.execute(
                "INSERT INTO reply_votes (replyId, uid, vote, createdAt) "
                "VALUES (?,?,?,?)", (replyId, uid, vote, int(time.time())))
        else:
            conn.execute(
                "UPDATE reply_votes SET vote=?, createdAt=? "
                "WHERE replyId=? AND uid=?",
                (vote, int(time.time()), replyId, uid))

        conn.execute("UPDATE replies SET likeCount=?, dislikeCount=? WHERE id=?",
                     (like, dis, replyId))
        conn.execute("COMMIT")
        return True, {"like": like, "dislike": dis, "my": vote}
    except Exception as e:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        return False, "投票失败：%s" % str(e)[:80]


def votes_for(uid, reply_ids):
    """一次取出一批回复里，这个用户投过什么。返回 {replyId: vote}。"""
    if not uid or not reply_ids:
        return {}
    conn = _connect()
    qs = ",".join("?" * len(reply_ids))
    rows = conn.execute(
        "SELECT replyId, vote FROM reply_votes WHERE uid=? AND replyId IN (%s)" % qs,
        (uid,) + tuple(reply_ids)).fetchall()
    return {r["replyId"]: int(r["vote"]) for r in rows}


# ================================================================ 通知
def add_notification(uid, ntype, fromUid="", fromName="", postId="",
                     postTitle="", replyId="", text="", link=""):
    """写一条通知。返回 id。uid 为空或等于自己时不写（不给自己发通知）。"""
    if not uid:
        return ""
    if fromUid and fromUid == uid:
        return ""       # 自己 @ 自己、自己赞自己，不发通知
    conn = _connect()
    nid = "n_" + secrets.token_hex(8)
    conn.execute(
        "INSERT INTO notifications (id, uid, type, fromUid, fromName, postId, "
        "postTitle, replyId, text, link, readAt, createdAt) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,0,?)",
        (nid, uid, ntype, fromUid, fromName, postId, postTitle, replyId,
         text, link, int(time.time())))
    return nid


def list_notifications(uid, limit=50, only_unread=False):
    conn = _connect()
    sql = "SELECT * FROM notifications WHERE uid=?"
    if only_unread:
        sql += " AND readAt=0"
    sql += " ORDER BY createdAt DESC LIMIT ?"
    rows = conn.execute(sql, (uid, max(1, min(int(limit), 200)))).fetchall()
    return [dict(r) for r in rows]


def unread_count(uid):
    if not uid:
        return 0
    conn = _connect()
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM notifications WHERE uid=? AND readAt=0",
        (uid,)).fetchone()
    return int(row["n"] or 0)


def mark_read(uid, ids=None):
    """
    标记已读。ids 为空就全部已读。
    返回实际标记的条数。
    """
    conn = _connect()
    now = int(time.time())
    if not ids:
        cur = conn.execute(
            "UPDATE notifications SET readAt=? WHERE uid=? AND readAt=0",
            (now, uid))
        return cur.rowcount
    qs = ",".join("?" * len(ids))
    cur = conn.execute(
        "UPDATE notifications SET readAt=? WHERE uid=? AND readAt=0 AND id IN (%s)" % qs,
        (now, uid) + tuple(ids))
    return cur.rowcount


def delete_notification(uid, nid):
    conn = _connect()
    cur = conn.execute("DELETE FROM notifications WHERE uid=? AND id=?", (uid, nid))
    return cur.rowcount > 0


def clear_notifications(uid):
    conn = _connect()
    cur = conn.execute("DELETE FROM notifications WHERE uid=?", (uid,))
    return cur.rowcount


# ================================================================ 积分
# 余额存在 users 表外，用一个专门的表更干净：
# users.json 是账号文件，积分是业务数据，放一起会让账号文件越来越大。
def _ensure_balance_table(conn):
    conn.execute(
        "CREATE TABLE IF NOT EXISTS balances ("
        "  uid TEXT PRIMARY KEY,"
        "  points INTEGER NOT NULL DEFAULT 0,"
        "  updatedAt INTEGER NOT NULL DEFAULT 0)")


def balance(uid):
    if not uid:
        return 0
    conn = _connect()
    _ensure_balance_table(conn)
    row = conn.execute("SELECT points FROM balances WHERE uid=?", (uid,)).fetchone()
    return int(row["points"]) if row else 0


# ---------------------------------------------------------------- 采纳（已解决）


def accept_reply(postId, uid, replyId):
    """
    楼主采纳某条留言为该帖的正确答案。

    返回 (ok, 结果 dict 或错误)。

    校验：
      1. 帖子存在
      2. 调用者是楼主（只有楼主能判断「这个答案对不对」）
      3. 留言确实属于这个帖子（否则跨帖伪造）
    """
    if not (postId and uid and replyId):
        return False, "参数缺失"
    conn = _connect()
    post = conn.execute(
        "SELECT uid, solvedAt FROM posts WHERE id=?", (postId,)).fetchone()
    if not post:
        return False, "帖子不存在"
    if post["uid"] != uid:
        return False, "只有楼主能采纳答案"
    rep = conn.execute(
        "SELECT id FROM replies WHERE id=? AND postId=?",
        (replyId, postId)).fetchone()
    if not rep:
        return False, "这条留言不属于这个帖子"

    now = int(time.time() * 1000)
    conn.execute(
        "UPDATE posts SET acceptedReplyId=?, solvedAt=? WHERE id=?",
        (replyId, now, postId))
    conn.commit()
    return True, {"acceptedReplyId": replyId, "solvedAt": now}


def unaccept_reply(postId, uid):
    """取消采纳（点错了要能改）"""
    if not (postId and uid):
        return False, "参数缺失"
    conn = _connect()
    post = conn.execute("SELECT uid FROM posts WHERE id=?", (postId,)).fetchone()
    if not post:
        return False, "帖子不存在"
    if post["uid"] != uid:
        return False, "只有楼主能取消采纳"
    conn.execute(
        "UPDATE posts SET acceptedReplyId='', solvedAt=0 WHERE id=?",
        (postId,))
    conn.commit()
    return True, {"acceptedReplyId": "", "solvedAt": 0}


def is_solved(post):
    """帖子是否已解决（传入一行 dict）"""
    if not post:
        return False
    return bool(post.get("acceptedReplyId") or post.get("solvedAt"))


# ---------------------------------------------------------------- 番茄钟

FOCUS_MIN_MINUTES = 25      # 满多少分钟算一个完整番茄
FOCUS_POINTS = 20           # 一个番茄的积分
FOCUS_DAILY_CAP = 8         # 每天最多几个番茄有积分（防刷分）


def focus_start(uid, target=FOCUS_MIN_MINUTES):
    """
    开始一个番茄。返回 (ok, {sessionId} 或错误)。

    如果用户上次的番茄还没结束（比如中途关了网页），
    直接作废上一条，开新的 —— 不让悬空记录累积。
    """
    if not uid:
        return False, "缺少用户"
    conn = _connect()
    now = int(time.time() * 1000)
    # 作废未结束的旧记录
    conn.execute(
        "UPDATE focus_sessions SET done=0, endedAt=?, minutes=0 "
        "WHERE uid=? AND endedAt=0", (now, uid))
    sid = "f_" + secrets.token_hex(8)
    conn.execute(
        "INSERT INTO focus_sessions (id, uid, startedAt, target) VALUES (?,?,?,?)",
        (sid, uid, now, int(target)))
    conn.commit()
    return True, {"sessionId": sid, "startedAt": now,
                  "target": int(target), "points": FOCUS_POINTS}


def focus_finish(uid, sid, day):
    """
    结束番茄。day 是本地时区的 YYYY-MM-DD（由调用方算好）。

    返回 (ok, 结果)。结果含：
      minutes  实际专注分钟数
      done     是否算完成（满 25 分钟）
      points   本次得分
      capped   是否撞到每日上限
      balance  当前积分

    **关键：时长由服务端算，不看前端说什么。**
    """
    if not uid or not sid:
        return False, "缺少参数"
    conn = _connect()
    now = int(time.time() * 1000)
    row = conn.execute(
        "SELECT startedAt, target, endedAt FROM focus_sessions "
        "WHERE id=? AND uid=?", (sid, uid)).fetchone()
    if not row:
        return False, "这个番茄不存在"
    if int(row["endedAt"] or 0) > 0:
        return False, "这个番茄已经结束过了"

    elapsed_ms = now - int(row["startedAt"])
    minutes = max(0, elapsed_ms // 60000)
    target = int(row["target"] or FOCUS_MIN_MINUTES)
    need = max(FOCUS_MIN_MINUTES, target)
    done = 1 if minutes >= need else 0

    points = 0
    capped = False
    if done:
        # 今天已经完成几个番茄？
        today_done = conn.execute(
            "SELECT COUNT(*) AS n FROM focus_sessions "
            "WHERE uid=? AND day=? AND done=1", (uid, day)).fetchone()["n"]
        if int(today_done) >= FOCUS_DAILY_CAP:
            capped = True
        else:
            points = FOCUS_POINTS

    conn.execute(
        "UPDATE focus_sessions SET endedAt=?, minutes=?, day=?, done=?, points=? "
        "WHERE id=?", (now, minutes, day, done, points, sid))
    conn.commit()

    balance = None
    if points:
        okp, res = add_points(uid, points, "focus",
                              "%d 分钟专注" % minutes)
        if okp:
            balance = res
        else:
            # 加分失败也不能让番茄记录丢掉，只是没拿到分
            points = 0

    return True, {
        "minutes": int(minutes),
        "done": bool(done),
        "points": int(points),
        "capped": capped,
        "need": int(need),
        "balance": balance,
    }


def focus_today(uid, day):
    """今天已经专注了多少分钟、拿了多少分、完成了几个番茄"""
    if not uid:
        return {"minutes": 0, "points": 0, "sessions": 0}
    conn = _connect()
    # 已结束的 + 正在进行的（进行中的按 now-startedAt 估算）
    rows = conn.execute(
        "SELECT minutes, points, done FROM focus_sessions "
        "WHERE uid=? AND day=? AND done=1", (uid, day)).fetchall()
    minutes = sum(int(r["minutes"] or 0) for r in rows)
    points = sum(int(r["points"] or 0) for r in rows)
    return {"minutes": minutes, "points": points, "sessions": len(rows)}


def focus_week(uid, days):
    """
    最近 N 天（含今天）的专注统计。

    days 是日期字符串列表，调用方按本地时区生成。
    返回 {totalMinutes, days: [{day, minutes, sessions}], byDay: {...}}
    """
    if not uid or not days:
        return {"totalMinutes": 0, "days": [], "byDay": {}}
    conn = _connect()
    marks = ",".join("?" * len(days))
    rows = conn.execute(
        "SELECT day, SUM(minutes) AS m, COUNT(*) AS n "
        "FROM focus_sessions "
        "WHERE uid=? AND done=1 AND day IN (%s) "
        "GROUP BY day" % marks, (uid, *days)).fetchall()
    by_day = {r["day"]: {"minutes": int(r["m"] or 0),
                         "sessions": int(r["n"] or 0)} for r in rows}
    out = []
    total = 0
    for d in days:
        rec = by_day.get(d, {"minutes": 0, "sessions": 0})
        out.append({"day": d, **rec})
        total += rec["minutes"]
    return {"totalMinutes": total, "days": out, "byDay": by_day}


def focus_has_running(uid):
    """有没有正在进行的番茄（用来恢复页面状态）"""
    if not uid:
        return None
    conn = _connect()
    row = conn.execute(
        "SELECT id, startedAt, target FROM focus_sessions "
        "WHERE uid=? AND endedAt=0 ORDER BY startedAt DESC LIMIT 1",
        (uid,)).fetchone()
    if not row:
        return None
    return {"sessionId": row["id"], "startedAt": int(row["startedAt"]),
            "target": int(row["target"] or FOCUS_MIN_MINUTES)}


def add_points(uid, delta, reason, note=""):
    """
    加/扣积分。返回 (ok, 新余额 或 错误)。

    扣分时余额不足直接拒绝，不会变成负数。
    余额和流水在同一个事务里改。
    """
    if not uid:
        return False, "缺少用户"
    conn = _connect()
    _ensure_balance_table(conn)
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT points FROM balances WHERE uid=?", (uid,)).fetchone()
        cur = int(row["points"]) if row else 0
        nxt = cur + int(delta)
        if nxt < 0:
            conn.execute("ROLLBACK")
            return False, "积分不够（当前 %d，需要 %d）" % (cur, -int(delta))
        now = int(time.time())
        if row:
            conn.execute("UPDATE balances SET points=?, updatedAt=? WHERE uid=?",
                         (nxt, now, uid))
        else:
            conn.execute("INSERT INTO balances (uid, points, updatedAt) VALUES (?,?,?)",
                         (uid, nxt, now))
        conn.execute(
            "INSERT INTO points_ledger (id, uid, delta, reason, note, balance, createdAt) "
            "VALUES (?,?,?,?,?,?,?)",
            ("pl_" + secrets.token_hex(8), uid, int(delta), reason, note, nxt, now))
        conn.execute("COMMIT")
        return True, nxt
    except Exception as e:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        return False, "积分操作失败：%s" % str(e)[:80]


def ledger(uid, limit=50):
    conn = _connect()
    rows = conn.execute(
        "SELECT * FROM points_ledger WHERE uid=? ORDER BY createdAt DESC LIMIT ?",
        (uid, max(1, min(int(limit), 200)))).fetchall()
    return [dict(r) for r in rows]


# ================================================================ 签到
CHECKIN_BASE = 5        # 每天基础分
CHECKIN_STREAK_BONUS = 2   # 连签每天多给的分，最多给到 5 天


def checkin(uid, day):
    """
    签到。day 是 'YYYY-MM-DD'（由调用方按本地时区算好）。

    返回 (ok, 结果 dict / 错误)。
    结果含：points（本次得分）、streak（连签天数）、already（今天签过没）
    """
    if not uid or not day:
        return False, "缺少参数"
    conn = _connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        exist = conn.execute(
            "SELECT streak FROM checkins WHERE uid=? AND day=?",
            (uid, day)).fetchone()
        if exist:
            conn.execute("COMMIT")
            return True, {"already": True, "points": 0,
                          "streak": int(exist["streak"] or 1)}

        # 昨天签过就 +1，否则重置为 1
        import datetime as _dt
        y = (_dt.date.fromisoformat(day) - _dt.timedelta(days=1)).isoformat()
        prev = conn.execute(
            "SELECT streak FROM checkins WHERE uid=? AND day=?", (uid, y)).fetchone()
        streak = (int(prev["streak"]) + 1) if prev else 1

        conn.execute(
            "INSERT INTO checkins (uid, day, streak, createdAt) VALUES (?,?,?,?)",
            (uid, day, streak, int(time.time())))
        conn.execute("COMMIT")
    except Exception as e:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        return False, "签到失败：%s" % str(e)[:80]

    # 积分单独走 add_points（它自己开事务）
    bonus = min(max(streak - 1, 0), 5) * CHECKIN_STREAK_BONUS
    gained = CHECKIN_BASE + bonus
    ok2, res = add_points(uid, gained, "checkin", "签到第 %d 天" % streak)
    if not ok2:
        return False, res
    return True, {"already": False, "points": gained, "streak": streak,
                  "balance": res}


def checkin_status(uid, today):
    """今天签了没、连签几天、总签几天。"""
    conn = _connect()
    row = conn.execute("SELECT streak FROM checkins WHERE uid=? AND day=?",
                       (uid, today)).fetchone()
    total = conn.execute("SELECT COUNT(*) AS n FROM checkins WHERE uid=?",
                         (uid,)).fetchone()
    last = conn.execute(
        "SELECT day, streak FROM checkins WHERE uid=? ORDER BY day DESC LIMIT 1",
        (uid,)).fetchone()
    # 连签：如果最后一次不是今天也不是昨天，说明断了
    import datetime as _dt
    streak_now = 0
    if last:
        y = (_dt.date.fromisoformat(today) - _dt.timedelta(days=1)).isoformat()
        if last["day"] in (today, y):
            streak_now = int(last["streak"] or 0)
    return {
        "checked": bool(row),
        "todayStreak": int(row["streak"]) if row else 0,
        "streak": streak_now,
        "total": int(total["n"] or 0),
        "lastDay": (last["day"] if last else ""),
    }


# ================================================================ 发光特效
def set_glow(postId, until):
    conn = _connect()
    cur = conn.execute("UPDATE posts SET glowUntil=? WHERE id=?", (int(until), postId))
    return cur.rowcount > 0


# ================================================================ 任务（积分兑换的一种）
def create_task(uid, title, body, reward):
    conn = _connect()
    tid = "tk_" + secrets.token_hex(8)
    now = int(time.time())
    conn.execute(
        "INSERT INTO tasks (id, uid, title, body, reward, status, createdAt, updatedAt) "
        "VALUES (?,?,?,?,?,'open',?,?)", (tid, uid, title, body, int(reward), now, now))
    return tid


def list_tasks(limit=50, status=None):
    conn = _connect()
    if status:
        rows = conn.execute(
            "SELECT * FROM tasks WHERE status=? ORDER BY createdAt DESC LIMIT ?",
            (status, max(1, min(int(limit), 200)))).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM tasks ORDER BY createdAt DESC LIMIT ?",
            (max(1, min(int(limit), 200)),)).fetchall()
    return [dict(r) for r in rows]


def take_task(taskId, uid, name):
    """接任务。同一个任务只能一个人接。"""
    conn = _connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT status FROM tasks WHERE id=?", (taskId,)).fetchone()
        if not row:
            conn.execute("ROLLBACK")
            return False, "任务不存在"
        if row["status"] != "open":
            conn.execute("ROLLBACK")
            return False, "任务已经被接了"
        conn.execute(
            "UPDATE tasks SET status='taken', takerUid=?, takerName=?, updatedAt=? "
            "WHERE id=?", (uid, name, int(time.time()), taskId))
        conn.execute("COMMIT")
        return True, "已接单"
    except Exception as e:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        return False, str(e)[:80]


def finish_task(taskId, takerUid, result):
    """完成任务，把悬赏积分从发布者转给接单人。"""
    conn = _connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM tasks WHERE id=?", (taskId,)).fetchone()
        if not row:
            conn.execute("ROLLBACK")
            return False, "任务不存在"
        if row["status"] != "taken":
            conn.execute("ROLLBACK")
            return False, "任务状态不对"
        if row["takerUid"] != takerUid:
            conn.execute("ROLLBACK")
            return False, "只有接单的人能提交"
        conn.execute(
            "UPDATE tasks SET status='done', result=?, updatedAt=? WHERE id=?",
            (result, int(time.time()), taskId))
        conn.execute("COMMIT")
    except Exception as e:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        return False, str(e)[:80]

    # 赏金转账：先扣发布者，再给接单人
    ok1, r1 = add_points(row["uid"], -int(row["reward"]), "task_pay",
                         "任务「%s」赏金" % row["title"][:20])
    if not ok1:
        # 发布者积分不够（理论上不该发生，发布时已冻结）
        return False, "发放赏金失败：%s" % r1
    ok2, r2 = add_points(takerUid, int(row["reward"]), "task_reward",
                         "完成「%s」" % row["title"][:20])
    if not ok2:
        add_points(row["uid"], int(row["reward"]), "task_refund", "赏金退回")
        return False, "发放赏金失败：%s" % r2
    return True, {"reward": int(row["reward"])}


def cancel_task(taskId, uid):
    conn = _connect()
    row = conn.execute("SELECT * FROM tasks WHERE id=?", (taskId,)).fetchone()
    if not row:
        return False, "任务不存在"
    if row["uid"] != uid:
        return False, "只能取消自己发的任务"
    if row["status"] not in ("open",):
        return False, "已经有人接了，不能取消"
    conn.execute("UPDATE tasks SET status='cancelled', updatedAt=? WHERE id=?",
                 (int(time.time()), taskId))
    return True, "已取消"
