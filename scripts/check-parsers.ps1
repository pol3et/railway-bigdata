param([string]$ModelCache = '', [switch]$Full)
# Optional wrapper. Use check-parsers.cmd if PowerShell scripts are disabled.
$parserRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$parserArguments = @((Join-Path $PSScriptRoot 'launch_parser_checks.py'))
if ($ModelCache) { $parserArguments += @('--model-cache', $ModelCache) }
if ($Full) { $parserArguments += '--full' }
& (Join-Path $parserRoot '.venv/Scripts/python.exe') @parserArguments
exit $LASTEXITCODE
