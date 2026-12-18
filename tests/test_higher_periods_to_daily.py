"""高周期只聚合目标：真实临时行情贯穿 API、匹配引擎和报告，避免误用周期候选库。"""
import io
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

from a import semi_daily_match as sdm
from sonetto import app_base
from sonetto.app_base import AppConfig
from sonetto.engine import (
    normalize_match_frequency, resample_ohlcv_monthly, resample_ohlcv_quarterly, resample_ohlcv_nperiods,
    resample_ohlcv_weekly, run_pattern_search, trim_partial_last_bar,
)
from sonetto.reporting import build_report_filename, _freq_badge_html


AGGREGATORS = {"W2D": resample_ohlcv_weekly, "M2D": resample_ohlcv_monthly,
               "Q2D": resample_ohlcv_quarterly,
               "3W2D": lambda *a: resample_ohlcv_nperiods(*a, period="W-FRI")[:3],
               "3M2D": lambda *a: resample_ohlcv_nperiods(*a, period="M")[:3],
               "3Q2D": lambda *a: resample_ohlcv_nperiods(*a, period="Q-DEC")[:3]}


@pytest.fixture
def market_data(tmp_path):
    dates = pd.bdate_range("2020-01-02", "2023-12-29")
    codes = ["TARGET", "OTHER"]
    close = 100 + np.arange(len(dates)) * .02 + np.sin(np.arange(len(dates)) / 13)
    wide = pd.DataFrame({codes[0]: close, codes[1]: close[::-1]}, index=dates)
    wide.to_parquet(tmp_path / "daily.parquet")
    details = pd.concat([
        pd.DataFrame({"code": code, "date": dates, "open": wide[code].values - .1,
                      "close": wide[code].values, "high": wide[code].values + .3,
                      "low": wide[code].values - .3, "volume": 10., "amount": 100.})
        for code in codes
    ], ignore_index=True)
    details.to_parquet(tmp_path / "detail.parquet", index=False)
    # 故意存在且完全不同的旧周期库，路径选择错误会立刻暴露。
    pd.DataFrame({"WRONG_POOL": [1., 2., 3.]}, index=dates[:3]).to_parquet(tmp_path / "weekly.parquet")
    pd.DataFrame({"WRONG_POOL": [9., 8., 7.]}, index=dates[:3]).to_parquet(tmp_path / "monthly.parquet")
    str_dates = dates.strftime("%Y-%m-%d").tolist()
    ohlcv = {d: {"open": float(c - .1), "close": float(c), "high": float(c + .3),
                 "low": float(c - .3), "volume": 10., "amount": 100.}
             for d, c in zip(str_dates, close)}
    return tmp_path, (close, str_dates, ohlcv)


@pytest.mark.parametrize("market", ["A", "US"])
@pytest.mark.parametrize("frequency,canonical", [("W2D", "W2D"), ("3W2D", "3W2D"), ("M2D", "M2D"), ("Q2D", "Q2D"),
                                                 ("3M2D", "3M2D"), ("3Q2D", "3Q2D"),
                                                 ("W", "W2D"), ("M", "M2D"), ("Q", "Q2D")])
