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
测试环境探测

背景：
  GitHub Actions 里没有 AI Key、没有 Ollama、仓库里也没有 admins.json。
  但有一批测试断言「AI 审核拦截了 X」「能基于附件出关键词」这类需要真模型的行为，
  在 CI 里必然失败 —— 那不是代码 bug，是环境差异。

  之前这些断言直接 check()，导致 CI 从第一天就是红的，
  每次 push 都发一封「Run failed」邮件。

做法：
  提供一个 needs_ai() / needs_local_ai() / has_admins()，
  测试里包一层：
      if needs_ai():
          check("AI 拒绝 [xxx]", ...)
      else:
          skip("AI 拒绝 [xxx]（没有 API Key）")

  skip() 不算失败，但会打印出来，本地跑的时候能看见「这些没测」。
  这样 CI 能绿，本地有 Key 时仍然全测。
"""
import os
import sys


class _State(object):
    ai_checked = False
    ai_ok = False
    ai_reason = ""
    local_checked = False
    local_ok = False
    skipped = []


_ST = _State()


def _repo_root():
    return os.path.dirname(os.path.abspath(__file__))


def ai_reason():
    """返回 (可用?, 原因)。可用时原因为空。"""
    if _ST.ai_checked:
        return _ST.ai_ok, _ST.ai_reason
    _ST.ai_checked = True
    try:
        sys.path.insert(0, _repo_root())
        import ai_summary
        cfg = ai_summary.load_config()
        if not cfg.get("enabled"):
            _ST.ai_reason = "AI 总开关关闭"
        elif not (cfg.get("api_key") or "").strip():
            _ST.ai_reason = "没有 API Key"
        else:
            _ST.ai_ok = True
    except Exception as e:
        _ST.ai_reason = "读不到配置：%s" % str(e)[:40]
    return _ST.ai_ok, _ST.ai_reason


def needs_ai():
    """有没有可用的云端 AI（有 Key）"""
    return ai_reason()[0]


def needs_local_ai():
    """本机 Ollama 是否在跑"""
    if _ST.local_checked:
        return _ST.local_ok
    _ST.local_checked = True
    try:
        import socket
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(1.0)
        _ST.local_ok = s.connect_ex(("127.0.0.1", 11434)) == 0
        s.close()
    except Exception:
        _ST.local_ok = False
    return _ST.local_ok


def has_admins():
    """仓库上一级有没有 admins.json（本机有，CI 没有）"""
    p = os.path.join(os.path.dirname(_repo_root()), "admins.json")
    return os.path.isfile(p)


def has_web():
    """联网检索能不能用（CI 里通常可以，但别让它决定成败）"""
    if os.environ.get("ANSTUDY_NO_WEB") == "1":
        return False
    try:
        import socket
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(2.0)
        ok = s.connect_ex(("www.so.com", 443)) == 0
        s.close()
        return ok
    except Exception:
        return False


# ---------------------------------------------------------------- 打印
def skip(name, why=""):
    """
    标记一个「因环境不具备而跳过」的用例。

    不算失败，但会记录下来，结尾统一打印 —— 否则 CI 绿了也不知道漏了什么。
    """
    _ST.skipped.append(name)
    print("SKIP %s%s" % (name, ("  （%s）" % why) if why else ""))


def skip_summary(colorlog=None):
    """结尾打印跳过汇总"""
    if not _ST.skipped:
        return
    line = "跳过 %d 项（环境不具备，非失败）：" % len(_ST.skipped)
    if colorlog is not None:
        try:
            print(colorlog.warn(line))
        except Exception:
            print(line)
    else:
        print(line)
    for s in _ST.skipped[:10]:
        print("  - " + s)
    if len(_ST.skipped) > 10:
        print("  ... 还有 %d 项" % (len(_ST.skipped) - 10))


def env_banner():
    """开头打印一行环境状态，方便对照"""
    ai_ok, why = ai_reason()
    parts = [
        "AI=%s" % ("on" if ai_ok else "off(%s)" % why),
        "Ollama=%s" % ("on" if needs_local_ai() else "off"),
        "admins.json=%s" % ("yes" if has_admins() else "no"),
    ]
    print("环境: " + "  ".join(parts))


def read_page():
    """
    读 forum.html，并把 style.css 拼在后面。

    返回的是「页面 + 样式」的完整文本，供静态断言使用。
    CSS 在 2026-12 从 forum.html 拆到了 style.css，
    但很多测试要断言「某条 CSS 规则存在」，不应该让它们关心文件在哪。
    所以这里统一拼好给他们。
    """
    import os as _o
    root = _o.path.dirname(_o.path.dirname(_o.path.abspath(__file__)))
    html = open(_o.path.join(root, "forum.html"), encoding="utf-8").read()
    css_path = _o.path.join(root, "style.css")
    if _o.path.isfile(css_path):
        css = open(css_path, encoding="utf-8").read()
        # 必须**插在最前面**。
    #
    # 很多测试用 CSS = HTML[HTML.find("<style>"):HTML.find("</style>")] 取样式块，
    # 那是「第一个 style 块」。forum.html 拆出 CSS 后还留着一个 <style> ——
    # 但那是 JS 字符串里的沙盒 iframe 样式。
    # 如果拼在末尾，find 拿到的就是那个沙盒块，所有样式断言都会失败。
    head = "<style>\n" + css + "\n</style>\n"
    return head + html
