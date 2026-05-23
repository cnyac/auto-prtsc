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

def build_a_share_filtered_pool(universe_path, output_path):
    if not os.path.exists(universe_path):
        print(f'Universe not found: {universe_path}')
        print('Run a/build_universe.py first')
        return
    df = pd.read_parquet(universe_path)
    print(f'Total stocks: {df.symbol.nunique()}, rows: {len(df)}')
    latest = df.sort_values('日期').groupby('symbol').tail(1).copy()
    import akshare as ak
    spot = ak.stock_zh_a_spot_em()
    spot['代码'] = spot['代码'].astype(str).str.zfill(6)
    cap = {}
    for _,r in spot.iterrows():
        cap[r['代码']] = (r.get('总市值',0) or 0, r.get('流通市值',0) or 0, r.get('市盈率-动态',0) or 0, str(r.get('名称','')))
    st_set = set(ak.stock_zh_a_st_em()['代码'].astype(str).str.zfill(6))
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

def build_us_filtered_pool(universe_path, output_path):
    """从 US_Universe.parquet 读取全市场数据，过滤后输出（同 A 股模式）"""
    if not os.path.exists(universe_path):
        print(f'Universe not found: {universe_path}')
        print('Run us/build_universe.py first')
        return
    df = pd.read_parquet(universe_path)
    print(f'Total stocks: {df.symbol.nunique()}, rows: {len(df)}')

    # 最新行（含 MA20_成交额、收盘价）
    latest = df.sort_values('日期').groupby('symbol').tail(1).copy()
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
    p.add_argument('--universe')
    args = p.parse_args()
    import config as _cfg
    if args.market == 'A':
        u = args.universe
        if not u:
            u = os.path.join(_cfg.QUANT_DATA, 'A_Share_Universe.parquet')
        if not u or not os.path.exists(u):
            print('Universe not found. Run a/build_universe.py first.')
            sys.exit(1)
        build_a_share_filtered_pool(u, os.path.join(_cfg.A_DATA_DIR, 'stock_pool_filtered.json'))
    else:
        u = os.path.join(_cfg.QUANT_DATA, 'us', 'US_Universe.parquet')
        if not os.path.exists(u):
            print('US Universe not found. Run us/build_universe.py first.')
            sys.exit(1)
        build_us_filtered_pool(u, os.path.join(_cfg.US_DATA_DIR, 'stock_pool_filtered.json'))
