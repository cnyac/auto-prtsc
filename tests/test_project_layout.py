"""Entry and package contracts: probe isolated copies, never update the live database."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.dev import build_client  # noqa: E402


@pytest.fixture
def tmp_path():
    # Fresh directories also work when an older pytest-of-user folder has different ACLs.
    with tempfile.TemporaryDirectory(prefix="sonetto-layout-") as folder:
        yield Path(folder)


def _probe(root, data, code):
    env = os.environ.copy()
    env.update(SONETTO_INSTALL_DIR=str(root), SONETTO_DATA_DIR=str(data),
               SONETTO_RUNTIME_DIR=str(data / "runtime"),
               SONETTO_REPORTS_DIR=str(data / "reports"),
               SONETTO_READONLY="1", SONETTO_TDX_ONLY="1", SONETTO_NO_BROWSER="1",
               PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
    result = subprocess.run(
        [sys.executable, "-I", "-B", "-X", "utf8", "-c",
         "import sys; sys.path.insert(0, sys.argv[1]); " + code, str(root)],
        cwd=data, env=env, capture_output=True, text=True, encoding="utf-8", timeout=40,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_client_staging_starts_without_the_development_checkout(tmp_path, monkeypatch):
    staged = tmp_path / "客户软件"
    staged.mkdir()
    data = tmp_path / "客户数据"
    data.mkdir()
    monkeypatch.setattr(build_client, "CLIENT_DIR", str(staged))
    build_client._copy_code()
    _probe(staged, data, """
import importlib
import socket
from pathlib import Path
socket.socket.connect = lambda *args: (_ for _ in ()).throw(AssertionError('network is forbidden'))
import launcher
from a.app import app as a_app
from us.app import app as us_app
from sonetto import launcher as implementation
assert launcher.app is implementation.app
for app in (launcher.app, a_app, us_app):
    client = app.test_client()
    assert client.get('/').status_code == 200
    assert client.get('/static/lib/fonts.css').status_code == 200
    assert client.get('/api/status').status_code == 200
assert a_app.test_client().post('/api/mirror', json={}).status_code == 400
for module in ['sonetto.reporting', 'sonetto.update_state', 'sonetto.tdx_fetchers',
               'sonetto.target_gap_fill', 'a.update', 'a.build', 'us.update', 'us.build',
               'scripts.tdx.tdx_build', 'scripts.tdx.tdx_update',
               'scripts.datasource.longbridge_oauth_setup', 'scripts.datasource.longbridge_oauth_register']:
    loaded = importlib.import_module(module)
    assert Path(loaded.__file__).is_relative_to(Path(sys.argv[1]))
assert Path(implementation.APPS['A']['script']).is_file()
assert Path(implementation.APPS['US']['script']).is_file()
assert Path(implementation.TDX_UPDATE_SCRIPT).is_file()
"""
    )
    assert not (staged / ".env").exists()
    assert not (staged / "tests").exists()


def test_external_python_consumers_keep_their_imports_and_data_contract(tmp_path):
    import pandas as pd

    a_slices = tmp_path / "quant_data" / "etf_slices"
    us_slices = tmp_path / "quant_data" / "us" / "slices"
    a_slices.mkdir(parents=True)
    us_slices.mkdir(parents=True)
    row = {"date": [pd.Timestamp("2020-01-02")], "open": [10.0], "close": [10.5],
           "high": [11.0], "low": [9.0], "volume": [12300.0], "amount": [129150.0]}
    df = pd.DataFrame(row)
    df.rename(columns={"date": "日期", "open": "开盘", "close": "收盘", "high": "最高",
                       "low": "最低", "volume": "成交量", "amount": "成交额"}).to_parquet(a_slices / "SH510050.parquet")
    df.to_parquet(us_slices / "AAPL.parquet")
    us_names = tmp_path / "us" / "US_Daily_Close_Wide_Names.json"
    us_names.parent.mkdir()
    us_names.write_text('{"AAPL":"Apple"}', encoding="utf-8")
    pool = tmp_path / "pool.yaml"
    pool.write_text('etfs:\n  - code: SH510050\n    name: 测试ETF\n', encoding="utf-8")
    _probe(ROOT, tmp_path, """
