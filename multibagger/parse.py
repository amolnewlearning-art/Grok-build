"""Parse a Screener company page into dated series. Blank cells stay blank."""

from __future__ import annotations

import re
from typing import Any

from bs4 import BeautifulSoup

from multibagger.numbers import parse_number

LABEL_ALIASES = {
    "sales": "sales",
    "revenue": "revenue",
    "net profit": "net_profit",
    "eps in rs": "eps",
    "equity capital": "equity_capital",
    "reserves": "reserves",
    "roce %": "roce",
    "roe %": "roe",
    "gross npa %": "gross_npa",
    "net npa %": "net_npa",
    "financing profit": "financing_profit",
    "financing margin %": "financing_margin",
    "promoters": "promoters",
}


def _clean_label(text: str) -> str:
    text = text.replace("\xa0", " ").replace("+", " ")
    text = re.sub(r"\s+", " ", text).strip().lower()
    return text


def _section_table(soup: BeautifulSoup, section_id: str):
    section = soup.find(id=section_id)
    if section is None:
        return None
    return section.find("table", class_="data-table")


def parse_dated_table(table) -> dict[str, dict[str, float | None]]:
    if table is None:
        return {}
    header_cells = table.select("thead th")
    dates: list[str | None] = []
    for th in header_cells[1:]:
        dates.append(th.get("data-date-key"))
    rows: dict[str, dict[str, float | None]] = {}
    for tr in table.select("tbody tr"):
        cells = tr.find_all("td")
        if not cells:
            continue
        label = LABEL_ALIASES.get(_clean_label(cells[0].get_text(" ", strip=True)))
        if not label:
            continue
        series: dict[str, float | None] = {}
        for date_key, cell in zip(dates, cells[1:]):
            if not date_key or date_key == "TTM":
                continue
            series[date_key] = parse_number(cell.get_text(" ", strip=True))
        # Prefer the first occurrence (annual shareholding can repeat promoters).
        if label not in rows:
            rows[label] = series
        elif label == "promoters":
            # Keep the longer annual history when both quarterly and yearly tables exist.
            if len(series) > len(rows[label]):
                rows[label] = series
    return rows


def parse_top_ratios(soup: BeautifulSoup) -> dict[str, float | None]:
    out: dict[str, float | None] = {}
    box = soup.find(id="top-ratios")
    if box is None:
        return out
    for item in box.select("li"):
        name_el = item.select_one(".name")
        if name_el is None:
            continue
        name = re.sub(r"\s+", " ", name_el.get_text(" ", strip=True)).strip().lower()
        number_el = item.select_one(".number")
        value = parse_number(number_el.get_text(" ", strip=True) if number_el else item.get_text(" ", strip=True))
        if name == "stock p/e":
            out["pe"] = value
        elif name == "roe":
            out["roe"] = value
        elif name == "roce":
            out["roce"] = value
        elif name == "current price":
            out["price"] = value
        elif name == "market cap":
            out["market_cap_cr"] = value
    return out


def parse_shareholding(soup: BeautifulSoup) -> dict[str, dict[str, float | None]]:
    section = soup.find(id="shareholding")
    if section is None:
        return {}
    quarterly: dict[str, float | None] = {}
    annual: dict[str, float | None] = {}
    for table in section.find_all("table", class_="data-table"):
        parsed = parse_dated_table(table)
        promoters = parsed.get("promoters") or {}
        if not promoters:
            continue
        dates = sorted(promoters)
        # Quarterly keys are not only March.
        if any(not d.endswith("-03-31") for d in dates):
            quarterly = promoters
        else:
            annual = promoters
    return {"promoters_quarterly": quarterly, "promoters_annual": annual}


def parse_latest_crar(soup: BeautifulSoup) -> dict[str, Any]:
    """Current CRAR from the peer snapshot, when the page shows one.

    This is a latest figure, not a historical series.
    """
    for table in soup.find_all("table"):
        headers = table.find_all("th")
        crar_idx = None
        for idx, header in enumerate(headers):
            label = header.get_text(" ", strip=True)
            if label.startswith("CRAR") or "Capital adequacy" in label:
                crar_idx = idx
                break
        if crar_idx is None:
            continue
        rows = table.find_all("tr")
        if len(rows) < 2:
            continue
        cells = rows[1].find_all(["td", "th"])
        if crar_idx >= len(cells):
            continue
        text = cells[crar_idx].get_text(" ", strip=True)
        # Cell text looks like "22% Capital adequacy ratio · Mar 2026 Source"
        match = re.search(r"(-?\d+(?:\.\d+)?)\s*%", text)
        asof = None
        asof_match = re.search(
            r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{4}", text
        )
        if asof_match:
            asof = asof_match.group(0)
        if not match:
            return {"crar_latest": None, "crar_asof": asof, "crar_text": text}
        return {"crar_latest": float(match.group(1)), "crar_asof": asof, "crar_text": text}
    return {"crar_latest": None, "crar_asof": None}


def parse_company_page(html: str, basis: str) -> dict[str, Any]:
    soup = BeautifulSoup(html, "html.parser")
    profit = parse_dated_table(_section_table(soup, "profit-loss"))
    balance = parse_dated_table(_section_table(soup, "balance-sheet"))
    ratios = parse_dated_table(_section_table(soup, "ratios"))
    quarters = parse_dated_table(_section_table(soup, "quarters"))
    holding = parse_shareholding(soup)
    top = parse_top_ratios(soup)
    crar = parse_latest_crar(soup)
    name = None
    heading = soup.find("h1")
    if heading:
        name = heading.get_text(" ", strip=True)
    return {
        "basis": basis,
        "name": name,
        "top": top,
        "net_profit": profit.get("net_profit") or {},
        "eps": profit.get("eps") or {},
        "sales": profit.get("sales") or profit.get("revenue") or {},
        "equity_capital": balance.get("equity_capital") or {},
        "reserves": balance.get("reserves") or {},
        "roce": ratios.get("roce") or {},
        "roe": ratios.get("roe") or {},
        "gross_npa": quarters.get("gross_npa") or {},
        "net_npa": quarters.get("net_npa") or {},
        "financing_profit": profit.get("financing_profit") or quarters.get("financing_profit") or {},
        "promoters_quarterly": holding.get("promoters_quarterly") or {},
        "promoters_annual": holding.get("promoters_annual") or {},
        "has_npa_row": bool(quarters.get("gross_npa") or quarters.get("net_npa")),
        "has_financing_row": bool(profit.get("financing_profit") or quarters.get("financing_margin")),
        "crar_latest": crar.get("crar_latest"),
        "crar_asof": crar.get("crar_asof"),
    }


def series_has_value(series: dict[str, float | None]) -> bool:
    return any(v is not None for v in series.values())
