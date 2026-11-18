@echo off
rem Bounded statistics-only acceptance; no embedding model is loaded.
call "%~dp0check-parsers.cmd" --scope A
exit /b %ERRORLEVEL%
