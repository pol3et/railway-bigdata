@echo off
set "PYTHONUTF8=1"
"%~dp0..\.venv\Scripts\python.exe" "%~dp0check_legacy_security.py"
set "legacyExit=%ERRORLEVEL%"
echo.
echo Legacy check exited with code %legacyExit%.
if not "%RAIL_PARSER_NO_PAUSE%"=="1" pause
exit /b %legacyExit%
