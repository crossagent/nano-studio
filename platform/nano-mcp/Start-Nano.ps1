param(
 [int]$Port=4292,
 [string]$Python='python',
 [string]$RuntimeRoot='',
 [switch]$InstallDependencies,
 [switch]$Stdio
)
$ErrorActionPreference='Stop'
$source=$PSScriptRoot
$project=(Resolve-Path (Join-Path $source '..\..')).Path
if(-not $env:NANO_PROJECT_ROOT){$env:NANO_PROJECT_ROOT=$project}
if($RuntimeRoot){$env:NANO_RUNTIME_DIR=(Resolve-Path -Path $RuntimeRoot -ErrorAction SilentlyContinue).Path;if(-not $env:NANO_RUNTIME_DIR){$env:NANO_RUNTIME_DIR=[IO.Path]::GetFullPath($RuntimeRoot)}}
if(-not $env:NANO_RUNTIME_DIR){$env:NANO_RUNTIME_DIR=Join-Path $env:NANO_PROJECT_ROOT 'local\nano-mcp'}
$env:NANO_PORT=[string]$Port
$env:PYTHONUTF8='1'
if($InstallDependencies){
 Push-Location $source
 try {& $Python -c "import runtime_config"; if($LASTEXITCODE){throw "Unsafe Nano runtime options"}} finally {Pop-Location}
 $venv=Join-Path $env:NANO_RUNTIME_DIR '.venv'
 & $Python -m venv $venv
 if($LASTEXITCODE){throw 'Could not create Nano venv'}
 $Python=Join-Path $venv 'Scripts\python.exe'
 & $Python -m pip install --requirement (Join-Path $source 'requirements.lock')
 if($LASTEXITCODE){throw 'Could not install pinned Nano dependencies'}
}
if(-not $Stdio -and (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)){throw 'Port already used; no existing service was stopped.'}
if($Stdio){& $Python (Join-Path $source 'nano_v2.py') --stdio}else{& $Python (Join-Path $source 'nano_v2.py')}
exit $LASTEXITCODE
