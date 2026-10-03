import sys
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sonetto import jumei_fetchers
from sonetto.jumei_fetchers import fetch_history_raw_jumei, to_jumei_symbol
from sonetto.longbridge_fetchers import LongbridgeError


class SymbolMappingTests(unittest.TestCase):
    def test_stock_and_index_and_etf(self):
        self.assertEqual(to_jumei_symbol("600000"), "sh600000")
        self.assertEqual(to_jumei_symbol("000001"), "sz000001")
        self.assertEqual(to_jumei_symbol("300750"), "sz300750")
        self.assertEqual(to_jumei_symbol("sh000001"), "sh000001")
        self.assertEqual(to_jumei_symbol("sz399006"), "sz399006")
        self.assertEqual(to_jumei_symbol("sh510300"), "sh510300")

    def test_unsupported_markets_rejected(self):
        with self.assertRaises(LongbridgeError):
            to_jumei_symbol("830799")      # 北交所
        with self.assertRaises(LongbridgeError):
            to_jumei_symbol("980018.CNI")  # 国证指数


def _make_response(status=200, payload=None, headers=None, text=""):
    resp = mock.Mock()
    resp.status_code = status
    resp.headers = headers or {}
    resp.text = text
    if payload is None:
        resp.json.side_effect = ValueError("no json")
    else:
        resp.json.return_value = payload
    return resp


def _ok_payload(rows):
    return {"code": 200, "msg": "成功", "data": {"list": rows}}


_BAR = {
    "volume": 578229, "high_px": 9.21, "change": 1.1, "close_px": 9.16,
    "low_px": 9.01, "changeRate": 2.21, "value": 528748220.0,
    "day": "2026-07-13", "open": 9.04,
}


class FetchTests(unittest.TestCase):
    def setUp(self):
        self._env = mock.patch.dict("os.environ", {"JUMEI_APPCODE": "dummycode"})
        self._env.start()
        self.addCleanup(self._env.stop)

    def test_missing_appcode_raises(self):
        with mock.patch.dict("os.environ", {"JUMEI_APPCODE": ""}):
            with self.assertRaises(LongbridgeError):
                fetch_history_raw_jumei("600000", date(2026, 7, 1), date(2026, 7, 13))

    def test_success_parses_and_filters_window(self):
        rows = [
            dict(_BAR, day="2026-07-10", close_px=9.05),
            dict(_BAR, day="2026-07-13", close_px=9.16),
            dict(_BAR, day="2026-07-14", close_px=9.30, high_px=9.35),  # 超出 end，应被过滤
        ]
        with mock.patch.object(jumei_fetchers.requests, "post",
                               return_value=_make_response(payload=_ok_payload(rows))) as post:
            df = fetch_history_raw_jumei("600000", date(2026, 7, 1), date(2026, 7, 13))
        # 校验请求参数：不复权日K + APPCODE 认证头
        _, kwargs = post.call_args
        self.assertEqual(kwargs["data"]["symbol"], "sh600000")
        self.assertEqual(kwargs["data"]["type"], "101")
        self.assertEqual(kwargs["data"]["fuquan"], "0")
        self.assertTrue(kwargs["headers"]["Authorization"].startswith("APPCODE "))
        # 窗口过滤：07-14 被剔除
        self.assertEqual(list(df.columns), jumei_fetchers.RAW_COLUMNS)
        self.assertEqual(len(df), 2)
        self.assertEqual(df["收盘"].tolist(), [9.05, 9.16])
        self.assertEqual(df["成交量_raw"].tolist(), [578229.0, 578229.0])

    def test_empty_list_returns_empty_frame(self):
        with mock.patch.object(jumei_fetchers.requests, "post",
                               return_value=_make_response(payload=_ok_payload([]))):
            df = fetch_history_raw_jumei("600000", date(2026, 7, 1), date(2026, 7, 13))
        self.assertTrue(df.empty)
        self.assertEqual(list(df.columns), jumei_fetchers.RAW_COLUMNS)

    def test_http_error_raises(self):
        resp = _make_response(status=403, headers={"X-Ca-Error-Message": "Quota Exhausted"})
        with mock.patch.object(jumei_fetchers.requests, "post", return_value=resp):
            with self.assertRaises(LongbridgeError) as ctx:
                fetch_history_raw_jumei("600000", date(2026, 7, 1), date(2026, 7, 13))
        self.assertIn("Quota Exhausted", str(ctx.exception))

    def test_business_error_code_raises(self):
        resp = _make_response(payload={"code": 400, "msg": "参数错误", "data": {}})
        with mock.patch.object(jumei_fetchers.requests, "post", return_value=resp):
            with self.assertRaises(LongbridgeError):
                fetch_history_raw_jumei("600000", date(2026, 7, 1), date(2026, 7, 13))

    def test_request_exception_raises(self):
        with mock.patch.object(jumei_fetchers.requests, "post",
                               side_effect=jumei_fetchers.requests.RequestException("boom")):
            with self.assertRaises(LongbridgeError):
                fetch_history_raw_jumei("600000", date(2026, 7, 1), date(2026, 7, 13))


if __name__ == "__main__":
    unittest.main()
