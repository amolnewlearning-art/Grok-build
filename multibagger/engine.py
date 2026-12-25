"""Run the scanner and the backtest on cached public data."""

from __future__ import annotations

import statistics
from datetime import date, datetime, timezone
from typing import Any, Callable

from multibagger.fetch import fetch_company, fetch_prices, load_universe
from multibagger.prices import forward_return, relative_strength
from multibagger.rules import evaluate, parse_iso

Progress = Callable[[str, int, int, str], None]


def yahoo_symbol(nse_symbol: str) -> str:
    return nse_symbol + ".NS"


def _price_bundle(symbol: str, nifty_points: list, as_of: date) -> dict[str, Any]:
    stock = fetch_prices(yahoo_symbol(symbol))
    if not stock.get("ok"):
        return {"error": stock.get("error") or "Stock prices missing"}
    return relative_strength(stock.get("points"), nifty_points, as_of, years=3)


def run_scan(
    universe_name: str,
    as_of: date,
    require_price: bool,
    progress: Progress | None = None,
) -> dict[str, Any]:
    universe = load_universe(universe_name)
    nifty = fetch_prices("^NSEI")
    nifty_points = nifty.get("points") if nifty.get("ok") else None
    rows = []
    total = len(universe)
    for i, item in enumerate(universe, start=1):
        if progress:
            progress("scan", i, total, item["symbol"])
        company = fetch_company(item["symbol"])
        company["symbol"] = item["symbol"]
        if not company.get("name"):
            company["name"] = item["name"]
        price_info = _price_bundle(item["symbol"], nifty_points or [], as_of)
        row = evaluate(company, item["industry"], as_of, price_info, require_price)
        row["universe_name"] = item["name"]
        rows.append(row)

    rows.sort(key=_rank_key)
    passed = [r for r in rows if r["passed"]]
    return {
        "kind": "scan",
        "universe": universe_name,
        "as_of": as_of.isoformat(),
        "require_price": require_price,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "coverage": coverage_note(universe_name, len(universe)),
        "counts": {
            "scanned": len(rows),
            "passed": len(passed),
            "failed": len(rows) - len(passed),
            "source_missing": sum(1 for r in rows if any(c["name"] == "Source page" for c in r["checks"])),
        },
        "rows": rows,
        "nifty_price_ok": bool(nifty_points),
    }


def _rank_key(row: dict[str, Any]) -> tuple:
    cagr = None
    for check in row["checks"]:
        if check["name"] == "Earnings growth":
            cagr = (check.get("numbers") or {}).get("cagr")
    # Passes first, then higher profit CAGR. Missing CAGR sorts last.
    return (0 if row["passed"] else 1, -(cagr if isinstance(cagr, (int, float)) else -999), row["symbol"])


def run_backtest(
    universe_name: str,
    as_of: date,
    hold_years: int,
    require_price: bool,
    progress: Progress | None = None,
) -> dict[str, Any]:
    if hold_years not in {1, 3, 5}:
        raise ValueError("Holding period must be 1, 3, or 5 years")
    scan = run_scan(universe_name, as_of, require_price, progress)
    nifty = fetch_prices("^NSEI")
    nifty_fwd = forward_return(nifty.get("points") if nifty.get("ok") else None, as_of, hold_years)

    picks = []
    for row in scan["rows"]:
        if not row["passed"]:
            continue
        if progress:
            progress("backtest-prices", len(picks) + 1, max(scan["counts"]["passed"], 1), row["symbol"])
        stock = fetch_prices(yahoo_symbol(row["symbol"]))
        fwd = forward_return(stock.get("points") if stock.get("ok") else None, as_of, hold_years)
        excess = None
        if fwd.get("ok") and nifty_fwd.get("ok"):
            excess = fwd["return"] - nifty_fwd["return"]
        picks.append(
            {
                "symbol": row["symbol"],
                "name": row["name"],
                "industry": row["industry"],
                "forward": fwd,
                "nifty_return": nifty_fwd.get("return") if nifty_fwd.get("ok") else None,
                "excess": excess,
                "checks": row["checks"],
                "clues": row["clues"],
            }
        )

    finished = [p for p in picks if p["forward"].get("ok")]
    stock_rets = [p["forward"]["return"] for p in finished]
    excesses = [p["excess"] for p in finished if p["excess"] is not None]
    summary = {
        "picks": len(picks),
        "with_forward_price": len(finished),
        "missing_forward_price": len(picks) - len(finished),
        "median_stock_return": statistics.median(stock_rets) if stock_rets else None,
        "mean_stock_return": statistics.mean(stock_rets) if stock_rets else None,
        "nifty_return": nifty_fwd.get("return") if nifty_fwd.get("ok") else None,
        "median_excess": statistics.median(excesses) if excesses else None,
        "beat_nifty": sum(1 for p in finished if p["excess"] is not None and p["excess"] > 0),
        "nifty_window": {
            "ok": nifty_fwd.get("ok"),
            "start_date": nifty_fwd.get("start_date"),
            "end_date": nifty_fwd.get("end_date"),
            "error": nifty_fwd.get("error"),
            "return": nifty_fwd.get("return"),
        },
    }
    return {
        "kind": "backtest",
        "universe": universe_name,
        "as_of": as_of.isoformat(),
        "hold_years": hold_years,
        "require_price": require_price,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "coverage": scan["coverage"],
        "limits": [
            "Survivorship: the universe is today's index list. Companies that left the index, delisted, or failed are missing, so the past result is biased toward names that survived.",
            "Look-ahead: annual figures are the series shown on Screener today, which can include later restatements. A fiscal year is used only after a 75-day lag from its end date. Quarterly NPA is used only after a 45-day lag.",
            "NPA history on the public pages is only about the latest 13 quarters, so older as-of dates often cannot test lender asset quality. Those lenders do not pass on a guessed NPA.",
            "Historical capital adequacy is not on these pages. Today's CRAR is not applied to a past date.",
            "This backtest shows what the same rules would have selected and what prices did afterward. It does not predict future multibaggers.",
        ],
        "scan_counts": scan["counts"],
        "summary": summary,
        "picks": picks,
        "nifty": summary["nifty_window"],
    }


def coverage_note(universe_name: str, count: int) -> str:
    label = "Nifty 50" if universe_name == "nifty50" else "Nifty 500"
    return (
        f"Coverage is the current {label} ({count} names from the NSE index list), not every NSE stock. "
        "Fundamentals come from public Screener company pages. Prices and the Nifty come from Yahoo Finance daily closes. "
        "If a page or figure is missing, the scanner says so and does not fill it in."
    )


def parse_as_of(value: str | None) -> date:
    if not value:
        return date.today()
    return parse_iso(value)