def test_api_searches_daily_candidates_and_generates_correct_report(market_data, market, frequency, canonical):
    root, target = market_data
    cfg = AppConfig(
        market=market, port=0, parquet_file=str(root / "daily.parquet"),
        detail_file=str(root / "detail.parquet"), names_file=str(root / "missing.json"),
        pool_file=str(root / "pool.json"), etf_sources_file=str(root / "etf.json"),
        report_dir=str(root / "reports"), slices_dir=str(root / "slices"),
        normalize_code=lambda x: x, search_all_stocks=lambda: [],
        weekly_parquet_file=str(root / "weekly.parquet"), monthly_parquet_file=str(root / "monthly.parquet"),
    )
    app = app_base.create_app(cfg)
    captured = {}

    def search(*args, **kwargs):
        captured.update(kwargs)
        captured["parquet"] = args[0]
        result = run_pattern_search(*args, **kwargs)
        captured["result"] = result
        return result

    with patch.object(app_base, "load_ohlcv_from_slice", return_value=target), \
         patch.object(app_base, "run_pattern_search", side_effect=search), \
         patch("sonetto.analog_forecast.compute", return_value=None) as forecast:
        response = app.test_client().post("/api/run", json={
            "code": "TARGET", "frequency": frequency, "min_len": 3, "max_len": 4,
            "use_volume": True,
        })
    assert response.status_code == 200, response.get_json()
    payload = response.get_json()
    assert payload["status"] == "ok" and payload["report"]
    assert captured["parquet"] == str(root / "daily.parquet")
    assert captured["bar_period"] is None and captured["use_volume"] is False
    expected = AGGREGATORS[canonical](*target)
    if canonical in ("3W2D", "3M2D", "3Q2D"):
        sizes = resample_ohlcv_nperiods(*target, period={"3W2D": "W-FRI", "3M2D": "M", "3Q2D": "Q-DEC"}[canonical])[3]
        expected = trim_partial_last_bar(*expected, canonical, market, False, sizes)[:3]
    np.testing.assert_allclose(captured["target_close"], expected[0])
    assert captured["target_dates"] == expected[1]
    assert "量纲" in payload["w2d_volume_note"]
    matches, info = captured["result"]
    assert matches and len(info["dates"]) <= len(expected[1])
    for match in matches:
        assert match["code"] != "WRONG_POOL"
        # 真实候选展示连续日K，而不是一周/月/季一根。
        assert min(np.diff(pd.to_datetime(match["dates"])).astype("timedelta64[D]").astype(int)) == 1
        assert match["ohlcv"]
        assert all(row["volume"] == 10. for row in match["ohlcv"].values())
    assert forecast.call_args.kwargs["horizons"] == (5, 20, 60)
    assert forecast.call_args.args[1] == str(root / "daily.parquet")
    html = next((root / "reports").glob("*.html")).read_text(encoding="utf-8")
    assert {"W2D": "周K→日K", "3W2D": "3周K→日K", "M2D": "月K→日K", "Q2D": "季K→日K",
            "3M2D": "3月K→日K", "3Q2D": "3季K→日K"}[canonical] in html


@pytest.mark.parametrize("market", ["A", "US"])
@pytest.mark.parametrize("frequency", ["W2D", "3W2D", "M2D", "Q2D", "W", "M", "3M2D", "3Q2D"])
def test_xls_uses_daily_pool_and_does_not_reaggregate_native_bars(market_data, market, frequency):
    root, target = market_data
    canonical = normalize_match_frequency(frequency)
    # 用真实交易日构成原生周/月/季表，既能识别周期，也能检验没有二次聚合。
    import exchange_calendars as ec
    sessions = ec.get_calendar("XSHG" if market == "A" else "XNYS").sessions_in_range("2020-01-02", "2023-12-29")
    dates = sessions.strftime("%Y-%m-%d").tolist()
    target = (np.arange(len(dates), dtype=float) + 1, dates,
              {d: {"open": float(i + 1), "close": float(i + 1), "high": float(i + 1),
                   "low": float(i + 1), "volume": 10., "amount": 100.} for i, d in enumerate(dates)})
    native = AGGREGATORS[canonical](*target)
    period = {"W2D": "W", "3W2D": "3W", "M2D": "M", "Q2D": "Q", "3M2D": "Q", "3Q2D": "3Q"}[canonical]
    assert sdm.detect_xls_frequency(native[1], market) == period
    cfg = {**sdm.MARKET_CONFIG[market], "parquet": str(root / "daily.parquet"),
           "detail": str(root / "detail.parquet"), "names": None, "report_dir": str(root / "reports")}
    for uploaded in (target, native):
        with patch.dict(sdm.MARKET_CONFIG, {market: cfg}), \
             patch.object(sdm, "parse_tonghuashun_xls", return_value=uploaded), \
             patch.object(sdm, "run_pattern_search", return_value=([{"code": "OTHER"}], {})) as search, \
             patch.object(sdm, "generate_html_report", return_value=str(root / "r.html")) as report:
            result = sdm.run_semi_daily_match("dummy.xls", "TARGET", market=market, frequency=frequency,
                                               length_range=(3, 4), use_volume=True, include_partial_week=True)
        assert result["status"] == "ok", result
        kwargs = search.call_args.kwargs
        assert kwargs["parquet_path"] == cfg["parquet"] and kwargs["bar_period"] is None
        assert not kwargs["use_volume"]
        assert kwargs["target_dates"] == native[1]
        np.testing.assert_allclose(kwargs["target_close"], native[0])
        assert report.call_args.kwargs["frequency"] == canonical


