---
name: ps-grits-stand-downloads
description: Plan, execute, resume, verify, and audit PS-GRiTS Planet Basemap Quad-to-Zarr and PSScene TIFF with optional gridded Zarr archives.
---

# PS-GRiTS Stand Downloads

Operate the repository paths without mixing their products, storage, budgets, or completion counts:

- Basemap: complete Quad → independent native Zarr + Parquet, with weekly, biweekly, monthly or quarterly selection from provider metadata.
- Legacy monthly Visual Basemap: complete Quad → B0/Smonth Zarr for existing monthly archives.
- PSScene: complete Scene → original 8-band SR TIFF, UDM2, XML, and item JSON; optionally build a separate gridded Zarr + Parquet archive.

Use the repository virtual environment and read [README.md](../../../README.md) plus the relevant command `--help` before execution. Detailed contracts live in [the B0 plan](../../../docs/b0_production_plan.md) and [the Scenes implementation](../../../docs/scenes_tiff_parquet_implementation.md).

## Authenticate

PS-GRiTS reads `PL_API_KEY` only from the current process. On Windows, first import the value already stored for the current user:

~~~powershell
$repo = '.'
$exe = Join-Path $repo '.venv/Scripts/psgrits.exe'
$env:PL_API_KEY = [Environment]::GetEnvironmentVariable('PL_API_KEY', 'User')
if (-not $env:PL_API_KEY) { throw 'PL_API_KEY is not configured for this Windows user.' }
[bool]$env:PL_API_KEY
& $exe series
~~~

If User scope is also empty, obtain the key from Planet **My Settings / User Settings**, then use `Read-Host -AsSecureString` and `[Environment]::SetEnvironmentVariable(..., 'User')` exactly as documented in the repository README. Never print, log, commit, or place the key in a command argument. A 403 can mean product permission failure even when authentication succeeds.

## Shared workflow

1. Freeze explicit WGS84 AOI, research geometry, time-window CSV, IDs, product/profile, output root, budget, and plan.
2. Run catalog first. It never authorizes or executes a download. Do not add an unrequested cloud filter.
3. Deduplicate immutable sources while keeping plot–source memberships.
4. Preview the exact frozen batch without `--execute`.
5. Execute within the approved plan and persistent resource ledger.
6. Verify the frozen denominator, committed files, hashes, coverage, and quality before reporting completion.

Keep Basemap and PSScene output roots separate. Resume with the same plan and root. Do not delete ledgers, create a new budget identity to evade consumed bytes, or reinterpret pending data as success.

## Basemap cadence selection

Use `basemap-catalog → basemap-plan → basemap-fetch → basemap-verify` for new native archives. Repeat `--cadence weekly`, `--cadence biweekly`, `--cadence monthly`, or `--cadence quarterly` on catalog to select a union of provider intervals. Omitting cadence retains all available intervals. Historical/custom `semiannual`, `annual`, `custom`, and `unknown` are explicit compatibility choices; do not promise unavailable products or infer cadence from query-window length. Period and product metadata remain part of provenance and independent stores.

Monthly and quarterly Visual have real download evidence. Weekly/biweekly currently have offline validation only; provider availability and authorization must be checked per account. Independent confidence, UDM2, and provenance attachments are not yet acquired by this new main-image path.

## Legacy monthly Visual Basemap

Use:

~~~text
catalog → quad-plan → quad-fetch → quad-status → quad-verify / quad-audit
~~~

Download complete Quads and reuse a Quad-month across every intersecting plot. `quad-fetch --max-batches N` selects the first N frozen batches; increasing N advances the plan and rerunning the same prefix reuses committed sources. B0 is the default Zarr layout. It preserves supported Visual JPEG blocks and decoded pixel meaning without keeping an intermediate TIFF.

Basemap Orders accept one Mosaic per order; different months cannot share an order. With no merge, a single Mosaic order can contain at most 500 Quad IDs. Local multi-month fetch batching is not a multi-Mosaic provider order.

## Event-window PSScene

Use:

~~~text
catalog → freeze selected=true → scene-plan → scene-fetch preview → scene-fetch --execute
        → scene-status → scene-verify → scene-audit / scene-preview
~~~

The default `sr8` profile is `PSScene / analytic_8b_sr_udm2`: 8-band SR TIFF, UDM2 TIFF, analytic XML, and item metadata JSON. Current production scope is `full_scene`; do not invent clip support or convert these originals to B0 Zarr.

`scene-plan` requires an explicit cumulative response-body budget, maximum asset size, and minimum free disk. Save the exact returned `plan` and `plan_id`. `scene-fetch --max-items N` resumes any unfinished frozen submission first, otherwise takes the next N incomplete scenes, unlike Basemap's prefix semantics.

On recovery, preserve request, submission, and provider order identities. If an `order_id` exists, poll or refresh links from that order; do not POST a duplicate because a wait timed out or a signed link expired. Partial, failed, retried, and interrupted response bytes remain charged to the plan budget.

Unknown POST outcomes are not automatically retried: reconcile existing orders before another submission. Changes to a registered source plan must be rejected before any request.

`scene-fetch` alone keeps TIFF originals. Add `--cube-output` and an explicit valid grid to build each committed batch into separate Zarr; originals remain available. For already downloaded TIFFs, use `scene-cube-plan → scene-cube-build → scene-cube-verify` locally. Source and cube roots must be separate and non-nested. There is no automatic TIFF deletion or Zarr-only download mode.

The 2026-09-21 W16 canary verified 8/8 scenes and 32/32 assets with about 6.01 GiB received. This supports bounded SR8 full-scene work; it does not validate other profiles, clip, or large parallel runs.

For previews, SR8 natural color is bands 6/4/2. `--stretch none` maps the full uint16 range and can look dark; `p2-p98` changes only the PNG display. Use plot-local UDM2 for cloud reporting. Scene metadata cloud, valid coverage, image integrity, and UDM2 availability are separate fields; unknown cloud is never 0%.

## Report status

Separate expected, selected, reused, received, committed, verified, blocked, failed, and pending counts. Also separate response bytes, logical archive bytes, physical disk use, and reserved budget. A zero exit code, provider `success`, or a row in SQLite does not alone prove the frozen target is complete.

For status-only requests, inspect ledgers and reports without starting a download. Updating this skill never starts a download.
