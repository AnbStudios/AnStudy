# -*- coding: utf-8 -*-
r"""
mindmap.py —— 从帖子生成 Mermaid 脑图

为什么需要它
------------
长贴看不下去，这是真痛点。但直接把「请生成 mermaid」丢给模型，
产出大概有三种坏情况：

  1. 包了 ```mermaid 代码块（很常见，得剥）
  2. 节点文字里有括号、引号、冒号 —— Mermaid 语法会炸
  3. 用了不存在的语法（graph TB 里写 -->|label| 却忘了箭头方向）

所以这里做三件事：**约束输出 → 校验结构 → 洗掉危险字符**。
校验不过就返回失败，前端明确说「生成失败」，而不是丢一段坏代码
给 mermaid 抛异常把页面搞白。

为什么不用 mindmap 语法
-----------------------
Mermaid 的 `mindmap` 类型需要缩进层级，模型缩进经常对齐错，
一错就是整张图消失。`flowchart TD` 用显式箭头，容错高得多，
而且看起来也像一棵树。
"""
import json
import re

# 节点文字里会破坏 Mermaid 语法的字符
# 方括号定义节点、圆括号定义圆角节点、花括号定义菱形、
# 引号是字符串边界、竖线是标签分隔、分号是语句结束
UNSAFE = re.compile(r'[\[\]\(\)\{\}"`|;<>]')

MAX_NODES = 28
MAX_CHILDREN = 4      # 每个父节点最多几个子节点，超了图会太宽
MAX_DEPTH = 4


def _clean_label(text, limit=24):
    """把一段文字变成可以安全放进 Mermaid 节点的标签"""
    t = str(text or "").strip()
    # 冒号、逗号留着可读，只洗掉会破坏语法的
    t = UNSAFE.sub(" ", t)
    # 换行、连续空格压成一个
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) > limit:
        t = t[:limit].rstrip() + "…"
    return t


def build_prompt(title, body):
    """构造给模型的提示词。要求极严，减少返工。"""
    return (
        "你是知识整理助手。把下面这篇帖子压缩成一张结构化的脑图。\n\n"
        "**只输出 Mermaid 代码，不要 ``` 包裹，不要任何解释文字。**\n\n"
        "格式必须严格如下（第一行照抄，之后每行一个箭头）：\n"
        "flowchart TD\n"
        "    R[主题]\n"
        "    R --> A[要点一]\n"
        "    R --> B[要点二]\n"
        "    A --> A1[细节]\n\n"
        "硬性要求：\n"
        "1. 第一行必须是 flowchart TD\n"
        "2. 每个节点写成 标识符[文字]，标识符只能用英文字母数字（A1、B2）\n"
        "3. 文字里**不能出现**：方括号、圆括号、花括号、引号、竖线、分号、尖括号\n"
        "4. 节点总数 8～20 个，层级不超过 3 层\n"
        "4.1 每个节点的子节点**最多 4 个**，多的合并成一类\n"
        "5. 第一个节点是主题，用 R 作为标识符\n"
        "6. 只提取帖子讲了什么，不要加你自己的评价\n"
        "7. 每个节点文字不超过 14 个字\n"
    )


