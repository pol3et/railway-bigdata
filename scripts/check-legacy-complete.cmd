@echo off
rem Sequential frozen checks, then isolated converter qualification. No model weights.
setlocal
set "PYTHONUTF8=1"
set "RAIL_PARSER_NO_PAUSE=1"
call "%~dp0check-parsers.cmd" --reuse-environment --with-ocr --scope E --scope N --scope F --scope R --scope contracts --scope J --scope JS --scope Q --scope TF --scope K
if errorlevel 1 goto failed
"%~dp0..\.venv\Scripts\python.exe" "%~dp0check_legacy_pdf.py"
if errorlevel 1 goto failed
"%~dp0..\.venv\Scripts\python.exe" "%~dp0check_legacy_security.py"
if errorlevel 1 goto failed
echo.
echo All selected checks finished. Evidence is saved in work\engine\output\evidence.
pause
exit /b 0
:failed
echo.
echo A check failed. Later phases were not started. Evidence was retained.
pause
exit /b 1
