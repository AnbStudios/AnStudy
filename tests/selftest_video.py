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
"""视频上传回归：类型校验 / 大小限制 / 发帖带视频 / 留言带视频 / 静态访问 / 安全"""
import json
import os
import struct
import sys
import urllib.error
import urllib.request
import uuid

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
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8"))
        except Exception:
            return e.code, {}
    except Exception as e:
        return 0, {"error": str(e)}


def upload_video(raw, token):
    req = urllib.request.Request(BASE + "/api/upload/video", data=raw, method="POST")
    req.add_header("Content-Type", "application/octet-stream")
    req.add_header("Content-Length", str(len(raw)))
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


def make_mp4(size=4096):
    """构造一个结构上像 MP4 的字节串：ftyp box + 填充"""
    ftyp = b"ftyp" + b"isom" + b"\x00\x00\x02\x00" + b"isomiso2avc1mp41"
    box = struct.pack(">I", len(ftyp) + 4) + ftyp
    pad = b"\x00" * max(0, size - len(box))
    return box + pad


suffix = uuid.uuid4().hex[:8]
st, r = call("POST", "/api/auth/register",
             {"name": "vid_" + suffix, "password": "pw123456", "email": "vid" + suffix + "@e.com"})
check("register", st == 200 and r.get("ok"), (st, r))
tok = r.get("token")

mp4 = make_mp4(8192)

# 1. 正常上传
st, r = upload_video(mp4, tok)
check("upload mp4", st == 200 and r.get("ok") and r.get("name"), (st, r))
name = r.get("name", "")
url = r.get("url", "")
check("extension is mp4", name.endswith(".mp4"), name)
check("kind is video", r.get("kind") == "video", r.get("kind"))

# 2. 静态访问
req = urllib.request.Request(BASE + url)
with urllib.request.urlopen(req, timeout=10) as resp:
    data = resp.read()
    ctype = resp.headers.get("Content-Type", "")
check("serve video", len(data) == len(mp4), (len(data), len(mp4)))
check("content-type video", "video/" in ctype, ctype)

# 3. 未登录不能传
st, r = upload_video(mp4, None)
check("anon cannot upload video", st == 401, (st, r))

# 4. 非视频被拒
st, r = upload_video(b"just some text, definitely not a video file here", tok)
check("reject non-video", st == 400, (st, r))

# 5. 超大被拒：服务端在流式写入超过 80MB 时立即中止并断开连接，
#    客户端表现为连接被重置（这比先收完 81MB 再报 413 更省内存/带宽）
big_head = make_mp4(0)
st, r = upload_video(big_head + b"\x00" * (81 * 1024 * 1024), tok)
# 两种情况都算合格：服务端提前断开（st==0，连接被重置），或返回 413/400
aborted = (st == 0 and "10053" in str(r.get("error", "")))
check("reject oversize video", aborted or st in (400, 413), (st, r))
if aborted:
    print("      （服务端在流式写入中超限，主动断开连接）")

# 6. WebM 识别（EBML 头）
webm = b"\x1a\x45\xdf\xa3" + b"\x00" * 2048
st, r = upload_video(webm, tok)
check("upload webm", st == 200 and r.get("ok") and r.get("name", "").endswith(".webm"), (st, r))
webm_name = r.get("name", "")

# 7. 发帖带视频
st, r = call("POST", "/api/post", {
    "title": "视频测试 " + suffix, "body": "看视频", "category": "note",
    "images": [], "videos": [{"name": name, "w": 640, "h": 360, "duration": 8.5}]
}, token=tok)
check("create post with video", st == 200 and r.get("ok"), (st, r))
pid = (r.get("post") or {}).get("id")
vids = (r.get("post") or {}).get("videos") or []
check("post has video url", vids and vids[0].get("url") == url, vids)
check("duration kept", vids and abs(vids[0].get("duration", 0) - 8.5) < 0.01, vids)

# 8. 详情返回视频
st, r = call("GET", "/api/post?id=" + pid)
check("detail returns videos", len((r.get("post") or {}).get("videos") or []) == 1, r.get("post", {}).get("videos"))

# 9. 只有视频没正文
st, r = call("POST", "/api/post", {
    "title": "纯视频帖 " + suffix, "body": "", "category": "note",
    "videos": [{"name": name}]
}, token=tok)
check("post with video only", st == 200 and r.get("ok"), (st, r))
pid2 = (r.get("post") or {}).get("id")

# 10. 留言带视频
st, r = call("POST", "/api/replies", {"id": pid, "body": "补充视频", "videos": [{"name": webm_name}]}, token=tok)
check("reply with video", st == 200 and r.get("ok"), (st, r))
st, r = call("GET", "/api/replies?id=" + pid)
rows = r.get("replies") or []
check("reply video returned", rows and (rows[0].get("videos") or []), rows[:1])

# 11. 超过 1 个视频会被截断
st, r = call("POST", "/api/post", {
    "title": "多视频 " + suffix, "body": "x",
    "videos": [{"name": name}, {"name": webm_name}]
}, token=tok)
check("only first video kept", len((r.get("post") or {}).get("videos") or []) == 1, r.get("post", {}).get("videos"))

# 12. 非法文件名被丢弃
st, r = call("POST", "/api/post", {
    "title": "视频穿越 " + suffix, "body": "x",
    "videos": [{"name": "../../evil.mp4"}, {"name": "a.exe"}, {"name": "b.mp4"}]
}, token=tok)
vs = (r.get("post") or {}).get("videos") or []
check("video name whitelist", len(vs) == 1 and vs[0]["name"] == "b.mp4", vs)

# 13. 图片接口不接受视频扩展名（走 /api/upload 会被当成非法图片）
import base64
st, r = call("POST", "/api/upload", {"data": base64.b64encode(mp4).decode()}, token=tok)
check("image endpoint rejects video", st == 400, (st, r))

# 14. 访问穿越路径
try:
    req = urllib.request.Request(BASE + "/uploads/../serve.py")
    with urllib.request.urlopen(req, timeout=10) as resp:
        check("uploads traversal blocked", resp.status == 404, resp.status)
except urllib.error.HTTPError as e:
    check("uploads traversal blocked", e.code == 404, e.code)

# 清理
for q in (pid, pid2):
    if q:
        call("DELETE", "/api/post?id=" + q, token=tok)

print()
print("FAILED: %d" % len(FAILS))
sys.exit(1 if FAILS else 0)
