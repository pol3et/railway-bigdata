@echo off
rem Interactive Windows launcher: preserve errors instead of closing the window.
"%~dp0..\.venv\Scripts\python.exe" "%~dp0launch_parser_checks.py" %*
set "parserExit=%ERRORLEVEL%"
echo.
echo Parser check exited with code %parserExit%.
echo Logs are in "%~dp0..\output\evidence\parser-checks\light" or "full".
if not "%RAIL_PARSER_NO_PAUSE%"=="1" pause
exit /b %parserExit%
