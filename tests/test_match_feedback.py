"""Tests for match feedback trail (offline HTML, Sonetto manager helpers, and export_feedback CLI)."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import zipfile

import pytest

from scripts.export_feedback import (
    extract_data_from_html,
    extract_report_record,
    load_feedback_from_path,
)
from sonetto.reporting import generate_html_report


def _sample_report_args():
    ohlcv = {
        "2026-12-01": {"open": 10.0, "close": 10.5, "high": 10.6, "low": 9.9, "volume": 1000, "amount": 10000, "ma5": 10.2, "ma10": 10.1, "ma20": 10.0, "ma30": 9.9, "ma60": 9.8},
        "2026-12-02": {"open": 10.5, "close": 11.0, "high": 11.1, "low": 10.4, "volume": 1200, "amount": 12500, "ma5": 10.4, "ma10": 10.2, "ma20": 10.1, "ma30": 10.0, "ma60": 9.9},
        "2026-12-03": {"open": 11.0, "close": 10.8, "high": 11.2, "low": 10.7, "volume": 900, "amount": 9800, "ma5": 10.6, "ma10": 10.3, "ma20": 10.1, "ma30": 10.0, "ma60": 9.9},
    }
    target_info = {
        "code": "300308",
        "similarity": 100.0,
        "length": 2,
        "date_range": "2026-12-01 ~ 2026-12-02",
        "start_date": "2026-12-01",
        "highlight_start": "2026-12-01",
        "highlight_end": "2026-12-02",
        "dates": list(ohlcv.keys()),
        "ohlcv": ohlcv,
    }
    matches = [
        {
            "code": "000001",
            "name": "平安银行",
            "similarity": 94.5,
            "length": 2,
            "date_range": "2026-12-01 ~ 2026-12-02",
            "start_date": "2026-12-01",
            "highlight_start": "2026-12-01",
            "highlight_end": "2026-12-02",
            "dates": list(ohlcv.keys()),
            "ohlcv": ohlcv,
        },
        {
            "code": "600519",
            "name": "贵州茅台",
            "similarity": 91.2,
            "length": 2,
            "date_range": "2026-12-01 ~ 2026-12-02",
            "start_date": "2026-12-01",
            "highlight_start": "2026-12-01",
            "highlight_end": "2026-12-02",
            "dates": list(ohlcv.keys()),
            "ohlcv": ohlcv,
        },
        {
            "code": "300750",
            "name": "宁德时代",
            "similarity": 88.0,
            "length": 2,
            "date_range": "2026-12-01 ~ 2026-12-02",
            "start_date": "2026-12-01",
            "highlight_start": "2026-12-01",
            "highlight_end": "2026-12-02",
            "dates": list(ohlcv.keys()),
            "ohlcv": ohlcv,
        },
    ]
    return matches, target_info


def test_offline_html_embeds_meta_and_feedback_controls(tmp_path):
    matches, target_info = _sample_report_args()
    out = generate_html_report(
        matches,
        target_info,
        "300308",
        "中际旭创",
        output_dir=str(tmp_path),
        mode_label="纯价格匹配",
        frequency="W2D",
    )
    html = Path(out).read_text(encoding="utf-8")
    assert "toggleHideFuture()" in html
    assert "exportFeedbackJson()" in html
    assert "removeMatch(" in html
    assert "toggleRating(" in html
    assert "非常像" in html and "比较像" in html and "一般" in html

    data = extract_data_from_html(html)
    assert data is not None
    assert data["meta"]["target_code"] == "300308"
    assert data["meta"]["frequency"] == "W2D"
    assert data["feedback"] is None
    assert len(data["matches"]) == 3


def test_extract_report_record_merges_two_delete_reasons_and_ratings(tmp_path):
    matches, target_info = _sample_report_args()
    out = generate_html_report(matches, target_info, "300308", "中际旭创", output_dir=str(tmp_path))
    data = extract_data_from_html(Path(out).read_text(encoding="utf-8"))
    assert data is not None

    rec = extract_report_record(
        data,
        filename=Path(out).name,
        report_date="2026-12-18",
        edits={
            "deletedMatchIndices": [0, 2],
            "deleteReasons": {"0": "not_similar", "2": "collapsed"},
            "deletedAt": {"0": "2026-12-18T08:00:00Z", "2": "2026-12-20T08:00:00Z"},
            "matchRatings": {"1": "very_similar"},
            "matchNotes": {"1": "最后两根博弈很像"},
            "matchClassifications": {"1": "beat"},
            "blindModeUsed": True,
        },
        with_ohlcv=True,
    )
    assert rec["blind_mode_used"] is True
    assert rec["summary"] == {
        "total": 3,
        "kept": 1,
        "deleted_not_similar": 1,
        "deleted_collapsed": 1,
        "rated": 1,
    }
    by_code = {c["code"]: c for c in rec["candidates"]}
    assert by_code["000001"]["status"] == "deleted"
    assert by_code["000001"]["delete_reason"] == "not_similar"
    assert by_code["300750"]["status"] == "deleted"
    assert by_code["300750"]["delete_reason"] == "collapsed"
    assert by_code["600519"]["status"] == "kept"
    assert by_code["600519"]["rating"] == "very_similar"
    assert by_code["600519"]["note"] == "最后两根博弈很像"
    assert by_code["600519"]["expectation"] == "beat"
    # Highlight end is 2026-12-02, so future bar 2026-12-03 must not leak into ohlcv slice
    assert "2026-12-03" not in by_code["600519"]["ohlcv"]
    assert "2026-12-02" in by_code["600519"]["ohlcv"]


def test_rpkg_export_preserves_draft_deletions(tmp_path):
    matches, target_info = _sample_report_args()
    html_path = Path(
        generate_html_report(matches, target_info, "300308", "中际旭创", output_dir=str(tmp_path))
    )
    rpkg = tmp_path / "sample.rpkg"
    manifest = {
        "version": 1,
        "reports": [
            {
                "id": "rep1",
                "filename": "20261218_300308_中际旭创_周线.html",
                "date": "2026-12-18",
                "code": "300308",
                "name": "中际旭创",
                "edits": {
                    "deletedMatchIndices": [0],
                    "deleteReasons": {"0": "not_similar"},
                    "deletedAt": {"0": "2026-12-22T08:00:00Z"},
                    "matchRatings": {"1": "similar"},
                },
            }
        ],
    }
    with zipfile.ZipFile(rpkg, "w") as zf:
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
        zf.writestr("reports/rep1.html", html_path.read_text(encoding="utf-8"))

    recs = load_feedback_from_path(rpkg, date_filter="2026-12-18", only_with_feedback=True)
    assert len(recs) == 1
    by_code = {c["code"]: c for c in recs[0]["candidates"]}
    assert by_code["000001"]["status"] == "deleted"
    assert by_code["000001"]["timing_hint"] == "delayed_delete_check"
    assert by_code["600519"]["rating"] == "similar"


def test_sonetto_build_modified_data_preserves_deleted_trail_across_saves():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")

    html = Path("report-manager/renderer/index.html").read_text(encoding="utf-8")
    # Extract the inline feedback helper block and verify multi-round overwrite retention in Node.js
    start = html.index("const RATING_LABELS =")
    end = html.index("function buildIndexRemap(")
    snippet = html[start:end]

    script = f"""
{snippet}
const orig = {{
  target: {{ code: '300308' }},
  meta: {{ target_code: '300308', frequency: 'W2D' }},
  matches: [
    {{ code: 'A', name: '甲', length: 10, similarity: 95, highlight_start: '2025-01-01', highlight_end: '2025-01-15' }},
    {{ code: 'B', name: '乙', length: 10, similarity: 92, highlight_start: '2025-02-01', highlight_end: '2025-02-15' }},
    {{ code: 'C', name: '丙', length: 10, similarity: 90, highlight_start: '2025-03-01', highlight_end: '2025-03-15' }}
  ]
}};
// Round 1: delete index 0 as not_similar (with timestamp), rate index 1 with timestamp
const r1 = buildModifiedData(orig, new Set([0]), {{
  deleteReasons: {{ 0: 'not_similar' }},
  deletedAt: {{ 0: '2026-12-18T07:00:00Z' }},
  ratings: {{ 1: 'very_similar' }},
  ratedAt: {{ 1: '2026-12-18T07:01:00Z' }},
  notes: {{ 1: '像极了' }},
  notedAt: {{ 1: '2026-12-18T07:02:00Z' }},
  blindModeUsed: true
}});
// Round 2 (after index remap): remaining matches are [B, C]; delete index 1 (C) with NO timestamp (legacy draft)
const r2 = buildModifiedData(r1, new Set([1]), {{
  deleteReasons: {{ 1: 'collapsed' }},
  ratings: {{ 0: 'very_similar' }}
}});
console.log(JSON.stringify({{ r1_len: r1.matches.length, r2_len: r2.matches.length, items: r2.feedback.items }}));
"""
    res = subprocess.run([node, "-e", script], capture_output=True, text=True, check=True)
    out = json.loads(res.stdout)
    assert out["r1_len"] == 2
    assert out["r2_len"] == 1
    assert len(out["items"]) == 3
    by_code = {v["code"]: v for v in out["items"].values()}
    assert by_code["A"]["status"] == "deleted" and by_code["A"]["delete_reason"] == "not_similar"
    assert by_code["A"]["deleted_at"] == "2026-12-18T07:00:00Z"
    assert by_code["C"]["status"] == "deleted" and by_code["C"]["delete_reason"] == "collapsed"
    assert by_code["C"]["deleted_at"] is None  # legacy missing timestamp must stay null, never fabricated
    assert by_code["B"]["status"] == "kept" and by_code["B"]["rating"] == "very_similar"
    assert by_code["B"]["rated_at"] == "2026-12-18T07:01:00Z"
    assert by_code["B"]["note"] == "像极了"
    assert by_code["B"]["noted_at"] == "2026-12-18T07:02:00Z"
