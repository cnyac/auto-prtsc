DOCS
xfinlink documentation.
Six endpoints. Install, query, done. Everything you need to integrate xfinlink into a research pipeline, trading system, or weekend project.

Quick start
Install the package, set your API key, and make your first query in under a minute.

terminal
pip install xfinlink
Create a free account to get your API key, then:

quickstart.py
import xfinlink as xfl

# Set your API key — get a free key at https://xfinlink.com/signup
xfl.set_api_key("YOUR_API_KEY")

# Historical prices
prices = xfl.prices("AAPL", start="2024-01-01")

# Financial statements
fundamentals = xfl.fundamentals("AAPL", period_type="annual")

# Pre-computed metrics (P/E, ROE, margins, ...)
metrics = xfl.metrics("AAPL", fields=["pe_ratio", "roe"])

# Index constituents
sp500 = xfl.index("sp500")

# Search for entities
results = xfl.search(q="apple")

# Entity resolution (handles ticker recycling)
entity = xfl.resolve("GM")
All endpoints require an API key via the X-API-Key header (the Python client handles this automatically).

Authentication
All API requests require an API key. Create a free account to get yours.

Pass the key via the X-API-Key header:

curl
curl -H "X-API-Key: your-api-key" \
  https://api.xfinlink.com/v1/prices/AAPL?start=2024-01-01
The Python client handles auth automatically:

auth.py
import xfinlink as xfl

# Set your API key — get a free key at https://xfinlink.com/signup
xfl.set_api_key("YOUR_API_KEY")
Your API key is shown on the dashboard after sign-up. You can regenerate it at any time.

/v1/prices/{ticker}
Daily OHLCV prices with split adjustment, total returns, and dividend/split event data. Coverage back to 1996 for every US-listed stock and ETF.

param	type	default	description
ticker	str | list[str]	required	Ticker(s) to fetch.
start	str (ISO date)	optional	Earliest date, inclusive.
end	str (ISO date)	optional	Latest date, inclusive. Defaults to today.
fields	list[str]	optional	Subset of columns. Defaults to all 12 fields.
adjust	str	"split"	Adjustment mode: split (default) or none.
Request:

request.py
df = xfl.prices("AAPL", start="2024-01-01", fields=["close", "volume"])
Response:

stdout
  date        ticker   close      volume
  2024-01-02  AAPL     185.64  45,123,456
  2024-01-03  AAPL     184.25  42,889,012
  2024-01-04  AAPL     181.91  49,301,234
  ...
/v1/fundamentals/{ticker}
Reported financials — income statement, balance sheet, cash flow — back to 1950 for most listed US companies.

param	type	default	description
ticker	str | list[str]	required	Ticker(s) to fetch.
period_type	str	"all"	"annual" | "quarterly" | "all"
fields	list[str]	optional	Subset of 129 available fields.
start	str (ISO date)	optional	Earliest period_end.
end	str (ISO date)	optional	Latest period_end.
request.py
df = xfl.fundamentals("AAPL", period_type="annual",
                fields=["revenue", "net_income"])
/v1/resolve/{ticker}
Full entity history for a ticker. Every company that ever used this ticker, with validity dates, classifications, and index membership.

param	type	default	description
ticker	str	required	Ticker symbol to resolve.
as_of	str (ISO date)	optional	Resolve as of a specific date.
include	str	optional	index, classifications
request.py
info = xfl.resolve("GM")
for entity in info["data"]["GM"]["entities"]:
    print(entity["name"], entity["ticker_valid_from"], entity["ticker_valid_to"])
/v1/search
Discover entities by name, sector, type, or classification code.

param	type	default	description
q	str	optional	Fuzzy search on name or ticker.
gics_sector	str	optional	Filter by GICS sector name.
entity_type	str	optional	Filter by entity type (corporation, etc.).
sic	str	optional	Filter by SIC code.
naics	str	optional	Filter by NAICS code.
country	str	US	Country filter.
limit	int	50	Results per page (max 500).
offset	int	0	Pagination offset.
request.py
df = xfl.search(gics_sector="Consumer Staples")
df = xfl.search(q="apple")
/v1/index/{index_name}
Current and historical index constituents. Available indices: sp500.

param	type	default	description
index_name	str	sp500	Index name (path parameter).
as_of	str (ISO date)	today	Point-in-time membership date.
limit	int	500	Results per page (max 1000).
offset	int	0	Pagination offset.
request.py
df = xfl.index("sp500")
df = xfl.index("sp500", as_of="2020-01-01")
/v1/metrics/{ticker}
36 pre-computed financial metrics derived from prices and fundamentals. All ratios as decimals (0.46 = 46%). Market cap and enterprise value in millions USD. Per-share values in dollars.

