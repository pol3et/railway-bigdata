@echo off
rem Opt-in full acceptance, including the large local embedding model.
call "%~dp0check-parsers.cmd" --full %*
exit /b %ERRORLEVEL%