import inspect
import json
from unittest.mock import patch
import etf_data_api as api
import config
import trade_cal
from us.update import _download_via_akshare, _merge_to_slices
expected = {'get_a_etf_ohlcv': '(codes, start_date, end_date)', 'get_a_etf_realtime': '(codes)',
            'run_a_etf_daily_update': '(pool_path=None, full_backfill=False)',
            'get_us_ohlcv': '(codes, start_date, end_date)', 'run_us_single_update': '(code)',
            'get_a_etf_pool_names': '(pool_path=None)', 'get_us_names': '()'}
assert {name: str(inspect.signature(getattr(api, name))) for name in expected} == expected
a = api.get_a_etf_ohlcv(['SH510050'], '2020-01-01', '2020-01-03')
u = api.get_us_ohlcv(['AAPL'], '2020-01-01', '2020-01-03')
assert list(a.columns) == list(u.columns) == ['date', 'code', 'open', 'close', 'high', 'low', 'volume', 'amount']
assert a.iloc[0]['volume'] == 12300 and a.iloc[0]['amount'] == 129150
assert u.iloc[0]['close'] == 10.5
assert api.get_us_names() == {'AAPL': 'Apple'}
assert api.get_a_etf_pool_names('pool.yaml') == {'SH510050': '测试ETF'}
with patch('a.etf_update.update_pool', return_value={'ok': 1}) as update:
    assert api.run_a_etf_daily_update('pool.yaml', True) == {'ok': 1}
    update.assert_called_once_with(pool_path='pool.yaml', full_backfill=True)
with patch('us.update.update_single_stock_us', return_value=True) as update:
    assert api.run_us_single_update('AAPL') is True
    update.assert_called_once_with('AAPL')
"""
    )


def test_cleanup_does_not_descend_into_data_reports_or_linked_directories(tmp_path):
    import shutil

    repo = tmp_path / "repo"
    script = repo / "scripts" / "dev" / "clean_workspace.ps1"
    script.parent.mkdir(parents=True)
    shutil.copy2(ROOT / "scripts" / "dev" / "clean_workspace.ps1", script)
    protected = ["quant_data", "tdx_db", ".update_state", "semi_daily_data", "etf_weight_reports", "a/报告", "us/报告",
                 "data/quant_data", "data/tdx_db", "runtime/.update_state", "runtime/semi_daily_data", "runtime/etf_weight_reports",
                 "reports/a", "reports/us"]
    for directory in protected:
        folder = repo / directory / "__pycache__"
        folder.mkdir(parents=True)
        (folder / "keep.log").write_text("keep", encoding="utf-8")
    cache = repo / "sonetto" / "__pycache__"
    cache.mkdir(parents=True)
    (cache / "generated.pyc").write_bytes(b"cache")
    outside = tmp_path / "outside" / "__pycache__"
    outside.mkdir(parents=True)
    (outside / "keep.log").write_text("keep", encoding="utf-8")
    link_script = tmp_path / "make-junction.ps1"
    link_script.write_text('param([string]$Link, [string]$Target)\n'
                           'New-Item -ItemType Junction -Path $Link -Target $Target | Out-Null\n', encoding="utf-8")
    junction = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(link_script),
         str(repo / "linked"), str(outside.parent)], capture_output=True, timeout=30,
    )
    assert junction.returncode == 0, junction.stderr.decode(errors="replace")
    result = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script),
                             "-IncludeLogs", "-Apply"], capture_output=True, timeout=30)
    assert result.returncode == 0, result.stderr.decode(errors="replace")
    assert not cache.exists()
    assert all((repo / directory / "__pycache__" / "keep.log").exists() for directory in protected)
    assert (outside / "keep.log").exists()
