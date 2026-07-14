from __future__ import annotations

import csv
import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def slugify(value: str, *, fallback: str = "article") -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug[:80] or fallback


def read_csv(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as handle:
        rows: list[dict[str, str]] = []
        for raw in csv.DictReader(handle, restkey="__extra_columns"):
            row: dict[str, str] = {}
            for key, value in raw.items():
                resolved_key = key or "__extra_columns"
                if isinstance(value, list):
                    row[resolved_key] = " | ".join(value)
                else:
                    row[resolved_key] = "" if value is None else value
            rows.append(row)
        return rows


def write_csv(path: Path, rows: list[dict[str, Any]], headers: list[str] | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    resolved_headers = headers or _headers_from_rows(rows)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=resolved_headers, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({header: "" if row.get(header) is None else row.get(header, "") for header in resolved_headers})


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")


def compact_snippet(value: str, limit: int = 320) -> str:
    compact = re.sub(r"\s+", " ", value or "").strip()
    if len(compact) <= limit:
        return compact
    return f"{compact[: limit - 3]}..."


def file_manifest(root: Path) -> list[dict[str, str]]:
    if not root.exists():
        return []
    rows: list[dict[str, str]] = []
    for path in sorted(item for item in root.rglob("*") if item.is_file()):
        rows.append(
            {
                "path": str(path.relative_to(root)),
                "sha256": sha256_file(path),
                "bytes": str(path.stat().st_size),
            }
        )
    return rows


def directory_digest(root: Path) -> str:
    manifest = file_manifest(root)
    return sha256_text(json.dumps(manifest, sort_keys=True))


def lock_stage(run_root: Path, stage: str, output_dir: Path, *, metadata: dict[str, Any] | None = None) -> Path:
    lock_dir = run_root / "stage_locks"
    lock_dir.mkdir(parents=True, exist_ok=True)
    lock_path = lock_dir / f"{stage}.lock.json"
    payload = {
        "stage": stage,
        "locked_at": utc_now_iso(),
        "output_dir": str(output_dir),
        "output_digest": directory_digest(output_dir),
        "files": file_manifest(output_dir),
        "metadata": metadata or {},
    }
    write_json(lock_path, payload)
    return lock_path


def require_lock(run_root: Path, stage: str) -> Path:
    lock_path = run_root / "stage_locks" / f"{stage}.lock.json"
    if not lock_path.exists():
        raise FileNotFoundError(f"Required locked stage is missing: {stage}")
    return lock_path


def _headers_from_rows(rows: list[dict[str, Any]]) -> list[str]:
    headers: list[str] = []
    for row in rows:
        for key in row:
            if key not in headers:
                headers.append(key)
    return headers
