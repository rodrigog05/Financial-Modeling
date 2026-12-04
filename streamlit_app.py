"""Interactive companion to the Supply Chain Detective backtest."""

import logging

import numpy as np
import pandas as pd
import plotly.express as px
import streamlit as st

from backtest import (
    DEFAULT_COST_BPS, DEFAULT_LOOKBACK, DEFAULT_TOP_N, UNIVERSE, BacktestError,
    active_return_t_stat, growth_of_one, measures, operating_prices, run_backtest,
)
from market_data import load_market_data

STRATEGY = "Strategy · net"
GROSS = "Strategy · gross"
THEME = "Sector-balanced universe · net"
MARKET = "ACWI ETF"
COLORS = {STRATEGY: "#65E4C5", GROSS: "#62A5A9", THEME: "#F4BD70", MARKET: "#A6B7F9"}
LOG = logging.getLogger(__name__)

st.set_page_config(page_title="Supply Chain Detective", page_icon="📈", layout="wide")


@st.cache_data(ttl=6 * 60 * 60, show_spinner="Loading adjusted closes from Yahoo Finance…")
def cached_market_data():
    return load_market_data()


@st.cache_data(max_entries=32, show_spinner=False)
def scenario(prices, lookback, top_n, cost_bps, include_spacs):
    if not include_spacs:
        prices = operating_prices(prices)
    return (
        run_backtest(prices, top_n, lookback, cost_bps),
        run_backtest(prices, None, lookback, cost_bps, sector_equal=True),
    )


def line_chart(data, ylabel, percent=False, log=False):
    data = data.rename_axis("Month end")
    fig = px.line(
        data, labels={"value": ylabel, "variable": "Series"},
        color_discrete_map=COLORS, log_y=log,
    )
    fig.update_layout(
        height=385, hovermode="x unified", legend=dict(orientation="h", y=1.08, title=None),
        margin=dict(l=5, r=10, t=42, b=8),
    )
    fig.update_yaxes(tickformat=".0%" if percent else None)
    fig.update_traces(hovertemplate="%{y:.2%}" if percent else "%{y:.2f}")
    st.plotly_chart(fig, width="stretch", config={"displaylogo": False})


def metrics_table(stats):
    percentage = {
        "Average return", "CAGR", "Volatility", "Maximum drawdown", "Alpha", "Tracking error",
    }
    return pd.DataFrame({
        name: [
            "—" if pd.isna(value) else format(value, ".2%" if metric in percentage else ".2f")
            for metric, value in column.items()
        ]
        for name, column in stats.items()
    }, index=stats.index).rename(
        index={"Average return": "Annualized average return"},
    ).rename_axis("Measure")


