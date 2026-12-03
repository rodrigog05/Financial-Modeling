"""Portfolio rules and performance calculations from the group's v6 notebook."""

from dataclasses import dataclass

import numpy as np
import pandas as pd
import statsmodels.api as sm

START_DATE = "2014-11-01"
END_DATE = "2026-12-01"  # Exclusive for the data provider
FIRST_SELECTION = pd.Timestamp("2015-11-30")
LAST_SELECTION = pd.Timestamp("2026-11-30")
DEFAULT_LOOKBACK = 12
DEFAULT_TOP_N = 4
DEFAULT_COST_BPS = 20
BENCHMARK = "ACWI"
RISK_FREE = "^IRX"

UNIVERSE = {
    "Semiconductors": {
        "AMAT": "Applied Materials", "ASML": "ASML Holding", "KLAC": "KLA",
        "LRCX": "Lam Research", "MU": "Micron Technology", "ONTO": "Onto Innovation",
        "TER": "Teradyne", "TSM": "TSMC",
    },
    "Copper & critical materials": {
        "BHP": "BHP Group", "ERO": "Ero Copper", "FCX": "Freeport-McMoRan",
        "HBM": "Hudbay Minerals", "MP": "MP Materials", "RIO": "Rio Tinto",
        "SCCO": "Southern Copper", "TECK": "Teck Resources",
    },
    "Electrical & data-centre infrastructure": {
        "ABBN.SW": "ABB", "ETN": "Eaton", "GEV": "GE Vernova", "HUBB": "Hubbell",
        "PWR": "Quanta Services", "SU.PA": "Schneider Electric", "ENR.DE": "Siemens Energy",
        "VRT": "Vertiv",
    },
    "Automation & robotics": {
        "CGNX": "Cognex", "6954.T": "FANUC", "6861.T": "Keyence", "6268.T": "Nabtesco",
        "6645.T": "Omron", "ROK": "Rockwell Automation", "6273.T": "SMC",
        "6506.T": "Yaskawa Electric",
    },
}
STOCKS = [ticker for sector in UNIVERSE.values() for ticker in sector]
FX_TICKERS = ["CHF=X", "EURUSD=X", "JPY=X"]
REQUIRED_TICKERS = [*STOCKS, BENCHMARK, RISK_FREE, *FX_TICKERS]
SPAC_CUTOFFS = {"VRT": "2020-02-29", "MP": "2020-11-30"}


class BacktestError(ValueError):
    """Data cannot support the requested backtest."""


@dataclass
class Backtest:
    returns: pd.DataFrame
    weights: dict[pd.Timestamp, pd.Series]
    rankings: dict[pd.Timestamp, pd.DataFrame]
    turnover: pd.Series
    sleeves: pd.DataFrame


def prepare_monthly(daily):
    """Use each listing's last close of the month and convert prices to USD."""
    calendar = pd.date_range(START_DATE, LAST_SELECTION, freq="ME")
    monthly = daily.sort_index().resample("ME").last().reindex(calendar)
    if daily[BENCHMARK].last_valid_index() != LAST_SELECTION:
        raise BacktestError("Yahoo Finance did not return the final ACWI close for 30 Nov 2026.")
    if (monthly[REQUIRED_TICKERS].drop(columns=RISK_FREE) <= 0).any().any():
        raise BacktestError("The provider returned a non-positive price or FX rate.")
    missing = monthly[[BENCHMARK, RISK_FREE, *FX_TICKERS]].isna().any()
    if missing.any():
        raise BacktestError(f"Missing monthly benchmark, yield or FX data for {', '.join(missing[missing].index)}.")
    prices = monthly[STOCKS].copy()
    for ticker in prices:
        if ticker.endswith(".T"):
            prices[ticker] /= monthly["JPY=X"]
        elif ticker.endswith(".SW"):
            prices[ticker] /= monthly["CHF=X"]
        elif ticker.endswith((".DE", ".PA")):
            prices[ticker] *= monthly["EURUSD=X"]
    missing_final = prices.columns[prices.iloc[-1].isna()]
    if len(missing_final):
        raise BacktestError(f"Missing final-month prices for {', '.join(missing_final)}.")
    acwi = monthly[BENCHMARK].pct_change(fill_method=None)
    risk_free = (monthly[RISK_FREE] / 1200).shift(1)
    return prices, acwi, risk_free


def operating_prices(prices):
    result = prices.copy()
    for ticker, cutoff in SPAC_CUTOFFS.items():
        result.loc[result.index < cutoff, ticker] = np.nan
    return result


