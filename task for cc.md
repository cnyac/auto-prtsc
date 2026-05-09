# Task For CC

## 1. Run index crawler (manual, ~15-20 min)

304 indices, Tencent API rate-limited at 1.5-3s per request.

Full crawl:
  python a/crawl_index.py

Resume from symbol:
  python a/crawl_index.py --start-from sh000903

Test with 5:
  python a/crawl_index.py --limit 5

Output: quant_data/index_slices/*.parquet, manifest: quant_data/index_slice_manifest.json

## 2. Add indices to stock pool

Edit a/stock_pool_filtered.json, add entries like:
  {"code": "sh000001", "name": "SSE Composite", "market": "A"}
  {"code": "sz399001", "name": "SZSE Component", "market": "A"}
  {"code": "sh000300", "name": "CSI 300", "market": "A"}

## 3. Rebuild wide table with indices

Via frontend: Data Mgmt -> A-share Extend
Or CLI:
  python a/build.py --from-universe --pool a/stock_pool_filtered.json

## 4. Verify index matching works

1. Launch via launcher.bat
2. Search for sh000001 in the frontend
3. Run pattern match, confirm report generates

## 5. Update update_all.py for index snapshots (optional)

Currently update_all.py only updates stock slices. To also update
index slices daily, add index snapshot logic to a/update.py using
ak.stock_zh_index_spot_em().

---

### Code changes completed

- engine.py:84 - load_ohlcv_from_slice accepts index_slices_dir
- app_base.py:380 - passes index_slices_dir to load_ohlcv_from_slice
- a/app.py:8 - normalize_a_code preserves sh/sz prefix
- a/app.py:14 - search_a_stocks includes index manifest
- a/build.py:162 - build_from_universe detects index codes, reads index_slices
- a/crawl_index.py - new index daily crawler script
