"""
Flask app factory — 为 A股和美股提供共用的 Web 服务。
通过 AppConfig 注入市场相关的配置（文件路径、数据源、规范化函数）。
"""
import os
import json
import threading
import numpy as np
import pandas as pd
from flask import Flask, request, jsonify, send_from_directory
from cachetools import LRUCache

from engine import (
    load_local_market_data, load_ohlcv_detail, get_stock_name,
    load_ohlcv_from_slice, run_pattern_search, generate_html_report, calc_ma_dict
)
from etf_extractor import (
    search_a_share_etfs, fetch_a_share_etf_constituents,
    search_us_etfs, fetch_us_etf_constituents
)
from error_messages import ErrorMessage


class AppConfig:
    def __init__(self, *, market, port, parquet_file, detail_file, names_file,
                 pool_file, etf_sources_file, report_dir, slices_dir,
                 normalize_code, search_all_stocks, builder_func, updater_func,
                 volume_file=None, single_updater_func=None, slice_manifest_file=None,
                 weekly_parquet_file=None, alt_sources=None):
        self.market = market
        self.port = port
        self.parquet_file = parquet_file
        self.detail_file = detail_file
        self.names_file = names_file
        self.pool_file = pool_file
        self.etf_sources_file = etf_sources_file
        self.report_dir = report_dir
        self.slices_dir = slices_dir
        self.normalize_code = normalize_code
        self.search_all_stocks = search_all_stocks
        self.builder_func = builder_func
        self.updater_func = updater_func
        self.volume_file = volume_file
        self.single_updater_func = single_updater_func
        self.slice_manifest_file = slice_manifest_file
        self.weekly_parquet_file = weekly_parquet_file
        # 双库切换：alt_sources = {"tdx": {parquet_file/detail_file/names_file/
        #   slices_dir/weekly_parquet_file/volume_file ...}}；缺省键回落到默认源
        self.alt_sources = alt_sources or {}