param	type	default	description
ticker	str	required	Ticker or comma-separated tickers.
period_type	str	annual	annual or quarterly.
fields	str	all	Comma-separated metric names.
start	str (ISO date)	optional	Start date for period_end.
end	str (ISO date)	optional	End date for period_end.
limit	int	20	Rows per page.
Valuation: market_cap, enterprise_value, pe_ratio, ps_ratio, pb_ratio, price_to_cash_flow, ev_ebitda, earnings_yield, dividend_yield

Profitability: gross_margin, operating_margin, net_margin, ebitda_margin, roe, roa, roic

Leverage: debt_to_equity, debt_to_assets, long_term_debt_to_equity, long_term_debt_to_assets, current_ratio, quick_ratio, interest_coverage

Efficiency: asset_turnover, inventory_turnover

Per-share ($/share): revenue_per_share, book_value_per_share, tangible_book_value_per_share, cash_per_share, debt_per_share, ocf_per_share, fcf_per_share, ebit_per_share, ebitda_per_share, capex_per_share, working_capital_per_share

request.py
df = xfl.metrics("AAPL", fields=["pe_ratio", "roe", "market_cap"])
Field reference
195+ data fields across six endpoints. See the Explorer on the home page for live values.

• /v1/fundamentals — 147 fields
revenue
net_income
eps_basic
eps_diluted
gross_profit
operating_income
ebit
ebitda
total_assets
total_liabilities
total_equity
cash_and_equivalents
long_term_debt
free_cash_flow
operating_cash_flow
capital_expenditures
cost_of_revenue
research_and_development
selling_general_admin
accounts_receivable
inventory
...
• /v1/prices — 12 fields
open
high
low
close
adj_close
volume
return_daily
shares_outstanding
exchange_code
split_ratio
dividend
market_cap
• /v1/metrics — 36 fields
market_cap
enterprise_value
pe_ratio
ps_ratio
pb_ratio
ev_ebitda
roe
roa
roic
gross_margin
operating_margin
net_margin
debt_to_equity
current_ratio
revenue_per_share
book_value_per_share
fcf_per_share
...
• /v1/resolve — 13 fields
entity_id
name
entity_type
country
ticker_valid_from
ticker_valid_to
sic_code
naics_code
gics_sector
gics_group
gics_industry
gics_subindustry
index_membership
Understanding price fields
xfinlink follows the academic convention for price data. This matters for backtesting and returns analysis.

field	description
close	Raw unadjusted closing price — what actually traded on the exchange that day.
adj_close	Split-only adjusted close. Adjusted for stock splits but NOT for dividends. Comparable across split events.
return_daily	Total daily return including dividends. Use this for performance analysis and backtesting.
dividend	Cash dividend amount on ex-date. Zero on non-dividend days.
split_ratio	Split ratio on split date (e.g., 4.0 for a 4:1 split). 1.0 on non-split days.
Why no dividend-adjusted prices? Dividend-adjusted prices retroactively change every time a company pays a dividend, making historical values unstable. xfinlink stores stable values (split-only adjusted) plus total returns, which is the academic standard for quantitative research.

How to compute dividend-adjusted prices client-side:

div_adjusted.py
import xfinlink as xfl

df = xfl.prices("AAPL", start="2020-01-01", fields=["adj_close", "return_daily"])

# Build cumulative total return index
df["total_return_index"] = (1 + df["return_daily"]).cumprod()

# Derive dividend-adjusted price series
df["div_adj_close"] = df["adj_close"].iloc[-1] * df["total_return_index"] / df["total_return_index"].iloc[-1]
Data caveats
Price fields and fundamentals fields are on different split-adjustment bases.

adj_close is split-only adjusted (no dividend adjustment). All fundamentals per-share fields (eps_diluted, dividends_per_share) are as-reported with no split adjustment. Do not combine them for ratios (P/E, P/B, etc.) unless no split occurred between the reporting date and today.

Recipes
— Revenue comparison across big tech
compare.py
import xfinlink as xfl

df = xfl.fundamentals(
    ["AAPL", "MSFT", "GOOGL"],
    period_type="annual",
    fields=["revenue", "net_income", "operating_cash_flow"],
    start="2024-01-01",
)
print(df[["ticker", "period_end", "revenue", "net_income"]])
— AAPL cumulative return
backtest.py
import xfinlink as xfl

