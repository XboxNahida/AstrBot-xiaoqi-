@echo off
chcp 65001 >nul
title Build Ha-Gemi Executable
cd /d "%~dp0"

echo ===================================================
echo   Building Ha-Gemi Desktop Pet Executable (.exe)
echo ===================================================

set "PY_EXE=python"
if exist ".venv\Scripts\python.exe" (
    set "PY_EXE=.venv\Scripts\python.exe"
) else if exist "%LOCALAPPDATA%\Programs\Python\Python311\python.exe" (
    set "PY_EXE=%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
)

echo [信息] 使用构建环境：%PY_EXE%
echo [信息] 默认构建动态扩展版；经典版请传入 --mode classic。
"%PY_EXE%" -X utf8 release_build.py %*
if errorlevel 1 (
    echo.
    echo [错误] 构建失败，未发布安装目录。
    pause
    exit /b 1
)

echo.
echo [完成] 新包已保存到上方打印的独立目录，未复制个人配置和历史。
pause
