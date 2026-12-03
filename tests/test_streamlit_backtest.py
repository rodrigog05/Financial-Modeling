"""Reproduce the backtest and Streamlit checks without external market data."""

import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd
import streamlit as st
from streamlit.testing.v1 import AppTest

from backtest import (
    BENCHMARK, FIRST_SELECTION, LAST_SELECTION, REQUIRED_TICKERS, RISK_FREE, STOCKS,
    UNIVERSE, BacktestError, growth_of_one, operating_prices, prepare_monthly, run_backtest,
)
from market_data import load_market_data

APP = Path(__file__).resolve().parents[1] / "streamlit_app.py"


def example_closes():
    dates = pd.date_range("2014-11-30", LAST_SELECTION, freq="ME")
    rng = np.random.default_rng(42)
    log_returns = rng.normal(0.01, 0.06, (len(dates), len(REQUIRED_TICKERS)))
    closes = pd.DataFrame(
        100 * np.exp(log_returns.cumsum(axis=0)), index=dates, columns=REQUIRED_TICKERS,
    )
    closes[RISK_FREE] = rng.uniform(0, 5, len(dates))
    # Give one sector three eligible stocks at the first rebalance and eight by the last.
    late_listings = list(UNIVERSE["Electrical & data-centre infrastructure"])[3:]
    closes.loc[dates < "2017-12-31", late_listings] = np.nan
    closes.loc[dates < "2020-06-30", "MP"] = np.nan
    return closes


class BacktestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.daily = example_closes()
        cls.prices, cls.acwi, cls.cash = prepare_monthly(cls.daily)

    def test_calendar_counts_and_weights(self):
        self.assertEqual(len(STOCKS), 32)
        self.assertEqual(len(set(STOCKS)), 32)
        result = run_backtest(self.prices)
        self.assertEqual(len(result.weights), 12)
        self.assertEqual(len(result.returns), 132)
        self.assertEqual(result.returns.index[0], pd.Timestamp("2015-12-31"))
        self.assertEqual(result.returns.index[-1], LAST_SELECTION)
        self.assertEqual(len(result.weights[FIRST_SELECTION]), 15)
        self.assertEqual(len(result.weights[LAST_SELECTION]), 16)
        for date, weights in result.weights.items():
            self.assertAlmostEqual(weights.sum(), 1)
            ranking = result.rankings[date]
            for _, sector in ranking.groupby("Sector"):
                picked = sector.loc[sector["Weight"] > 0, "Rank"]
                self.assertEqual(picked.tolist(), list(range(1, min(4, len(sector)) + 1)))
        np.testing.assert_allclose(result.weights[LAST_SELECTION], 1 / 16)
        self.assertEqual(result.returns.loc[LAST_SELECTION, "traded"], 0)
        growth = growth_of_one(result.returns[["net"]])
        self.assertEqual(growth.index[0], FIRST_SELECTION)
        self.assertEqual(growth.iloc[0, 0], 1)

    def test_portfolio_size_and_theme_weights(self):
        for top_n in (3, 4, 5):
            with self.subTest(top_n=top_n):
                result = run_backtest(self.prices, top_n=top_n)
                self.assertEqual(len(result.weights[LAST_SELECTION]), top_n * 4)
        theme = run_backtest(self.prices, top_n=None, sector_equal=True)
        for ranking in theme.rankings.values():
            self.assertTrue((ranking["Weight"] > 0).all())
            np.testing.assert_allclose(ranking.groupby("Sector")["Weight"].sum(), 0.25)
        self.assertEqual(len(theme.weights[LAST_SELECTION]), 32)

    def test_costs_only_reduce_net_returns_on_trade_months(self):
        baseline = run_backtest(self.prices, cost_bps=0)
        cost = run_backtest(self.prices, cost_bps=100)
        pd.testing.assert_series_equal(baseline.returns["gross"], cost.returns["gross"])
        pd.testing.assert_series_equal(baseline.turnover, cost.turnover)
        self.assertAlmostEqual(cost.turnover.loc[FIRST_SELECTION], 1)
        self.assertEqual(int((cost.returns["traded"] > 0).sum()), 11)
        np.testing.assert_allclose(
            1 + cost.returns["net"],
            (1 + baseline.returns["gross"]) * (1 - 0.01 * cost.returns["traded"]),
        )

    def test_future_prices_cannot_change_selections_or_returns_to_date(self):
        cutoff = pd.Timestamp("2020-11-30")
        original = run_backtest(self.prices)
        changed = self.prices.copy()
        after = changed.index > cutoff
        rng = np.random.default_rng(18)
        changed.loc[after] *= rng.uniform(0.8, 1.2, size=changed.loc[after].shape)
        rerun = run_backtest(changed)
        pd.testing.assert_frame_equal(original.returns.loc[:cutoff], rerun.returns.loc[:cutoff])
        pd.testing.assert_frame_equal(original.rankings[cutoff], rerun.rankings[cutoff])
        future_returns = original.returns.index > cutoff
        self.assertFalse(original.returns.loc[future_returns].equals(rerun.returns.loc[future_returns]))

    def test_currency_conversion_cash_lag_and_spac_cutoffs(self):
        date = LAST_SELECTION
        self.assertAlmostEqual(
            self.prices.at[date, "6954.T"], self.daily.at[date, "6954.T"] / self.daily.at[date, "JPY=X"],
        )
        self.assertAlmostEqual(
            self.prices.at[date, "ABBN.SW"], self.daily.at[date, "ABBN.SW"] / self.daily.at[date, "CHF=X"],
        )
        self.assertAlmostEqual(
            self.prices.at[date, "SU.PA"], self.daily.at[date, "SU.PA"] * self.daily.at[date, "EURUSD=X"],
        )
        self.assertAlmostEqual(self.cash.loc[date], self.daily[RISK_FREE].iloc[-2] / 1200)
        masked = operating_prices(self.prices)
        for ticker, last_spac, first_operating in [
            ("MP", "2020-10-31", "2020-11-30"), ("VRT", "2020-01-31", "2020-02-29"),
        ]:
            self.assertTrue(pd.notna(self.prices.at[last_spac, ticker]))
            self.assertTrue(pd.isna(masked.at[last_spac, ticker]))
            self.assertEqual(masked.at[first_operating, ticker], self.prices.at[first_operating, ticker])

    def test_download_retries_only_missing_tickers(self):
        incomplete = self.daily.drop(columns=BENCHMARK)
        with patch("market_data.fetch_closes", side_effect=[incomplete, self.daily[[BENCHMARK]]]) as fetch:
            prices, acwi, cash = load_market_data()
        self.assertEqual(fetch.call_args_list[1].args[0], [BENCHMARK])
        pd.testing.assert_frame_equal(prices, self.prices)
        pd.testing.assert_series_equal(acwi, self.acwi)
        pd.testing.assert_series_equal(cash, self.cash)


