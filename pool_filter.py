"""核心运算池过滤引擎"""
import os, sys, json, glob
import pandas as pd
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from etf_extractor import _etf_cache_get

ROOT = os.path.dirname(os.path.abspath(__file__))
A_THRESHOLDS = {'min_amount_20d': 5e7, 'min_turnover_20d': 0.3, 'min_mkt_cap': 50e8, 'min_float_cap': 30e8, 'min_days': 60, 'max_pe': 500}
US_THRESHOLDS = {'min_price': 5, 'min_adv_20d': 50e6, 'min_volume_20d': 1e5, 'min_mkt_cap': 2e9}
ETF_EXEMPT_TIER1 = 0.5
ETF_EXEMPT_TIER2 = 2.0
TIER1_ETFS = {'A': ['510050','510300'], 'US': ['SPY','IVV','VOO','QQQ']}
TIER2_ETFS = {'A': ['510500','159915'], 'US': ['IWM','DIA','VTI']}

def build_etf_weight_map(etf_cache_dir, market):
    wm = {}
    if not os.path.isdir(etf_cache_dir):
        return wm
    for fn in os.listdir(etf_cache_dir):
        if not fn.endswith('.json'): continue
        code = fn.replace('.json','')
        cached = _etf_cache_get(code, market)
        if not cached: continue
        t1 = code in TIER1_ETFS.get(market,[])
        t2 = code in TIER2_ETFS.get(market,[])
        for s in cached:
            w = s.get('weight',0)
            if t1 and w < ETF_EXEMPT_TIER1: continue
            if (not t1) and t2 and w < ETF_EXEMPT_TIER2: continue
            if w > wm.get(s['code'],0):
                wm[s['code']] = w
    return wm

def _latest_with_ma20(slices_dir, date_col, close_col, amount_expr, scale=1.0):
    """每只标的的最新一行 + 近 20 行成交额均值（不足 10 行记 NaN）。
    直接从切片算，取代原先的全市场长表 *_Universe.parquet（那张表只为这里存在）。"""
    import duckdb
    glob_ = os.path.join(slices_dir, '*.parquet').replace('\\', '/')
    return duckdb.connect().execute(f"""
        WITH t AS (
            SELECT symbol, "{date_col}" AS "日期", CAST("{close_col}" AS DOUBLE) AS "收盘",
                   COUNT(*) OVER w AS n, AVG({amount_expr} / {scale}) OVER w AS ma,
                   ROW_NUMBER() OVER (PARTITION BY symbol ORDER BY "{date_col}" DESC) AS rn
            FROM read_parquet('{glob_}', union_by_name=true)
            WHERE "{date_col}" IS NOT NULL
            WINDOW w AS (PARTITION BY symbol ORDER BY "{date_col}"
                         ROWS BETWEEN 19 PRECEDING AND CURRENT ROW)
        )
        SELECT symbol, "日期", "收盘", CASE WHEN n >= 10 THEN ma END AS "MA20_成交额"
        FROM t WHERE rn = 1
    """).df()


def _tushare_cap_and_st():
    """最近交易日的总市值/流通市值/PE（daily_basic，万元→元）+ 名称与 ST 标记（stock_basic）。"""
    import datetime
    import tushare as ts
    from config import TUSHARE_TOKEN
    pro = ts.pro_api(TUSHARE_TOKEN)
    basic = pro.stock_basic(exchange='', list_status='L', fields='ts_code,name')
    day = datetime.date.today()
    for _ in range(15):
        db = pro.daily_basic(trade_date=day.strftime('%Y%m%d'), fields='ts_code,total_mv,circ_mv,pe_ttm')
        if db is not None and not db.empty:
            break
        day -= datetime.timedelta(days=1)
    else:
        raise RuntimeError('Tushare daily_basic 近 15 天均为空')
    print(f'市值口径: Tushare daily_basic {day}')
    df = basic.merge(db, on='ts_code', how='left')
    df['code'] = df['ts_code'].str[:6]
    cap = {r.code: ((r.total_mv or 0) * 1e4, (r.circ_mv or 0) * 1e4, r.pe_ttm or 0, str(r.name))
           for r in df.fillna(0).itertuples()}
    st_set = set(df.loc[df['name'].str.upper().str.contains('ST'), 'code'])
    return cap, st_set


