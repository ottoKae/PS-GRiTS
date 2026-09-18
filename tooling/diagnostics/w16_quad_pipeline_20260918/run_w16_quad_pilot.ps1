param(
    [switch]$Execute,
    [switch]$RecoverRejected400,
    [string]$OutputRoot = 'D:\PlanetScope_plot_validation\W16_007360_quad_zarr'
)

$ErrorActionPreference = 'Stop'
$project = 'D:\Project\claude-demo\data_pipeline\PS-GRiTS'
$exe = Join-Path $project '.venv\Scripts\psgrits.exe'
$config = Join-Path $project 'config\w16_007360'
$candidates = 'D:\PlanetScope_plot_validation\W16_007360\searches\20260918T014628Z_2408865f\candidates.csv'
$seriesId = '431b62a0-eaf9-45e7-acf1-d58278176d52'

if (-not (Test-Path -LiteralPath $candidates)) { throw "W16 catalog snapshot missing: $candidates" }
if (-not $env:PL_API_KEY) { throw 'Set PL_API_KEY in this PowerShell process before running the W16 quad pilot.' }

& $exe quad-plan `
    --candidates $candidates `
    --aois (Join-Path $config 'download_aois.geojson') `
    --series-id $seriesId `
    --month-from '2025-12' `
    --month-through '2026-02' `
    --batch-months 3 `
    --max-quad-months 12 `
    --output $OutputRoot
if ($LASTEXITCODE -ne 0) { throw 'quad-plan failed; no order was submitted.' }

$plan = Join-Path $OutputRoot 'plans\quad_plan.json'
$runArguments = @('quad-fetch', '--plan', $plan, '--output', $OutputRoot,
                  '--max-batches', '1', '--workers', '2', '--max-asset-mib', '512', '--chunk-size', '512')
if ($Execute) { $runArguments += '--execute' }
if ($RecoverRejected400) { Write-Host 'Planet allows one Basemap product per order; using direct Quad transfer instead. Recovery flag is not needed.' }
& $exe @runArguments
if ($LASTEXITCODE -ne 0) { throw 'quad-fetch failed; inspect direct receipts and resume with the same output root.' }

if ($Execute) {
    & $exe quad-audit `
        --plan $plan `
        --research-polygons (Join-Path $config 'research_polygon.geojson') `
        --output $OutputRoot `
        --report (Join-Path $OutputRoot 'qa\monthly_quality_2025-12_2026-02.csv')
    if ($LASTEXITCODE -ne 0) { throw 'quad-audit failed; the ingested Zarr remains available.' }
    & $exe quad-status --output $OutputRoot
    & $exe quad-verify --output $OutputRoot --report (Join-Path $OutputRoot 'qa\pixel_integrity.json')
    if ($LASTEXITCODE -ne 0) { throw 'quad-verify found unreadable or changed pixels.' }
    Write-Host 'Direct Basemaps Quad delivery contains imagery only; local UDM2 cloud fractions remain unknown.'
}
