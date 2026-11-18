@echo off
rem Native/PDF publication and capture integration, without embedding weights.
call "%~dp0check-parsers.cmd" --scope E --scope R
exit /b %ERRORLEVEL%
