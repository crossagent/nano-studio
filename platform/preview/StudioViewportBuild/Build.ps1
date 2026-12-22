param([Parameter(Mandatory)][string]$UnrealEditor)
$ErrorActionPreference = "Stop"
$bin = Split-Path (Resolve-Path $UnrealEditor).Path
$plugin = "$PSScriptRoot/Plugins/StudioViewport"
& "$bin/../../Build/BatchFiles/Build.bat" UnrealEditor Win64 Development "-Project=$PSScriptRoot/ViewportHost.uproject" "-Plugin=$plugin/StudioViewport.uplugin" -Module=StudioViewport -NoHotReloadFromIDE -NoEngineChanges
if ($LASTEXITCODE) { throw "StudioViewport build failed" }
# A single-module build does not emit the editor module manifest.
$id = (Get-Content "$bin/UnrealEditor.modules" -Raw | ConvertFrom-Json).BuildId
if (!$id -or !(Test-Path "$plugin/Binaries/Win64/UnrealEditor-StudioViewport.dll")) { throw "Missing editor build ID or DLL" }
@{ BuildId = $id; Modules = @{ StudioViewport = "UnrealEditor-StudioViewport.dll" } } |
    ConvertTo-Json | Set-Content "$plugin/Binaries/Win64/UnrealEditor.modules" -Encoding ASCII
