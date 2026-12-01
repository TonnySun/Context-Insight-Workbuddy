@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion
title Context Insight 实时看板
rem 通用启动器：服务与看板都在本 Skill 目录内，不写死用户路径、不写死端口。
rem 放到任意 Windows 机器都能用；MAC/Linux 用户请用终端运行 python3 scripts/render.py --serve。

set "SKILL_DIR=%~dp0"
set "PY=%SKILL_DIR%scripts\render.py"

rem 从默认端口 8765 起探测 8765-8794，找到已在运行的服务就直接用它
set "BASE="
for /l %%p in (8765,1,8794) do (
  if not defined BASE (
    for /f %%c in ('curl -s -o nul -w "%%{http_code}" "http://127.0.0.1:%%p/api/snapshot?probe=1" 2^>nul') do set "CODE=%%c"
    if "!CODE!"=="200" set "BASE=http://127.0.0.1:%%p"
  )
)
if not defined BASE goto start_server
goto open

:start_server
echo 未检测到运行中的服务，正在启动本地实时服务（默认 8765，占用则自动顺延）...
start "ContextInsight-Server" /min python "%PY%" --serve --port 8765
timeout /t 5 /nobreak >nul
set "BASE=http://127.0.0.1:8765"

:open
echo 打开实时看板 %BASE%
start "" "%BASE%/"
echo.
echo 本窗口可直接关闭；服务在后台窗口 ContextInsight-Server 中运行。
echo 页面自身也会自动探测端口，双击 %SKILL_DIR%dashboard.html 同样可用。
timeout /t 3 /nobreak >nul
