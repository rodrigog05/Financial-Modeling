# Supply Chain Detective

A Streamlit companion to the 2270 Financial Modeling group's **Supply Chain Detective** backtest notebook (v6). It simulates an annual, equal-weight stock momentum strategy and compares it with a sector-balanced candidate universe and the iShares MSCI ACWI ETF.

## Run locally

Use Python 3.12 and an internet connection to Yahoo Finance.

```bash
python -m pip install -r requirements.txt
python -m streamlit run streamlit_app.py
```

The app downloads split- and dividend-adjusted closes for 1 Nov 2014 through 30 Nov 2026 via yfinance. It converts the non-USD listings using month-end exchange rates. The first selection is on 30 Nov 2015 and portfolio returns run from Dec 2015 through Nov 2026. Data is cached for six hours. If a Yahoo Finance request fails, use **Retry market data**.

## Explore scenarios

The sidebar starts at the notebook's settings of 12–1 month momentum, four stocks per sector, 20 basis points on each side traded, and SPAC history included. Change an assumption to recalculate portfolio results. Portfolio size applies to the strategy, while lookback controls eligibility for both portfolios and costs apply to both. The ACWI ETF is independent of the sidebar controls.

- **Reset to notebook defaults** restores the four sidebar assumptions in one click.
- **Performance** shows growth of $1, risk and return measures, a comparison with the sector-balanced universe, and drawdowns.
- **Holdings** shows candidate, eligible, and selected counts for each sector alongside stock rankings and allocations. Changing the date or filters changes the holdings view. Some sectors can have fewer eligible stocks than the selected maximum. The final selection is indicative.
- **Implementation** shows holding-period returns, two-sided traded value, turnover, trading costs, and sector correlations.
- **Methodology** documents the investor profile, source data, timing, formulas and risks. The four sectors and their stocks were selected with hindsight.

## Run the regression tests

After installing the requirements, run the suite from the repository root.

```bash
python -m unittest discover -s tests -v
```

The tests use deterministic price histories and a mocked provider, so they run without Yahoo Finance. They cover counts, allocation weights, timing, costs, currency conversion, sidebar controls, holdings filters, and recovery after a failed download.

## Deploy later on Streamlit Community Cloud

In [Streamlit Community Cloud](https://share.streamlit.io/), create an app from `rodrigog05/Financial-Modeling`, choose the branch containing the app, and enter `streamlit_app.py` as the entry point. Select Python 3.12 in Advanced settings. Dependencies are declared in `requirements.txt` and the app uses no secrets. See the [Streamlit deployment guide](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/deploy).

For the optional assignment component, the brief calls for the deployed app and GitHub URLs in both the prospectus and notebook, with access for graders. Describe the AI assistance used for the app and how the group checked it in your project disclosure.
