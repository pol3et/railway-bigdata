@echo off
rem Sequential installed E/N/F and contracts. Cached environment, no model weights.
set "PYTHONUTF8=1"
call "%~dp0check-parsers.cmd" --reuse-environment --scope E --scope N --scope F --scope contracts
exit /b %ERRORLEVEL%