df = xfl.prices("AAPL", start="2024-01-01", end="2024-12-31")
df["cumulative_return"] = (1 + df["return_daily"]).cumprod() - 1
print(f"AAPL 2024 total return: {df['cumulative_return'].iloc[-1]:.1%}")
— Entity resolution: GM bankruptcy split
resolve.py
import xfinlink as xfl

info = xfl.resolve("GM")
for entity in info["data"]["GM"]["entities"]:
    print(f"{entity['name']}: {entity['ticker_valid_from']} → {entity['ticker_valid_to']}")
# General Motors Corporation (pre-2009 bankruptcy): 1962-07-02 → 2009-06-01
# General Motors Company: None → None (current)
Vibe coding
Path 1 — Code Generation
For developers with Python + IDE

Get your API key (free)
Install: pip install xfinlink
Copy the context block below and paste it into Claude, ChatGPT, or Cursor as system context
Describe what you want — the LLM writes working xfinlink code
context.md
copy ⧉
# xfinlink

Python client for US equity data: prices, financial statements, computed metrics, entity resolution, search, and index constituents. All US-listed stocks and ETFs. API key required. Free tier available.

## Install and authenticate

pip install xfinlink

import xfinlink as xfl
xfl.set_api_key("YOUR_API_KEY")  # get a free key at https://xfinlink.com/signup

Always call set_api_key() before any other xfl function. Do not use os.environ or environment variables.

## Quick example

import xfinlink as xfl
xfl.set_api_key("YOUR_API_KEY")

df = xfl.prices("AAPL", start="2025-01-01", end="2025-03-31")
print(df[["date", "close", "adj_close", "volume"]].head())

## Full API surface

### xfl.prices(ticker, start, end, period, fields, adjust, limit, max_rows) -> pd.DataFrame

def prices(
    ticker: str | list[str] | tuple,
    start: str | date | None = None,     # defaults to 1 year ago
    end: str | date | None = None,
    period: str | None = None,            # "1w","1mo","3mo","6mo","1y","2y","3y","5y","10y","ytd","max"
    fields: list[str] | str | None = None,
    adjust: str = "split",                # "split" or "none"
    limit: int = 5000,
    max_rows: int = 10000,
) -> pd.DataFrame

Historical end-of-day prices. Max 50 tickers per call.

Columns returned (structural, always present):
  entity_id, ticker, entity_name, gics_sector, date

Columns returned (data, selectable via fields=):
  open, high, low, close, adj_close, volume, return_daily,
  shares_outstanding, exchange_code, split_ratio, dividend, market_cap

Default when fields is omitted: all except market_cap.
When adjust="none", adj_close is excluded.

Examples:
  df = xfl.prices("AAPL", start="2025-01-01", end="2025-06-30")
  df = xfl.prices(["AAPL", "MSFT"], start="2025-01-01")
  df = xfl.prices("AAPL MSFT GOOG", period="1y")
  df = xfl.prices("AAPL", start=date(2025, 1, 1))
  df = xfl.prices("AAPL", fields=["close", "volume"])

### xfl.fundamentals(ticker, start, end, period, period_type, version, fields, period_only, limit, max_rows) -> pd.DataFrame

def fundamentals(
    ticker: str | list[str] | tuple,
    start: str | date | None = None,      # defaults to 1 year ago
    end: str | date | None = None,
    period: str | None = None,
    period_type: str = "all",              # "annual", "quarterly", or "all"
    version: str = "restated",             # "restated", "original", or "all"
    fields: list[str] | str | None = None,
    period_only: bool = False,             # de-cumulate YTD cash flows to single-quarter
    limit: int = 5000,
    max_rows: int = 10000,
) -> pd.DataFrame

Financial statement data (income, balance sheet, cash flow). 147 fields (129 standard + 18 industry-specific). Max 10 tickers per call. All monetary values in millions USD. EPS and dividends_per_share in dollars. shares_outstanding in millions.

Columns returned (structural, always present):
  entity_id, ticker, entity_name, gics_sector, period_end,
  period_type, fiscal_year, fiscal_period, filing_date, version, source

Columns returned (data): 147 financial fields (129 standard + 18 industry-specific). See "Fundamentals fields" section below.

Examples:
  df = xfl.fundamentals("AAPL", period_type="annual", period="5y")
  df = xfl.fundamentals("AAPL", period_type="quarterly", fields=["revenue", "net_income", "eps_diluted"])
  df = xfl.fundamentals("AAPL", period_type="quarterly", period_only=True)

### xfl.metrics(ticker, period_type, fields, start, end, period, limit, max_rows) -> pd.DataFrame

