@echo off
rem Focused retry after the other parser scopes passed.
call "%~dp0check-parsers.cmd" --scope N
exit /b %ERRORLEVEL%
