@echo off
rem Retry only OCR/table contracts, then the converter phases not yet started.
setlocal
set "PYTHONUTF8=1"
set "RAIL_PARSER_NO_PAUSE=1"
call "%~dp0check-parsers.cmd" --reuse-environment --with-ocr --scope Q --scope contracts
if errorlevel 1 goto failed
"%~dp0..\.venv\Scripts\python.exe" "%~dp0check_legacy_pdf.py"
if errorlevel 1 goto failed
"%~dp0..\.venv\Scripts\python.exe" "%~dp0check_legacy_security.py"
if errorlevel 1 goto failed
echo.
echo Remaining checks finished. Evidence is saved in work\engine\output\evidence.
pause
exit /b 0
:failed
echo.
echo A remaining check failed. Later phases were not started. Evidence was retained.
pause
exit /b 1
