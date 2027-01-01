@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"
title 安装杀戮尖塔2思路讲解

echo ============================================
echo   杀戮尖塔2 思路讲解 安装
echo ============================================
echo 安装前请先完全退出杀戮尖塔2。
echo.

set "PYEXE="
if defined SPIREADVISOR_VENV if exist "%SPIREADVISOR_VENV%\Scripts\python.exe" set "PYEXE=%SPIREADVISOR_VENV%\Scripts\python.exe"
if not defined PYEXE if exist "%USERPROFILE%\.spireadvisor\venv\Scripts\python.exe" set "PYEXE=%USERPROFILE%\.spireadvisor\venv\Scripts\python.exe"
if not defined PYEXE if exist "%USERPROFILE%\.spireadvisor\py311\python.exe" set "PYEXE=%USERPROFILE%\.spireadvisor\py311\python.exe"
if not defined PYEXE (
  where py >nul 2>nul && set "PYEXE=py"
)
if not defined PYEXE (
  where python >nul 2>nul && (
    for /f "delims=" %%I in ('where python') do (
      echo %%I | find /i "WindowsApps" >nul
      if errorlevel 1 if not defined PYEXE set "PYEXE=%%I"
    )
  )
)

if not defined PYEXE (
  echo [安装失败] 没有找到 Python。
  echo 官方 SpireAdvisor 第一次运行时会自己准备 Python，位置一般在：
  echo   %USERPROFILE%\.spireadvisor\venv\Scripts\python.exe
  echo 请先从 Steam 正常启动一次游戏，让 SpireAdvisor 准备好环境，然后再双击本文件。
  echo.
  pause
  exit /b 1
)

if not exist "%~dp0install_explain.py" (
  echo [安装失败] 找不到 install_explain.py。请把压缩包完整解压到一个文件夹后，再双击本文件。
  echo.
  pause
  exit /b 1
)

if "%~1"=="" (
  "%PYEXE%" -X utf8 "%~dp0install_explain.py"
) else (
  "%PYEXE%" -X utf8 "%~dp0install_explain.py" --spire-advisor-dir "%~1"
)
set "RC=%ERRORLEVEL%"
echo.
if not "%RC%"=="0" echo 安装没有成功，原因见上面的中文说明。
pause
exit /b %RC%
