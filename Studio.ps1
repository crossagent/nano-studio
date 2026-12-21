param([ValidateSet('start','stop','restart','status')] [string]$Action='status')
$ErrorActionPreference='Stop'
$port=14659
$server=Join-Path $PSScriptRoot 'mcp\server.py'
$python=Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
$url="http://127.0.0.1:$port/mcp"

function Get-StudioListener {
    $listener=Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
    if (!$listener) { return }
    $owners=@($listener.OwningProcess | Sort-Object -Unique)
    if ($owners.Count -ne 1) { throw "Multiple processes own port $port" }
    $owner=Get-CimInstance Win32_Process -Filter "ProcessId=$($owners[0])"
    $scriptPath = [regex]::Escape($server)
    $expected = '^(?:"[^"]+\.exe"|\S+\.exe)\s+-B\s+(?:"' + $scriptPath + '"|' + $scriptPath + ')\s*$'
    if ($owner.Name -ne 'python.exe' -or $owner.CommandLine -notmatch $expected) {
        throw "Port $port belongs to another process"
    }
    Get-Process -Id $owner.ProcessId
}

$current=Get-StudioListener
if ($current -and $Action -in 'stop','restart') {
    Stop-Process -InputObject $current -Force
    if (!$current.WaitForExit(10000)) { throw 'Nano Studio stop timed out' }
    $current=$null
}
if (!$current -and $Action -in 'start','restart') {
    $env:STUDIO_MCP_PORT="$port"
    $child=Start-Process -FilePath $python -ArgumentList '-B',('"'+$server+'"') -WindowStyle Hidden -WorkingDirectory $PSScriptRoot -PassThru -RedirectStandardError "$PSScriptRoot/studio-error.local.log" -RedirectStandardOutput "$PSScriptRoot/studio-run.local.log"
    for ($i=0; $i -lt 30; $i++) {
        Start-Sleep -Milliseconds 400
        if ($child.HasExited) { throw 'Nano Studio exited. Check studio-error.local.log' }
        $current=Get-StudioListener
        if ($current) { break }
    }
    if (!$current) { throw 'Nano Studio startup timed out' }
}
if ($current) {
    Get-NetTCPConnection -LocalPort $port -State Listen -OwningProcess $current.Id | ForEach-Object {
        "Nano Studio http://$($_.LocalAddress):$port/mcp PID $($current.Id)"
    }
} else { 'Nano Studio stopped' }
