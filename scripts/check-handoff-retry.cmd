@echo off
rem Retry the byte-preservation integration boundary, then all real search checks.
setlocal
set "PYTHONUTF8=1"
set "RAIL_PARSER_NO_PAUSE=1"
echo Phase 1: parser, scheduling and contracts. Parser 2 GiB, database 512 MiB.
call "%~dp0check-parsers.cmd" --reuse-environment --scope E --scope JS --scope contracts
if errorlevel 1 goto failed
echo.
echo Phase 2: full search with the existing offline model cache. Parser limit 6 GiB.
call "%~dp0check-parsers.cmd" --reuse-environment --full --scope F
if errorlevel 1 goto failed
echo.
echo Retry checks finished. Both isolated test databases were stopped.
pause
exit /b 0
:failed
echo.
echo A check failed. Later phases were not started; evidence was retained.
pause
exit /b 1
