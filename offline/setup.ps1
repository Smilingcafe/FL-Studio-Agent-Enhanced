param(
  [Parameter(Mandatory)][string]$FLExe,
  [Parameter(Mandatory)][string]$Work,
  [string]$PluginMap,
  [switch]$InstallBridge
)
$ErrorActionPreference = 'Stop'
function Invoke-Checked([string]$Program,[string[]]$ArgList) {
  & $Program @ArgList
  if ($LASTEXITCODE -ne 0) { throw "Failed to run $Program ($LASTEXITCODE)" }
}
$exe = (Resolve-Path -LiteralPath $FLExe).Path
if ((Split-Path $exe -Leaf) -ne 'FL64.exe') { throw 'Specify FL64.exe' }
$dir = (New-Item -ItemType Directory -Force -Path $Work).FullName
$live = Join-Path (Split-Path $PSScriptRoot -Parent) 'mcp-server'
$bin = Join-Path $live '.venv\Scripts'
$py = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
$mapping = @{}
if ($PluginMap) {
  $mapping = Get-Content -LiteralPath $PluginMap -Raw -Encoding utf8 | ConvertFrom-Json
  foreach ($entry in $mapping.psobject.Properties) {
    if (!(Test-Path -LiteralPath $entry.Value) -or $entry.Value -notlike '*.vst3') { throw "Invalid VST3 path for $($entry.Name)" }
  }
}
Invoke-Checked uv @('sync','--project',$live,'--frozen','--no-editable','--no-dev','--python','3.12')
if (!(Test-Path $py)) { Invoke-Checked uv @('venv','--python','3.12',(Join-Path $PSScriptRoot '.venv')) }
Invoke-Checked uv @('pip','install','--python',$py,'-r',(Join-Path $PSScriptRoot 'requirements.txt'))
if ($InstallBridge) { Invoke-Checked (Join-Path $bin 'fl-mcp-install.exe') @('--no-clients') }
$project = & (Join-Path $bin 'python.exe') -c 'from fl_mcp.make_agent_project import destination; print(str(destination()).encode().hex())'
if ($LASTEXITCODE -ne 0) { throw "Cannot locate FL settings" }
$project = [Text.Encoding]::UTF8.GetString([byte[]]@(for ($i=0; $i -lt $project.Length; $i+=2) { [Convert]::ToByte($project.Substring($i,2),16) }))
if (!(Test-Path -LiteralPath $project)) { throw 'Initialize FL and install Bridge first' }
$config = Join-Path $PSScriptRoot 'machine.local.json'
@{work=$dir; exe=$exe; project=$project; plugins=$mapping} | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $config -Encoding utf8
Invoke-Checked codex @('mcp','add','fl-live-enhanced','--',(Join-Path $bin 'fl-studio-agent.exe'))
Invoke-Checked codex @('mcp','add','fl-offline','--',$py,(Join-Path $PSScriptRoot 'studio.py'),'--config',$config)