def metrics(
    ticker: str | list[str] | tuple,
    period_type: str = "annual",           # "annual" or "quarterly" only
    fields: list[str] | str | None = None,
    start: str | date | None = None,       # defaults to 1 year ago
    end: str | date | None = None,
    period: str | None = None,
    limit: int = 20,
    max_rows: int = 10000,
) -> pd.DataFrame

36 computed financial metrics. Max 50 tickers per call. Computed at query time from fundamentals + prices. Ratios are decimals (0.46 = 46%). market_cap and enterprise_value in millions USD. Per-share values in dollars.

Columns returned (structural, always present):
  entity_id, ticker, entity_name, period_end, period_type

Columns returned (data): 36 metrics. See "Metrics fields" section below.

Note: metrics period_type only accepts "annual" or "quarterly" (not "all").

Examples:
  df = xfl.metrics("AAPL", period_type="annual", period="5y")
  df = xfl.metrics("AAPL", fields=["pe_ratio", "roe", "market_cap"])
  df = xfl.metrics(["AAPL", "MSFT", "GOOGL"], fields=["pe_ratio", "market_cap"])

### xfl.resolve(ticker, include) -> dict

def resolve(
    ticker: str | list[str] | tuple,
    include: list[str] | None = None,      # ["index","classifications"] or None for all
) -> dict

Entity resolution. Shows every company that has used a ticker, with validity dates. Max 10 tickers per call.

Returns dict with structure:
  result["data"]["TICKER"]["entities"] -> list of:
    { entity_id, name, entity_type, country, ticker_valid_from, ticker_valid_to,
      classifications: { sic_code, naics_code, gics_sector, gics_group, gics_industry, gics_subindustry },
      index_membership: [{ index, added, removed }] }
  result["meta"] -> { tickers_requested, tickers_resolved, tickers_unresolved, include }

Examples:
  info = xfl.resolve("GM")
  entities = info["data"]["GM"]["entities"]
  info = xfl.resolve("AAPL", include=["classifications"])

### xfl.search(q, gics_sector, entity_type, sic, naics, country, limit, offset) -> pd.DataFrame

def search(
    q: str | None = None,
    gics_sector: str | None = None,
    entity_type: str | None = None,
    sic: str | None = None,
    naics: str | None = None,
    country: str = "US",
    limit: int = 50,
    offset: int = 0,
) -> pd.DataFrame

Search for entities. Max limit: 500.

Columns returned:
  entity_id, ticker, entity_name, entity_type, gics_sector,
  gics_sub_industry, sic, naics, country

Examples:
  df = xfl.search(q="apple")
  df = xfl.search(gics_sector="Energy", limit=100)
  df = xfl.search(entity_type="etf")

### xfl.index(index_name, as_of, limit, offset) -> pd.DataFrame

def index(
    index_name: str = "sp500",
    as_of: str | date | None = None,
    limit: int = 500,
    offset: int = 0,
) -> pd.DataFrame

Index constituents, current or historical. Currently only "sp500" is available. Max limit: 1000.

Columns returned:
  entity_id, ticker, entity_name, added_date, removed_date

Examples:
  df = xfl.index("sp500")
  df = xfl.index("sp500", as_of="2020-01-01")

### Utility functions

xfl.status() -> dict          # API health check
xfl.usage() -> dict           # rate limit status (requires API key)
xfl.llm_context() -> str      # print and return this file
xfl.set_api_base(url: str)    # override base URL (for testing)

## Ticker input formats

All ticker-accepting functions accept:
  "AAPL"                       # single string
  ["AAPL", "MSFT"]             # list
  ("AAPL", "MSFT")             # tuple
  "AAPL,MSFT"                  # comma-separated string
  "AAPL MSFT GOOG"             # space-separated string

## Date input formats

start and end accept:
  "2025-01-01"                 # string, YYYY-MM-DD
  date(2025, 1, 1)             # datetime.date
  datetime(2025, 1, 1)         # datetime.datetime
  pd.Timestamp("2025-01-01")   # pandas Timestamp

period shorthand (use period OR start/end, not both):
  "1w", "1mo", "3mo", "6mo", "1y", "2y", "3y", "5y", "10y", "ytd", "max"

## Worked examples

### 1. Quarterly income statement for one company

import xfinlink as xfl
xfl.set_api_key("YOUR_API_KEY")

# period_type is case-insensitive: "annual", "quarterly", "Annual" all work
df = xfl.fundamentals(
    "AAPL",
    period_type="quarterly",
    fields=["revenue", "gross_profit", "operating_income", "net_income", "eps_diluted"],
    period="2y",
)
print(df[["period_end", "revenue", "net_income", "eps_diluted"]])

