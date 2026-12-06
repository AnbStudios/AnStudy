#!/usr/bin/env bash
# ============================================================
#  AnStudy — macOS 双击启动
#
#  .command 文件在 Finder 里双击就会用终端执行，
#  这是 macOS 上「双击启动」的标准做法（相当于 Windows 的 .bat）。
#
#  和 .start.sh 的区别：这个额外做了两件事
#    1. 失败时暂停，让人看清报错（否则窗口一闪就没了）
#    2. 结束前提示可以关闭窗口
#
#  首次使用可能需要：
#      chmod +x .启动论坛.command
#  如果双击提示「无法打开，因为来自身份不明的开发者」：
#      右键 → 打开 → 打开
# ============================================================

cd "$(dirname "$0")" || exit 1

# UTF-8（macOS 终端默认就是，这里显式设一次防止用户环境被改过）
export LANG="${LANG:-en_US.UTF-8}"
export LC_ALL="${LC_ALL:-en_US.UTF-8}"
export PYTHONIOENCODING="utf-8"

# ---- 找 Python --------------------------------------------------
PY=""
if [ -n "${DSH_PYTHON:-}" ] && [ -x "$DSH_PYTHON" ]; then
    PY="$DSH_PYTHON"
fi
if [ -z "$PY" ]; then
    for cand in ".venv/bin/python" ".venv/bin/python3"; do
        if [ -x "$cand" ]; then PY="$cand"; break; fi
    done
fi
if [ -z "$PY" ]; then
    for name in python3 python; do
        if command -v "$name" >/dev/null 2>&1; then PY="$name"; break; fi
    done
fi

if [ -z "$PY" ]; then
    echo ""
    echo "  [错误] 没找到 Python。"
    echo ""
    echo "  装法一（推荐）：去 https://www.python.org/downloads/ 下 macOS 安装包"
    echo "  装法二：brew install python3"
    echo ""
    echo "  按回车关闭这个窗口。"
    read -r _
    exit 1
fi

echo ""
echo "  用这个 Python: $PY"
echo ""

# ---- 运行 -------------------------------------------------------
"$PY" launch.py
CODE=$?

echo ""
if [ $CODE -eq 0 ]; then
    echo "  服务已停止。可以关闭这个窗口了。"
else
    echo "  [退出码 $CODE] 如果看到红色错误，把它截图反馈。"
    echo "  按回车关闭这个窗口。"
    read -r _
fi
