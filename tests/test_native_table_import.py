"""原表导入的行为契约：无需身份/周期、量能自动选列、缺失不造数。"""
import io
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from sonetto.engine import vectorized_matching
from sonetto.table_import import read_table


def table(tmp_path, extra="总手\t金额", values=None, dates=None):
    values = values or ["100\t--", "--\t200", "300\t400", "400\t500"]
    dates = dates or [f"2024-01-0{i + 1},一" for i in range(len(values))]
    rows = ["时间\t开盘\t最高\t最低\t收盘\t" + extra]
    for i, (date, value) in enumerate(zip(dates, values)):
        rows.append(f"{date}\t{10+i}\t{12+i}\t{9+i}\t{11+i}\t{value}")
    path = tmp_path / "Table.xlsx"
    path.write_bytes(("\n".join(rows) + "\n").encode("gb18030"))
    return path


def test_select_most_complete_not_first_or_per_row(tmp_path):
    path = table(tmp_path, values=["--\t100", "--\t--", "300\t400", "400\t500"])
    close, dates, bars, activity, info = read_table(path)
    assert info["activity_column"] == "金额"
    assert info["activity_valid"] == 3
    assert np.isnan(activity[1])
    assert activity[0] == 100
    assert bars[dates[0]]["volume"] is None
    assert len(close) == 4
    assert info["code"].startswith("IMPORT-")


def test_ties_prefer_volume_not_column_order(tmp_path):
    path = table(tmp_path, extra="金额\t总手", values=["100\t10", "200\t20", "300\t30", "400\t40"])
    assert read_table(path)[4]["activity_column"] == "总手"


def test_no_activity_or_all_missing_still_keeps_prices(tmp_path):
    path = table(tmp_path, extra="换手%\t成交次数", values=["0\t5"] * 4)
    _, _, _, activity, info = read_table(path)
    assert info["activity_column"] is None
    assert np.isnan(activity).all()
    path = table(tmp_path, values=["--\t-"] * 4)
    assert read_table(path)[4]["activity_valid"] == 0


def test_intraday_timestamps_survive_and_prices_are_not_silently_dropped(tmp_path):
    path = table(tmp_path, dates=[f"2024-01-02 10:{i*15:02d}:00" for i in range(4)])
    _, dates, bars, _, _ = read_table(path)
    assert len(bars) == 4
    assert dates[1].endswith("10:15:00")
    path.write_bytes(path.read_bytes().replace(b"\t10\t12\t", b"\t--\t12\t", 1))
    with pytest.raises(ValueError, match="价格"):
        read_table(path)


def test_excel_workbook_and_unit_suffixes(tmp_path):
    from openpyxl import Workbook
    path = tmp_path / "real.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["时间", "开盘", "最高", "最低", "收盘", "成交量（手）"])
    sheet.append([pd.Timestamp("2024-01-01").to_pydatetime(), 10, 12, 9, 11, "1.5万"])
    sheet.append([pd.Timestamp("2024-01-02").to_pydatetime(), 11, 13, 10, 12, "2,000"])
    workbook.save(path)
    np.testing.assert_equal(read_table(path)[3], [15000, 2000])


def test_activity_changes_ranking_and_is_scale_invariant():
    prices = np.array([[10, 12, 11, 14], [10, 12, 11, 14]], float)
    volumes = np.array([[10, 100, 20, 200], [200, 20, 100, 10]], float)
    args = dict(volume_matrix=volumes, target_volume=volumes[0], vol_weight=.3, volume_shape_only=True)
    score = vectorized_matching(prices, prices[0], **args)
    assert score[0, 0] > score[1, 0]
    scaled = vectorized_matching(prices, prices[0], **dict(args, target_volume=volumes[0]*10000))
    np.testing.assert_allclose(score, scaled, atol=1e-12)


@pytest.mark.parametrize("target", [[np.nan]*4, [np.nan, 2, np.nan, np.nan], [5]*4])
def test_unusable_activity_falls_back_to_price_without_score_bonus(target):
    prices = np.array([[10, 13, 12, 14], [12, 10, 15, 13]], float)
    plain = vectorized_matching(prices, prices[0])
    score = vectorized_matching(prices, prices[0], volume_matrix=prices, target_volume=np.array(target),
                                vol_weight=.3, volume_shape_only=True)
    np.testing.assert_allclose(score, plain, atol=1e-12)
    assert np.isfinite(score).all()