def show_performance(returns, risk_free):
    stats = pd.DataFrame({name: measures(returns[name], returns[MARKET], risk_free) for name in returns})
    net = stats[STRATEGY]
    cards = st.columns(4)
    cards[0].metric("Strategy CAGR", f"{net['CAGR']:.2%}", f"{100 * (net['CAGR'] - stats.at['CAGR', MARKET]):+.2f} pp vs ACWI",
                    border=True)
    cards[1].metric("Strategy Sharpe", f"{net['Sharpe ratio']:.2f}", border=True)
    cards[2].metric("Maximum drawdown", f"{net['Maximum drawdown']:.2%}", border=True)
    cards[3].metric("Market beta", f"{net['Beta']:.2f}", border=True)
    st.caption(
        f"CAGR: **{net['CAGR']:.2%} strategy** · "
        f"**{stats.at['CAGR', THEME]:.2%} sector-balanced universe** · "
        f"**{stats.at['CAGR', MARKET]:.2%} ACWI ETF**"
    )
    panel, scale = st.columns([4, 1], vertical_alignment="center")
    panel.subheader("Growth of $1")
    log = scale.toggle("Log scale")
    wealth = growth_of_one(returns)
    line_chart(wealth, "Value of $1", log=log)
    st.caption(
        f"All series begin at $1 on {wealth.index[0]:%d %b %Y}. "
        f"{len(returns)} monthly returns from {returns.index[0]:%b %Y} to {returns.index[-1]:%b %Y}."
    )

    st.subheader("Risk and return")
    st.dataframe(metrics_table(stats), width="stretch")
    active = returns[STRATEGY] - returns[THEME]
    active_t = active_return_t_stat(active)
    gap = net["CAGR"] - stats.at["CAGR", THEME]
    st.write(
        f"The strategy’s compound return differs from the sector-balanced universe by "
        f"**{100 * gap:+.2f} percentage points per year**. The Newey–West t-statistic for their "
        f"mean monthly return difference is **{active_t:.2f}**."
    )
    if abs(active_t) < 1.96:
        st.caption("The mean monthly return difference is within 1.96 standard errors of zero.")
    st.write(
        f"Against ACWI, the strategy has **{net['Beta']:.2f} beta** and "
        f"**{net['Alpha']:+.2%} annualized alpha** (t-statistic **{net['Alpha t-statistic']:.2f}**). "
        "Use the t-statistic to judge how clearly the sample distinguishes alpha from zero."
    )
    st.subheader("Drawdowns")
    line_chart(wealth.div(wealth.cummax()) - 1, "Drawdown from peak", percent=True)
    st.download_button("Download monthly returns (CSV)", returns.to_csv(index_label="Month end"),
                       "monthly_returns.csv", "text/csv")


def show_holdings(result, lookback, top_n):
    date = st.selectbox("November rebalance", sorted(result.rankings, reverse=True),
                        format_func=lambda value: value.strftime("%d %b %Y"))
    ranking = result.rankings[date]
    held = ranking[ranking["Weight"] > 0]
    counts = pd.DataFrame({
        "Candidates": pd.Series({sector: len(names) for sector, names in UNIVERSE.items()}),
        "Eligible": ranking.groupby("Sector").size().reindex(UNIVERSE, fill_value=0),
        "Selected": held.groupby("Sector").size().reindex(UNIVERSE, fill_value=0),
        "Portfolio weight": held.groupby("Sector")["Weight"].sum().reindex(UNIVERSE, fill_value=0),
    }).rename_axis("Sector")
    counts.loc["Total"] = counts.sum().to_dict()
    counts = counts.astype({"Candidates": int, "Eligible": int, "Selected": int})
    st.subheader("Selection by sector")
    st.dataframe(
        counts, width="stretch",
        column_config={"Portfolio weight": st.column_config.NumberColumn(format="percent")},
    )
    target = top_n * len(UNIVERSE)
    if len(held) < target:
        st.caption(
            f"{len(held)} of a possible {target} stocks were selected. "
            "Some sectors had too few eligible stocks at this rebalance."
        )
    if date >= result.returns.index[-1]:
        st.info("The final rebalance is indicative. Its holdings have no subsequent return in this sample.")

    st.subheader("Stock rankings")
    sectors = st.multiselect("Sectors", list(UNIVERSE), default=list(UNIVERSE), key="holdings_sectors")
    selected_only = st.toggle("Selected stocks only", value=True, key="selected_only")
    table = ranking[ranking["Sector"].isin(sectors)]
    if selected_only:
        table = table[table["Weight"] > 0]
    st.caption(
        f"Showing {len(table)} of {len(ranking)} eligible stocks. "
        f"Momentum is the {lookback}–1 month USD price change."
    )
    if table.empty:
        st.info("No stocks match these filters. Add a sector or turn off Selected stocks only.")
        return
    fig = px.bar(
        table, x="Momentum", y="Ticker", color="Sector", orientation="h",
        hover_name="Company", labels={"Momentum": "USD momentum", "Ticker": ""},
        color_discrete_sequence=["#65E4C5", "#F4BD70", "#A6B7F9", "#F2A7B0"],
        category_orders={"Sector": list(UNIVERSE)},
    )
    fig.update_xaxes(tickformat=".0%")
    fig.update_yaxes(autorange="reversed")
    fig.update_layout(height=max(340, 26 * len(table) + 60), legend_title_text="")
    st.plotly_chart(fig, width="stretch", config={"displaylogo": False})
    st.dataframe(
        table, hide_index=True, width="stretch",
        column_config={
            "Momentum": st.column_config.NumberColumn(format="percent"),
            "Weight": st.column_config.NumberColumn(format="percent"),
        },
    )
    st.download_button("Download displayed rankings (CSV)", table.to_csv(index=False),
                       f"rankings_{date:%Y-%m-%d}.csv", "text/csv")


