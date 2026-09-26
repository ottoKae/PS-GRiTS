param(
    [Parameter(Mandatory = $true)][string]$ConfigRoot,
    [Parameter(Mandatory = $true)][string]$OutputRoot,
    [Parameter(Mandatory = $true)][string]$SeriesId,
    [string]$ApiKey = $env:PL_API_KEY,
    [int]$Workers = 3
)

$ErrorActionPreference = 'Stop'
$exe = Join-Path $PSScriptRoot '..\.venv\Scripts\psgrits.exe'
$python = Join-Path $PSScriptRoot '..\.venv\Scripts\python.exe'
$cfg = (Resolve-Path -LiteralPath $ConfigRoot).Path
$out = $OutputRoot
$series = $SeriesId

if ([string]::IsNullOrWhiteSpace($ApiKey)) {
    throw 'PL_API_KEY is empty. Set it in this PowerShell session; the key is never written to disk.'
}
$env:PL_API_KEY = $ApiKey

& $exe catalog `
    --aois "$cfg\download_aois.geojson" `
    --windows "$cfg\time_windows.csv" `
    --series-id $series `
    --select-all `
    --output $out
if ($LASTEXITCODE -ne 0) { throw "catalog failed with exit code $LASTEXITCODE" }

$search = Get-ChildItem -LiteralPath (Join-Path $out 'searches') -Directory |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1
if ($null -eq $search -or -not (Test-Path -LiteralPath (Join-Path $search.FullName 'candidates.csv'))) {
    throw 'The latest catalog search did not produce candidates.csv.'
}

& $exe download `
    --candidates (Join-Path $search.FullName 'candidates.csv') `
    --aois "$cfg\download_aois.geojson" `
    --output $out `
    --max-orders 128 `
    --workers $Workers `
    --execute
if ($LASTEXITCODE -ne 0) { throw "download failed with exit code $LASTEXITCODE" }

& $python (Join-Path $PSScriptRoot 'audit_monthly_quality.py') `
    --root $out `
    --research-polygon "$cfg\research_polygon.geojson" `
    --report (Join-Path $out 'qa\monthly_quality_2016_2026.csv') `
    --accepted-report (Join-Path $out 'qa\monthly_quality_2016_2026_cloud_le_90.csv') `
    --screen-metric cloud `
    --threshold 0.9
if ($LASTEXITCODE -ne 0) { throw "quality audit failed with exit code $LASTEXITCODE" }

Write-Host "Completed monthly download and quality report: $out"
