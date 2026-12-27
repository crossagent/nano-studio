param([ValidateSet('planning','working_agent','both')][string]$Role='both')
$ErrorActionPreference='Stop'
$root=Split-Path -Parent $PSScriptRoot
$python=Join-Path $root 'venv\Scripts\python.exe'
$private=Join-Path $root 'private'
$app=Join-Path $root 'app'
$server=Join-Path $app 'mcp\server.py'
$ports=[ordered]@{planning=19251;working_agent=19252}
Add-Type -AssemblyName System.Security
function Get-StudioPrivateValue([string]$Name) {
  $bytes=[IO.File]::ReadAllBytes((Join-Path $private "$Name.dpapi"))
  return [Text.Encoding]::ASCII.GetString([Security.Cryptography.ProtectedData]::Unprotect($bytes,$null,[Security.Cryptography.DataProtectionScope]::CurrentUser))
}
if($Role -eq 'both') {$roles=@($ports.Keys)} else {$roles=@($Role)}
foreach ($r in $roles) {
  if (Get-NetTCPConnection -LocalPort $ports[$r] -State Listen -ErrorAction SilentlyContinue) { throw "Occupied $r port" }
}
$time=Get-Date -Format 'yyyyMMdd-HHmmssfff'
foreach ($r in $roles) {
  $port=$ports[$r]
  $cfg=Join-Path $private "$r.json"
  $prefix=Join-Path $root "logs\$r-$time"
  $save=@{}
  foreach ($n in 'STUDIO_MCP_TOKEN','STUDIO_SIGNING_KEY','STUDIO_HARNESS_TOKEN','STUDIO_POSTGRES_DSN','STUDIO_CLOUD_HOST','STUDIO_RENDER_ORIGIN','PORT','TEMP','TMP','PYTHONPATH','PYTHONHOME','STUDIO_CONFIG') {
    $save[$n]=[Environment]::GetEnvironmentVariable($n,'Process')
    [Environment]::SetEnvironmentVariable($n,$null,'Process')
  }
  try {
    $env:TEMP=$env:TMP=Join-Path $private "$r-tmp"
    $env:STUDIO_MCP_TOKEN=Get-StudioPrivateValue $r
    if ($r -eq 'planning') {
      $env:STUDIO_POSTGRES_DSN=Get-StudioPrivateValue 'postgres'
    } elseif ($r -eq 'working_agent') {
      $cfgBody=Get-Content -Raw -LiteralPath $cfg | ConvertFrom-Json
      if ($cfgBody.harness) { $env:STUDIO_HARNESS_TOKEN=Get-StudioPrivateValue 'harness' }
      else { $env:STUDIO_SIGNING_KEY=Get-StudioPrivateValue 'signing' }
    }
    $child=Start-Process -FilePath $python -WindowStyle Hidden -WorkingDirectory $app -ArgumentList @('-B','-E','-s','-X','utf8',('"'+$server+'"'),'--config',('"'+$cfg+'"'),'--port',"$port") -PassThru -RedirectStandardOutput "$prefix.out" -RedirectStandardError "$prefix.err"
  } finally {
    foreach ($n in $save.Keys) { [Environment]::SetEnvironmentVariable($n,$save[$n],'Process') }
  }
  [pscustomobject]@{Role=$r;Port=$port;Launcher=$child.Id;Log=$prefix}
}
foreach ($r in $roles) {
  $listener=@()
  for ($j=0;$j -lt 48;$j++){
    $listener=@(Get-NetTCPConnection -LocalPort $ports[$r] -State Listen -ErrorAction SilentlyContinue)
    if ($listener.Count) { break }
    Start-Sleep -Milliseconds 300
  }
  if ($listener.Count -ne 1 -or $listener[0].LocalAddress -ne '127.0.0.1') { throw "$r missing isolated loopback" }
  $process=Get-CimInstance Win32_Process -Filter "ProcessId=$($listener[0].OwningProcess)"
  if (!$process.CommandLine.Contains($server) -or !$process.CommandLine.Contains((Join-Path $private "$r.json"))) { throw "$r ownership check" }
  Write-Output "$r ready on loopback port $($ports[$r]) pid $($process.ProcessId)"
}
