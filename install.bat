@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 安装 星镜 AstroLens

echo ==========================================================
echo   星镜 AstroLens  安装程序
echo ==========================================================
echo.

set PY=
where python >nul 2>nul && set PY=python
if "%PY%"=="" (
  if exist "D:\Python3.12.5\python.exe" set PY=D:\Python3.12.5\python.exe
)
if "%PY%"=="" (
  if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe
)
if "%PY%"=="" (
  echo   [X] 没有找到 Python。请先安装 Python 3.10 以上版本：
  echo       https://www.python.org/downloads/
  echo       安装时请勾选 "Add Python to PATH"。
  pause
  exit /b 1
)
echo   使用 Python: %PY%
%PY% --version

echo.
echo [1/3] 创建虚拟环境 .venv ...
if not exist ".venv\Scripts\python.exe" (
  %PY% -m venv .venv
  if errorlevel 1 ( echo   [X] 创建虚拟环境失败 & pause & exit /b 1 )
) else (
  echo   已存在，跳过。
)

echo.
echo [2/3] 安装依赖（numpy / Pillow / astropy / FastAPI 等）...
".venv\Scripts\python.exe" -m pip install --upgrade pip -q
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 ( echo   [X] 依赖安装失败，请检查网络 & pause & exit /b 1 )

echo.
echo [3/3] 下载星表数据（约 40 MB，需要联网）...
if exist "data\catalogs\stars.npz" (
  echo   星表已存在，跳过。删除 data\catalogs\stars.npz 可重新下载。
) else (
  ".venv\Scripts\python.exe" scripts\fetch_catalogs.py
  if errorlevel 1 ( echo   [!] 星表下载失败，可稍后手动运行：scripts\fetch_catalogs.py & pause )
)

echo.
echo ==========================================================
echo   安装完成！双击 start.bat 启动星镜。
echo ==========================================================
pause
