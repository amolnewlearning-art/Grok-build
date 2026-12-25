"""Run the scanner and the backtest on cached public data."""

from __future__ import annotations

import statistics
from datetime import date, datetime, timezone
from typing import Any, Callable

from multibagger.fetch import fetch_company, fetch_prices, load_listing_rows, load_universe
from multibagger.listings import LISTING_YEAR_CHOICES, listing_price_context, recent_listings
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


def _universe_rows(universe_name: str, as_of: date, listing_years: int) -> list[dict[str, str]]:
    if universe_name == "recent":
        return recent_listings(load_listing_rows(), as_of, listing_years)
    return load_universe(universe_name)


def run_scan(
    universe_name: str,
    as_of: date,
    require_price: bool,
    progress: Progress | None = None,
    listing_years: int = 5,
) -> dict[str, Any]:
    if universe_name == "recent" and listing_years not in LISTING_YEAR_CHOICES:
        raise ValueError("listing_years must be 1, 3, or 5")
    universe = _universe_rows(universe_name, as_of, listing_years)
    nifty = fetch_prices("^NSEI")
    nifty_points = nifty.get("points") if nifty.get("ok") else None
    rows = []
    total = len(universe)
    recent = universe_name == "recent"
    for i, item in enumerate(universe, start=1):
        if progress:
            progress("scan", i, total, item["symbol"])
        company = fetch_company(item["symbol"])
        company["symbol"] = item["symbol"]
        if not company.get("name"):
            company["name"] = item["name"]
        stock = fetch_prices(yahoo_symbol(item["symbol"]))
        if stock.get("ok"):
            price_info = relative_strength(stock.get("points"), nifty_points or [], as_of, years=3)
        else:
            price_info = {"error": stock.get("error") or "Stock prices missing"}
        listing_date = None
        listing_context = None
        if recent:
            listing_date = parse_iso(item["nse_listing_date"])
            listing_context = listing_price_context(
                stock.get("points") if stock.get("ok") else None,
                nifty_points,
                listing_date,
                as_of,
                issue_price=None,
            )
        row = evaluate(
            company,
            item.get("industry") or "",
            as_of,
            price_info,
            require_price,
            listing_date=listing_date,
            listing_context=listing_context,
        )
        row["universe_name"] = item["name"]
        rows.append(row)

    if recent:
        _watch_sort(rows)
    else:
        rows.sort(key=_rank_key)
    passed = [r for r in rows if r["passed"]]
    missing_growth = [
        r
        for r in rows
        if any(c["name"] == "Earnings growth" and c["status"] == "missing" for c in r["checks"])
    ]
    return {
        "kind": "scan",
        "universe": universe_name,
        "as_of": as_of.isoformat(),
        "require_price": require_price,
        "listing_years": listing_years if recent else None,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "coverage": coverage_note(universe_name, len(universe), listing_years),
        "counts": {
            "scanned": len(rows),
            "passed": len(passed),
            "failed": len(rows) - len(passed),
            "source_missing": sum(1 for r in rows if any(c["name"] == "Source page" for c in r["checks"])),
            "earnings_missing": len(missing_growth),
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


def _watch_business_order(row: dict[str, Any]) -> int:
    growth = next((c for c in row["checks"] if c["name"] == "Earnings growth"), None)
    status = (growth or {}).get("status")
    if row.get("passed"):
        return 0
    if status == "missing":
        return 1
    return 2


def _watch_sort(rows: list[dict[str, Any]]) -> None:
    # Newest NSE listing first. Within a date: pass, then missing history, then fail.
    # The size of the first price rise is not a sort key.
    rows.sort(key=lambda row: row["symbol"])
    rows.sort(key=_watch_business_order)
    rows.sort(key=lambda row: row.get("nse_listing_date") or "", reverse=True)


def run_backtest(
    universe_name: str,
    as_of: date,
    hold_years: int,
    require_price: bool,
    progress: Progress | None = None,
    listing_years: int = 5,
) -> dict[str, Any]:
    if hold_years not in {1, 3, 5}:
        raise ValueError("Holding period must be 1, 3, or 5 years")
    scan = run_scan(universe_name, as_of, require_price, progress, listing_years=listing_years)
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
                "nse_listing_date": row.get("nse_listing_date"),
                "listing_age_days": row.get("listing_age_days"),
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
        "listing_years": listing_years if universe_name == "recent" else None,
        "limits": _backtest_limits(universe_name),
        "scan_counts": scan["counts"],
        "summary": summary,
        "picks": picks,
        "nifty": summary["nifty_window"],
    }


def _backtest_limits(universe_name: str) -> list[str]:
    if universe_name == "recent":
        survivorship = (
            "Survivorship: the recent-listing universe is today's NSE equity master. "
            "Names that later delisted are missing, so the past result is biased toward names that stayed listed."
        )
    else:
        survivorship = (
            "Survivorship: the universe is today's index list. Companies that left the index, delisted, or failed are missing, so the past result is biased toward names that survived."
        )
    limits = [
        survivorship,
        "Look-ahead: annual figures are the series shown on Screener today, which can include later restatements. A fiscal year is used only after a 75-day lag from its end date. Quarterly NPA is used only after a 45-day lag.",
        "NPA history on the public pages is only about the latest 13 quarters, so older as-of dates often cannot test lender asset quality. Those lenders do not pass on a guessed NPA.",
        "Historical capital adequacy is not on these pages. Today's CRAR is not applied to a past date.",
        "This backtest shows what the same rules would have selected and what prices did afterward. It does not predict future multibaggers.",
    ]
    if universe_name == "recent":
        limits.insert(
            2,
            "NSE listing date: DATE OF LISTING is the NSE date, which can be later than a BSE listing. A figure from a period that ended before that NSE date is not treated as public before the NSE listing date. The listing-date file does not say whether a row is an IPO, a migration, or a relisting.",
        )
        limits.insert(
            3,
            "Price since listing is shown as context. It does not pass or fail a stock. Issue price stays missing unless a filing supplied it.",
        )
    return limits


def coverage_note(universe_name: str, count: int, listing_years: int = 5) -> str:
    if universe_name == "recent":
        return (
            f"Coverage is NSE EQ rows whose NSE listing date falls in the {listing_years} years up to the as-of date "
            f"({count} names from the NSE equity master). This is not every NSE stock, and SME rows are left out. "
            "The NSE listing date can be later than a BSE listing. The file does not say whether a row is an IPO, a migration, or a relisting. "
            "Fundamentals come from public Screener company pages. Prices and the Nifty come from Yahoo Finance daily closes. "
            "A short earnings history stays visible and is marked missing. Price since listing is context only. "
            "If a page or figure is missing, the scanner says so and does not fill it in."
        )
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
