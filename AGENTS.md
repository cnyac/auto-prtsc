# Project Agent Guide

## Purpose

This repository is a local market-pattern research tool. Preserve data truth and historical-result comparability before optimizing convenience or code volume.

## Sources of truth

- `AGENTS.md`: repository workflow, ownership, and hygiene rules.
- `docs/运行护栏.md`: operational data-pipeline constraints and known production hazards (`CLAUDE.md` is the automatic-discovery pointer).
- `docs/数据口径.md`: volume, amount, schema, and source-normalization contracts.
- `docs/数据待办.md`: unresolved data defects and completed repair history.
- `docs/打包发布指南.md`: client and Sonetto packaging procedure.

When two documents conflict, verify the live code and tests, then update or retire the stale document in the same commit.

## Safe development workflow

1. Do code work in an isolated branch or worktree. Do not run market-data update scripts from a worktree because ignored databases and credentials are not shared.
2. Bootstrap with `powershell -ExecutionPolicy Bypass -File scripts\dev\bootstrap.ps1`.
3. Test with `powershell -ExecutionPolicy Bypass -File scripts\dev\test.ps1`.
4. Keep `data/`, runtime uploads/checkpoints/history, reports, and `.env` out of cleanup and source-control operations. Only migrate these files when the user explicitly authorizes a layout change and verify hashes before/after.
5. Client packaging uses explicit allowlists in `scripts/dev/build_client.py`. Register every new runtime module there deliberately.

## Repository hygiene

- Generated caches, logs, reports, build directories, and market data never belong in Git.
- `scripts/dev/check_repo_hygiene.py` blocks generated artifacts, tracked-and-ignored files, and new tracked files over 5 MiB.
- One-time repair scripts must state their incident, safe default, owner, and removal condition. Delete them after the repair is verified; Git history is the archive.
- Compatibility code must name the legacy version or consumer and its removal condition.
- Prefer one supported command for each workflow. Retire superseded wrappers instead of documenting multiple near-equivalent entrypoints.
- Reusable data-source and storage logic belongs in shared adapters; do not copy unit conversion, manifest writes, or atomic-write implementations into new pipelines.

## Code ownership and compatibility

- Root Python files are limited to `launcher.py`, `config.py`, `etf_data_api.py`, and `trade_cal.py` for existing CLI/external consumers. Packaging belongs to `scripts/dev/build_client.py`; dependency lists to `scripts/dev/requirements/`; the environment example to `scripts/dev/env.example`.
- Keep `a/` and `us/` market entrypoints and pipelines at their existing paths. Templates/assets belong in `web/templates/` / `web/static/`; operational scripts keep their existing `scripts/` categories.
- `launcher.py` is the stable command entrypoint; its implementation lives in `sonetto/launcher.py`. Report generation belongs to `sonetto/reporting.py`; matching belongs to `sonetto/engine.py`.
- `etf_cc` and `mark_cc` import root `etf_data_api.py`. `etf_cc` also imports root `config`, `trade_cal`, and `us.update._download_via_akshare` / `_merge_to_slices`. These existing consumers must continue to work without edits to their repositories.
- `jianwang` consumes `POST /api/mirror` on port 5000. Preserve HTTP routes, payloads, ports 5000/5001/5002 and report filenames. New reports go to `reports/a/` / `reports/us/`; legacy a/报告 and us/报告 reads remain supported.
- Use `config.WEB_DIR` for frontend resources, `QUANT_DATA` / `TDX_DATA_DIR` for databases, and `LOG_DIR` / `UPLOAD_DIR` / `STATE_DIR` for runtime paths. Do not reconstruct these from `ROOT` or the current working directory.
- Consolidated development layout: `data/quant_data/`, `data/tdx_db/`, `runtime/logs/`, `runtime/semi_daily_data/`, `runtime/.update_state/`, `runtime/etf_weight_reports/`. Market wide tables/pools/names remain in root a/us; shareable report files are centralized in reports/a and reports/us.
- Use `config.A_REPORT_DIR` / `US_REPORT_DIR` and `report_directories()` / `find_report_path()` for report writes/reads. `SONETTO_REPORTS_DIR` explicitly overrides and isolates the report root. Historical report directories were moved with SHA-256 verification; local legacy junctions serve pre-2026-10-04 installed report managers until those consumers upgrade.
- Keep reports/ and all legacy report aliases out of Git and cleanup. The manager accepts either the project root or reports root and still scans old layouts without duplicate ingestion.
- `SONETTO_DATA_DIR` remains an explicit customer/custom data root containing quant_data/tdx_db/a/us. `SONETTO_RUNTIME_DIR` explicitly overrides runtime storage and disables legacy runtime fallback. Without overrides, config also reads pre-2026-10-04 layouts until those installations migrate.
- Customer software still copies web assets into package-root templates/static; customer data archives keep data/quant_data, data/tdx_db, data/a and data/us. Do not change this distribution contract when changing source layout.
- Keep production databases, reports, uploads, `.env`, and checkpoints out of cleanup, including their descendants. Never follow directory links during cleanup.
- Compatibility re-exports of report callables in `sonetto.engine` support `a/semi_daily_match.py` and the existing tests. Remove only after those consumers migrate together.
