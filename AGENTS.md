# Project Agent Guide

Local market-pattern research tool. Preserve data truth and historical comparability over convenience.

## Docs (read on demand)
- `docs/运行护栏.md`: data-pipeline hard constraints & production hazards.
- `docs/数据口径.md`: volume, amount, schema, and source-normalization contracts.
- `docs/数据待办.md`: unresolved data defects.
- `docs/打包发布指南.md`: client and Sonetto packaging.

When docs conflict with code, verify live code/tests and update the stale doc in the same commit.

## Workflow & safety
- Work in an isolated branch/worktree. **Do not run data update scripts from a worktree** (ignored DBs and `.env` are not shared).
- Bootstrap: `powershell -ExecutionPolicy Bypass -File scripts\dev\bootstrap.ps1`
- Test (ruff + hygiene + pytest): `powershell -ExecutionPolicy Bypass -File scripts\dev\test.ps1`
- Never clean, track, or follow directory links into `data/`, `reports/`, `runtime/`, `dist/`, or `.env` (including descendants).
- One-time repair scripts must state incident/default/owner/removal condition and be deleted once verified (Git history is the archive).
- `scripts/dev/check_repo_hygiene.py` blocks generated dirs/files, tracked-ignored files, extra root `.py` files, and tracked files >5 MiB.

## External consumer & compatibility contracts
- **Root Python allowlist**: only `launcher.py`, `config.py`, `etf_data_api.py`, `trade_cal.py`. Keep `a/` and `us/` entrypoints at existing paths.
- **`etf_cc` / `mark_cc`**: both import root `etf_data_api.py`; `etf_cc` also imports root `config`, `trade_cal`, and `us.update._download_via_akshare` / `_merge_to_slices`. Do not break without coordinating those repos.
- **`jianwang`**: consumes `POST /api/mirror` on port `5000`. Preserve HTTP routes, payloads, ports `5000`/`5001`/`5002`, and report filenames (new reports go to `reports/a/` & `reports/us/`; legacy `a/报告` & `us/报告` reads remain supported).
- **Paths & overrides**: use `config.WEB_DIR`, `QUANT_DATA`/`TDX_DATA_DIR`, `LOG_DIR`/`UPLOAD_DIR`/`STATE_DIR`, `A_REPORT_DIR`/`US_REPORT_DIR`, and `report_directories()`/`find_report_path()` instead of deriving from `ROOT`/CWD. Respect `SONETTO_DATA_DIR`, `SONETTO_RUNTIME_DIR`, and `SONETTO_REPORTS_DIR`.
- **Report re-exports**: keep report callable re-exports in `sonetto.engine` for `a/semi_daily_match.py` and existing tests.
- **Packaging**: register new runtime modules explicitly in `scripts/dev/build_client.py` allowlists. Customer packages place web assets at package-root `templates/`/`static/` and data archives under `data/quant_data`, `data/tdx_db`, `data/a`, `data/us`.
