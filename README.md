# Indian multibagger research scanner

Research tool for Amol V. **Not investment advice.** A screen pass is not a recommendation, and the backtest does not predict future multibaggers.

The rules follow the project note on past Indian multibaggers:

- Several years of earnings growth, not one year. The screen uses a net-profit CAGR of at least 15% across 3 consecutive annual years, and profit up in at least 2 of those 3 years. A missing year is not treated as one year of growth. The 15% growth and 15% return cutoffs come from the HDFC Securities decade study cited in the note.
- Return on equity, or return on capital for non-lenders, that is at least 15% or clearly improving for two consecutive years.
- For lenders, bad-loan ratios, and capital adequacy when the page shows it. Debt-to-equity is not used as a lender gate.
- Valuation and promoter holding are shown as clues only.
- Price versus the Nifty is optional. A calm chart is not required. Drawdowns are shown only as context.

No volume or named chart-pattern rules are used. The note could not verify those.

## Run

```bash
python3 -m pip install -r requirements.txt
python3 app.py
```

Open http://127.0.0.1:5055

Use **Scanner** to rank the universe and open a row for the pass/fail reasons and the figures. Use **Backtest** to apply the same rules on a past date and compare later price returns with the Nifty.

The first Nifty 500 scan downloads public pages and can take several minutes. Later runs reuse `data/cache/`.

## Data coverage

- Universe: current Nifty 500 from the NSE index list, Nifty 50, or recent NSE listings. Recent listings are EQ rows from the NSE equity master `EQUITY_L.csv`, defaulting to an NSE listing date in the last 5 years. SME rows are left out. This is not every NSE stock.
- The date on a recent listing is the NSE listing date. It can be later than a BSE listing. The listing file does not say whether a row is an IPO, a migration, or a relisting.
- A figure from a period that ended before the NSE listing date is not treated as public before that listing date. Price since the first available close on or after that date is shown as context only. It does not pass or fail a stock.
- Issue price stays missing unless a filing or prospectus supplied it. This build does not store issue prices.
- A recent listing with fewer than four public annual profit years stays on the watch list. Its earnings check is missing. It is not treated as a pass.
- The recent-listing backtest uses today's NSE listing file, so names that later delisted are missing. That survivorship limit is shown with the result.
- Fundamentals: public Screener company pages (`screener.in`). Consolidated and standalone pages are both read. The page whose latest annual profit year is newer is used, because some consolidated pages stop years ago. Bank NPA is taken from the standalone page when that page has a newer NPA reading than the chosen page.
- Prices and the Nifty 50: Yahoo Finance daily closes, adjusted where Yahoo provides an adjusted close. If the NSE Yahoo symbol is missing, the BSE Yahoo symbol is tried and named in the price source.
- Annual figures are treated as public 75 days after the fiscal year end. Quarterly NPA and shareholding are treated as public 45 days after the period end.
- Public quarterly NPA history on these pages is short (about 13 quarters). Older backtest dates often cannot test lender asset quality. Those cases are marked missing, not filled in.
- Historical capital adequacy is not on the downloaded annual tables. A current CRAR is used only on a current scan, and only when the page shows it.
- Screener figures are a secondary compilation and can include later restatements. The backtest universe is today's index list, so it has survivorship bias.

If a figure is missing, the app says so and does not guess.
