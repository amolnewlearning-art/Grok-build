"""NSE listing dates and the price path after the NSE listing date.

The listing file does not say whether a row is an IPO, a migration, or a
relisting. Dates are labeled as NSE listing dates. A missing file is not
replaced by the first Yahoo price.
"""

from __future__ import annotations

import csv
import io
from datetime import date, datetime
from typing import Any

from multibagger.prices import close_on_or_before, max_drawdown
from multibagger.rules import parse_iso

LISTING_URL = "https://archives.nseindia.com/content/equities/EQUITY_L.csv"
RECENT_UNIVERSE = "recent"
LISTING_YEAR_CHOICES = {1, 3, 5}


def parse_listing_date(raw: str) -> date | None:
    text = (raw or "").strip()
    if not text:
        return None
    for fmt in ("%d-%b-%Y", "%d-%B-%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _field(row: dict[str, str], name: str) -> str:
    if name in row and row[name] is not None:
        return str(row[name]).strip()
    for key, value in row.items():
        if key and key.strip().upper() == name.upper():
            return str(value or "").strip()
    return ""


def parse_listing_csv(text: str) -> list[dict[str, str]]:
    """Keep EQ rows with a parsed NSE listing date. Skip the rest."""
    reader = csv.DictReader(io.StringIO(text))
    rows = []
    for raw in reader:
        symbol = _field(raw, "SYMBOL")
        series = _field(raw, "SERIES")
        listed = parse_listing_date(_field(raw, "DATE OF LISTING"))
        if not symbol or series != "EQ" or listed is None:
            continue
        rows.append(
            {
                "symbol": symbol,
                "name": _field(raw, "NAME OF COMPANY"),
                "industry": "",
                "series": series,
                "nse_listing_date": listed.isoformat(),
            }
        )
    rows.sort(key=lambda item: (item["nse_listing_date"], item["symbol"]), reverse=True)
    return rows


def years_before(as_of: date, years: int) -> date:
    if as_of.month == 2 and as_of.day == 29:
        return date(as_of.year - years, 2, 28)
    return date(as_of.year - years, as_of.month, as_of.day)


def recent_listings(
    rows: list[dict[str, str]], as_of: date, listing_years: int
) -> list[dict[str, str]]:
    if listing_years not in LISTING_YEAR_CHOICES:
        raise ValueError("listing_years must be 1, 3, or 5")
    start = years_before(as_of, listing_years)
    chosen = []
    for row in rows:
        listed = parse_iso(row["nse_listing_date"])
        if listed > as_of or listed < start:
            continue
        chosen.append(row)
    chosen.sort(key=lambda item: (item["nse_listing_date"], item["symbol"]), reverse=True)
    return chosen


def first_close_on_or_after(
    points: list[list] | None, start: date, as_of: date
) -> tuple[str, float] | None:
    if not points:
        return None
    start_key = start.isoformat()
    end_key = as_of.isoformat()
    for day, close in points:
        if day < start_key:
            continue
        if day > end_key:
            break
        return day, float(close)
    return None


def listing_price_context(
    stock_points: list[list] | None,
    nifty_points: list[list] | None,
    listing_date: date,
    as_of: date,
    issue_price: float | None = None,
) -> dict[str, Any]:
    """Price path from the first available close on or after the NSE listing date.

    The first available close is not assumed to be the listing-day price.
    Issue price stays missing unless a filing supplied it.
    """
    context: dict[str, Any] = {
        "ok": False,
        "nse_listing_date": listing_date.isoformat(),
        "issue_price": issue_price,
        "error": None,
    }
    first = first_close_on_or_after(stock_points, listing_date, as_of)
    latest = close_on_or_before(stock_points or [], as_of)
    if first is None or latest is None:
        context["error"] = "No stock close on or after the NSE listing date and on or before the as-of date"
        return context
    if first[1] <= 0:
        context["error"] = "First available close is not positive"
        return context
    context.update(
        {
            "ok": True,
            "first_close_date": first[0],
            "first_close": first[1],
            "latest_close_date": latest[0],
            "latest_close": latest[1],
            "stock_return": latest[1] / first[1] - 1.0,
            "drawdown": max_drawdown(stock_points or [], parse_iso(first[0]), parse_iso(latest[0])),
        }
    )
    nifty_start = close_on_or_before(nifty_points or [], parse_iso(first[0]))
    nifty_end = close_on_or_before(nifty_points or [], as_of)
    if nifty_start and nifty_end and nifty_start[1] > 0:
        context["nifty_return"] = nifty_end[1] / nifty_start[1] - 1.0
        context["nifty_start_date"] = nifty_start[0]
        context["nifty_end_date"] = nifty_end[0]
    else:
        context["nifty_return"] = None
    return context
