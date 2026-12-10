@echo off
setlocal EnableExtensions DisableDelayedExpansion
title Fiji Research MCP - Uninstall
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0Install-FijiMCP.ps1" -Uninstall %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" echo Removal stopped. Check the first error above.
if "%~1"=="" pause
exit /b %RC%
