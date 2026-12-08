"""Check the staged public source tree without printing credentials or reading user data."""

from __future__ import annotations

import json
import hashlib
import posixpath
import re
import subprocess
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit


PRIVATE_PREFIXES = (
    "config/w16_007360/", "config/dated_gapfill29_20260921_v1/",
    "config/dated_gapfill29_20260921_v2/", "config/drc_east_historical_test_20260926/",
    "config/local/", "local-data/", "runs/", ".tmp/", ".venv/", "release-artifacts/",
    "tooling/diagnostics/zarr_ab/p5b_20260920/freeze/",
    "tooling/diagnostics/", "docs/internal/", "docs/design/", "docs/evidence/", "docs/decisions/",
)
PRIVATE_FILES = {"docs/evidence/sample_manifest.csv"}
DATA_SUFFIXES = {".tif", ".tiff", ".sqlite", ".parquet", ".gpkg", ".zip", ".pem", ".key"}
SECRET_PATTERNS = (
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(r"(?i)[?&](?:api_key|apikey|access_token|signature|x-amz-signature)=[A-Za-z0-9_/%+=.-]{16,}"),
    re.compile(r'''(?i)\b(?:api_key|pl_api_key|access_token|authorization)\s*[:=]\s*["'](?:Bearer\s+)?[A-Za-z0-9_./+=-]{20,}["']'''),
    re.compile(r"\b(?:ghp_|github_pat_)[A-Za-z0-9_]{20,}"),
)
MACHINE_PATH = re.compile(r"(?i)[A-Z]:[\\/](?:Users|Project|PlanetScope_plot_validation)[\\/]")
ABSOLUTE_PATH = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/](?![\\/])|/(?:home|Users)/")

# Individually reviewed logos and user-selected animations, not an image-wide exemption.
PUBLIC_ASSETS = {
    "assets/logo-preview-dark.png": "05c06e6c03060c5a203c8d315ffcf0ce46911deb35982a28ebcc16f2d3b5550d",
    "assets/logo-preview-light.png": "1ed5f2a13bdd1dcc1409af9dbd101aec3b16a2fd368150f832c9a26bbe57fbf7",
    "assets/demos/moergele_seasons.gif": "6bf29b81113ea2b98d23b7ea86be3ad8dac03acbcdc877855ce04a1e4c398f37",
    "assets/demos/shenzhen_bay_tides.gif": "ab087bb3ea852289071e2a29c69d319d57068e055bf663be96842946902078b0",
}


def check_files(files: dict[str, bytes]) -> list[dict]:
    findings = []
    for name, payload in files.items():
        path = PurePosixPath(name)
        if (name.startswith(PRIVATE_PREFIXES) or name in PRIVATE_FILES
                or (name.startswith('config/') and not name.startswith('config/example/'))
                or path.suffix.lower() in DATA_SUFFIXES or any(part.endswith('.zarr') for part in path.parts)
                or path.name == '.env' or path.name.startswith('.env.')):
            findings.append({"path": name, "reason": "private input or runtime data in index"})
        if name in PUBLIC_ASSETS:
            if hashlib.sha256(payload).hexdigest() != PUBLIC_ASSETS[name]:
                findings.append({"path": name, "reason": "reviewed asset changed; publication review required"})
            continue
        try:
            text = payload.decode('utf-8-sig')
        except UnicodeDecodeError:
            findings.append({"path": name, "reason": "binary/non-UTF-8 file needs explicit publication review"})
            continue
        if any(pattern.search(text) for pattern in SECRET_PATTERNS):
            findings.append({"path": name, "reason": "possible literal credential (value withheld)"})
        if MACHINE_PATH.search(text) or (path.suffix in {'.md', '.json', '.csv', '.toml'} and ABSOLUTE_PATH.search(text)):
            findings.append({"path": name, "reason": "machine-specific absolute path"})
        if path.suffix == '.geojson':
            data = json.loads(text)
            if not name.startswith('config/example/') or not all(
                    feature.get('properties', {}).get('synthetic') is True for feature in data.get('features', [])):
                findings.append({"path": name, "reason": "non-synthetic spatial input"})
        if path.suffix == '.md':
            links = re.findall(r'\[[^\]\n]*\]\(([^)\n]+)\)', text)
            links += re.findall(r'(?:href|src)="([^"]+)"', text)
            for link in links:
                target = link.split(' "', 1)[0].strip('<>')
                parsed = urlsplit(target)
                if parsed.scheme or parsed.netloc or not parsed.path:
                    continue
                # ponytail: inline local links only; rendered anchor validation is not needed here.
                normalized = posixpath.normpath(str(PurePosixPath(name).parent / unquote(parsed.path)))
                if normalized not in files and not any(item.startswith(normalized.rstrip('/') + '/') for item in files):
                    findings.append({"path": name, "reason": "local link missing from index", "target": target})
    return findings


def staged_files(repo: Path) -> dict[str, bytes]:
    names = subprocess.check_output(['git', 'ls-files', '-z'], cwd=repo).decode('utf-8').split('\0')
    return {name: subprocess.check_output(['git', 'show', ':' + name], cwd=repo) for name in names if name}


def main() -> int:
    repo = Path(__file__).resolve().parents[1]
    files = staged_files(repo)
    findings = check_files(files)
    print(json.dumps({"scope": "git-index-only", "files": len(files), "findings": findings,
                      "accepted": not findings, "history_audited": False}, ensure_ascii=False, indent=2))
    return 1 if findings else 0


if __name__ == '__main__':
    raise SystemExit(main())