def build_a_share_filtered_pool(slices_dir, output_path):
    latest = _latest_with_ma20(slices_dir, '日期', '收盘', 'CAST("成交额" AS DOUBLE)', 1e8)
    print(f'Total stocks: {len(latest)}')
    cap, st_set = _tushare_cap_and_st()
    latest['mkt_cap'] = latest['symbol'].map(lambda x: cap.get(x,(0,0,0,''))[0])
    latest['float_cap'] = latest['symbol'].map(lambda x: cap.get(x,(0,0,0,''))[1])
    latest['pe'] = latest['symbol'].map(lambda x: cap.get(x,(0,0,0,''))[2])
    latest['name'] = latest['symbol'].map(lambda x: cap.get(x,(0,0,0,''))[3])
    latest['is_st'] = latest['symbol'].isin(st_set)
    latest['amount_20d'] = latest['MA20_成交额'] * 1e8
    t = len(latest)
    l1 = latest[~latest['is_st']]
    l2 = l1[l1['amount_20d'] >= A_THRESHOLDS['min_amount_20d']]
    l3 = l2[l2['mkt_cap'] >= A_THRESHOLDS['min_mkt_cap']]
    print(f'L1(ST): {t}->{len(l1)} L2(amt): {len(l1)}->{len(l2)} L3(cap): {len(l2)}->{len(l3)}')
    etf_map = build_etf_weight_map(os.path.join(ROOT,'a','etf_cache'),'A')
    exempt = 0
    for _,row in latest.iterrows():
        if row['symbol'] in etf_map and row['symbol'] not in l3['symbol'].values:
            if not row['is_st']:
                l3 = pd.concat([l3, row.to_frame().T])
                exempt += 1
    print(f'ETF exempt: +{exempt}')
    result = l3[['symbol','name','mkt_cap','amount_20d','pe']].copy()
    result = result.rename(columns={'symbol':'code'}).sort_values('mkt_cap',ascending=False)
    print(f'Final pool: {len(result)}')
    pool = {'name':'核心运算池(A股)','stocks':[]}
    for _,r in result.iterrows():
        pool['stocks'].append({'code':r['code'],'name':r.get('name',r['code']),'market':'A'})
    with open(output_path,'w',encoding='utf-8') as f:
        json.dump(pool,f,ensure_ascii=False,indent=2)
    print(f'Saved: {output_path}')

def build_us_filtered_pool(slices_dir, output_path):
    """从美股切片算最新行与 20 日均成交额，过滤后输出（同 A 股模式）"""
    # 最新行（含 MA20_成交额、收盘价）
    latest = _latest_with_ma20(slices_dir, 'date', 'close', 'CAST("close" * "volume" AS DOUBLE)')
    print(f'Total stocks: {len(latest)}')
    print(f'Latest date: {latest["日期"].max()}')

    # 用 yfinance 批量获取当前价格和名称（比逐个 Ticker.info 快得多）
    import yfinance as yf
    symbols = latest['symbol'].tolist()
    print(f'批量获取 {len(symbols)} 只实时行情 (yfinance)...')
    batch_size = 20
    current_prices = {}
    for i in range(0, len(symbols), batch_size):
        batch = symbols[i:i + batch_size]
        clean = [s.replace(".", "-") for s in batch]
        try:
            d = yf.download(clean, period="5d", auto_adjust=True, progress=False)
            if not d.empty:
                close = d["Close"]
                for j, sym in enumerate(batch):
                    csym = clean[j]
                    if csym in close.columns:
                        val = close[csym].dropna()
                        if not val.empty:
                            current_prices[sym] = float(val.iloc[-1])
        except:
            pass
        if (i // batch_size + 1) % 5 == 0:
            print(f'  {min(i+batch_size, len(symbols))}/{len(symbols)}...')

    latest['price'] = latest['symbol'].map(lambda x: current_prices.get(x, latest.loc[latest['symbol']==x, '收盘'].values[0] if len(latest.loc[latest['symbol']==x, '收盘'].values) > 0 else 0))
    # 用最近收盘价替代市值过滤（S&P 500 成分股全满足 $2B+）
    t = len(latest)
    l1 = latest[latest['price'] >= US_THRESHOLDS['min_price']]
    l2 = latest[latest['MA20_成交额'] >= US_THRESHOLDS['min_adv_20d']]
    l3 = l1[l1.index.isin(l2.index)]
    print(f'L1(price>=${US_THRESHOLDS["min_price"]}): {t}->{len(l1)}')
    print(f'L2(adv>={US_THRESHOLDS["min_adv_20d"]/1e6:.0f}M): {len(l1)}->{len(l3)}')

    result = l3[['symbol', 'price', 'MA20_成交额']].copy()
    result = result.rename(columns={'symbol': 'code'}).sort_values('price', ascending=False)
    print(f'Final pool: {len(result)}')

    pool = {'name': '核心运算池(美股)', 'stocks': []}
    for _, r in result.iterrows():
        pool['stocks'].append({'code': r['code'], 'name': r['code'], 'market': 'US'})
    with open(output_path, 'w', encoding='utf-8') as f:
        json.dump(pool, f, ensure_ascii=False, indent=2)
    print(f'Saved: {output_path}')

if __name__ == '__main__':
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument('--market',choices=['A','US'],default='A')
    args = p.parse_args()
    import config as _cfg
    if args.market == 'A':
        build_a_share_filtered_pool(os.path.join(_cfg.QUANT_DATA, 'slices'),
                                    os.path.join(_cfg.A_DATA_DIR, 'stock_pool_filtered.json'))
    else:
        build_us_filtered_pool(os.path.join(_cfg.QUANT_DATA, 'us', 'slices'),
                               os.path.join(_cfg.US_DATA_DIR, 'stock_pool_filtered.json'))
