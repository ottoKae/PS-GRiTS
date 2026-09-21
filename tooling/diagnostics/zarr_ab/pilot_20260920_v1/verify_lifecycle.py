"""Verify B0 backfill, idempotence, revision isolation, and crash recovery."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from pathlib import Path

import imagecodecs.zarr as imagecodecs_zarr
import numpy as np
import zarr


ARRAYS = tuple(
    [f"band_{index}" for index in range(1, 5)]
    + [f"mask_{index}" for index in range(1, 5)]
)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def clone_metadata(source: Path, target: Path) -> None:
    if target.exists():
        raise FileExistsError(f"Lifecycle target already exists: {target}")
    for item in source.rglob("zarr.json"):
        destination = target / item.relative_to(source)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, destination)
    for item in (source / "time").rglob("*"):
        if item.is_file() and item.name != "zarr.json":
            destination = target / item.relative_to(source)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, destination)


def slot_files(root: Path, slot: int) -> list[Path]:
    result = []
    for name in ARRAYS:
        chunk_root = root / "image" / name / "c" / str(slot)
        result.extend(item for item in chunk_root.rglob("*") if item.is_file())
    return sorted(result)


def copy_slot(source: Path, target: Path, slot: int, limit: int | None = None) -> int:
    files = slot_files(source, slot)
    if limit is not None:
        files = files[:limit]
    for item in files:
        destination = target / item.relative_to(source)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, destination)
    return len(files)


def write_commits(path: Path, value: dict) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def committed_slots(path: Path) -> set[int]:
    if not path.exists():
        return set()
    value = json.loads(path.read_text(encoding="utf-8"))
    return {int(slot) for slot, state in value["slots"].items() if state == "complete"}


def require_committed(path: Path, slot: int) -> None:
    if slot not in committed_slots(path):
        raise RuntimeError(f"Slot {slot} is not committed")


def verify_slot(source_group, target_group, slot: int) -> dict:
    mismatches = checked = 0
    for name in ARRAYS:
        expected = np.asarray(source_group[f"image/{name}"][slot])
        actual = np.asarray(target_group[f"image/{name}"][slot])
        mismatches += int(np.count_nonzero(actual != expected))
        checked += actual.size
    return {"slot": slot, "values_checked": checked, "mismatches": mismatches}


def hash_slot(root: Path, slot: int) -> str:
    digest = hashlib.sha256()
    for item in slot_files(root, slot):
        digest.update(item.relative_to(root).as_posix().encode())
        digest.update(bytes.fromhex(sha256_file(item)))
    return digest.hexdigest()


def main(args: argparse.Namespace) -> int:
    imagecodecs_zarr.register_codecs()
    source = args.source.resolve()
    output = args.output.resolve()
    live = output / "live.zarr"
    revision = output / "revisions" / "synthetic_same_payload.zarr"
    clone_metadata(source, live)
    source_group = zarr.open_group(str(source), mode="r")
    target_group = zarr.open_group(str(live), mode="r")
    months = list(source_group.attrs["months"])
    selected_months = ("2024-01", "2024-03", "2024-02")
    slots = [months.index(month) for month in selected_months]
    commit_path = output / "commits.json"
    state = {"slots": {str(slot): "missing" for slot in range(len(months))}}
    write_commits(commit_path, state)

    first_files = slot_files(source, slots[0])
    partial_count = copy_slot(source, live, slots[0], max(1, len(first_files) // 2))
    state["slots"][str(slots[0])] = "writing"
    write_commits(commit_path, state)
    uncommitted_rejected = False
    try:
        require_committed(commit_path, slots[0])
    except RuntimeError:
        uncommitted_rejected = True

    resumed_count = copy_slot(source, live, slots[0])
    state["slots"][str(slots[0])] = "complete"
    write_commits(commit_path, state)
    require_committed(commit_path, slots[0])
    checks = [verify_slot(source_group, target_group, slots[0])]

    for slot in slots[1:]:
        state["slots"][str(slot)] = "writing"
        write_commits(commit_path, state)
        copy_slot(source, live, slot)
        state["slots"][str(slot)] = "complete"
        write_commits(commit_path, state)
        checks.append(verify_slot(source_group, target_group, slot))

    before = hash_slot(live, slots[-1])
    copy_slot(source, live, slots[-1])
    after = hash_slot(live, slots[-1])

    clone_metadata(source, revision)
    revision_commit = output / "revisions" / "synthetic_same_payload.commits.json"
    revision_state = {"slots": {str(slots[-1]): "writing"}}
    write_commits(revision_commit, revision_state)
    copy_slot(source, revision, slots[-1])
    revision_state["slots"][str(slots[-1])] = "complete"
    write_commits(revision_commit, revision_state)
    revision_group = zarr.open_group(str(revision), mode="r")
    revision_check = verify_slot(source_group, revision_group, slots[-1])

    report = {
        "source": str(source),
        "live": str(live),
        "months": dict(zip(selected_months, slots, strict=True)),
        "interruption": {
            "partial_files": partial_count,
            "full_files": resumed_count,
            "uncommitted_read_rejected": uncommitted_rejected,
        },
        "backfill_order": list(selected_months),
        "checks": checks,
        "idempotent_rerun": before == after,
        "revision": {
            "kind": "synthetic_same_payload_no_real_provider_revision",
            "isolated_path": str(revision),
            "check": revision_check,
        },
        "passed": (
            uncommitted_rejected
            and before == after
            and all(check["mismatches"] == 0 for check in checks)
            and revision_check["mismatches"] == 0
        ),
    }
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report["passed"] else 2


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser()
    result.add_argument("--source", type=Path, required=True)
    result.add_argument("--output", type=Path, required=True)
    result.add_argument("--report", type=Path, required=True)
    return result


if __name__ == "__main__":
    raise SystemExit(main(parser().parse_args()))
