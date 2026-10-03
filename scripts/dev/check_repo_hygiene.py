"""Fail when generated artifacts or large accidental blobs enter Git."""

import os
import pathlib
import subprocess
import sys


ROOT = pathlib.Path(__file__).resolve().parents[2]
MAX_TRACKED_BYTES = 5 * 1024 * 1024
FORBIDDEN_DIRS = {"__pycache__", ".pytest_cache", ".ruff_cache", ".venv", "dist", "node_modules", "etf_cache", "data", "runtime"}
FORBIDDEN_SUFFIXES = {".log", ".parquet", ".pyc", ".pyo"}
ROOT_PYTHON_FILES = {"launcher.py", "build_client.py", "config.py", "etf_data_api.py", "trade_cal.py"}


def _git(*args):
    return subprocess.check_output(
        ["git", "-c", f"core.excludesfile={os.devnull}", *args],
        cwd=ROOT,
        text=True,
        encoding="utf-8",
        errors="replace",
    ).splitlines()


def main():
    failures = []
    tracked = _git("-c", "core.quotepath=false", "ls-files")

    for rel in tracked:
        path = pathlib.PurePosixPath(rel)
        if FORBIDDEN_DIRS.intersection(path.parts):
            failures.append(f"generated directory is tracked: {rel}")
        if path.suffix.lower() in FORBIDDEN_SUFFIXES:
            failures.append(f"generated file is tracked: {rel}")
        full = ROOT / pathlib.Path(*path.parts)
        if len(path.parts) == 1 and path.suffix == ".py" and full.is_file() and rel not in ROOT_PYTHON_FILES:
            failures.append(f"shared implementation belongs in sonetto/, not the root: {rel}")
        if full.is_file() and full.stat().st_size > MAX_TRACKED_BYTES:
            failures.append(f"tracked file exceeds 5 MiB: {rel} ({full.stat().st_size} bytes)")

    for rel in _git("ls-files", "-ci", "--exclude-standard"):
        failures.append(f"tracked file is also ignored: {rel}")

    if failures:
        print("Repository hygiene check failed:", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1

    print(f"Repository hygiene OK: {len(tracked)} tracked files")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
