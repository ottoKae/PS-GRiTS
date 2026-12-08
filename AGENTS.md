# PS-GRiTS agent guide

This repository contains the PlanetScope download and archive code. Keep
Basemap and PSScene products in separate output roots, and keep real imagery,
credentials, ledgers, and run directories out of Git.

## Skill entry point

For PlanetScope catalog, planning, download, resume, coverage, or audit work,
invoke `$ps-grits-stand-downloads` before choosing commands. The repository
keeps a standalone entry at `.agents/skills/ps-grits-stand-downloads/SKILL.md`.
In the parent workspace, the canonical maintained copy is
`.agents/skills/ps-grits-stand-downloads/SKILL.md` relative to that workspace root;
when both are available, use that copy as the maintained authority. The
repository copy supports standalone use. When asked to synchronize skills,
merge unique workflow content first, remove personal paths and private run
identifiers from shareable text, then synchronize the same skill files.

If the skill is unavailable, read `README.md` and the relevant design contract
under `docs/` before acting. Do not invent a command from a historical plan.

For web quicklook ROI selection and RGB/false-color visual delivery, invoke
`$ps-grits-roi-visual-delivery` at
`.agents/skills/ps-grits-roi-visual-delivery/SKILL.md`. This repository-local
skill is the canonical workflow for clipping, alignment, reflectance and snow
display, PNG quicklooks, comparison PPT, and large/WeChat GIF delivery. Keep
its download steps consistent with the download skill above; do not install
a duplicate copy elsewhere.

## Operating rules

1. Inspect the current CLI with `psgrits --help` and the subcommand help.
2. Query first. Catalog and plan commands must run without `--execute`.
3. Freeze AOI, time windows, product/profile, selected sources, output root,
   budget, and plan identity before ordering anything.
4. Treat a zero exit code or provider success as insufficient. Verify the
   frozen denominator, committed objects, hashes, index generation, and
   coverage before reporting completion.
5. Never print or store `PL_API_KEY`; import it from the current process or
   the Windows User environment as documented in `README.md`.
6. Resume with the same plan, output root, and resource ledger. Do not create
   a new budget identity to bypass consumed bytes or delete a ledger.

## Product boundaries

- New Basemap: `basemap-catalog → basemap-plan → basemap-fetch → basemap-verify`.
- Legacy Visual B0: `catalog → quad-plan → quad-fetch → quad-verify/quad-audit`.
- PSScene (default `sr8`): `catalog → scene-plan → scene-fetch →
  scene-verify/scene-audit`.
- Scene gridded Zarr is a local derivative. It never replaces the original
  TIFF, UDM2, XML, or item JSON archive.

## Verification

Use the repository environment for checks:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe tooling\check_pipeline.py
```

Status-only questions are read-only. They must inspect plans, ledgers,
indexes, receipts, and live process state without starting a download.