def test_partial_missing_values_remain_finite_and_unknown_positions_do_not_score():
    prices = np.array([[10, 13, 12, 14], [12, 10, 15, 13]], float)
    target = np.array([10, np.nan, 20, 200])
    volume = np.array([[10, 999, 20, 200], [20, 555, 200, np.nan]], float)
    a = vectorized_matching(prices, prices[0], volume_matrix=volume, target_volume=target,
                            vol_weight=.3, volume_shape_only=True, recency_w=np.array([.4,.6,1,2]))
    volume[:, 1] = 1e12
    b = vectorized_matching(prices, prices[0], volume_matrix=volume, target_volume=target,
                            vol_weight=.3, volume_shape_only=True, recency_w=np.array([.4,.6,1,2]))
    np.testing.assert_equal(a, b)
    assert np.isfinite(a).all()


@pytest.fixture
def market(tmp_path, monkeypatch):
    from a import semi_daily_match as sdm
    dates = pd.bdate_range("2020-01-01", periods=100)
    close = 10 + np.arange(100) % 4
    wide = pd.DataFrame({"OTHER": close}, index=dates)
    wide.to_parquet(tmp_path / "Close_Wide.parquet")
    pd.DataFrame({"OTHER": np.resize([10., 20., 30., 40.], 100)}, index=dates).to_parquet(tmp_path / "Amount_Wide.parquet")
    pd.DataFrame(dict(code="OTHER", date=dates, open=close, high=close+1, low=close-1,
                      close=close, volume=np.resize([10.,20.,30.,40.],100))).to_parquet(tmp_path / "detail.parquet")
    cfg = dict(parquet=str(tmp_path / "Close_Wide.parquet"), detail=str(tmp_path / "detail.parquet"),
               slices=str(tmp_path / "slices"), index_slices=None, names=None,
               report_dir=str(tmp_path / "reports"), volume_unit_factor=100)
    monkeypatch.setitem(sdm.MARKET_CONFIG, "A", cfg)
    return cfg


def test_actual_upload_to_report_without_code_or_period(tmp_path, monkeypatch, market):
    from sonetto import launcher
    monkeypatch.setattr(launcher, "SEMI_DAILY_DIR", str(tmp_path / "uploads"))
    path = table(tmp_path, dates=["2024-01-01 10:00", "2024-01-01 10:17", "2024-01-02 10:17", "2024-01-10 10:17"])
    client = launcher.app.test_client()
    response = client.post("/api/semi_daily/run", data={
        "file": (io.BytesIO(path.read_bytes()), "Table.xlsx"), "use_volume": "true",
        "min_len": "3", "max_len": "4", "original_bars": "true", "frequency": "17MIN",
    }, content_type="multipart/form-data")
    assert response.status_code == 200, response.json
    result = response.json
    assert result["import_info"]["activity_enabled"]
    assert result["match_count"] > 0
    assert "report_url" in result
    report = next(Path(market["report_dir"]).glob("*.html")).read_text(encoding="utf-8")
    assert "原表K线→日K" in report
    assert "总手" in report
    assert "10:17:00" in report
    payload = report.split("const DATA = ", 1)[1].split(";\n", 1)[0]
    parsed = json.loads(payload, parse_constant=lambda x: pytest.fail(f"non-finite JSON: {x}"))
    assert parsed["target"]["import_info"]["activity_column"] == "总手"
    # 同名上传的原件分别保存，不互相覆盖。
    assert len(list((tmp_path / "uploads").glob("*/Table.xlsx"))) == 1


def test_detail_volume_fallback_without_amount_wide(tmp_path, market):
    from a.semi_daily_match import run_semi_daily_match
    (tmp_path / "Amount_Wide.parquet").unlink()
    path = table(tmp_path)
    result = run_semi_daily_match(str(path), length_range=(3,4), use_volume=True, original_bars=True)
    assert result["status"] == "ok", result
    assert result["import_info"]["candidate_activity"] == "日线成交量"
    assert result["import_info"]["activity_enabled"]


def test_all_missing_activity_still_produces_report(tmp_path, market):
    from a.semi_daily_match import run_semi_daily_match
    path = table(tmp_path, values=["--\t--"] * 4)
    result = run_semi_daily_match(str(path), length_range=(3,4), use_volume=True, original_bars=True)
    assert result["status"] == "ok", result
    assert result["match_count"] > 0
    assert not result["import_info"]["activity_enabled"]
    assert result["import_info"]["note"]


def test_empty_candidate_activity_does_not_block_price_matches(tmp_path, market):
    from a.semi_daily_match import run_semi_daily_match
    amount_path = tmp_path / "Amount_Wide.parquet"
    amount = pd.read_parquet(amount_path) * np.nan
    amount.to_parquet(amount_path)
    result = run_semi_daily_match(str(table(tmp_path)), length_range=(3,4), use_volume=True, original_bars=True)
    assert result["status"] == "ok", result
    assert result["match_count"] > 0
    assert not result["import_info"]["activity_enabled"]
