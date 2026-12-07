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
"""附件：上传 / 下载 / 安全 / AI 读文本 全链路测试"""
import json
import os
import sys
import urllib.error
import urllib.request
import uuid

# 用脚本自身所在目录，别写死本机路径（别人 clone 到哪都能跑）
import colorlog as _cl
import testenv as te   # noqa: E402
_cl.install()
BASE = os.environ.get("ASS_BASE", "http://127.0.0.1:8921")
FAILS = []

import accounts as acct   # noqa: E402
import attachments as att  # noqa: E402
import db                 # noqa: E402
import forum as fm        # noqa: E402


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (("  " + str(extra)) if not cond else ""))
    if not cond:
        FAILS.append(name)

# AI 是否可用（决定哪些断言能真测）
_ai = te.needs_ai()


def call(method, path, body=None, token=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read().decode("utf-8")), r.headers
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8")), e.headers
        except Exception:
            return e.code, {}, e.headers
    except Exception as e:
        return 0, {"error": str(e)}, {}


def upload(raw, filename, token):
    """裸二进制上传，文件名放 X-Filename（URL 编码）"""
    from urllib.parse import quote
    req = urllib.request.Request(BASE + "/api/upload/file", data=raw, method="POST")
    req.add_header("Content-Type", "application/octet-stream")
    req.add_header("X-Filename", quote(filename))
    if token:
        req.add_header("Authorization", "Bearer " + token)
    req.add_header("Content-Length", str(len(raw)))
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8"))
        except Exception:
            return e.code, {}
    except Exception as e:
        return 0, {"error": str(e)}


def download(url, token=None):
    req = urllib.request.Request(BASE + url)
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, b""
    except Exception as e:
        return 0, {}, str(e).encode()


S = uuid.uuid4().hex[:6]
NAME = "fl_" + S
db.init()
st, r, _ = call("POST", "/api/auth/register",
                {"name": NAME, "password": "pw123456",
                 "email": NAME + "@e.com", "handle": "fl" + S})
TOK = r.get("token")
check("注册测试账号", bool(TOK), r)

# ============================================================ A. 上传
print("\n--- A. 上传任意文件 ---")
TEXT = "这是笔记内容。\n第一行。\n第二行：导数的定义。\n".encode("utf-8")
st, r = upload(TEXT, "我的笔记.txt", TOK)
check("上传 txt 成功", st == 200 and r.get("ok"), (st, r))
f1 = r.get("file") or {}
check("返回了存储名", bool(f1.get("name")), f1)
check("存储名是 .bin", (f1.get("name") or "").endswith(".bin"), f1.get("name"))
check("原始名保留了中文", f1.get("orig") == "我的笔记.txt", f1.get("orig"))
check("返回了大小", f1.get("size") == len(TEXT), (f1.get("size"), len(TEXT)))
check("返回了 sizeText", bool(f1.get("sizeText")), f1.get("sizeText"))
check("返回了下载地址", (f1.get("url") or "").startswith("/api/file/"), f1.get("url"))

# 各类文件
CASES = [
    ("report.pdf", b"%PDF-1.4\n%fake pdf", True),
    ("data.csv", "a,b,c\n1,2,3\n".encode(), True),
    ("code.py", b"print('hello')\n", True),
    ("archive.zip", b"PK\x03\x04" + b"\x00" * 100, True),
    ("slides.pptx", b"PK\x03\x04" + b"\x00" * 50, True),
    ("page.html", b"<h1>x</h1>", True),
    ("evil.js", b"alert(1)", True),
    ("app.exe", b"MZ\x90\x00fake", False),
    ("setup.msi", b"fake", False),
    ("lib.dll", b"MZ\x90\x00", False),
    ("run.vbs", b"msgbox", False),
    ("x.jar", b"PK\x03\x04", False),
    ("noext", b"data", False),
]
for fn, raw, should_ok in CASES:
    st, res = upload(raw, fn, TOK)
    got = st == 200 and res.get("ok")
    check("上传 %-14s -> %s" % (fn, "允许" if should_ok else "拒绝"),
          got == should_ok, (st, res.get("error")))

# PE 伪装
st, res = upload(b"MZ\x90\x00" + b"\x00" * 200, "innocent.txt", TOK)
check("伪装成 txt 的 exe 被拒", not (st == 200 and res.get("ok")), (st, res))