### 2. Rank a sector by market cap using search + metrics

import xfinlink as xfl
xfl.set_api_key("YOUR_API_KEY")

tech = xfl.search(gics_sector="Information Technology", limit=50)
tickers = tech["ticker"].dropna().tolist()

# metrics already returns entity_name — no need to merge with search results
# metrics accepts up to 50 tickers per call (prices and fundamentals: max 10)
m = xfl.metrics(tickers, fields=["market_cap", "pe_ratio", "roe"])
latest = m.sort_values("period_end").groupby("ticker").tail(1).reset_index(drop=True)
print(latest.sort_values("market_cap", ascending=False).head(20))

### 3. Resolve an ambiguous ticker (GM pre/post bankruptcy)

import xfinlink as xfl
xfl.set_api_key("YOUR_API_KEY")

info = xfl.resolve("GM")
for entity in info["data"]["GM"]["entities"]:
    print(f"{entity['name']} (id={entity['entity_id']})")
    print(f"  ticker valid: {entity['ticker_valid_from']} to {entity['ticker_valid_to']}")

### 4. Price series with cumulative return calculation

import xfinlink as xfl
xfl.set_api_key("YOUR_API_KEY")

# adj_close is split-only adjusted (stable, no dividend component)
# return_daily is total return including dividends (use this for performance)
# There is no dividend-adjusted price column — compute from return_daily if needed
df = xfl.prices("AAPL", period="1y", fields=["close", "adj_close", "return_daily"])
df["cum_return"] = (1 + df["return_daily"]).cumprod() - 1
print(f"Total return: {df['cum_return'].iloc[-1]:.2%}")

### 5. S&P 500 constituents with fundamentals

import xfinlink as xfl
xfl.set_api_key("YOUR_API_KEY")

sp = xfl.index("sp500")
tickers = sp["ticker"].dropna().tolist()

# fundamentals: max 10 tickers per call — batch in groups of 10
# prices: max 50 tickers per call — fewer batches needed
# metrics: max 50 tickers per call — fewer batches needed
import pandas as pd
frames = []
for i in range(0, len(tickers), 10):
    batch = tickers[i:i+10]
    df = xfl.fundamentals(batch, period_type="annual", fields=["revenue", "net_income"], period="1y")
    frames.append(df)
result = pd.concat(frames, ignore_index=True)
print(result.sort_values("revenue", ascending=False).head(20))

### 6. Single-quarter cash flow using period_only

import xfinlink as xfl
xfl.set_api_key("YOUR_API_KEY")

# SEC quarterly cash flows are YTD cumulative (Q3 = Jan-Sep, not Jul-Sep)
# period_only=True de-cumulates to single-quarter values
# Use period="2y" or wider date range — de-cumulation needs the prior quarter
df = xfl.fundamentals(
    "AAPL",
    period_type="quarterly",
    period_only=True,
    fields=["operating_cash_flow", "free_cash_flow", "capital_expenditures", "net_income_cf"],
    period="2y",
)
# Filter to a specific quarter
q3 = df[df["fiscal_period"] == "Q3"].iloc[-1]
print(f"AAPL {q3['fiscal_period']} FY{int(q3['fiscal_year'])}:")
print(f"  Operating cash flow: ${q3['operating_cash_flow']:,.0f}M")
print(f"  Free cash flow:      ${q3['free_cash_flow']:,.0f}M")
print(f"  Capital expenditures: ${q3['capital_expenditures']:,.0f}M")

## Entity Resolution & Recycled Tickers

xfinlink uses permanent entity IDs. Each company has one entity_id regardless of ticker changes.
Data endpoints (prices, fundamentals, metrics) resolve any ticker to its single current holder.
The resolve endpoint shows the full entity lineage including all historical holders.

Example: Travelers Companies has been STPL, SPK, SPC, TAP, C, STA, and currently TRV.
- /v1/fundamentals/TRV returns Travelers' full history across all ticker changes
- /v1/prices/C returns Citigroup (current holder of C), not Travelers
- /v1/resolve/C shows both Citigroup (current) and Travelers (1998-2002)

To get a specific historical entity's data, use its most recent ticker.
To discover which entity held a ticker at a specific time, use /v1/resolve/{ticker}.

Common recycled tickers:
- C: Citigroup (current) vs Travelers (1998-2002)
- GM: General Motors post-bankruptcy (current) vs pre-bankruptcy (1920-2009)
- T: AT&T (current) vs SBC Medical (historical)
- CVX: Chevron (current) vs SandRidge Permian Trust (historical)

## Gotchas

