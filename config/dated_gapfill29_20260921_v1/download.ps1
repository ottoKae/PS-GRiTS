param(
    [ValidateSet('main_2017_2025','edges_2016_2026')]
    [string]$Phase = 'main_2017_2025',
    [ValidateRange(1,200)][int]$MaxBatches = 1,
    [switch]$Execute
)
$ErrorActionPreference = 'Stop'
$pipelineRoot = (Resolve-Path "$PSScriptRoot\..\..").Path
$exe = Join-Path $pipelineRoot '.venv\Scripts\psgrits.exe'
$planPath = Join-Path $PSScriptRoot "$Phase.json"
$summary = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'PLAN_SUMMARY.json') -Raw -Encoding utf8 | ConvertFrom-Json
$phaseSummary = $summary.phases.$Phase
$actualHash = (Get-FileHash -LiteralPath $planPath -Algorithm SHA256).Hash.ToLowerInvariant()
if ($actualHash -ne $phaseSummary.plan_file_sha256) { throw 'Frozen plan checksum changed.' }
$archiveRoot = "D:\PlanetScope_plot_validation\PSB0_gapfill29_20260921\$Phase"
$arguments = @('quad-fetch','--plan',$planPath,'--output',$archiveRoot,'--max-batches',[string]$MaxBatches,'--workers','1','--max-asset-mib','64','--format','zarr','--zarr-layout','b0','--min-free-gib','100')
if ($Execute) {
    if (-not $env:PL_API_KEY) { $env:PL_API_KEY = [Environment]::GetEnvironmentVariable('PL_API_KEY','User') }
    if (-not $env:PL_API_KEY) { throw 'PL_API_KEY is unavailable; provide it in the calling session without printing it.' }
    $arguments += '--execute'
}
& $exe @arguments
if ($LASTEXITCODE -ne 0) { throw "quad-fetch failed with exit code $LASTEXITCODE; preserve this root to resume." }
