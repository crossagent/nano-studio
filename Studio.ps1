# One foreground process per operator-owned identity. Stop with Ctrl+C.
param(
    [Parameter(Mandatory)][string]$Config,
    [Parameter(Mandatory)][ValidateRange(1024,65535)][int]$Port
)
$ErrorActionPreference = 'Stop'
$python = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
$server = Join-Path $PSScriptRoot 'mcp/server.py'
& $python -B $server --config (Resolve-Path -LiteralPath $Config).Path --port $Port
exit $LASTEXITCODE
