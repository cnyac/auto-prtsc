import pandas as pd

# 清理宽表中5月6日的数据
wide = pd.read_parquet('a/A_Share_Daily_Close_Wide.parquet')
wide = wide[wide.index < '2026-05-06']
wide.to_parquet('a/A_Share_Daily_Close_Wide.parquet')
print(f'宽表已清理，最新日期: {wide.index.max()}')

# 清理详情表中5月6日的数据
detail = pd.read_parquet('a/A_Share_Daily_Close_Wide_Detail.parquet')
detail = detail[detail['date'] < '2026-05-06']
detail.to_parquet('a/A_Share_Daily_Close_Wide_Detail.parquet')
print(f'详情表已清理，最新日期: {detail["date"].max()}')