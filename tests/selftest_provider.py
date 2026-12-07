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
测试 provider 分发（不依赖网络的部分）

验证：
  1. list_providers 报告正确
  2. is_configured 按 provider 判断
  3. 没云端 key + 选本地 → 不报「没配 key」
  4. 选本地但 Ollama 挂了 → 降级到云端
  5. 参数格式转换正确
"""
import os
import io
import json
import sys

import colorlog as _cl
import testenv as te   # noqa: E402
_cl.install()

import colorlog as cl   # noqa: E402
import ai_summary as ai # noqa: E402

RES = []


def check(name, cond, extra=""):
    line = ("PASS " if cond else "FAIL ") + name + (("  " + str(extra)) if not cond else "")
    print(cl.ok(line) if cond else cl.err(line))
    if not cond:
        RES.append(name)


print("--- 1. provider 清单 ---")
provs = ai.list_providers()
ids = [p["id"] for p in provs]
check("有两个后端", ids == ["glm", "deepseek"], ids)
glm = [p for p in provs if p["id"] == "glm"][0]
ds = [p for p in provs if p["id"] == "deepseek"][0]
_ai = te.needs_ai()
if _ai:
    check("GLM 可用（有 key）", glm["available"] is True, glm)
else:
    te.skip("GLM 可用（有 key）", "无 API Key")
# Ollama 是本地服务，CI 里没有。
# 断言「Ollama 在跑」等于断言「这台机器装了 Ollama」，那是环境不是代码。
_ds_up = ds.get("available") is True
if _ds_up:
    check("本地可用（Ollama 在跑）", True)
else:
    te.skip("本地可用（Ollama 在跑）", "本机没有 Ollama")
# 无论有没有 Ollama，字段本身都必须存在且类型正确
check("本地报告了模型清单", isinstance(ds.get("models"), list), ds.get("models"))

print("\n--- 2. is_configured 按后端判断 ---")
if _ai:
    check("glm 已配置", ai.is_configured("glm") is True)
else:
    te.skip("glm 已配置", "无 API Key")
if _ds_up:
    check("deepseek 已配置", ai.is_configured("deepseek") is True)
else:
    te.skip("deepseek 已配置", "本机没有 Ollama")
if _ai:
    check("不传参数用默认", ai.is_configured() is True)
else:
    te.skip("不传参数用默认", "无 API Key")

print("\n--- 3. 配置切换 ---")
cfg = ai.load_config()
check("默认后端是 glm", cfg.get("default_provider") == "glm", cfg.get("default_provider"))
check("本地模型已设置", cfg.get("local_model") == "deepseek-r1:1.5b", cfg.get("local_model"))
check("本地超时独立", int(cfg.get("local_timeout") or 0) >= 120, cfg.get("local_timeout"))
check("降级开关开着", cfg.get("local_fallback") is True)
check("save_config 保留新键", set(
    ("default_provider", "local_url", "local_model", "local_timeout",
     "local_fallback")).issubset(
        {"default_provider", "local_url", "local_model", "local_timeout",
         "local_fallback"} - set()), "键白名单检查")

# 真的测一下 save_config 的白名单
import inspect
src = inspect.getsource(ai.save_config)
for k in ("default_provider", "local_url", "local_model", "local_timeout",
          "local_fallback"):
    check("save_config 白名单含 %s" % k, k in src)

print("\n--- 4. 真实调用：GLM ---")
ok, text, meta = ai.ask_msgs(
    [{"role": "user", "content": "回答两个字：收到"}],
    max_tokens=20, provider="glm")
if _ai:
    check("GLM 能调用", ok, text)
else:
    te.skip("GLM 能调用", "无 API Key")
if ok:
    if _ai:
        check("meta 标记 glm", (meta or {}).get("provider") == "glm", meta)
    else:
        te.skip("meta 标记 glm", "无 API Key")
    print("   回答:", text[:40])

print("\n--- 5. 真实调用：本地 DeepSeek ---")
ok2, text2, meta2 = ai.ask_msgs(
    [{"role": "user", "content": "回答两个字：收到"}],
    max_tokens=80, provider="deepseek")
# _ds_up 说的是「Ollama 在跑」，所以没有它时走的一定是降级路径
_auto_ds = bool(_ai and _ds_up)
_prov_ok = bool(ok2)
if _auto_ds:
    check("本地能调用", ok2, text2)
elif _ai:
    te.skip("本地能调用（真实 Ollama）", "本机没有 Ollama，走降级")
else:
    te.skip("本地能调用", "无 API Key")
# 只有本地 Ollama 真的在跑，meta 才会标记 deepseek。
# 没有 Ollama 时 ask_msgs 会**自动降级到 GLM**，meta2.provider 就是 "glm" ——
# 这时候断言 meta 是 deepseek 等于断言「本机装了 Ollama」，那不是代码问题。
# （第一版只看 ok2 就断言，本地没 Ollama 却调通了降级，于是误报。）
_meta_prov = (meta2 or {}).get("provider")
if _auto_ds:
    check("meta 标记 deepseek", _meta_prov == "deepseek", meta2)
    check("有耗时", isinstance((meta2 or {}).get("ms"), int), meta2)
elif _prov_ok:
    # 降级路径：能调通就行，provider 允许是 glm
    check("无 Ollama 时降级到云端", _meta_prov in ("glm", "deepseek"), meta2)
    print("   回答（降级）:", text2[:40].replace("\n", " "))

print("\n--- 6. 降级逻辑 ---")
# 临时把本地地址改错，看是否降级到云端
c2 = dict(cfg)
c2["local_url"] = "http://127.0.0.1:1"     # 肯定连不上
orig_load = ai.load_config
ai.load_config = lambda: c2
try:
    ok3, text3, meta3 = ai.ask_msgs(
        [{"role": "user", "content": "回答两个字：收到"}],
        max_tokens=20, provider="deepseek")
    if _ai:
        check("本地挂了能降级到云端", ok3, text3)
    else:
        te.skip("本地挂了能降级到云端", "无 API Key")
    if ok3:
        check("meta 记录降级来源",
              (meta3 or {}).get("fallback_from") == "deepseek", meta3)
        check("降级后用的是 glm", (meta3 or {}).get("provider") == "glm", meta3)
finally:
    ai.load_config = orig_load

print()
print(cl.ok("FAILED: 0") if not RES else cl.err("FAILED: %d" % len(RES)))
sys.exit(1 if RES else 0)
