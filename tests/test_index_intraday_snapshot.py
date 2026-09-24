"""指数盘中快照路由契约：腾讯未收录的国证/中证指数必须回落东财，且单位与腾讯路径一致。

背景：腾讯只收录 16 只国证 .CNI 中的 6 只、中证 .CSI 与 sh930xxx 全无，
盘中模式曾对这 25 只指数一律报「无法获取盘中快照」。
"""
import json
from unittest.mock import patch

from a import etf_fetchers as ef


def test_tencent_symbol_for_cni_strips_suffix():
    assert ef._to_tencent_sym_generic("980018.CNI", "index") == "sz980018"
    assert ef._to_tencent_sym_generic("sh000001", "index") == "sh000001"


def test_eastmoney_secids():
    assert ef._to_eastmoney_secids("980026.CNI") == ["0.980026"]
    assert ef._to_eastmoney_secids("931008.CSI") == ["2.931008"]
    # sh930xxx 真身在中证：交易所优先，中证兜底
    assert ef._to_eastmoney_secids("sh930651") == ["1.930651", "2.930651"]
    assert ef._to_eastmoney_secids("sz399006") == ["0.399006", "2.399006"]


class _Resp:
    def __init__(self, payload):
        self._b = json.dumps(payload).encode()

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


_EM_ROW = {"f2": 1371.1, "f5": 4470992, "f6": 9764972000.0, "f15": 1384.21,
           "f16": 1371.6, "f17": 1377.16, "f18": 1381.94, "f124": 1790216828}


def test_eastmoney_units_and_timestamp():
    with patch("urllib.request.urlopen", return_value=_Resp({"data": {"diff": [_EM_ROW]}})):
        s = ef.fetch_snapshot_eastmoney_index("980026.CNI")
    assert s["收盘"] == 1371.1 and s["昨收"] == 1381.94
    assert s["成交量"] == 4470992          # 手，不转换
    assert s["成交额"] == 9764972.0        # 元 → 千元
    assert s["timestamp"] == "20260924102708"  # 按北京时间
    assert s["date_str"] == "20260924"


def test_eastmoney_suspended_or_missing_returns_none():
    row = dict(_EM_ROW, f2="-")
    with patch("urllib.request.urlopen", return_value=_Resp({"data": {"diff": [row]}})):
        assert ef.fetch_snapshot_eastmoney_index("980026.CNI") is None
    with patch("urllib.request.urlopen", return_value=_Resp({"data": None})):
        assert ef.fetch_snapshot_eastmoney_index("980111.CNI") is None


def test_index_snapshot_falls_back_to_eastmoney():
    with patch.object(ef, "fetch_snapshot_tencent_raw", return_value=None) as t, \
         patch.object(ef, "fetch_snapshot_eastmoney_index", return_value={"x": 1}) as e:
        assert ef.fetch_index_snapshot("980026.CNI") == {"x": 1}
    t.assert_called_once_with("980026.CNI", kind="index")
    e.assert_called_once_with("980026.CNI")


def test_index_snapshot_prefers_tencent_and_skips_it_for_csi():
    with patch.object(ef, "fetch_snapshot_tencent_raw", return_value={"t": 1}), \
         patch.object(ef, "fetch_snapshot_eastmoney_index") as e:
        assert ef.fetch_index_snapshot("980018.CNI") == {"t": 1}
    e.assert_not_called()
    with patch.object(ef, "fetch_snapshot_tencent_raw") as t, \
         patch.object(ef, "fetch_snapshot_eastmoney_index", return_value={"e": 1}):
        assert ef.fetch_index_snapshot("931008.CSI") == {"e": 1}
    t.assert_not_called()