def test_quarter_ohlcv_crosses_years_and_uses_last_trading_date():
    dates = ["2023-12-28", "2023-12-29", "2024-01-02", "2024-03-28", "2024-04-01"]
    close = np.arange(1., 6.)
    ohlcv = {d: {"open": c - .5, "close": c, "high": c + 1, "low": c - 1,
                 "volume": 10., "amount": 100.} for d, c in zip(dates, close)}
    c, d, o = resample_ohlcv_quarterly(close, dates, ohlcv)
    assert d == ["2023-12-29", "2024-03-28", "2024-04-01"]
    assert list(c) == [2., 4., 5.]
    assert o[d[1]]["open"] == 2.5 and o[d[1]]["high"] == 5. and o[d[1]]["low"] == 2.
    assert o[d[1]]["volume"] == 20. and o[d[1]]["amount"] == 200.


@pytest.mark.parametrize("market", ["A", "US"])
def test_unfinished_quarter_can_be_dropped_or_kept(market):
    dates = ["2020-03-31", "2020-06-30"]
    close = np.array([1., 2.])
    ohlcv = {d: {"close": c} for d, c in zip(dates, close)}
    import exchange_calendars as ec
    cal = ec.get_calendar("XSHG" if market == "A" else "XNYS")
    # 确定的季度收盘时刻，避免测试随当天日期漂移。
    with patch.object(cal, "session_close", return_value=pd.Timestamp("2099-01-01", tz="UTC")):
        _, trimmed, _, note = trim_partial_last_bar(close, dates, ohlcv, "Q2D", market, False)
        assert trimmed == dates[:1] and note == "已剔除未完成的最新一根季K"
        _, kept, _, note = trim_partial_last_bar(close, dates, ohlcv, "Q2D", market, True)
        assert kept == dates and "已保留未完成的最新一根季K" in note
    _, kept, _, note = trim_partial_last_bar(close, dates, ohlcv, "Q2D", market, False)
    assert kept == dates and note is None


def test_quarter_report_filename_and_badge():
    assert build_report_filename("20261021", "000001", "平安银行", "Q2D") == "20261021_000001_平安银行_季线.html"
    assert "季K→日K" in _freq_badge_html("Q2D")


@pytest.mark.parametrize("frequency", ["W2D", "3W2D", "M2D", "Q2D", "W", "M", "3M2D", "3Q2D"])
def test_upload_endpoint_forwards_higher_frequency(tmp_path, frequency):
    from sonetto import launcher
    with patch.object(launcher, "SEMI_DAILY_DIR", str(tmp_path)), \
         patch.object(sdm, "run_semi_daily_match", return_value={"status": "ok"}) as run:
        response = launcher.app.test_client().post("/api/semi_daily/run", data={
            "file": (io.BytesIO(b"test"), "probe.xls"), "code": "000001", "frequency": frequency,
            "include_partial_week": "true",
        })
    assert response.status_code == 200, response.get_json()
    assert run.call_args.kwargs["frequency"] == normalize_match_frequency(frequency)
    assert run.call_args.kwargs["include_partial_week"] is True
