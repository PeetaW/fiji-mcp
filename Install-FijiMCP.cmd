@echo off
setlocal
set "FIJI_MCP_JAR="
set "FIJI_MCP_CODEX="
if "%~1"=="" (
    set "FIJI_MCP_JAR=-SkipBuild"
    choice /C YN /N /M "Register Fiji Research in your local Codex configuration? [Y/N] "
    if errorlevel 1 if not errorlevel 2 set "FIJI_MCP_CODEX=-RegisterCodex"
)
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0Install-FijiMCP.ps1" %FIJI_MCP_CODEX% %FIJI_MCP_JAR% %*
set "FIJI_MCP_EXIT=%errorlevel%"
if "%~1"=="" pause
exit /b %FIJI_MCP_EXIT%