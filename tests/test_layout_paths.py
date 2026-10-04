"""Data/runtime/web path contracts for development, old client packages and overrides."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def layout_root():
    with tempfile.TemporaryDirectory(prefix="sonetto-paths-") as folder:
        yield Path(folder)


def _config(root, variables=None):
    shutil.copy2(ROOT / "config.py", root / "config.py")
    env = {key: value for key, value in os.environ.items() if not key.startswith("SONETTO_")}
    env.update(TUSHARE_TOKEN="test", FMP_API_KEY="test")
    env.update(variables or {})
    code = "import config,json; print(json.dumps({k:getattr(config,k) for k in " + repr(
        ["ROOT", "DATA_DIR", "QUANT_DATA", "TDX_DATA_DIR", "A_DATA_DIR", "US_DATA_DIR", "WEB_DIR",
         "RUNTIME_DIR", "LOG_DIR", "UPLOAD_DIR", "STATE_DIR"]
    ) + "}))"
    result = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c",
                             "import sys; sys.path.insert(0, sys.argv[1]); " + code, str(root)],
                            cwd=root, env=env, text=True, encoding="utf-8", capture_output=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr
    return {key: Path(value) for key, value in json.loads(result.stdout.strip().splitlines()[-1]).items()}


def test_old_development_layout_remains_readable(layout_root):
    for rel in ["quant_data", "tdx_db", "templates", "static", "a", "us", "logs", "semi_daily_data", ".update_state"]:
        (layout_root / rel).mkdir()
    cfg = _config(layout_root)
    assert cfg["DATA_DIR"] == cfg["WEB_DIR"] == layout_root
    assert cfg["QUANT_DATA"] == layout_root / "quant_data"
    assert cfg["TDX_DATA_DIR"] == layout_root / "tdx_db"
    assert cfg["STATE_DIR"] == layout_root / ".update_state"
    assert cfg["LOG_DIR"] == layout_root / "logs"
    assert cfg["UPLOAD_DIR"] == layout_root / "semi_daily_data"


def test_empty_container_folders_do_not_hide_legacy_data_or_assets(layout_root):
    for rel in ["data", "web", "quant_data", "tdx_db", "templates", "static"]:
        (layout_root / rel).mkdir()
    cfg = _config(layout_root)
    assert cfg["DATA_DIR"] == cfg["WEB_DIR"] == layout_root
    assert cfg["QUANT_DATA"] == layout_root / "quant_data"


def test_consolidated_development_layout_preserves_market_files(layout_root):
    for rel in ["data/quant_data", "data/tdx_db", "runtime/logs", "runtime/.update_state",
                "runtime/semi_daily_data", "web/templates", "web/static", "a", "us"]:
        (layout_root / rel).mkdir(parents=True)
    cfg = _config(layout_root)
    assert cfg["DATA_DIR"] == layout_root / "data"
    assert cfg["A_DATA_DIR"] == layout_root / "a"
    assert cfg["US_DATA_DIR"] == layout_root / "us"
    assert cfg["WEB_DIR"] == layout_root / "web"
    assert cfg["STATE_DIR"] == layout_root / "runtime/.update_state"
    assert cfg["LOG_DIR"] == layout_root / "runtime/logs"
    assert cfg["UPLOAD_DIR"] == layout_root / "runtime/semi_daily_data"


def test_old_client_package_preserves_its_data_and_checkpoint(layout_root):
    for rel in ["data/a", "data/us", "data/.update_state", "templates", "static", "logs", "semi_daily_data"]:
        (layout_root / rel).mkdir(parents=True)
    checkpoint = layout_root / "data/.update_state/job.json"
    checkpoint.write_text('{"done":["000001"]}', encoding="utf-8")
    cfg = _config(layout_root, {"SONETTO_INSTALL_DIR": str(layout_root), "SONETTO_DATA_DIR": str(layout_root / "data")})
    assert cfg["A_DATA_DIR"] == layout_root / "data/a"
    assert cfg["US_DATA_DIR"] == layout_root / "data/us"
    assert cfg["WEB_DIR"] == layout_root
    assert cfg["STATE_DIR"] == checkpoint.parent
    assert cfg["LOG_DIR"] == layout_root / "logs"
    assert checkpoint.read_text(encoding="utf-8") == '{"done":["000001"]}'


def test_explicit_roots_win_over_existing_local_folders(layout_root):
    (layout_root / "runtime/.update_state").mkdir(parents=True)
    (layout_root / "logs").mkdir()
    data, runtime = layout_root / "other-data", layout_root / "other-runtime"
    cfg = _config(layout_root, {"SONETTO_DATA_DIR": str(data), "SONETTO_RUNTIME_DIR": str(runtime)})
    assert cfg["QUANT_DATA"] == data / "quant_data"
    assert cfg["TDX_DATA_DIR"] == data / "tdx_db"
    assert cfg["A_DATA_DIR"] == data / "a"
    assert cfg["STATE_DIR"] == runtime / ".update_state"
    assert cfg["LOG_DIR"] == runtime / "logs"


def test_data_package_keeps_the_existing_customer_layout(layout_root, monkeypatch):
    from scripts.dev import build_client

    source = layout_root / "source"
    fixtures = {
        "data/tdx_db/a/close.parquet": b"tdx-wide",
        "data/tdx_db/quant_data/slices/000001.parquet": b"tdx-slice",
        "data/quant_data/us/slices/AAPL.parquet": b"us-slice",
        "data/quant_data/slice_manifest.json": b"{}",
        "a/stock_pool_filtered.json": b'{"stocks":[]}',
        "us/US_Daily_Close_Wide.parquet": b"us-wide",
        "us/etf_cache/SPY.json": b"{}",
    }
    for rel, content in fixtures.items():
        file = source / rel
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(content)
    for key, relative in [("TDX_DATA_DIR", "data/tdx_db"), ("QUANT_DATA", "data/quant_data"),
                          ("A_DATA_DIR", "a"), ("US_DATA_DIR", "us")]:
        monkeypatch.setattr(build_client._cfg, key, str(source / relative))
    staging = layout_root / "staging"
    monkeypatch.setattr(build_client, "DATA_STAGING", str(staging))
    monkeypatch.setattr(build_client, "DATA_DIR_IN_STAGING", str(staging / "data"))
    archived = []
    monkeypatch.setattr(build_client, "_archive_data", lambda today: archived.append(today))
    build_client.build_data()
    assert (staging / "data/tdx_db/a/close.parquet").read_bytes() == b"tdx-wide"
    assert (staging / "data/tdx_db/quant_data/slices/000001.parquet").read_bytes() == b"tdx-slice"
    assert (staging / "data/quant_data/us/slices/AAPL.parquet").read_bytes() == b"us-slice"
    assert (staging / "data/a/stock_pool_filtered.json").read_bytes() == b'{"stocks":[]}'
    assert (staging / "data/us/US_Daily_Close_Wide.parquet").read_bytes() == b"us-wide"
    assert (staging / "data/us/etf_cache/SPY.json").is_file()
    assert (staging / "data/data_ready.tag").is_file() and len(archived) == 1
    assert not (staging / ".env").exists()
