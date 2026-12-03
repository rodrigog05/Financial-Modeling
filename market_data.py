"""Historical adjusted closes from Yahoo Finance."""

import pandas as pd
import yfinance as yf

from backtest import END_DATE, REQUIRED_TICKERS, START_DATE, BacktestError, prepare_monthly


def fetch_closes(tickers):
    downloaded = yf.download(
        tickers, start=START_DATE, end=END_DATE, interval="1d",
        auto_adjust=True, progress=False, ignore_tz=True, timeout=10,
        threads=4, multi_level_index=True,
    )
    if downloaded.empty:
        return pd.DataFrame()
    return downloaded["Close"].sort_index()


def load_market_data():
    daily = pd.DataFrame()
    missing = REQUIRED_TICKERS
    for _ in range(4):
        closes = fetch_closes(missing)
        daily = pd.concat([daily.drop(columns=closes.columns, errors="ignore"), closes], axis=1)
        missing = [ticker for ticker in REQUIRED_TICKERS
                   if ticker not in daily or daily[ticker].isna().all()]
        if not missing:
            return prepare_monthly(daily)
    raise BacktestError(f"Yahoo Finance did not return adjusted closes for {', '.join(missing)}.")