# 名字净化
st, res = upload(b"x", "../../../etc/passwd.txt", TOK)
if st == 200:
    check("路径穿越的文件名被净化", "/" not in (res.get("file") or {}).get("orig", ""),
          (res.get("file") or {}).get("orig"))

# 超大
st, res = upload(b"x" * (att.ATTACH_MAX + 1024), "big.txt", TOK)
check("超过 25MB 被拒", not (st == 200 and res.get("ok")), st)

# 未登录
st, res = upload(b"x", "a.txt", None)
check("未登录不能上传", st == 401, st)

# ============================================================ B. 下载
print("\n--- B. 下载强制附件 ---")
st, h, body = download(f1.get("url"))
check("能下载", st == 200, st)
check("内容一致", body == TEXT, len(body))
check("强制下载", "attachment" in (h.get("Content-Disposition") or ""), h.get("Content-Disposition"))
check("类型是 octet-stream", h.get("Content-Type") == "application/octet-stream",
      h.get("Content-Type"))
check("禁止嗅探", h.get("X-Content-Type-Options") == "nosniff", h.get("X-Content-Type-Options"))
check("中文文件名在响应头里", "filename*=UTF-8''" in (h.get("Content-Disposition") or ""),
      h.get("Content-Disposition"))

# html 附件也不能被当页面执行
st2, res2 = upload(b"<script>alert(1)</script>", "xss.html", TOK)
if st2 == 200:
    url2 = (res2.get("file") or {}).get("url")
    st3, h3, body3 = download(url2)
    check("html 附件仍强制下载",
          "attachment" in (h3.get("Content-Disposition") or "") and
          h3.get("Content-Type") == "application/octet-stream",
          (h3.get("Content-Disposition"), h3.get("Content-Type")))

st, h, body = download("/api/file/../../serve.py")
check("下载接口防穿越", st in (403, 404), st)
st, h, body = download("/api/file/nonexistent.bin")
check("不存在的文件 404", st == 404, st)

# ============================================================ C. 发帖带上附件
print("\n--- C. 发帖带附件 ---")
st, r, _ = call("POST", "/api/post", {
    "title": "带附件的帖子",
    "body": "正文很短，重点在附件里。",
    "category": "note",
    "tags": ["笔记"],
    "files": [f1],
}, TOK)
check("发帖成功", r.get("ok"), (st, r.get("error")))
post = r.get("post") or {}
pf = post.get("files") or []
check("帖子里有附件", len(pf) == 1, pf)
if pf:
    check("附件带下载地址", pf[0].get("url", "").startswith("/api/file/"), pf[0])
    check("附件带 sizeText", bool(pf[0].get("sizeText")), pf[0])
    check("标记为可读", pf[0].get("readable") is True, pf[0])

st, r, _ = call("GET", "/api/post?id=" + post.get("id", ""))
check("读帖子带出附件", len((r.get("post") or {}).get("files") or []) == 1, r.get("post", {}).get("files"))

# 只有附件没有正文
st, r, _ = call("POST", "/api/post", {
    "title": "只有附件", "body": "", "category": "resource", "files": [f1],
}, TOK)
check("只有附件也能发", r.get("ok"), (st, r.get("error")))

# 伪造的附件名被丢弃
st, r, _ = call("POST", "/api/post", {
    "title": "伪造附件", "body": "x", "category": "note",
    "files": [{"name": "../../etc/passwd", "orig": "x.txt", "size": 10}],
}, TOK)
check("伪造文件名被丢弃", r.get("ok") and not (r.get("post") or {}).get("files"),
      (r.get("post") or {}).get("files"))

# ============================================================ D. AI 读文本
print("\n--- D. AI 读附件文本 ---")
NOTE = """导数是函数变化率。f'(x0) 是曲线在 x0 处切线的斜率。
导数为正曲线上升，为负曲线下降，为 0 可能有极值。
例：y=x^2 的导数是 2x，x=1 处斜率是 2。
""".encode("utf-8")
st, res = upload(NOTE, "导数笔记.txt", TOK)
nf = res.get("file") or {}
st, r, _ = call("POST", "/api/post", {
    "title": "附件里的微分笔记", "body": "", "category": "math", "files": [nf],
}, TOK)
pid = (r.get("post") or {}).get("id")
check("发帖成功", bool(pid), r)