def create_app(config):
    app = Flask(__name__, template_folder=os.path.join(
        os.path.dirname(os.path.abspath(__file__)), 'templates'))

    _pool_lock = threading.Lock()
    _etf_sources_lock = threading.Lock()
    _all_stocks_cache = {"data": None, "lock": threading.Lock()}

    # 进程内任务锁：防止 /api/update、/api/build 连点并行踩踏
    _job_lock = threading.Lock()
    _job_state = {"running": False, "job": None, "started_at": None}

    def _try_start_job(job_name):
        """尝试占用任务锁；成功返回 True，已有任务在跑返回 False。"""
        with _job_lock:
            if _job_state["running"]:
                return False
            _job_state["running"] = True
            _job_state["job"] = job_name
            _job_state["started_at"] = pd.Timestamp.now().isoformat()
            return True

    def _finish_job():
        with _job_lock:
            _job_state["running"] = False
            _job_state["job"] = None
            _job_state["started_at"] = None

    # 使用LRU缓存限制内存占用
    _detail_cache = LRUCache(maxsize=2)  # 缓存2个detail_by_code（双库切换免重载）
    _name_cache = LRUCache(maxsize=10)   # 缓存10个name_map
    _volume_cache = {}  # 按 volume_file 路径键缓存成交额矩阵（支持多数据源）

    def _read_pool():
        with _pool_lock:
            if not os.path.exists(config.pool_file):
                return {"name": "自选核心池", "stocks": []}
            with open(config.pool_file, 'r', encoding='utf-8') as f:
                return json.load(f)

    def _write_pool(pool):
        with _pool_lock:
            with open(config.pool_file, 'w', encoding='utf-8') as f:
                json.dump(pool, f, ensure_ascii=False, indent=2)

    def _read_etf_sources():
        with _etf_sources_lock:
            if not os.path.exists(config.etf_sources_file):
                return {}
            with open(config.etf_sources_file, 'r', encoding='utf-8') as f:
                return json.load(f)

    def _write_etf_sources(sources):
        with _etf_sources_lock:
            with open(config.etf_sources_file, 'w', encoding='utf-8') as f:
                json.dump(sources, f, ensure_ascii=False, indent=2)

    def _get_all_stocks():
        with _all_stocks_cache["lock"]:
            if _all_stocks_cache["data"] is not None:
                return _all_stocks_cache["data"]
        try:
            result = config.search_all_stocks()
            with _all_stocks_cache["lock"]:
                _all_stocks_cache["data"] = result
            return result
        except Exception:
            return []

    def _resolve_source(src_name):
        """按 data_source 名解析数据文件路径包；未知/缺省→默认源。"""
        b = config.alt_sources.get(src_name) if src_name else None
        b = b or {}
        return {
            "parquet": b.get("parquet_file", config.parquet_file),
            "detail":  b.get("detail_file", config.detail_file),
            "names":   b.get("names_file", config.names_file),
            "slices":  b.get("slices_dir", config.slices_dir),
            "weekly":  b.get("weekly_parquet_file", config.weekly_parquet_file),
            "volume":  b.get("volume_file", config.volume_file),
            "is_default": not bool(b),
        }

    def _load_cache(detail_file=None, names_file=None, volume_file=None):
        """加载缓存，使用LRU限制大小（按文件路径键，支持多数据源）"""
        detail_file = detail_file or config.detail_file
        names_file = names_file or config.names_file
        volume_file = volume_file if volume_file is not None else config.volume_file
        cache_key = detail_file

        if cache_key not in _detail_cache:
            size_mb = _estimate_cache_size(detail_file)
            print(f"[缓存] 加载 detail_by_code，预计占用 {size_mb} MB")
            _detail_cache[cache_key] = load_ohlcv_detail(detail_file)

        name_key = names_file
        if name_key not in _name_cache and os.path.exists(names_file):
            with open(names_file, 'r', encoding='utf-8') as f:
                _name_cache[name_key] = json.load(f)

        name_map = _name_cache.get(name_key, {})

        if volume_file and volume_file not in _volume_cache and os.path.exists(volume_file):
            import pandas as pd
            print(f"[缓存] 加载成交额宽表: {volume_file}")
            _volume_cache[volume_file] = pd.read_parquet(volume_file).values.T

        return _detail_cache[cache_key], name_map, _volume_cache.get(volume_file)

    def _estimate_cache_size(file_path):
        """估算缓存大小（MB）"""
        if os.path.exists(file_path):
            size_bytes = os.path.getsize(file_path)
            return round(size_bytes / 1024 / 1024, 1)
        return 0

    def _invalidate_cache():
        """清空缓存"""
        _detail_cache.clear()
        _name_cache.clear()
        _volume_cache.clear()
        with _all_stocks_cache["lock"]:
            _all_stocks_cache["data"] = None
        print("[缓存] 已清空所有缓存")

    def _get_cache_stats():
        """获取缓存统计信息"""
        return {
            "detail_cache_size": len(_detail_cache),
            "name_cache_size": len(_name_cache),
            "all_stocks_cached": _all_stocks_cache["data"] is not None,
            "memory_estimate_mb": _estimate_cache_size(config.detail_file)
        }

    def _resolve_etf_name(code, market):
        sources = _read_etf_sources()
        if code in sources:
            return sources[code].get("name", code)
        return code

    def _splice_intraday_bar(target_code, target_close, target_dates, target_ohlcv):
        """盘中模式：把腾讯快照的当日未完成 bar 拼接到目标序列末尾（仅内存，不写盘）。
        返回 (new_close, new_dates, new_ohlcv, intraday_time_hhmm)。
        失败/护栏未通过时抛 ValueError(message)，调用方原样返回给前端。
        """
        from a.etf_fetchers import fetch_snapshot_tencent_raw
        from trade_cal import missing_sessions

        is_index = target_code.startswith(("sh", "sz")) or "." in target_code
        snap = fetch_snapshot_tencent_raw(target_code, kind="index" if is_index else "stock")
        if snap is None:
            raise ValueError("无法获取盘中快照，如需仅用截至昨日的数据匹配请关闭盘中模式")

        snap_date = snap["date_str"]
        snap_date_fmt = f"{snap_date[:4]}-{snap_date[4:6]}-{snap_date[6:8]}"

        if snap_date_fmt in target_dates:
            # 快照日期已存在于序列中（周末/节假日/盘后已更新等）→ 无需拼接，静默跳过
            return target_close, target_dates, target_ohlcv, None

        last_date = target_dates[-1]
        if snap_date_fmt <= last_date:
            raise ValueError("目标疑似今日除权或数据异常，盘中拼接价格不可比")

        # 连续性护栏：快照日期必须紧接库内末根日期的下一个交易日，
        # 否则拼接会在库内造成日期断裂（如库停更多日后直接接今日快照）。
        gap = missing_sessions(last_date, snap_date_fmt, "XSHG")
        if gap:
            raise ValueError(
                f"数据库未更新到最新（末根 {last_date}），盘中拼接会产生日期断裂；请先更新数据库"
            )

        last_close = float(target_close[-1])
        prev_close_snap = snap["昨收"]
        if last_close > 0 and prev_close_snap > 0:
            deviation = abs(prev_close_snap - last_close) / last_close
            if deviation > 0.005:
                raise ValueError("目标疑似今日除权或数据异常，盘中拼接价格不可比")

        new_close = list(target_close) + [snap["收盘"]]
        new_dates = list(target_dates) + [snap_date_fmt]
        new_ohlcv = dict(target_ohlcv)

        ma_data = calc_ma_dict(new_close)
        entry = {
            "open": snap["开盘"], "close": snap["收盘"],
            "high": snap["最高"], "low": snap["最低"],
            "volume": snap["成交量"], "amount": snap["成交额"],
        }
        for n in [5, 10, 20, 30, 60]:
            entry[f"ma{n}"] = ma_data[f"ma{n}"][-1]
        new_ohlcv[snap_date_fmt] = entry

        raw_ts = snap.get("timestamp", "")
        intraday_time = f"{raw_ts[8:10]}:{raw_ts[10:12]}" if len(raw_ts) >= 12 else ""

        return (np.array(new_close, dtype=float), new_dates, new_ohlcv, intraday_time)

    @app.route("/")
    def index():
        return jsonify({"status": "ok", "market": config.market})

    @app.route("/api/status")
    def api_status():
        info = {"has_data": False, "stock_count": 0, "latest_date": None, "total_days": 0}
        if os.path.exists(config.parquet_file):
            try:
                _, stock_list, date_list = load_local_market_data(config.parquet_file)
                info["has_data"] = True
                info["stock_count"] = len(stock_list)
                info["latest_date"] = date_list[-1] if date_list else None
                info["total_days"] = len(date_list)
            except Exception:
                pass
        return jsonify(info)

    @app.route("/api/pool")
    def api_pool():
        pool = _read_pool()
        return jsonify(pool)

    @app.route("/api/pool/add", methods=["POST"])
    def api_pool_add():
        data = request.get_json()
        stocks = data.get("stocks", [])
        if not stocks:
            return jsonify({"status": "error", "message": "请提供要添加的股票"}), 400

        pool = _read_pool()
        existing = {s["code"] for s in pool["stocks"]}
        added = []
        skipped = []
        for s in stocks:
            code = str(s.get("code", "")).strip()
            name = str(s.get("name", "")).strip()
            market = s.get("market", "A")
            code = config.normalize_code(code)
            if not code:
                continue
            if code in existing:
                skipped.append(code)
            else:
                entry = {"code": code, "name": name}
                if market and market != "A":
                    entry["market"] = market
                pool["stocks"].append(entry)
                existing.add(code)
                added.append(code)

        _write_pool(pool)
        return jsonify({"status": "ok", "added": added, "skipped": skipped, "total": len(pool["stocks"])})

    @app.route("/api/pool/remove", methods=["POST"])
    def api_pool_remove():
        data = request.get_json()
        codes = data.get("codes", [])
        if not codes:
            return jsonify({"status": "error", "message": "请提供要移除的股票代码"}), 400

        pool = _read_pool()
        code_set = set(codes)
        removed = [s["code"] for s in pool["stocks"] if s["code"] in code_set]
        pool["stocks"] = [s for s in pool["stocks"] if s["code"] not in code_set]

        _write_pool(pool)
        return jsonify({"status": "ok", "removed": removed, "total": len(pool["stocks"])})

    @app.route("/api/pool/search_all")
    def api_pool_search_all():
        q = request.args.get("q", "").strip()
        all_stocks = _get_all_stocks()
        if not q:
            return jsonify(all_stocks[:50])
        results = [s for s in all_stocks if q in s["code"] or q in s["name"]]
        return jsonify(results[:30])

    @app.route("/api/etf/search")
    def api_etf_search():
        q = request.args.get("q", "").strip()
        market = request.args.get("market", "A").strip()
        if not q:
            return jsonify([])
        if market == "A":
            results, err = search_a_share_etfs(q)
        elif market == "US":
            results, err = search_us_etfs(q)
        else:
            return jsonify({"status": "error", "message": f"不支持的市场类型: {market}"}), 400
        if err:
            return jsonify({"status": "error", "message": err}), 500
        return jsonify(results)

    @app.route("/api/etf/constituents")
    def api_etf_constituents():
        code = request.args.get("code", "").strip()
        market = request.args.get("market", "A").strip()
        if not code:
            return jsonify({"status": "error", "message": "请提供ETF代码"}), 400
        if market == "A":
            stocks, err = fetch_a_share_etf_constituents(code)
        elif market == "US":
            stocks, err = fetch_us_etf_constituents(code)
        else:
            return jsonify({"status": "error", "message": f"不支持的市场类型: {market}"}), 400
        if err:
            return jsonify({"status": "error", "message": err}), 500
        etf_name = _resolve_etf_name(code, market)
        return jsonify({"etf_code": code, "etf_name": etf_name, "market": market, "stocks": stocks, "total": len(stocks)})

    @app.route("/api/etf/import", methods=["POST"])
    def api_etf_import():
        data = request.get_json()
        stocks = data.get("stocks", [])
        etf_code = data.get("etf_code", "").strip()
        etf_name = data.get("etf_name", "").strip()
        etf_market = data.get("etf_market", "A").strip()

        if not stocks or not etf_code:
            return jsonify({"status": "error", "message": "请提供ETF代码和要导入的股票"}), 400

        pool = _read_pool()
        existing = {s["code"] for s in pool["stocks"]}
        added = []
        skipped = []
        for s in stocks:
            code = str(s.get("code", "")).strip()
            name = str(s.get("name", "")).strip()
            market = s.get("market", "A")
            code = config.normalize_code(code)
            if not code:
                continue
            if code in existing:
                skipped.append(code)
            else:
                entry = {"code": code, "name": name}
                if market and market != "A":
                    entry["market"] = market
                pool["stocks"].append(entry)
                existing.add(code)
                added.append(code)
        _write_pool(pool)

        sources = _read_etf_sources()
        if etf_code in sources:
            existing_stocks = set(sources[etf_code]["stocks"])
            for a in added:
                existing_stocks.add(a)
            sources[etf_code]["stocks"] = sorted(existing_stocks)
        else:
            sources[etf_code] = {
                "name": etf_name or etf_code,
                "market": etf_market,
                "stocks": sorted(added),
            }
        _write_etf_sources(sources)

        return jsonify({
            "status": "ok",
            "added": added,
            "skipped": skipped,
            "pool_total": len(pool["stocks"]),
        })

    @app.route("/api/etf/remove_by_source", methods=["POST"])
    def api_etf_remove_by_source():
        data = request.get_json()
        etf_code = data.get("etf_code", "").strip()

        if not etf_code:
            return jsonify({"status": "error", "message": "请提供ETF代码"}), 400

        sources = _read_etf_sources()
        if etf_code not in sources:
            return jsonify({"status": "error", "message": "未找到该ETF的导入记录"}), 404

        target_codes = set(sources[etf_code]["stocks"])

        pool = _read_pool()
        removed = [s["code"] for s in pool["stocks"] if s["code"] in target_codes]
        pool["stocks"] = [s for s in pool["stocks"] if s["code"] not in target_codes]
        _write_pool(pool)

        del sources[etf_code]
        _write_etf_sources(sources)

        return jsonify({
            "status": "ok",
            "removed": removed,
            "pool_total": len(pool["stocks"]),
        })

    @app.route("/api/etf/sources")
    def api_etf_sources():
        sources = _read_etf_sources()
        result = []
        for code, info in sources.items():
            result.append({
                "etf_code": code,
                "etf_name": info.get("name", code),
                "market": info.get("market", "A"),
                "stock_count": len(info.get("stocks", [])),
            })
        result.sort(key=lambda x: x["etf_code"])
        return jsonify(result)

    @app.route("/api/stocks")
    def api_stocks():
        q = request.args.get("q", "").strip()
        if not q:
            return jsonify([])
        name_map = {}
        if os.path.exists(config.names_file):
            try:
                with open(config.names_file, 'r', encoding='utf-8') as f:
                    name_map = json.load(f)
            except Exception:
                pass
        results = {}
        for code, name in name_map.items():
            if q in code or q in name:
                results[code] = {"code": code, "name": name}
        # 补充 slice manifest 中有数据但不在池内的股票
        manifest_path = os.path.join(os.path.dirname(config.slices_dir),
                                     "slice_manifest.json")
        if os.path.exists(manifest_path):
            try:
                with open(manifest_path, 'r', encoding='utf-8') as f:
                    manifest = json.load(f)
                for code in manifest:
                    if code not in results and q in code:
                        results[code] = {"code": code, "name": code}
            except Exception:
                pass
        # 补充指数切片 manifest 中有的指数（如 980017 国证芯片等）
        index_manifest_path = os.path.join(os.path.dirname(config.slices_dir),
                                           "index_slice_manifest.json")
        if os.path.exists(index_manifest_path):
            try:
                with open(index_manifest_path, 'r', encoding='utf-8') as f:
                    idx_manifest = json.load(f)
                for sym, info in idx_manifest.items():
                    name = info.get("name", sym)
                    bare = info.get("code", sym)
                    if (q in bare or q in sym or q in name) and sym not in results:
                        results[sym] = {"code": sym, "name": name}
            except Exception:
                pass
        sorted_results = sorted(results.values(),
                               key=lambda x: (0 if x["code"].startswith(q) else 1, x["code"]))
        return jsonify(sorted_results[:20])

    @app.route("/api/update", methods=["POST"])
    def api_update():
        if not _try_start_job("update"):
            return jsonify({"status": "error", "message": "任务进行中，请等待当前任务完成后再试",
                            "job": _job_state["job"]}), 409

        def task():
            try:
                config.updater_func(config.parquet_file)
                _invalidate_cache()
            finally:
                _finish_job()
        thread = threading.Thread(target=task, daemon=True)
        thread.start()
        return jsonify({
            "status": "started",
            "message": "数据更新已启动",
            "estimated_time": "3-5分钟",
            "estimated_time_seconds": 300,
            "tips": "更新期间可以继续使用其他功能"
        })

    @app.route("/api/build", methods=["POST"])
    def api_build():
        if not _try_start_job("build"):
            return jsonify({"status": "error", "message": "任务进行中，请等待当前任务完成后再试",
                            "job": _job_state["job"]}), 409

        def task():
            try:
                config.builder_func(config.parquet_file)
                _invalidate_cache()
            finally:
                _finish_job()
        thread = threading.Thread(target=task, daemon=True)
        thread.start()
        return jsonify({
            "status": "started",
            "message": "全量建库已启动",
            "estimated_time": "15-20分钟",
            "estimated_time_seconds": 1200,
            "tips": "建库期间可以关闭浏览器，稍后回来查看结果"
        })

    @app.route("/api/job_status")
    def api_job_status():
        return jsonify({
            "running": _job_state["running"],
            "job": _job_state["job"],
            "started_at": _job_state["started_at"],
        })

    @app.route("/api/cache/clear", methods=["POST"])
    def api_cache_clear():
        """手动清理缓存"""
        _invalidate_cache()
        import gc
        gc.collect()  # 触发垃圾回收
        return jsonify({"status": "ok", "message": "缓存已清空，内存已释放"})

    @app.route("/api/cache/stats")
    def api_cache_stats():
        """获取缓存统计"""
        stats = _get_cache_stats()
        return jsonify(stats)

    @app.route("/api/run", methods=["POST"])
    def api_run():
        data = request.get_json()
        target_code = data.get("code", "").strip()
        min_len = int(data.get("min_len", 9))
        max_len = int(data.get("max_len", 12))

        if not target_code:
            return jsonify(ErrorMessage.invalid_parameters("code", "", "非空股票代码")), 400

        # 参数验证
        if min_len < 2 or max_len > 150 or min_len > max_len:
            return jsonify(ErrorMessage.invalid_parameters(
                "length_range", f"{min_len}-{max_len}", "2 ≤ min_len ≤ max_len ≤ 150"
            )), 400

        # 数据源切换（默认=现有库；"tdx"=通达信库）。未知源回落默认，向后兼容。
        src = _resolve_source(data.get("data_source"))

        if not os.path.exists(src["parquet"]) or not os.path.exists(src["detail"]):
            return jsonify(ErrorMessage.universe_not_found()), 400

        target_name = get_stock_name(target_code, src["names"])
        if not target_name:
            # 尝试从指数 manifest 获取中文名称（如 中证1000、国证芯片）
            index_manifest_path = os.path.join(os.path.dirname(src["slices"]),
                                               "index_slice_manifest.json")
            try:
                with open(index_manifest_path, 'r', encoding='utf-8') as f:
                    idx_manifest = json.load(f)
                for sym, info in idx_manifest.items():
                    if (sym == target_code
                            or info.get("code") == target_code
                            or sym.replace("sh", "").replace("sz", "") == target_code):
                        target_name = info.get("name", "")
                        break
            except Exception:
                pass
        if not target_name:
            target_name = target_code

        use_volume = bool(data.get("use_volume", False))
        use_ma     = bool(data.get("use_ma", False))
        frequency  = data.get("frequency", "D")
        if frequency not in ("D", "W"):
            frequency = "D"
        include_intraday = bool(data.get("include_intraday", False))
        # 盘中模式仅对 A 股启用：腾讯快照只有 A 股行情（美股实例直接不启用，
        # 静默忽略而非报错）。默认源与 TDX 库均可用——连续性护栏
        # （_splice_intraday_bar 内）会在库未更新到位时响亮拦下，而不是静默放行。
        include_intraday = include_intraday and config.market == "A"
        active_parquet = (src["weekly"]
                          if frequency == "W" and src["weekly"]
                          and os.path.exists(src["weekly"])
                          else src["parquet"])

        # 单只前置更新(§9)仅对默认源(现有库,Tushare/yfinance 管道)启用；
        # 通达信库为快照(建库日为准)，且不应用现有管道写入 tdx_db。
        if config.single_updater_func is not None and src["is_default"]:
            try:
                ok = config.single_updater_func(target_code)
            except Exception as e:
                return jsonify({
                    "status": "error",
                    "message": f"单只更新异常：{str(e)[:200]}",
                    "hint": "请检查网络或 .env 中的 TUSHARE_TOKEN，然后重试"
                }), 500
            if not ok:
                return jsonify({
                    "status": "error",
                    "message": f"单只更新失败：所有数据源均无法获取 {target_code} 的最新日线",
                    "hint": "请检查网络或 .env 中的 TUSHARE_TOKEN，然后重试"
                }), 503

        detail_by_code, name_map, volume_matrix = _load_cache(
            src["detail"], src["names"], src["volume"])

        index_slices_dir = os.path.join(os.path.dirname(src["slices"]), "index_slices")
        target_close, target_dates, target_ohlcv = load_ohlcv_from_slice(
            target_code, src["slices"], index_slices_dir)
        if target_close is None:
            return jsonify(ErrorMessage.data_not_found(target_code)), 400

        # TDX 源新鲜度提示（非盘中场景）：末根落后「上一完整交易日」超过 1 个交易日则告警，
        # 不阻断匹配——TDX 库无单只前置更新兜底，新鲜度由每日增量+盘中护栏负责。
        staleness_warning = None
        if not src["is_default"] and config.market == "A" and not include_intraday:
            from trade_cal import missing_sessions
            last_date = target_dates[-1]
            today = pd.Timestamp.now().normalize()
            gap = missing_sessions(last_date, today.strftime("%Y-%m-%d"), "XSHG")
            if len(gap) > 1:
                staleness_warning = f"通达信库数据落后，末根日期为 {last_date}，请及时更新数据库"

        intraday_time = None
        if include_intraday:
            try:
                target_close, target_dates, target_ohlcv, intraday_time = _splice_intraday_bar(
                    target_code, target_close, target_dates, target_ohlcv)
            except ValueError as e:
                return jsonify({"status": "error", "message": str(e)}), 400
            if intraday_time is not None:
                # 拼接生效：宽表没有今天这一列，强制关闭成交额加权
                use_volume = False

        if frequency == "W":
            s = pd.Series(target_close, index=pd.to_datetime(target_dates))
            weekly_s = s.resample("W-FRI").last().dropna()
            target_close = weekly_s.values
            target_dates = [d.strftime("%Y-%m-%d") for d in weekly_s.index]
            target_ohlcv = {d: target_ohlcv[d] for d in target_dates if d in target_ohlcv}

        try:
            results, target_info = run_pattern_search(
                active_parquet, detail_by_code, target_code,
                length_range=(min_len, max_len), name_map=name_map,
                target_close=target_close, target_dates=target_dates,
                target_ohlcv_display=target_ohlcv,
                slices_dir=src["slices"], index_slices_dir=index_slices_dir,
                volume_matrix=volume_matrix, use_volume=use_volume, use_ma=use_ma,
            )
        except ValueError as e:
            return jsonify(ErrorMessage.pattern_validation_failed(str(e))), 400
        except Exception as e:
            return jsonify({
                "status": "error",
                "message": f"搜索失败：{str(e)}",
                "suggestion": "请检查数据完整性或联系技术支持"
            }), 500

        if target_info is None:
            return jsonify({"status": "error", "message": "运行失败。"}), 400

        if not results:
            return jsonify({"status": "ok", "message": "未发现匹配信号。", "report": None})

        # 成交额加权是否实际生效：请求要求 + 引擎未因日期缺失而响亮降级
        vol_degraded = bool(target_info.get('vol_weight_degraded'))
        vol_effective = use_volume and not vol_degraded

        if vol_effective and use_ma:
            mode_label = "成交额 + 均线偏离率加权"
        elif vol_effective:
            mode_label = "成交额加权"
        elif use_ma:
            mode_label = "均线偏离率加权"
        else:
            mode_label = "纯价格匹配"
        if use_volume and vol_degraded:
            mode_label += "（成交额加权因日期缺失已禁用）"
        if intraday_time:
            mode_label += f" | 盘中数据截至 {intraday_time}"
        if staleness_warning:
            mode_label += f" | {staleness_warning}"

        file_path = generate_html_report(results, target_info, target_code, target_name, output_dir=config.report_dir, mode_label=mode_label)
        file_name = os.path.basename(file_path)

        response = {
            "status": "ok",
            "message": f"报告生成完毕，共 {len(results)} 条匹配。",
            "report": {
                "file_name": file_name,
                "url": f"/reports/{file_name}",
                "match_count": len(results),
                "target_name": target_name
            }
        }
        if intraday_time:
            response["intraday"] = {"included": True, "as_of": intraday_time}
        if staleness_warning:
            response["staleness_warning"] = staleness_warning
        return jsonify(response)

    @app.route("/api/mirror", methods=["POST"])
    def api_mirror():
        """瘦膜端点：供「鉴往」报告层使用。只出 top-2 匹配结果 + Fit Score + 后续走势，
        不返回 HTML、不返回全部 15 条、不暴露匹配方法与历史标的身份。
        与 /api/run 不同：不联网做单只前置更新（数据新鲜度是独立职责），保持纯函数式出结果。"""
        from mirror_membrane import build_mirror_payload

        data = request.get_json() or {}
        target_code = data.get("code", "").strip()
        if not target_code:
            return jsonify(ErrorMessage.invalid_parameters("code", "", "非空股票代码")), 400

        min_len = int(data.get("min_len", 9))
        max_len = int(data.get("max_len", 12))
        if min_len < 2 or max_len > 150 or min_len > max_len:
            return jsonify(ErrorMessage.invalid_parameters(
                "length_range", f"{min_len}-{max_len}", "2 ≤ min_len ≤ max_len ≤ 150")), 400

        src = _resolve_source(data.get("data_source"))
        if not os.path.exists(src["parquet"]) or not os.path.exists(src["detail"]):
            return jsonify(ErrorMessage.universe_not_found()), 400

        target_name = get_stock_name(target_code, src["names"]) or target_code
        detail_by_code, name_map, volume_matrix = _load_cache(
            src["detail"], src["names"], src["volume"])
        index_slices_dir = os.path.join(os.path.dirname(src["slices"]), "index_slices")
        target_close, target_dates, target_ohlcv = load_ohlcv_from_slice(
            target_code, src["slices"], index_slices_dir)
        if target_close is None:
            return jsonify(ErrorMessage.data_not_found(target_code)), 400

        try:
            results, target_info = run_pattern_search(
                src["parquet"], detail_by_code, target_code,
                length_range=(min_len, max_len), name_map=name_map,
                target_close=target_close, target_dates=target_dates,
                target_ohlcv_display=target_ohlcv,
                slices_dir=src["slices"], index_slices_dir=index_slices_dir,
                volume_matrix=volume_matrix, use_volume=False, use_ma=False,
            )
        except ValueError as e:
            return jsonify(ErrorMessage.pattern_validation_failed(str(e))), 400
        except Exception as e:
            return jsonify({"status": "error", "message": f"搜索失败：{str(e)}"}), 500

        if not results or target_info is None:
            return jsonify({"status": "ok", "message": "未发现匹配信号。", "payload": None})

        payload = build_mirror_payload(
            results, target_info, target_name, config.market,
            target_ohlcv_full=target_ohlcv, target_dates=target_dates)
        return jsonify({"status": "ok", "payload": payload})

    @app.route("/reports/<path:filename>")
    def serve_report(filename):
        return send_from_directory(config.report_dir, filename)

    @app.route("/api/data_freshness", methods=["GET"])
    def api_data_freshness():
        if not config.slice_manifest_file or not os.path.exists(config.slice_manifest_file):
            return jsonify({"status": "error", "message": "manifest 不存在"}), 404
        try:
            import pandas as pd
            with open(config.slice_manifest_file, "r", encoding="utf-8") as f:
                manifest = json.load(f)
            dates = []
            for k, v in manifest.items():
                if k == "_meta":
                    continue
                ld = v.get("latest_date", "")
                if ld and len(ld) == 8:
                    dates.append(ld)
            if not dates:
                return jsonify({"status": "error", "message": "manifest 无有效日期"}), 404
            oldest = min(dates)
            oldest_dt = pd.Timestamp(oldest)
            today = pd.Timestamp.now().normalize()
            behind = len(pd.bdate_range(oldest_dt, today)) - 1
            threshold = 60
            return jsonify({
                "status": "ok",
                "market": config.market,
                "oldest_latest_date": oldest_dt.strftime("%Y-%m-%d"),
                "trading_days_behind": max(0, behind),
                "threshold": threshold,
                "needs_quarterly_update": behind > threshold,
            })
        except Exception as e:
            return jsonify({"status": "error", "message": str(e)[:200]}), 500

    return app
