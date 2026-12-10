@echo off
setlocal EnableExtensions DisableDelayedExpansion
title Fiji Research MCP - Windows setup
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0Install-FijiMCP.ps1" %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" echo Setup failed. Check the first error above and retry with the same settings.
if "%~1"=="" pause
exit /b %RC%
