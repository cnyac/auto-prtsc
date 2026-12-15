"""Sina fallback must initialize V8 before worker threads can create contexts."""
import threading
from types import SimpleNamespace
from unittest.mock import patch

import pandas as pd

from us.update import _download_via_akshare


def test_sina_initializes_v8_on_caller_before_parallel_fetches():
    caller = threading.get_ident()
    warmed = threading.Event()
    constructors = []

    class FakeMiniRacer:
        def __init__(self):
            tid = threading.get_ident()
            constructors.append(tid)
            if tid != caller and not warmed.is_set():
                raise RuntimeError("native allocator would abort before warmup")

        def eval(self, _):
            if threading.get_ident() == caller:
                warmed.set()
            return 0

    def fetch(symbol, adjust):
        assert adjust == "qfq"
        FakeMiniRacer().eval("0")  # AKShare creates a separate context per fetch.
        return pd.DataFrame({"date": ["2026-10-28"], "open": [1.], "high": [2.],
                             "low": [.5], "close": [1.5], "volume": [10.]})

    with patch.dict("sys.modules", {"py_mini_racer": SimpleNamespace(MiniRacer=FakeMiniRacer),
                                    "akshare": SimpleNamespace(stock_us_daily=fetch)}):
        result = _download_via_akshare(["AAPL", "MSFT", "^GSPC"])
    assert constructors[0] == caller
    assert len(constructors) == 4 and all(t != caller for t in constructors[1:])
    assert set(result["ticker"]) == {"AAPL", "MSFT", "^GSPC"}
    assert len(result) == 3
