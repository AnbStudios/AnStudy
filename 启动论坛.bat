@echo off
REM ============================================================
REM  AnStudy launcher
REM
REM  Only job: find a Python interpreter, then hand off to launch.py.
REM  Keep this file pure ASCII -- Chinese characters in a .bat can
REM  turn into mojibake, or make cmd choke on quoted echo text.
REM ============================================================
chcp 65001 >nul
title AnStudy - port 8921
cd /d "%~dp0"

set "PY="

REM 1. The interpreter bundled with this development setup (if present)
if exist "C:\Users\Administrator\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe" (
    set "PY=C:\Users\Administrator\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
)

REM 2. Whatever is on PATH
if not defined PY (
    where python.exe >nul 2>nul && set "PY=python.exe"
)
REM 3. The Windows py launcher
if not defined PY (
    where py.exe >nul 2>nul && set "PY=py.exe"
)

if not defined PY (
    echo.
    echo  [ERROR] Python not found.
    echo          Install Python 3.9 or newer and make sure it is on PATH.
    echo          https://www.python.org/downloads/
    echo.
    pause
    exit /b 1
)

echo.
echo  Using Python: %PY%
"%PY%" "%~dp0launch.py"

echo.
pause