def parse_mermaid(text):
    """
    从模型输出里抽出 mermaid 代码并校验。

    返回 (ok, code_or_error)
    """
    if not text:
        return False, "模型没有返回内容"

    t = str(text).strip()

    # 1. 剥代码块
    m = re.search(r"```(?:mermaid)?\s*([\s\S]*?)```", t)
    if m:
        t = m.group(1).strip()

    # 2. 去掉模型可能加的前言（"好的，这是脑图："）
    lines = [ln.rstrip() for ln in t.split("\n")]
    start = None
    for i, ln in enumerate(lines):
        if re.match(r"^\s*(flowchart|graph)\s+(TD|TB|LR|RL|BT)\s*$", ln):
            start = i
            break
    if start is None:
        return False, "没有找到 flowchart 声明"
    lines = lines[start:]

    # 3. 逐行校验
    header = lines[0].strip()
    if not re.match(r"^flowchart\s+(TD|TB|LR|RL|BT)$", header):
        return False, "第一行不是合法的 flowchart 声明"

    body_lines = []
    node_defs = {}     # id -> label
    edge_count = 0
    has_root = False

    defs_re = re.compile(r"^([A-Za-z][A-Za-z0-9_]*)\[([^\]]*)\]$")
    edge_re = re.compile(
        r"^([A-Za-z][A-Za-z0-9_]*)"
        r"(?:\[([^\]]*)\])?"
        r"\s*-->\s*"
        r"([A-Za-z][A-Za-z0-9_]*)"
        r"(?:\[([^\]]*)\])?$")

    for raw in lines[1:]:
        ln = raw.strip()
        if not ln:
            continue
        # 节点定义
        md = defs_re.match(ln)
        if md:
            nid, lbl = md.group(1), md.group(2)
            lbl = _clean_label(lbl)
            if not lbl:
                continue
            node_defs[nid] = lbl
            body_lines.append(("def", nid))
            if nid == "R":
                has_root = True
            continue
        # 边
        me = edge_re.match(ln)
        if me:
            a, albl, b, blbl = me.group(1), me.group(2), me.group(3), me.group(4)
            if albl is not None:
                albl = _clean_label(albl)
                if albl:
                    node_defs[a] = albl
            if blbl is not None:
                blbl = _clean_label(blbl)
                if blbl:
                    node_defs[b] = blbl
            # 两端都得有定义（或在这行定义）
            # 收尾时统一重写节点定义，所以这里只记 id -> label，
            # 边只写 id，避免「一边写 R[A] 一边写 R」导致 Mermaid 重复定义
            if a not in node_defs:
                node_defs[a] = a
            if b not in node_defs:
                node_defs[b] = b
            body_lines.append(("edge", a, b))
            edge_count += 1
            if a == "R" or b == "R":
                has_root = True
            continue
        # 其他语法一律丢弃（classDef、style、subgraph 等，容易出错）
        continue

    if not body_lines:
        return False, "没有解析出任何节点"
    if not has_root:
        return False, "缺少以 R 为主题节点"
    if edge_count == 0:
        return False, "没有连线"

    # 节点数超限就按出现顺序截断，只保留前 MAX_NODES 个
    order = list(node_defs.keys())
    if len(order) > MAX_NODES:
        keep = set(order[:MAX_NODES])
        node_defs = {k: v for k, v in node_defs.items() if k in keep}
        body_lines = [t for t in body_lines
                      if (t[1] in keep and (t[0] == "def" or t[2] in keep))]

    # 每个父节点最多保留 MAX_CHILDREN 条边。
    # 根节点子节点多、某个分支子节点也多的时候，图会横向铺开十来个节点，
    # 在 1000px 宽的容器里就得左右滚动 —— 不如砍掉尾巴保证一眼能看完。
    cnt = {}
    kept_edges = []
    for t in body_lines:
        if t[0] != "edge":
            continue
        _, a, b = t
        cnt[a] = cnt.get(a, 0) + 1
        if cnt[a] > MAX_CHILDREN:
            continue
        kept_edges.append(t)

    # 只保留真正连到图上的节点。
    # 砍掉超出 MAX_CHILDREN 的边之后，那些被砍的节点定义还在，
    # 留着会在图上画出一堆没连线的孤点。
    linked = set()
    for t in kept_edges:
        linked.add(t[1])
        linked.add(t[2])
    if "R" in linked:
        linked.add("R")
    node_defs = {k: v for k, v in node_defs.items() if k in linked}

    # 统一渲染：先定义（R 在最前），再写边
    out = [header]
    if "R" in node_defs:
        out.append("    R[%s]" % node_defs["R"])
    for nid, lbl in node_defs.items():
        if nid == "R":
            continue
        out.append("    %s[%s]" % (nid, lbl))
    for t in kept_edges:
        _, a, b = t
        if a in node_defs and b in node_defs:
            out.append("    %s --> %s" % (a, b))

    return True, "\n".join(out)


def fallback_from_post(title, body):
    """
    AI 不可用时的兜底：按 Markdown 标题 / 列表项粗略切结构。

    这不是「脑图」，是「帖子结构速览」。但比什么都没有强，
    而且它是真实反映文章结构的，不是编的。
    """
    lines = str(body or "").split("\n")
    root = _clean_label(title or "这篇帖子", 18) or "这篇帖子"
    heads = []
    for ln in lines:
        s = ln.strip()
        m = re.match(r"^(#{1,4})\s+(.+)$", s)
        if m:
            heads.append(_clean_label(m.group(2), 16))
    # 没有标题就用编号列表
    if not heads:
        for ln in lines:
            s = ln.strip()
            m = re.match(r"^(?:\d+[.)]|[-*+])\s+(.{2,40})$", s)
            if m:
                heads.append(_clean_label(m.group(1), 16))
    heads = [h for h in heads if h][:10]
    if not heads:
        return None

    out = ["flowchart TD", "    R[%s]" % root]
    for i, h in enumerate(heads):
        nid = "S%d" % (i + 1)
        out.append("    R --> %s[%s]" % (nid, h))
    return "\n".join(out)


def merge_children(body_lines, max_children=6):
    """把同一个父节点下过多子节点砍掉（图会太宽）"""
    cnt = {}
    out = []
    for ln in body_lines:
        m = re.match(r"^\s*([A-Za-z]\w*)\s*-->\s*([A-Za-z]\w*)$", ln)
        if m:
            p = m.group(1)
            cnt[p] = cnt.get(p, 0) + 1
            if cnt[p] > max_children:
                continue
        out.append(ln)
    return out