def show_implementation(result, returns, cost_bps):
    st.subheader("December to November returns")
    year = returns.index.year + (returns.index.month == 12).astype(int)
    annual = (1 + returns).groupby(year).prod() - 1
    annual.index = [f"Dec {end - 1} – Nov {end}" for end in annual.index]
    st.dataframe(annual.style.format("{:.2%}"), width="stretch")
    st.subheader("Turnover and trading costs")
    turnover = result.turnover.to_frame("Buys + sells")
    turnover["One-way turnover"] = turnover["Buys + sells"] / 2
    turnover["Cost at rebalance"] = turnover["Buys + sells"] * cost_bps / 10_000
    turnover["Included in backtest"] = turnover.index < result.returns.index[-1]
    turnover.index = turnover.index.strftime("%d %b %Y")
    st.dataframe(turnover.style.format({
        col: "{:.2%}" for col in ["Buys + sells", "One-way turnover", "Cost at rebalance"]
    }), width="stretch")
    st.caption(
        "Initial purchases count toward traded value. Trading drag is applied in the first holding "
        "month. The final row shows the indicative trade and its estimated cost."
    )
    st.subheader("Sector return correlations")
    st.dataframe(result.sleeves.corr().style.format("{:.2f}", na_rep="—"), width="stretch")
    st.caption("Positive correlations show where sector sleeves tended to rise and fall together.")


def show_methodology():
    st.subheader("Investor profile")
    st.write(
        "This USD portfolio illustrates a long-horizon thematic allocation for an investor who can "
        "tolerate large drawdowns and already holds a diversified core portfolio. Its four sectors "
        "cover chips, critical materials, electrical infrastructure, and factory automation."
    )
    st.subheader("Allocation and benchmarks")
    st.write(
        "The candidate universe has 32 stocks, eight per sector. "
        "At each November month-end, stocks with prices at t, t−1 and t−L are ranked within their "
        "sector by P(t−1) / P(t−L) − 1. The top names get equal stock weights and drift until "
        "the next rebalance. The default holds 16 stocks at 6.25% each when every sector supplies "
        "four eligible names. The sector-balanced universe holds every eligible stock, starting "
        "with 25% per sector and equal weights within each sector, using the same cost and eligibility "
        "settings. The global market benchmark is the dividend-adjusted ACWI ETF."
    )
    st.subheader("Data and calculations")
    st.write(
        "Yahoo Finance via yfinance supplies daily prices from 1 Nov 2014 through 30 Nov 2026, "
        "adjusted for splits and dividends. Each instrument uses its last available close each "
        "month. JPY, CHF and EUR listings are translated to USD using month-end exchange rates. "
        "Monthly risk-free returns use the prior month-end 13-week US Treasury bill yield "
        "(^IRX), divided by 100 and by 12. Trading cost is the cost rate times buys plus sells. "
        "Net growth in a rebalance month is gross growth multiplied by one minus that cost."
    )
    st.markdown(
        "- **Average return and CAGR** show annualized arithmetic and compounded historical returns.\n"
        "- **Volatility and maximum drawdown** show annualized monthly return variability and the "
        "largest peak-to-trough loss.\n"
        "- **Sharpe ratio** shows excess return over cash per unit of excess-return volatility.\n"
        "- **Beta and alpha** show sensitivity and annualized intercept against ACWI using monthly "
        "excess returns. Beta is measured at monthly frequency. Alpha t-statistics use "
        "Newey–West errors with three lags.\n"
        "- **Tracking error and information ratio** show annualized active-return variability "
        "and annualized active return per unit of that variability, both against ACWI."
    )
    st.subheader("Risks and limitations")
    st.write(
        "The candidate universe was assembled in 2026 and carries survivorship and selection bias. "
        "All four sectors are exposed to AI infrastructure spending. Momentum reversals, unhedged "
        "currencies, short listing histories, and a single historical sample limit what the results "
        "can tell an investor. The model assumes closing-price execution and omits taxes, market "
        "impact, and trading-lot constraints. The SPAC setting removes the predecessor histories "
        "of Vertiv and MP Materials from both strategy and theme benchmark."
    )


