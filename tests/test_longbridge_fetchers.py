import os
import sys
import unittest
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sonetto.longbridge_fetchers import (
    LongbridgeCredentialsMissing,
    LongbridgeError,
    UnitCalibrationError,
    _quote_context,
    calibrate_units,
    credentials_available,
    fetch_history_raw,
    normalize_with_tdx,
    oauth_config_kwargs,
    oauth_token_path,
    to_longbridge_symbol,
)


def candle(day, close, volume, turnover):
    return SimpleNamespace(
        timestamp=datetime.fromisoformat(day).replace(tzinfo=timezone.utc),
        open=Decimal(str(close - 0.1)), close=Decimal(str(close)),
        high=Decimal(str(close + 0.2)), low=Decimal(str(close - 0.2)),
        volume=volume, turnover=Decimal(str(turnover)),
    )


class FakeContext:
    def __init__(self, candles):
        self.candles = candles
        self.call = None

    def history_candlesticks_by_date(self, *args):
        self.call = args
        return self.candles


class InvalidTokenContext:
    def history_candlesticks_by_date(self, *args):
        exc = RuntimeError("token invalid")
        exc.code = 401004
        raise exc


class LongbridgeFetcherTests(unittest.TestCase):
    def setUp(self):
        self.raw = pd.DataFrame({
            "日期": pd.to_datetime(["2026-07-07", "2026-07-08", "2026-07-09"]),
            "开盘": [10.0, 10.1, 10.2], "收盘": [10.1, 10.2, 10.3],
            "最高": [10.2, 10.3, 10.4], "最低": [9.9, 10.0, 10.1],
            "成交量_raw": [1000.0, 1200.0, 900.0],
            "成交额_raw": [10100.0, 12240.0, 9270.0],
            "symbol": ["000001"] * 3,
        })

    def tdx(self, volume_multiplier=1.0, amount_multiplier=1.0):
        return pd.DataFrame({
            "日期": self.raw["日期"], "收盘": self.raw["收盘"],
            "成交量": self.raw["成交量_raw"] * volume_multiplier,
            "成交额": self.raw["成交额_raw"] * amount_multiplier,
        })

    def test_symbol_mapping(self):
        self.assertEqual(to_longbridge_symbol("600519"), "600519.SH")
        self.assertEqual(to_longbridge_symbol("000001"), "000001.SZ")
        self.assertEqual(to_longbridge_symbol("sh000001"), "000001.SH")
        self.assertEqual(to_longbridge_symbol("SH510050"), "510050.SH")
        self.assertEqual(to_longbridge_symbol("920186"), "920186.BJ")
        self.assertEqual(to_longbridge_symbol("980016.CNI"), "980016.CNI")

    def test_oauth_token_path_rejects_path_traversal(self):
        with self.assertRaises(LongbridgeCredentialsMissing):
            oauth_token_path("../../escape")

    def test_oauth_cache_is_required_before_runtime(self):
        with patch.dict(os.environ, {
                 "LONGBRIDGE_OAUTH_CLIENT_ID": "client-12345678",
                 "LONGBRIDGE_REGION": "global",
             }), \
             patch("pathlib.Path.is_file", return_value=False):
            self.assertFalse(credentials_available())
            with self.assertRaisesRegex(LongbridgeCredentialsMissing, "oauth_setup"):
                _quote_context()

    def test_oauth_is_preferred_and_uses_cached_token(self):
        oauth_handle = object()
        config_handle = object()
        context_handle = object()
        with patch.dict(os.environ, {
                 "LONGBRIDGE_OAUTH_CLIENT_ID": "client-12345678",
                 "LONGBRIDGE_REGION": "global",
             }), \
             patch("pathlib.Path.is_file", return_value=True), \
             patch("longbridge.openapi.OAuthBuilder") as builder, \
             patch("longbridge.openapi.Config") as config_cls, \
             patch("longbridge.openapi.QuoteContext", return_value=context_handle):
            builder.return_value.build.return_value = oauth_handle
            config_cls.from_oauth.return_value = config_handle
            self.assertTrue(credentials_available())
            result = _quote_context()
        self.assertIs(result, context_handle)
        builder.assert_called_once_with("client-12345678")
        config_cls.from_oauth.assert_called_once_with(
            oauth_handle, enable_print_quote_packages=False)

    def test_cn_region_selects_cn_endpoints(self):
        with patch.dict(os.environ, {"LONGBRIDGE_REGION": "cn"}, clear=False):
            self.assertEqual(oauth_config_kwargs(), {
                "http_url": "https://openapi.longbridge.cn",
                "quote_ws_url": "wss://openapi-quote.longbridge.cn/v2",
                "trade_ws_url": "wss://openapi-trade.longbridge.cn/v2",
            })

    def test_fetch_uses_forward_adjusted_daily_regular_session(self):
        ctx = FakeContext([
            candle("2026-07-07", 10.1, 1000, 10100),
            candle("2026-07-08", 10.2, 1200, 12240),
        ])
        result = fetch_history_raw(
            "000001", date(2026, 7, 7), date(2026, 7, 8), context=ctx)
        self.assertEqual(len(result), 2)
        self.assertEqual(ctx.call[0], "000001.SZ")
        self.assertEqual(str(ctx.call[1]), "Period.Day")
        self.assertEqual(str(ctx.call[2]), "AdjustType.ForwardAdjust")
        self.assertEqual(str(ctx.call[5]), "TradeSessions.Intraday")

    def test_volume_in_shares_is_detected(self):
        c = calibrate_units(self.raw, self.tdx())
        self.assertEqual(c.volume_multiplier, 1.0)
        self.assertEqual(c.amount_multiplier, 1.0)

    def test_volume_in_lots_is_converted_to_shares(self):
        c = calibrate_units(self.raw, self.tdx(volume_multiplier=100.0))
        self.assertEqual(c.volume_multiplier, 100.0)
        out, _ = normalize_with_tdx(self.raw, self.tdx(volume_multiplier=100.0), code="000001")
        self.assertEqual(out.loc[0, "成交量"], 100000.0)

    def test_ambiguous_volume_is_rejected(self):
        tdx = self.tdx()
        tdx["成交量"] *= 17.0
        with self.assertRaises(UnitCalibrationError):
            calibrate_units(self.raw, tdx)

    def test_price_adjustment_mismatch_is_rejected(self):
        tdx = self.tdx()
        tdx["收盘"] *= 0.9
        with self.assertRaises(UnitCalibrationError):
            calibrate_units(self.raw, tdx)

    def test_latest_overlap_price_mismatch_is_rejected_even_if_median_is_small(self):
        tdx = self.tdx()
        tdx.loc[2, "收盘"] *= 0.9
        with self.assertRaises(UnitCalibrationError):
            calibrate_units(self.raw, tdx)

    def test_invalid_ohlc_is_rejected(self):
        ctx = FakeContext([candle("2026-07-07", 10.1, 1000, 10100)])
        ctx.candles[0].high = Decimal("9")
        with self.assertRaises(LongbridgeError):
            fetch_history_raw("000001", date(2026, 7, 7), date(2026, 7, 7), context=ctx)

    def test_invalid_token_has_rotation_guidance(self):
        with self.assertRaisesRegex(LongbridgeError, "重新生成 Access Token"):
            fetch_history_raw(
                "000001", date(2026, 7, 7), date(2026, 7, 8),
                context=InvalidTokenContext(),
            )


if __name__ == "__main__":
    unittest.main()