- Default start date is 1 year ago. To get all history, pass period="max" or start="1900-01-01".
- period="1y" and start="2025-01-01" cannot be combined. Use one or the other. Combining raises XfinlinkError.
- adj_close is split-adjusted only. It does NOT include dividends. For total returns, use return_daily.
- shares_outstanding in prices is a raw count (e.g. 15115823000). In fundamentals it is in millions (e.g. 15115.823). Different scales.
- Quarterly cash flow values from SEC filings are YTD cumulative. Q3 operating_cash_flow is Jan-Sep, not Jul-Sep. Use period_only=True to de-cumulate to single-quarter values.
- When period_only=True and no explicit start is set, the client auto-widens lookback by 6 months so the prior quarter is available. If you set start manually, ensure it includes at least one quarter before your target period — otherwise de-cumulated values will be null.
- metrics() only accepts period_type="annual" or "quarterly". Passing "all" will cause a server error.
- Empty results return an empty DataFrame plus a UserWarning. No exception is raised.
- Banks and REITs have null for cost_of_goods_sold, inventory, and accounts_receivable. These fields do not exist in financial institution filings.
- Fiscal years vary: Apple ends September, Microsoft ends June, most companies end December.
- All fundamentals monetary values are in millions USD. EPS and dividends_per_share are in dollars.
- eps_diluted (and all per-share fundamentals fields) are as-reported — NOT retroactively adjusted for stock splits. adj_close in prices IS split-adjusted. Do not divide adj_close by eps_diluted to compute historical P/E ratios — the result will be wrong for any company with past splits. Use xfl.metrics(fields=["pe_ratio"]) instead, which correctly handles split adjustments.
- fundamentals max tickers: 10. prices max tickers: 50. metrics max tickers: 50.
- search limit max: 500. index limit max: 1000.
- Rate limits: Free tier: 100 requests/day, 20/hour. Pro: 10,000/day, 500/hour. Hitting the limit returns HTTP 429 with retry_after_seconds in the response body.

## What xfinlink does NOT do

- No intraday or real-time data. End-of-day prices only.
- No options, futures, or derivatives.
- No non-US equities. All data is US-listed stocks and ETFs.
- No dividend-adjusted prices stored. Compute from return_daily (see example 4).
- No analyst estimates, consensus, or forward-looking data.
- No ETF holdings or compositions.
- No indices beyond S&P 500 currently.

## Error handling

import xfinlink as xfl
xfl.set_api_key("YOUR_API_KEY")

try:
    df = xfl.prices("INVALIDTICKER")
except xfl.XfinlinkError as e:
    print(e)  # "xfinlink: Ticker 'INVALIDTICKER' not found. Fix: ..."

All xfinlink errors raise xfl.XfinlinkError. Common causes:
- 401/403: bad API key -> "xfinlink: API key invalid or missing. Fix: call xfl.set_api_key(...)"
- 404: unknown ticker -> "xfinlink: Ticker '...' not found. Fix: use xfl.search(q='...')"
- 429: rate limit -> "xfinlink: Rate limit reached. Fix: wait Ns"

## Price fields (12)

open, high, low, close, adj_close, volume, shares_outstanding,
return_daily, market_cap, exchange_code, split_ratio, dividend

Price convention:
  close = raw unadjusted price (what actually traded)
  adj_close = split-only adjusted (no dividend adjustment, values are stable)
  return_daily = total daily return including dividends (decimal, 0.05 = 5%)
  dividend = cash dividend on ex-date, null otherwise
  split_ratio = split factor on split date (4.0 for 4:1), null otherwise
  market_cap = close * shares_outstanding (opt-in, not in default response)
  exchange_code = primary exchange: NYSE, NASDAQ, AMEX (nullable)

  adj_close is split-only adjusted for all data (both historical and going-forward).
  Dividend payments are captured separately in the dividend field and incorporated
  into return_daily. adj_close values are stable — pulling the same date twice always
  returns the same number.

## Fundamentals fields (147)

Income Statement (38): revenue, cost_of_revenue, cost_of_goods_sold, gross_profit, research_and_development, selling_general_admin, selling_and_marketing, general_and_admin, stock_based_compensation, depreciation_amortization, depreciation, amortization_intangibles, depletion, restructuring_charges, impairment_charges, provision_for_credit_losses, gain_loss_on_sale_of_assets, other_operating_expenses, operating_expenses_total, operating_income, interest_expense, interest_income, income_from_equity_method_investments, other_non_operating_income, pretax_income, income_tax_expense, income_from_discontinued_operations, net_income, minority_interest_income, net_income_attributable_to_parent, preferred_dividends, net_income_available_to_common, comprehensive_income, ebit, ebitda, eps_basic, eps_diluted, dividends_per_share

