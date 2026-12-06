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
"""图片上传回归：上传 / 类型校验 / 大小限制 / 发帖带图 / 留言带图 / 静态访问 / 安全"""
import base64
import json
import os
import sys
import urllib.error
import urllib.request
import uuid
import zlib
import struct

BASE = os.environ.get("ASS_BASE", "http://127.0.0.1:8921")
FAILS = []
# 彩色控制台输出
import colorlog as _cl  # noqa: E402
_cl.install()



def call(method, path, body=None, token=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8"))
        except Exception:
            return e.code, {}
    except Exception as e:
        return 0, {"error": str(e)}


def head(url):
    req = urllib.request.Request(BASE + url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.headers.get("Content-Type", ""), len(r.read())
    except urllib.error.HTTPError as e:
        return e.code, "", 0


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (("  " + str(extra)) if not cond else ""))
    if not cond:
        FAILS.append(name)


def make_png(w, h, color=(90, 160, 255)):
    """生成一张最小合法的 PNG，不依赖 Pillow"""
    def chunk(typ, data):
        c = struct.pack(">I", len(data)) + typ + data
        return c + struct.pack(">I", zlib.crc32(typ + data) & 0xffffffff)
    raw = b""
    for _ in range(h):
        raw += b"\x00" + bytes(color) * w
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) +
            chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


suffix = uuid.uuid4().hex[:8]
st, r = call("POST", "/api/auth/register",
             {"name": "img_" + suffix, "password": "pw123456", "email": "img" + suffix + "@e.com"})
check("register", st == 200 and r.get("ok"), (st, r))
tok = r.get("token")

png = make_png(64, 40)
b64 = base64.b64encode(png).decode()

# 1. 上传
st, r = call("POST", "/api/upload", {"data": "data:image/png;base64," + b64}, token=tok)
check("upload png", st == 200 and r.get("ok") and r.get("name"), (st, r))
name = r.get("name", "")
url = r.get("url", "")

# 2. 静态访问
st2, ctype, size = head(url)
check("serve uploaded image", st2 == 200 and size == len(png), (st2, ctype, size))
check("content-type image", ctype.startswith("image/"), ctype)

# 3. 未登录不能上传
st, r = call("POST", "/api/upload", {"data": b64})
check("anon cannot upload", st == 401, (st, r))

# 4. 非图片被拒
st, r = call("POST", "/api/upload", {"data": base64.b64encode(b"not an image at all").decode()}, token=tok)
check("reject non-image", st == 400, (st, r))

# 5. 超大文件被拒（构造 6MB）
big = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x00" * (6 * 1024 * 1024)).decode()
st, r = call("POST", "/api/upload", {"data": big}, token=tok)
check("reject oversize", st == 400, (st, r))

# 6. 发帖带图
st, r = call("POST", "/api/post", {
    "title": "图片测试 " + suffix, "body": "正文", "category": "note",
    "tags": "测试", "images": [{"name": name, "w": 64, "h": 40}]
}, token=tok)
check("create post with image", st == 200 and r.get("ok"), (st, r))
pid = r.get("post", {}).get("id")
imgs = r.get("post", {}).get("images") or []
check("post has image url", imgs and imgs[0].get("url") == url, imgs)

# 7. 帖子详情返回图片
st, r = call("GET", "/api/post?id=" + pid)
p = r.get("post", {})
check("detail returns images", len(p.get("images") or []) == 1, p.get("images"))

# 8. 只有图片没有正文也能发
st, r = call("POST", "/api/post", {
    "title": "纯图片帖 " + suffix, "body": "", "category": "note",
    "images": [{"name": name}]
}, token=tok)
check("post with images only", st == 200 and r.get("ok"), (st, r))
pid2 = r.get("post", {}).get("id")

# 9. 留言带图
st, r = call("POST", "/api/replies", {"id": pid, "body": "看图", "images": [{"name": name}]}, token=tok)
check("reply with image", st == 200 and r.get("ok"), (st, r))
st, r = call("GET", "/api/replies?id=" + pid)
rows = r.get("replies") or []
check("reply image returned", rows and (rows[0].get("images") or []), rows[:1])

# 10. 非法文件名（路径穿越）被丢弃
st, r = call("POST", "/api/post", {
    "title": "穿越测试 " + suffix, "body": "x",
    "images": [{"name": "../../../etc/passwd"}, {"name": "..\\..\\win.ini"},
               {"name": "../../serve.py"}, {"name": "a.png"}, {"name": "x/../y.png"},
               {"name": ".htaccess"}, {"name": "</ script>.png"}]
}, token=tok)
imgs = (r.get("post") or {}).get("images") or []
# 只应留下「纯文件名 + 合法扩展名」的那一条（a.png）
check("only safe filename kept", len(imgs) == 1 and imgs[0]["name"] == "a.png", imgs)

# 11. 直接访问穿越路径被拒
st2, _, _ = head("/uploads/../serve.py")
check("uploads traversal blocked", st2 == 404 or st2 == 400, st2)

# 12. 编辑帖子换图
st, r = call("POST", "/api/post/update", {"id": pid, "images": []}, token=tok)
check("edit clears images", st == 200 and not (r.get("post", {}).get("images")), r)

# 清理
for q in (pid, pid2):
    call("DELETE", "/api/post?id=" + q, token=tok)

print()
print("FAILED: %d" % len(FAILS))
sys.exit(1 if FAILS else 0)