class StreamlitTests(unittest.TestCase):
    def setUp(self):
        st.cache_data.clear()
        self.market = prepare_monthly(example_closes())
        self.app = AppTest.from_file(str(APP), default_timeout=30)

    def assert_app_healthy(self):
        self.assertEqual(len(self.app.exception), 0, self.app.exception)
        self.assertEqual(len(self.app.error), 0, self.app.error)

    def test_scenario_controls_and_reset(self):
        with patch("market_data.load_market_data", return_value=self.market) as load:
            app = self.app.run()
            self.assert_app_healthy()
            initial = app.metric[0].value
            baseline_stats = app.tabs[0].dataframe[0].value
            app.slider(key="cost_bps").set_value(100).run()
            self.assert_app_healthy()
            self.assertLess(float(app.metric[0].value.rstrip("%")), float(initial.rstrip("%")))
            revised_stats = app.tabs[0].dataframe[0].value
            pd.testing.assert_series_equal(revised_stats["ACWI ETF"], baseline_stats["ACWI ETF"])
            pd.testing.assert_series_equal(revised_stats["Strategy · gross"], baseline_stats["Strategy · gross"])
            self.assertNotEqual(revised_stats.at["CAGR", "Sector-balanced universe · net"],
                                baseline_stats.at["CAGR", "Sector-balanced universe · net"])

            app.select_slider(key="top_n").set_value(5)
            app.select_slider(key="lookback").set_value(6)
            app.toggle(key="include_spacs").set_value(False)
            app.run()
            self.assert_app_healthy()
            holdings = app.tabs[1].dataframe
            self.assertEqual(holdings[0].value.at["Total", "Selected"], 20)
            self.assertEqual(len(holdings[1].value), 20)
            self.assertTrue(any("6–1" in caption.value for caption in app.tabs[1].caption))

            app.sidebar.button[0].click().run()
            self.assert_app_healthy()
            self.assertEqual(app.metric[0].value, initial)
            self.assertEqual(app.select_slider(key="lookback").value, 12)
            self.assertEqual(app.select_slider(key="top_n").value, 4)
            self.assertEqual(app.slider(key="cost_bps").value, 20)
            self.assertTrue(app.toggle(key="include_spacs").value)
            self.assertEqual(load.call_count, 1)

    def test_holdings_counts_and_filters(self):
        with patch("market_data.load_market_data", return_value=self.market):
            app = self.app.run()
            self.assert_app_healthy()
            counts = app.tabs[1].dataframe[0].value
            self.assertEqual(counts.at["Total", "Selected"], 16)
            for name in ("Candidates", "Eligible", "Selected"):
                self.assertTrue(pd.api.types.is_integer_dtype(counts[name]))
            self.assertEqual(len(app.tabs[1].dataframe[1].value), 16)
            self.assertTrue(any("indicative" in item.value for item in app.tabs[1].info))
            app.toggle(key="selected_only").set_value(False).run()
            self.assertEqual(len(app.tabs[1].dataframe[1].value), 32)
            app.tabs[1].selectbox[0].set_value(FIRST_SELECTION).run()
            self.assertEqual(app.tabs[1].dataframe[0].value.at["Total", "Selected"], 15)
            self.assertTrue(any("15 of a possible 16" in item.value for item in app.tabs[1].caption))
            app.multiselect(key="holdings_sectors").set_value([]).run()
            self.assert_app_healthy()
            self.assertTrue(any("No stocks match" in item.value for item in app.tabs[1].info))

    def test_provider_error_then_retry(self):
        with patch("market_data.load_market_data", side_effect=[BacktestError("Provider unavailable"), self.market]):
            app = self.app.run()
            self.assertEqual(app.error[0].value, "Provider unavailable")
            app.tabs[0].button[0].click().run()
            self.assert_app_healthy()
            self.assertEqual(len(app.metric), 4)
