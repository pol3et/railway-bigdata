@echo off
rem Final current-checkout checks; one phase at a time. No model downloads.
setlocal
set "PYTHONUTF8=1"
set "RAIL_PARSER_NO_PAUSE=1"
echo Phase 1: all affected scopes. Parser 2 GiB, database 512 MiB. No embedding weights.
call "%~dp0check-parsers.cmd" --reuse-environment --refresh-locked-environment --with-ocr --scope A --scope E --scope N --scope F --scope R --scope contracts --scope J --scope JS --scope Q --scope TF --scope K
if errorlevel 1 goto failed
echo.
echo Phase 2: full search checks with the existing offline model cache. Parser limit 6 GiB.
call "%~dp0check-parsers.cmd" --reuse-environment --full --scope F
if errorlevel 1 goto failed
echo.
echo Final affected-scope checks finished. Both isolated databases were stopped.
echo Evidence is in work\engine-checkout\output\evidence\parser-checks.
pause
exit /b 0
:failed
echo.
echo A final check failed. Later phases were not started; evidence was retained.
pause
exit /b 1