Balance Sheet Assets (23): cash_and_equivalents, restricted_cash, marketable_securities, short_term_investments, cash_and_short_term_investments, accounts_receivable, contract_assets, inventory, prepaid_expenses, other_current_assets, current_assets_total, property_plant_equipment_gross, accumulated_depreciation, property_plant_equipment_net, operating_lease_assets, finance_lease_assets, long_term_investments, equity_method_investments, goodwill, intangible_assets, deferred_tax_assets, other_noncurrent_assets, total_assets

Balance Sheet Liabilities (19): accounts_payable, short_term_debt, current_portion_long_term_debt, operating_lease_liabilities_current, finance_lease_liabilities_current, deferred_revenue_current, accrued_liabilities, other_current_liabilities, current_liabilities_total, long_term_debt, operating_lease_liabilities_noncurrent, finance_lease_liabilities_noncurrent, deferred_revenue_noncurrent, deferred_tax_liabilities, pension_liabilities, insurance_loss_reserves, other_noncurrent_liabilities, total_liabilities, total_debt

Balance Sheet Equity (10): common_stock_value, preferred_equity, additional_paid_in_capital, retained_earnings, treasury_stock, accumulated_other_comprehensive_income, temporary_equity, total_equity, minority_interest, total_equity_including_minority

Cash Flow Operating (10): net_income_cf, depreciation_amortization_cf, stock_based_compensation_cf, deferred_income_taxes, change_in_accounts_receivable, change_in_inventory, change_in_accounts_payable, change_in_working_capital, other_operating_activities, operating_cash_flow

Cash Flow Investing (7): capital_expenditures, acquisitions_net, proceeds_from_divestitures, purchases_of_investments, sales_of_investments, other_investing_activities, investing_cash_flow

Cash Flow Financing (11): long_term_debt_issuance, long_term_debt_repayment, short_term_debt_proceeds, short_term_debt_repayments, finance_lease_principal_payments, share_issuance, share_repurchases, dividends_paid, dividends_paid_common, other_financing_activities, financing_cash_flow

Cash Flow Supplemental (5): cash_taxes_paid, cash_interest_paid, effect_of_exchange_rate_on_cash, net_change_in_cash, free_cash_flow

Cash flow convention: Quarterly cash flow fields are single-quarter standalone values
  (de-cumulated from SEC YTD convention at ingestion time). Annual values are 12-month
  totals. To compute YTD figures, sum Q1 through the desired quarter.

Shares (5): shares_outstanding, common_shares_issued, weighted_avg_shares_basic, weighted_avg_shares_diluted, treasury_shares

Classification (2): sic, naics

Industry — Banking (9): bank_interest_income, bank_interest_expense, bank_net_interest_income, bank_noninterest_income, bank_noninterest_expense, bank_loans_net, bank_deposits, bank_allowance_for_credit_losses, bank_net_charge_offs

Industry — Insurance (5): ins_premiums_earned, ins_losses_incurred, ins_underwriting_expense, ins_net_investment_income, ins_policy_benefits

Industry — REITs (4): reit_rental_revenue, reit_noi, reit_ffo, reit_affo

Revenue note for financials: For banks, insurance, and REITs, filing-source revenue
  may be significantly narrower than historical-source revenue. Historical source
  (Compustat) includes all income (net interest income, premiums, rental revenue).
  Filing source follows ASC 606 and reports only fee-based or contract revenue. Use
  bank-specific fields (bank_net_interest_income, bank_noninterest_income) or insurance
  fields (ins_premiums_earned) for comprehensive financial company revenue.

Aliases (accepted in fields= param): inventories->inventory, current_assets->current_assets_total, current_liabilities->current_liabilities_total, deferred_revenue->deferred_revenue_current, accumulated_other_ci->accumulated_other_comprehensive_income, property_plant_equipment->property_plant_equipment_net

## Metrics fields (36)

Valuation (9): market_cap, enterprise_value, pe_ratio, ps_ratio, pb_ratio, price_to_cash_flow, ev_ebitda, earnings_yield, dividend_yield. pe_ratio is the recommended way to get P/E. It uses split-adjusted values internally. Manual P/E computation from prices + fundamentals requires careful split adjustment.
Profitability (7): gross_margin, operating_margin, net_margin, ebitda_margin, roe, roa, roic
Leverage (7): debt_to_equity, debt_to_assets, long_term_debt_to_equity, long_term_debt_to_assets, current_ratio, quick_ratio, interest_coverage
Efficiency (2): asset_turnover, inventory_turnover
Per-share (11): revenue_per_share, book_value_per_share, tangible_book_value_per_share, cash_per_share, debt_per_share, ocf_per_share, fcf_per_share, ebit_per_share, ebitda_per_share, capex_per_share, working_capital_per_share