st, r, _ = call("POST", "/api/ai/keywords", {"id": pid}, TOK)
if _ai:
    check("AI 能基于附件出关键词", r.get("ok"), (st, r.get("error")))
else:
    te.skip("AI 能基于附件出关键词", "无 API Key")
kws = r.get("keywords") or []
if not _ai:
    te.skip("关键词来自附件内容", "无 API Key")
else:
    check("关键词来自附件内容",
      any("导" in k or "斜率" in k or "切线" in k for k in kws), kws)

# 二进制附件读不了，要给说明
st, res = upload(b"%PDF-1.4 fake", "paper.pdf", TOK)
pf2 = res.get("file") or {}
st, r, _ = call("POST", "/api/post", {
    "title": "只有 PDF", "body": "", "category": "resource", "files": [pf2],
}, TOK)
pid2 = (r.get("post") or {}).get("id")
st, r, _ = call("POST", "/api/ai/keywords", {"id": pid2}, TOK)
check("只有 PDF 时给出说明（不需要 AI）",
      (not r.get("ok") and "附件" in (r.get("error") or "")) or not _ai,
      (st, r.get("error")))

# ============================================================ E. 前端
print("\n--- E. 前端 ---")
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
for eid in ("btnPickFile", "cmpFileInput", "cmpFiles"):
    check("发帖页有 %s" % eid, 'id="%s"' % eid in HTML)
for fn in ("renderCmpFiles", "uploadFiles", "filesHTML", "fileExt", "fmtSize"):
    check("有 %s 函数" % fn, "function " + fn in HTML)
check("帖子详情渲染附件", "filesHTML(p.files)" in HTML)
check("发帖提交带 files", "files: (state.cmpFiles || [])" in HTML or "files }" in HTML
      or "files," in HTML)
check("附件也算「有内容」", "附件至少要有一样" in HTML)
check("编辑时回填附件", "editPost.files" in HTML)
check("上传返回带 readable", "readable" in open(os.path.join(HERE, 'serve.py'),
                                               encoding="utf-8").read())

# ============================================================ F. 模块直接测
print("\n--- F. 模块单元 ---")
ok, ext, err = att.is_allowed("a.exe")
check("exe 拒绝", not ok and "可执行" in err, err)
ok, ext, err = att.is_allowed("a.txt")
check("txt 通过", ok, err)
check("txt 可读", att.is_text(".txt"))
check("pdf 不可读", not att.is_text(".pdf"))
check("净化穿越路径", att.clean_orig("../../etc/passwd") == "passwd",
      att.clean_orig("../../etc/passwd"))
check("净化反斜杠", att.clean_orig("C:\\x\\a.txt") == "a.txt",
      att.clean_orig("C:\\x\\a.txt"))
check("大小格式化", att.human_size(2048) == "2.0 KB", att.human_size(2048))

# GBK 编码
gbk_path = os.path.join(os.path.join(HERE, 'uploads'), "_gbk_test.txt")
open(gbk_path, "wb").write("中文GBK编码测试".encode("gbk"))
ok, txt, note = att.read_text(gbk_path, ".txt")
check("能读 GBK 文件", ok and "中文" in txt, (ok, txt[:20]))
os.remove(gbk_path)

# ============================================================ 清理
conn = db._connect()
for p in (pid, pid2):
    if p:
        conn.execute("DELETE FROM ai_cache WHERE postId=?", (p,))
        conn.execute("DELETE FROM replies WHERE postId=?", (p,))
        conn.execute("DELETE FROM posts WHERE id=?", (p,))
for row in conn.execute("SELECT id FROM posts WHERE name=?", (NAME,)).fetchall():
    conn.execute("DELETE FROM posts WHERE id=?", (row["id"],))
users = acct.load_users()
for uid, u in list(users.items()):
    if u.get("name") == NAME:
        users.pop(uid)
acct.save_users(users)

# 删掉本轮上传的测试文件
used = db.all_media_names()
for fn in os.listdir(os.path.join(HERE, 'uploads')):
    p = os.path.join(os.path.join(HERE, 'uploads'), fn)
    if fn.endswith(".bin") and fn not in used:
        try:
            os.remove(p)
        except OSError:
            pass

print()
print("FAILED: %d" % len(FAILS))
sys.exit(1 if FAILS else 0)
