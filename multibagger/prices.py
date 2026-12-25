"""Price windows from cached daily closes. No figure is invented."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from multibagger.rules import parse_iso


def close_on_or_before(points: list[list], on: date) -> tuple[str, float] | None:
    chosen = None
    target = on.isoformat()
    for day, close in points:
        if day <= target:
            chosen = (day, float(close))
        else:
            break
    return chosen


def window_return(points: list[list], start: date, end: date) -> dict[str, Any]:
    start_px = close_on_or_before(points, start)
    end_px = close_on_or_before(points, end)
    if start_px is None or end_px is None:
        return {"ok": False, "error": "Price missing on or before the window dates"}
    if start_px[1] <= 0:
        return {"ok": False, "error": "Start price is not positive"}
    # Require the end close to be reasonably near the requested end date.
    if parse_iso(end_px[0]) < end - timedelta(days=10):
        return {
            "ok": False,
            "error": f"Last close on or before {end.isoformat()} is {end_px[0]}, too far from the window end",
        }
    ret = end_px[1] / start_px[1] - 1.0
    return {
        "ok": True,
        "start_date": start_px[0],
        "end_date": end_px[0],
        "start_price": start_px[1],
        "end_price": end_px[1],
        "return": ret,
    }


def max_drawdown(points: list[list], start: date, end: date) -> float | None:
    window = [(d, c) for d, c in points if start.isoformat() <= d <= end.isoformat()]
    if len(window) < 2:
        return None
    peak = window[0][1]
    worst = 0.0
    for _, close in window:
        if close > peak:
            peak = close
        if peak > 0:
            dd = close / peak - 1.0
            if dd < worst:
                worst = dd
    return worst


def relative_strength(
    stock_points: list[list] | None,
    nifty_points: list[list] | None,
    as_of: date,
    years: int = 3,
) -> dict[str, Any]:
    if not stock_points:
        return {"error": "Stock price history missing"}
    if not nifty_points:
        return {"error": "Nifty price history missing"}
    start = date(as_of.year - years, as_of.month, as_of.day) if not (as_of.month == 2 and as_of.day == 29) else date(as_of.year - years, 2, 28)
    stock = window_return(stock_points, start, as_of)
    nifty = window_return(nifty_points, start, as_of)
    if not stock.get("ok") or not nifty.get("ok"):
        return {
            "error": stock.get("error") or nifty.get("error") or "Relative-strength window missing",
            "end_price": stock.get("end_price"),
        }
    return {
        "start_date": stock["start_date"],
        "end_date": stock["end_date"],
        "stock_return": stock["return"],
        "nifty_return": nifty["return"],
        "end_price": stock["end_price"],
        "drawdown": max_drawdown(stock_points, parse_iso(stock["start_date"]), parse_iso(stock["end_date"])),
    }


def forward_return(points: list[list] | None, as_of: date, hold_years: int) -> dict[str, Any]:
    if not points:
        return {"ok": False, "error": "Price history missing"}
    end = date(as_of.year + hold_years, as_of.month, as_of.day) if not (as_of.month == 2 and as_of.day == 29) else date(as_of.year + hold_years, 2, 28)
    last_day = parse_iso(points[-1][0])
    result = window_return(points, as_of, end)
    result["hold_end_requested"] = end.isoformat()
    result["complete"] = last_day >= end - timedelta(days=10) and result.get("ok")
    if not result.get("complete"):
        result["ok"] = False
        result["error"] = result.get("error") or f"Holding period to {end.isoformat()} is not finished in the price history (last close {points[-1][0]})"
    return result
