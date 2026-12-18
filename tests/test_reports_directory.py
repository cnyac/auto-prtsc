"""Central reports must remain visible to HTTP and both report-manager layouts."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

import pytest

import config
from sonetto import launcher
from sonetto.reporting import generate_html_report

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def reports_root(monkeypatch):
    with tempfile.TemporaryDirectory(prefix="sonetto-reports-") as folder:
        root = Path(folder)
        monkeypatch.setattr(config, "ROOT", str(root))
        monkeypatch.setattr(config, "REPORTS_DIR", str(root / "reports"))
        monkeypatch.setattr(config, "A_REPORT_DIR", str(root / "reports/a"))
        monkeypatch.setattr(config, "US_REPORT_DIR", str(root / "reports/us"))
        monkeypatch.delenv("SONETTO_REPORTS_DIR", raising=False)
        yield root


def test_report_generation_and_all_existing_http_links_use_central_folders(reports_root):
    client = launcher.app.test_client()
    for market, code in [("A", "000001"), ("US", "AAPL")]:
        directory = reports_root / "reports" / market.lower()
        path = Path(generate_html_report([], {"code": code, "ohlcv": {}}, code, "测试", output_dir=str(directory)))
        expected = path.read_bytes()
        assert path.parent == directory
        for url in [f"/reports/{market.lower()}/{path.name}", f"/api/proxy/report/{market}/{path.name}"]:
            response = client.get(url)
            assert response.status_code == 200 and response.data == expected
        listing = client.get(f"/api/proxy/report/{market}/list").get_json()
        assert [entry["file_name"] for entry in listing] == [path.name]


def test_legacy_reports_still_open_and_new_copy_wins_without_duplicate_listing(reports_root):
    old = reports_root / "a" / "报告"
    new = reports_root / "reports" / "a"
    old.mkdir(parents=True)
    new.mkdir(parents=True)
    (old / "same.html").write_text("old", encoding="utf-8")
    (new / "same.html").write_text("new", encoding="utf-8")
    (old / "legacy.html").write_text("legacy", encoding="utf-8")
    client = launcher.app.test_client()
    assert client.get("/reports/a/same.html").data == b"new"
    assert client.get("/reports/a/legacy.html").data == b"legacy"
    listing = client.get("/api/proxy/report/A/list").get_json()
    assert sorted(entry["file_name"] for entry in listing) == ["legacy.html", "same.html"]
    assert config.find_report_path("A", "../../.env") is None
    assert client.get("/reports/a/missing.html").status_code == 404


def test_explicit_report_root_does_not_read_legacy_files(reports_root, monkeypatch):
    old = reports_root / "a" / "报告"
    old.mkdir(parents=True)
    (old / "legacy.html").write_text("legacy", encoding="utf-8")
    monkeypatch.setenv("SONETTO_REPORTS_DIR", config.REPORTS_DIR)
    assert config.find_report_path("A", "legacy.html") is None


def test_report_manager_ingests_project_report_root_and_legacy_without_duplicates(reports_root):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is required for the independent Electron report-manager contract")
    script = r"""
const fs = require('fs'), path = require('path'), vm = require('vm'), assert = require('assert');
const root = process.argv[1], project = process.argv[2], user = path.join(root, 'manager');
fs.mkdirSync(user, {recursive:true});
const electron = {app:{requestSingleInstanceLock:()=>true, on:()=>{}, quit:()=>{},
  whenReady:()=>({then:()=>{}}), getPath:()=>user}, ipcMain:{handle:()=>{}},
  BrowserWindow:{getAllWindows:()=>[]}, dialog:{}, Menu:{}, shell:{}};
const sandbox = {require:name=>name==='electron'?electron:require(name), __dirname:path.join(project,'report-manager'),
  process, console, setTimeout, clearTimeout, Buffer};
vm.createContext(sandbox);
const source=fs.readFileSync(path.join(project,'report-manager','main.js'),'utf8');
vm.runInContext('(function(){'+source+'\nObject.assign(globalThis,{setReportSourceDir,autoIngestEngineReports,reportSourceDirectories});})()',sandbox);
for(const rel of ['reports/a','reports/us','a/报告']) fs.mkdirSync(path.join(root,rel),{recursive:true});
const files = ['20261004_000001_测试.html','20261004_AAPL_Apple.html','20261003_000002_旧报告.html'];
fs.writeFileSync(path.join(root,'reports/a',files[0]),'A');
fs.writeFileSync(path.join(root,'reports/us',files[1]),'US');
fs.writeFileSync(path.join(root,'a/报告',files[2]),'legacy');
fs.writeFileSync(path.join(root,'a/报告',files[0]),'duplicate');
sandbox.setReportSourceDir(root);
(async()=>{
  assert.equal(await sandbox.autoIngestEngineReports(),3);
  assert.equal(await sandbox.autoIngestEngineReports(),0);
  const catalog=JSON.parse(fs.readFileSync(path.join(user,'report_catalog.json'),'utf8'));
  assert.equal(Object.keys(catalog.reports).length,3);
  assert(Object.values(catalog.reports).every(r=>fs.existsSync(r.managedPath)));
  sandbox.setReportSourceDir(path.join(root,'reports'));
  assert.equal(await sandbox.autoIngestEngineReports(),0);
  const directories=sandbox.reportSourceDirectories(path.join(root,'reports'));
  assert(directories.some(dir=>dir===path.join(root,'reports','a')));
  assert(directories.some(dir=>dir===path.join(root,'reports','us')));
})().catch(error=>{console.error(error);process.exitCode=1;});
"""
    result = subprocess.run([node, "-e", script, str(reports_root), str(ROOT)], capture_output=True,
                            text=True, encoding="utf-8", timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr


def test_report_copy_and_reveal_endpoints(tmp_path):
    from unittest.mock import patch
    from sonetto import launcher

    report_file = tmp_path / "20261218_UCO_WTI原油.html"
    report_file.write_text("<html>ok</html>", encoding="utf-8")
    client = launcher.app.test_client()

    # 非法市场与路径穿越均应拦截
    assert client.post("/api/report/copy", json={"market": "JP", "filename": "a.html"}).status_code == 400
    assert client.post("/api/report/copy", json={"market": "A", "filename": "../.env"}).status_code == 404
    assert client.post("/api/report/reveal", json={"market": "US", "filename": "missing.html"}).status_code == 404

    with patch.object(launcher._cfg, "find_report_path", return_value=str(report_file)), \
         patch.object(launcher, "_copy_file_to_clipboard") as mock_copy, \
         patch.object(launcher, "_reveal_file_in_folder") as mock_reveal:
        rc = client.post("/api/report/copy", json={"market": "US", "filename": report_file.name})
        assert rc.status_code == 200 and rc.get_json()["status"] == "ok"
        mock_copy.assert_called_once_with(str(report_file))

        rr = client.post("/api/report/reveal", json={"market": "US", "filename": report_file.name})
        assert rr.status_code == 200 and rr.get_json()["status"] == "ok"
        mock_reveal.assert_called_once_with(str(report_file))
