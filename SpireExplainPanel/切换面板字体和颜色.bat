@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"
title 切换面板字体和颜色

set "PYEXE="
if defined SPIREADVISOR_VENV if exist "%SPIREADVISOR_VENV%\Scripts\python.exe" set "PYEXE=%SPIREADVISOR_VENV%\Scripts\python.exe"
if not defined PYEXE if exist "%USERPROFILE%\.spireadvisor\venv\Scripts\python.exe" set "PYEXE=%USERPROFILE%\.spireadvisor\venv\Scripts\python.exe"
if not defined PYEXE if exist "%USERPROFILE%\.spireadvisor\py311\python.exe" set "PYEXE=%USERPROFILE%\.spireadvisor\py311\python.exe"
if not defined PYEXE (
  where py >nul 2>nul && set "PYEXE=py"
)
if not defined PYEXE (
  where python >nul 2>nul && set "PYEXE=python"
)
if not defined PYEXE (
  echo 没有找到 Python。请先从 Steam 正常启动一次游戏，让官方 SpireAdvisor 准备好 Python 环境。
  pause
  exit /b 1
)
"%PYEXE%" -X utf8 "%~dp0switch_panel_style.py" %*
echo.
pause