## MCP Server

URL: https://api.xfinlink.com/mcp?api_key=YOUR_KEY
Tools: get_prices, get_fundamentals, get_metrics, resolve_ticker, search, get_index

## Detailed field references

https://xfinlink.com/llms-prices.txt
https://xfinlink.com/llms-fundamentals.txt
https://xfinlink.com/llms-metrics.txt
https://xfinlink.com/llms-resolve.txt
https://xfinlink.com/llms-search.txt
https://xfinlink.com/llms-index.txt
Path 2 — Direct Access via MCP
Zero code — ask questions, get answers

Get your API key (free)
Pick your AI platform and connect using the server URL below
Ask anything — “What’s AAPL’s P/E ratio?” or “Compare top 5 banks by ROE”
Server URL

MCP server URL
copy ⧉
https://api.xfinlink.com/mcp?api_key=YOUR_API_KEY
Replace YOUR_API_KEY with your key from the dashboard.

Available tools: get_prices, get_fundamentals, get_metrics, resolve_ticker, search, get_index

Claude (Anthropic)
Option A — Web (claude.ai)

Go to claude.ai and sign in
Click your profile icon → Settings → Connectors
Click + then Add custom connector
Name: xfinlink, URL: https://api.xfinlink.com/mcp?api_key=YOUR_API_KEY
Click Create
Start a new chat and ask: “What’s NVDA’s P/E ratio?”
Available on Free (1 connector), Pro, Max, Team, and Enterprise plans.

Option B — Claude Desktop

Open Claude Desktop → Settings → Developer → Edit Config
Add to claude_desktop_config.json:
claude_desktop_config.json
{
  "mcpServers": {
    "xfinlink": {
      "command": "npx",
      "args": ["-y", "mcp-remote", "https://api.xfinlink.com/mcp?api_key=YOUR_API_KEY"]
    }
  }
}
Restart Claude Desktop
ChatGPT (OpenAI)
Requires Plus, Pro, Team, Enterprise, or Edu plan.

Open chatgpt.com → Settings → Apps & Connectors
Scroll to Advanced Settings → toggle Developer Mode on
Go back to Connectors → click Create
Name: xfinlink, MCP server URL: https://api.xfinlink.com/mcp?api_key=YOUR_API_KEY, Authentication: None
Click Create
Start a new chat → click + → More → Developer Mode → Add sources → enable xfinlink
Ask: “Compare AAPL and MSFT revenue growth over the past 3 years”
Grok (xAI)
Option A — Web (grok.com)

Requires a paid Grok account.

Go to grok.com → Menu → Connectors
Click Add custom connector
Name: xfinlink, URL: https://api.xfinlink.com/mcp?api_key=YOUR_API_KEY
Enable the connector per conversation
Ask: “Screen the S&P 500 for stocks with P/E below 20”
Option B — xAI API (Developer)

python
from openai import OpenAI

client = OpenAI(
    api_key="your-xai-api-key",
    base_url="https://api.x.ai/v1",
)

response = client.responses.create(
    model="grok-4.20-reasoning",
    input=[{"role": "user", "content": "What's AAPL's quarterly revenue trend?"}],
    tools=[{
        "type": "mcp",
        "server_url": "https://api.xfinlink.com/mcp?api_key=YOUR_API_KEY",
        "server_label": "xfinlink",
    }],
)
Perplexity
Requires Pro, Max, or Enterprise plan.

Go to perplexity.ai → Account Settings → Connectors
Click + Custom connector → select Remote
Name: xfinlink, MCP Server URL: https://api.xfinlink.com/mcp?api_key=YOUR_API_KEY, Authentication: None, Transport: Streamable HTTP
Check acknowledgement box → click Add
Click the xfinlink card to enable it
In a new search, toggle xfinlink under Sources
Ask: “What’s NVDA’s gross margin trend over the past 2 years?”
Cursor
Add to .cursor/mcp.json:

.cursor/mcp.json
{
  "mcpServers": {
    "xfinlink": {
      "url": "https://api.xfinlink.com/mcp?api_key=YOUR_API_KEY"
    }
  }
}
Rate limits & usage policy
RATE LIMITS
API key required. Free: 100/day, Pro: 10,000/day.

Sign up to get your API key. View pricing for higher limits.