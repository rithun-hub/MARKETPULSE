# MARKETPULSE

**Simple Global Financial Intelligence Platform**

MARKETPULSE is a Python + Streamlit web application that brings together Indian and global market data, historical price charts, walk-forward validated machine-learning price forecasts, global news and macroeconomic developments, personal portfolio tracking, and multi-format data exports (`Excel`, `PDF`, `CSV`, `JSON`).

---

## Key Features

1. **Market Dashboard**
   - Overview cards for Indian markets (`NIFTY 50`, `SENSEX`, major NSE stocks), global markets (`S&P 500`, `NASDAQ`, `Dow Jones`, international stocks), precious metals (`Gold`, `Silver`, `Platinum`, plus derived INR benchmarks), cryptocurrencies (`Bitcoin`, `Ethereum`, `Solana`, `XRP`), forex (`USD/INR`, `EUR/USD`), and commodities (`WTI Crude`, `Brent`, `Natural Gas`).
   - Normalized 3-month benchmark trend chart, daily top gainers/losers, and latest headlines.
   - Explicit data status labels (`Delayed Market Data`, `Cached Market Data`, `Unavailable`) and timestamps—no fabricated prices.

2. **Search & Explore Markets**
   - Search across curated Indian/global assets or resolve additional tickers via Yahoo Finance.
   - Interactive Plotly historical charts offering only time ranges supported by available data (`1D` when intraday bars exist, `1W`, `1M`, `6M`, `1Y`, `5Y`, `MAX`).
   - Daily, weekly, monthly, and yearly performance metrics, plain-English market summaries, related news, and an expandable technical analysis panel.

3. **Price Prediction**
   - Evaluates five forecasting approaches—**Moving Average & Drift**, **Exponential Smoothing (ETS)**, **ARIMA**, **Random Forest**, and **XGBoost**—using chronological train/test splits and expanding-window walk-forward validation.
   - Forecasts `Next trading day`, `Next 7 days`, `Next 30 days`, and `Next 3 months` where sufficient historical data exists.
   - Displays reference price, estimated future price, expected direction, empirical prediction range, walk-forward error metrics (`RMSE`, `MAE`, `MAPE`, directional hit rate, empirical interval coverage), plain-English drivers, and verification of matured past forecasts against actual closes.

4. **Global News & Events**
   - Aggregates real external news from **GDELT Project DOC 2.0** and public financial RSS feeds, categorized into Geopolitical, Natural Disaster, Economic Development, and Industrial & Supply.
   - Maps potentially affected assets and non-deterministic market transmission channels.
   - Integrates official **World Bank Open Data** macroeconomic comparisons (GDP growth, CPI inflation, real interest rate, unemployment) and documented **Historical Event Analogs** computed from real historical price windows.

5. **My Portfolio (Optional Registration)**
   - Guest users have unrestricted access to all public market, prediction, news, and export features.
   - Registered users (secured with Argon2 password hashing) can log BUY/SELL transactions, track weighted-average buy prices, realized & unrealized P&L, manage watchlists, and configure price alerts.
   - Strictly distinguishes user-entered transactions from externally sourced market prices.

6. **Reports & Data Export**
   - Supports **Excel (`.xlsx`)**, **PDF (`.pdf` with embedded historical charts)**, **CSV (`.csv`)**, and **JSON (`.json`)**.
   - Supports single-asset and bulk multi-asset Market Data exports, Portfolio exports, Prediction exports, and Economic Data exports, with an audit log in SQLite.

---

## Project Structure

```
MARKETPULSE/
├── app.py                      # Main Streamlit entry point (6 navigation sections + separate account settings)
├── requirements.txt
├── .env.example
├── .streamlit/config.toml      # Traditional light white/navy/blue theme
├── config/
│   ├── settings.py             # Environment settings and logging configuration
│   └── catalog.py              # Curated asset catalog, macro indicators, historical event analogs
├── database/
│   ├── connection.py           # SQLite WAL connection manager
│   ├── schema.py               # 14-table relational schema and initial seeding
│   └── repositories.py         # Data persistence and query repositories
├── ml/
│   ├── preprocessing/features.py
│   ├── models/forecasters.py
│   └── evaluation/validator.py
├── services/
│   ├── market_data/            # Yahoo Finance (yfinance) & CoinGecko providers + unified market service
│   ├── economic_data/          # World Bank Open Data API client & caching
│   ├── news_data/              # GDELT DOC 2.0 + public RSS feed parser & classifier
│   ├── event_analysis/         # Non-deterministic impact reasoning & historical analog evaluation
│   ├── forecasting/            # Validation, forecasting, explanations, & outcome verification
│   └── exports/                # OpenPyXL, ReportLab PDF, CSV, JSON generators
├── modules/
│   ├── ui_components.py
│   ├── dashboard/
│   ├── markets/
│   ├── predictions/
│   ├── global_news/
│   ├── portfolio/
│   └── reports/
├── tests/                      # Automated pytest suite
├── exports/
└── logs/
```

---

## Local Setup & Execution

1. **Create and activate a virtual environment**
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```

2. **Install dependencies**
   ```powershell
   pip install -r requirements.txt
   ```

3. **Configure environment (optional)**
   Copy `.env.example` to `.env` and adjust cache TTLs or optional API keys if needed:
   ```powershell
   Copy-Item .env.example .env
   ```
   The database (`database/marketpulse.db`) is initialized and seeded automatically when the app starts. You can also initialize it manually:
   ```powershell
   python -c "from database.schema import init_db; init_db()"
   ```

4. **Run the application**
   ```powershell
   streamlit run app.py
   ```

5. **Run automated tests**
   ```powershell
   pytest -v
   ```

---

## External Data Sources & Limitations

- **Yahoo Finance (`yfinance`)**: Used for delayed/EOD stock, index, forex, futures, and commodity market data. Availability and intraday granularity depend on Yahoo Finance endpoints and applicable terms; not guaranteed real-time.
- **CoinGecko Public API**: Used as a secondary/fallback source for cryptocurrency quotes and history; subject to public rate limits (optional `COINGECKO_API_KEY` supported in `.env`).
- **World Bank Open Data API**: Used for official annual macroeconomic indicators (`GDP growth`, `CPI inflation`, `Real interest rate`, `Unemployment`). Annual series reflect latest published World Bank releases.
- **GDELT Project DOC 2.0 & Public RSS Feeds**: Used for global news and event monitoring without requiring API keys.
- **Optional Alpha Vantage Key (`ALPHA_VANTAGE_API_KEY`)**: Can be added to `.env` for future/optional extensions; the core platform runs without paid API keys.
- **Precious Metals in INR**: Derived INR gold/silver figures multiply international COMEX USD/oz futures by `USD/INR` and exclude Indian import duties, GST, and local dealer premia.

---

## Deployment Notes

- Suitable for free-tier or low-cost deployment platforms such as **Streamlit Community Cloud**, **Render**, or **Railway** (note: ephemeral filesystems on free-tier hosts do not persist SQLite writes across container restarts unless backed by a persistent volume or managed database).
- Keep `.env` out of version control and configure secrets via the hosting provider's environment variable settings.
