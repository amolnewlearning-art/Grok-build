"""Parse figures copied from public pages. Missing stays missing."""

from __future__ import annotations


def parse_number(text: str | None) -> float | None:
    if text is None:
        return None
    raw = (
        str(text)
        .replace("\xa0", " ")
        .replace(",", "")
        .replace("%", "")
        .replace("₹", "")
        .strip()
    )
    if raw in {"", "-", "—", "–", "NA", "N/A"}:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


def cagr(start: float | None, end: float | None, years: float) -> float | None:
    """Compound annual growth. Undefined when the start is not positive."""
    if start is None or end is None or years <= 0:
        return None
    if start <= 0 or end <= 0:
        return None
    return (end / start) ** (1.0 / years) - 1.0


def pct(value: float | None, digits: int = 1) -> str:
    if value is None:
        return "missing"
    return f"{value * 100:.{digits}f}%"


def num(value: float | None, digits: int = 2) -> str:
    if value is None:
        return "missing"
    if abs(value) >= 100:
        return f"{value:,.{0}f}" if digits == 0 else f"{value:,.{digits}f}"
    return f"{value:,.{digits}f}"