def select_portfolio(prices, date, top_n, lookback, sector_equal):
    momentum = (prices.shift(1) / prices.shift(lookback) - 1).loc[date]
    momentum = momentum.where(prices.loc[date].notna())
    rows, parts = [], []
    for sector, names in UNIVERSE.items():
        ranked = momentum.reindex(names).dropna().sort_values(ascending=False)
        chosen = ranked if top_n is None else ranked.iloc[:top_n]
        if not chosen.empty:
            weight = 1 / len(chosen) if sector_equal else 1.0
            parts.append(pd.Series(weight, index=chosen.index))
        for rank, (ticker, score) in enumerate(ranked.items(), start=1):
            rows.append((sector, ticker, names[ticker], score, rank))

    if not parts:
        raise BacktestError(f"No stocks were eligible on {date:%d %b %Y}.")
    weights = pd.concat(parts)
    weights /= weights.sum()
    ranking = pd.DataFrame(rows, columns=["Sector", "Ticker", "Company", "Momentum", "Rank"])
    ranking["Weight"] = ranking["Ticker"].map(weights).fillna(0.0)
    return weights, ranking


def net_of_cost(gross, traded, cost_bps):
    cost = traded * (cost_bps / 10_000)
    return np.expm1(np.log1p(gross) + np.log1p(-cost))


def run_backtest(prices, top_n=DEFAULT_TOP_N, lookback=DEFAULT_LOOKBACK,
                 cost_bps=DEFAULT_COST_BPS, sector_equal=False):
    monthly_returns = prices.pct_change(fill_method=None)
    dates = prices.index[(prices.index.month == 11) & (prices.index >= FIRST_SELECTION)]
    previous_weights = pd.Series(dtype=float)
    holdings, rankings, turnover = {}, {}, {}
    periods, sector_periods = [], []
    for i, date in enumerate(dates):
        weights, rankings[date] = select_portfolio(prices, date, top_n, lookback, sector_equal)
        holdings[date] = weights
        turnover[date] = weights.sub(previous_weights, fill_value=0).abs().sum()
        end = dates[i + 1] if i + 1 < len(dates) else prices.index[-1]
        period = monthly_returns.loc[date:end, weights.index].iloc[1:]
        if period.empty:
            continue
        missing = period.isna().any()
        if missing.any():
            raise BacktestError(
                f"Missing returns after {date:%d %b %Y} for {', '.join(missing[missing].index)}."
            )
        growth = np.exp(np.log1p(period).cumsum())
        value = growth.dot(weights)
        gross = value / value.shift(fill_value=1.0) - 1
        traded = pd.Series(0.0, index=period.index)
        traded.iloc[0] = turnover[date]
        net = net_of_cost(gross, traded, cost_bps)
        periods.append(pd.DataFrame({"gross": gross, "net": net, "traded": traded}))

        sleeves = {}
        for sector, names in UNIVERSE.items():
            sleeve_weights = weights[weights.index.isin(names)]
            if not sleeve_weights.empty:
                sleeve = growth[sleeve_weights.index].dot(sleeve_weights)
                sleeves[sector] = sleeve / sleeve.shift(fill_value=sleeve_weights.sum()) - 1
        sector_periods.append(pd.DataFrame(sleeves))
        previous_weights = weights * growth.iloc[-1] / value.iloc[-1]

    if not periods:
        raise BacktestError("The price history does not cover a full return month after the first selection.")
    return Backtest(pd.concat(periods), holdings, rankings, pd.Series(turnover), pd.concat(sector_periods))


def growth_of_one(returns):
    growth = np.exp(np.log1p(returns).cumsum())
    origin = pd.DataFrame(1.0, index=[FIRST_SELECTION], columns=returns.columns)
    return pd.concat([origin, growth]).rename_axis("Month end")


def active_return_t_stat(active):
    fit = sm.OLS(active, np.ones(len(active))).fit(cov_type="HAC", cov_kwds={"maxlags": 3})
    return float(fit.tvalues.iloc[0])


def measures(returns, market, risk_free):
    excess = returns - risk_free
    market_excess = market - risk_free
    active = returns - market
    tracking_error = np.sqrt(12) * active.std()
    wealth = growth_of_one(returns.to_frame()).iloc[:, 0]
    beta = excess.cov(market_excess) / market_excess.var()
    alpha = 12 * (excess.mean() - beta * market_excess.mean())
    alpha_t = np.nan
    information_ratio = np.nan
    if tracking_error > 0:
        fit = sm.OLS(excess, sm.add_constant(market_excess)).fit(
            cov_type="HAC", cov_kwds={"maxlags": 3}
        )
        alpha_t = fit.tvalues.iloc[0]
        information_ratio = 12 * active.mean() / tracking_error
    return pd.Series({
        "Average return": 12 * returns.mean(),
        "CAGR": wealth.iloc[-1] ** (12 / len(returns)) - 1,
        "Volatility": np.sqrt(12) * returns.std(),
        "Sharpe ratio": np.sqrt(12) * excess.mean() / excess.std(),
        "Maximum drawdown": (1 - wealth / wealth.cummax()).max(),
        "Beta": beta,
        "Alpha": alpha,
        "Alpha t-statistic": alpha_t,
        "Tracking error": tracking_error,
        "Information ratio": information_ratio,
    })
