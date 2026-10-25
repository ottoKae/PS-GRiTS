---
name: ps-grits-stand-downloads
description: Operate the PS-GRiTS PlanetScope catalog, Basemap, and PSScene download workflows with verified coverage and provenance.
---

# PS-GRiTS repository skill

Use this entry point for PlanetScope work in this repository. Read [`AGENTS.md`](../../../AGENTS.md), [`README.md`](../../../README.md), and the relevant command `--help` before acting. When this repository belongs to a parent workspace with its own `.agents/skills/ps-grits-stand-downloads/SKILL.md`, use that maintained workspace skill as the authority and do not edit both copies. In a standalone clone, use this entry point and the repository documentation.

## Required sequence

1. Confirm the requested product, AOI, time windows, profile, output root, and scope.
2. Run catalog/search first. It must not submit an order.
3. Freeze selected sources, plan identity, budget, and minimum free disk.
4. Preview the exact plan without `--execute`.
5. Execute only after explicit authorization, using the same plan, output root, and resource ledger for recovery.
6. Verify source denominator, committed objects, hashes, index generation, and spatial/quality coverage before reporting completion.

## Product entry points

- New Basemap: `basemap-catalog → basemap-plan → basemap-fetch → basemap-verify`.
- Legacy Visual B0: `catalog → quad-plan → quad-fetch → quad-verify/quad-audit`.
- PSScene (default `sr8`): `catalog → scene-plan → scene-fetch → scene-verify/scene-audit`.
- Scene gridded Zarr is a local derivative; keep the original TIFF, UDM2, XML, and item JSON.

Keep Basemap and Scenes in separate output roots. Never print or store
`PL_API_KEY`, delete a ledger to reset a budget, or treat a zero exit code as
proof that the frozen target is complete. Status-only questions are read-only.