def reset_assumptions():
    st.session_state.update(
        lookback=DEFAULT_LOOKBACK, top_n=DEFAULT_TOP_N,
        cost_bps=DEFAULT_COST_BPS, include_spacs=True,
    )


def main():
    st.title("Supply Chain Detective")
    st.caption("FINANCIAL MODELING 2270  /  USD  /  DEC 2015 – NOV 2026")
    st.write("Explore an annual momentum portfolio of companies supplying AI and industrial infrastructure.")
    with st.sidebar:
        st.header("Backtest assumptions")
        st.caption("Change an assumption to recalculate the backtest. The ACWI ETF stays the same.")
        lookback = st.select_slider("Momentum lookback", options=[6, 9, 12], value=DEFAULT_LOOKBACK,
                                    format_func=lambda months: f"{months}–1 months", key="lookback",
                                    help="Skips the most recent month. Also sets eligibility for the theme benchmark.")
        top_n = st.select_slider("Maximum stocks per sector", options=[3, 4, 5], value=DEFAULT_TOP_N,
                                 key="top_n", help="Limits the strategy holdings in each sector. "
                                 "The theme benchmark holds all eligible stocks.")
        cost = st.slider("Trading cost per side (bps)", 0, 100, DEFAULT_COST_BPS, step=1,
                         key="cost_bps", help="Applies to purchases and sales in both portfolios. "
                         "100 basis points equal 1%.")
        st.caption(f"{cost} bps = {cost / 100:.2f}% per side")
        include_spacs = st.toggle("Include SPAC price history", value=True, key="include_spacs",
                                  help="Includes the predecessor histories of Vertiv and MP Materials "
                                  "in both portfolios.")
        st.button("Reset to notebook defaults", on_click=reset_assumptions, width="stretch")

    performance, holdings, implementation, methodology = st.tabs(
        ["Performance", "Holdings", "Implementation", "Methodology"]
    )
    with methodology:
        show_methodology()
    with performance:
        try:
            prices, acwi, cash = cached_market_data()
            result, theme = scenario(prices, lookback, top_n, cost, include_spacs)
            returns = pd.DataFrame({
                STRATEGY: result.returns["net"], GROSS: result.returns["gross"],
                THEME: theme.returns["net"], MARKET: acwi.reindex(result.returns.index),
            })
            cash = cash.reindex(returns.index)
            if returns.isna().any().any() or cash.isna().any():
                raise BacktestError("Portfolio, benchmark and risk-free series do not cover the same return months.")
        except Exception as error:
            if isinstance(error, BacktestError):
                st.error(str(error))
            else:
                LOG.exception("Backtest data could not be loaded")
                st.error("The app could not load market data. Try again in a moment.")
            st.button("Retry market data", on_click=cached_market_data.clear)
            unavailable = "Results are unavailable until market data loads. See the Performance tab."
            with holdings:
                st.info(unavailable)
            with implementation:
                st.info(unavailable)
            return
        show_performance(returns, cash)
    with holdings:
        show_holdings(result, lookback, top_n)
    with implementation:
        show_implementation(result, returns, cost)


if __name__ == "__main__":
    main()
