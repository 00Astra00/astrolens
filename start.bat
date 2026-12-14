@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 星镜 AstroLens

if not exist ".venv\Scripts\python.exe" (
  echo.
  echo   [!] 还没有安装运行环境。
  echo       请先双击运行 install.bat 完成安装。
  echo.
  pause
  exit /b 1
)

if not exist "data\catalogs\stars.npz" (
  echo.
  echo   [!] 还没有星表数据。
  echo       请先双击运行 install.bat 下载星表。
  echo.
  pause
  exit /b 1
)

".venv\Scripts\python.exe" run.py
pause
