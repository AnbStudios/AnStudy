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
"""验证清理脚本不会误删真实账号的数据"""
import os
import sys
import uuid

# 用脚本自身所在目录，别写死本机路径（别人 clone 到哪都能跑）
import colorlog as _cl
_cl.install()
import accounts as acct   # noqa: E402
import db                 # noqa: E402

db.init()

# ---- 造一个「真实用户」的数据（模拟 AnxueP 自己的对话）
REAL_UID = None
users = acct.load_users()
for uid, u in users.items():
    if u.get("name") == "AnxueP":
        REAL_UID = uid
        break
assert REAL_UID, "找不到 AnxueP 账号"

TAG = uuid.uuid4().hex[:8]
real_sid = "c_real_" + TAG
db.create_session(real_sid, REAL_UID, "我的真实对话")
db.insert_chat_message("m_real1_" + TAG, real_sid, "user", "这是真实用户的问题")
db.insert_chat_message("m_real2_" + TAG, real_sid, "assistant", "这是真实用户的回答")
db.touch_session(real_sid, "我的真实对话")

# ---- 造一个测试账号 + 它的对话
suffix = uuid.uuid4().hex[:8]
name = "t_" + suffix
# 邮箱注册需要验证码（需求），测试改用手机号。
# 手机号必须 11 位且 1[3-9] 开头。
res = acct.register(name, "pw123456",
                    phone="139" + str(abs(hash(suffix)) % 100000000).zfill(8))
print("注册测试账号:", res.get("ok"), name)
users = acct.load_users()
test_uid = [uid for uid, u in users.items() if u.get("name") == name][0]

test_sid = "c_test_" + suffix
db.create_session(test_sid, test_uid, "测试对话")
db.insert_chat_message("m_t1_" + TAG, test_sid, "user", "测试问题")
db.insert_chat_message("m_t2_" + TAG, test_sid, "assistant", "测试回答")
db.touch_session(test_sid, "测试对话")

conn = db._connect()
print("\n清理前：")
print("  会话总数:", conn.execute("SELECT COUNT(*) FROM chat_sessions").fetchone()[0])
print("  真实用户会话:", conn.execute(
    "SELECT COUNT(*) FROM chat_sessions WHERE uid=?", (REAL_UID,)).fetchone()[0])
print("  测试账号会话:", conn.execute(
    "SELECT COUNT(*) FROM chat_sessions WHERE uid=?", (test_uid,)).fetchone()[0])

# 记录真实数据，供下面比对
before_msgs = conn.execute(
    "SELECT id, content FROM chat_messages WHERE sessionId=?", (real_sid,)).fetchall()

# ---- 运行清理
import subprocess
# 清脚本在重构时搬进了 tools/，原来写 HERE 找不到
# （症状：清理根本没执行，测试账号全留着，三个断言一起挂）
_cleaner = os.path.join(HERE, 'tools', 'cleanup_test_data.py')
r = subprocess.run([sys.executable, _cleaner, "--apply"],
                   capture_output=True, text=True, encoding="utf-8")
print("\n" + r.stdout.strip())
if r.returncode != 0:
    print("STDERR:", r.stderr[:500])

# ---- 验证
conn = db._connect()
print("\n清理后：")
fail = []

# 只查**本测试造的那个会话**在不在。
#
# 原来查的是「AnxueP 名下有几个会话」，期望 1 ——
# 但 AnxueP 本来就可能有自己的真实对话，一有就变成 2，误报「被误删」。
# 断言的意图是「清理没删掉真实数据」，不是「AnxueP 只能有一个会话」。
real_left = conn.execute(
    "SELECT COUNT(*) FROM chat_sessions WHERE id=?", (real_sid,)).fetchone()[0]
test_left = conn.execute(
    "SELECT COUNT(*) FROM chat_sessions WHERE uid=?", (test_uid,)).fetchone()[0]
print("  真实用户会话:", real_left, "(应为 1)")
print("  测试账号会话:", test_left, "(应为 0)")

if real_left != 1:
    fail.append("真实用户会话被误删")
if test_left != 0:
    fail.append("测试账号会话没删干净")

# 真实消息内容必须一字不差
after_msgs = conn.execute(
    "SELECT id, content FROM chat_messages WHERE sessionId=?", (real_sid,)).fetchall()
if [tuple(x) for x in after_msgs] != [tuple(x) for x in before_msgs]:
    fail.append("真实消息内容被改动")

# 账号
users = acct.load_users()
names = [u.get("name") for u in users.values()]
print("  剩余账号:", names)
if "AnxueP" not in names:
    fail.append("AnxueP 账号被误删")
if name in names:
    fail.append("测试账号没删掉")

# 清理验证数据
conn.execute("DELETE FROM chat_messages WHERE sessionId=?", (real_sid,))
conn.execute("DELETE FROM chat_sessions WHERE id=?", (real_sid,))

print()
if fail:
    print("失败:", fail)
    sys.exit(1)
print("全部通过：真实账号的对话完好无损，测试数据清理干净")
