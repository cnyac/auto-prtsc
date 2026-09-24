# Project Agent Guide

## Purpose

This repository is a local market-pattern research tool. Preserve data truth and historical-result comparability before optimizing convenience or code volume.

## Sources of truth

- `AGENTS.md`: repository workflow, ownership, and hygiene rules.
- `CLAUDE.md`: operational data-pipeline constraints and known production hazards.
- `docs/数据口径.md`: volume, amount, schema, and source-normalization contracts.
- `docs/数据待办.md`: unresolved data defects and completed repair history.
- `docs/打包发布指南.md`: client and Sonetto packaging procedure.

When two documents conflict, verify the live code and tests, then update or retire the stale document in the same commit.

## Safe development workflow

1. Do code work in an isolated branch or worktree. Do not run market-data update scripts from a worktree because ignored databases and credentials are not shared.
2. Bootstrap with `powershell -ExecutionPolicy Bypass -File scripts\dev\bootstrap.ps1`.
3. Test with `powershell -ExecutionPolicy Bypass -File scripts\dev\test.ps1`.
4. Keep `quant_data/`, `tdx_db/`, reports, `.env`, and `.update_state/` out of cleanup and source-control operations.
5. Client packaging uses explicit allowlists in `build_client.py`. Register every new runtime module there deliberately.

## Repository hygiene

- Generated caches, logs, reports, build directories, and market data never belong in Git.
- `scripts/dev/check_repo_hygiene.py` blocks generated artifacts, tracked-and-ignored files, and new tracked files over 5 MiB.
- One-time repair scripts must state their incident, safe default, owner, and removal condition. Delete them after the repair is verified; Git history is the archive.
- Compatibility code must name the legacy version or consumer and its removal condition.
- Prefer one supported command for each workflow. Retire superseded wrappers instead of documenting multiple near-equivalent entrypoints.
- Reusable data-source and storage logic belongs in shared adapters; do not copy unit conversion, manifest writes, or atomic-write implementations into new pipelines.
