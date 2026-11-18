@echo off
rem Refresh only the source snapshot/contracts, then converter checks. Cached deps.
setlocal
set "PYTHONUTF8=1"
set "RAIL_PARSER_NO_PAUSE=1"
call "%~dp0check-parsers.cmd" --reuse-environment --scope contracts
if errorlevel 1 goto failed
"%~dp0..\.venv\Scripts\python.exe" "%~dp0check_legacy_pdf.py" %*
set "railPdfExit=%ERRORLEVEL%"
"%~dp0..\.venv\Scripts\python.exe" "%~dp0check_legacy_security.py"
if errorlevel 1 goto failed
if not "%railPdfExit%"=="0" goto failed
echo.
echo Converter and safeguard checks finished. Evidence was retained.
pause
exit /b 0
:failed
echo.
echo A converter check failed. Evidence was retained.
pause
exit /b 1
