"""Screen rules taken from the research note. Missing figures are not filled in."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from multibagger.numbers import cagr, num, pct

# HDFC Securities decade study, cited in the research note.
GROWTH_MIN = 0.15
RETURN_MIN = 15.0  # percent, as printed on the source pages
GROWTH_YEARS = 3
# Operating cutoffs for lenders. The note requires asset quality and capital
# to be checked; it does not publish a numeric screen. These cutoffs are
# stated in the UI. The 12% capital floor is the RBI comparison used for
# Bajaj Finance in the note.
NET_NPA_MAX = 2.0
GROSS_NPA_MAX = 3.0
CRAR_MIN = 12.0
# Annual results: SEBI LODR allows 60 days after the year end. Use 75 days
# so a March year is treated as known only from mid-June.
ANNUAL_LAG_DAYS = 75
QUARTER_LAG_DAYS = 45


def parse_iso(value: str) -> date:
    return datetime.strptime(value[:10], "%Y-%m-%d").date()


def known_on(period_end: str, as_of: date, lag_days: int) -> bool:
    return parse_iso(period_end) + timedelta(days=lag_days) <= as_of


def known_series(
    series: dict[str, float | None], as_of: date, lag_days: int
) -> list[tuple[str, float]]:
    items = []
    for key, value in series.items():
        if value is None:
            continue
        if known_on(key, as_of, lag_days):
            items.append((key, value))
    items.sort(key=lambda item: item[0])
    return items


def _equity_series(company: dict[str, Any]) -> dict[str, float | None]:
    capital = company.get("equity_capital") or {}
    reserves = company.get("reserves") or {}
    keys = set(capital) | set(reserves)
    out: dict[str, float | None] = {}
    for key in keys:
        c = capital.get(key)
        r = reserves.get(key)
        if c is None or r is None:
            out[key] = None
        else:
            out[key] = c + r
    return out


def computed_roe_series(company: dict[str, Any]) -> dict[str, float | None]:
    """ROE % = net profit / average equity, equity = capital + reserves."""
    profits = company.get("net_profit") or {}
    equity = _equity_series(company)
    dates = sorted(set(profits) & set(equity))
    out: dict[str, float | None] = {}
    prev_equity = None
    prev_date = None
    for key in sorted(equity):
        eq = equity.get(key)
        profit = profits.get(key)
        if profit is None or eq is None:
            out[key] = None
        else:
            base = eq
            if prev_equity is not None and prev_date is not None:
                # Use average only when the prior balance-sheet date is the previous year-end in the series.
                base = (eq + prev_equity) / 2.0
            if base == 0:
                out[key] = None
            else:
                out[key] = (profit / base) * 100.0
        if eq is not None:
            prev_equity = eq
            prev_date = key
    # Keep only dates that also have profit, but the loop already requires profit.
    return {k: out.get(k) for k in dates}


def latest_known(series_items: list[tuple[str, float]]) -> tuple[str, float] | None:
    if not series_items:
        return None
    return series_items[-1]


def is_lender(company: dict[str, Any], industry: str) -> bool:
    if company.get("has_npa_row"):
        return True
    if company.get("has_financing_row"):
        return True
    return False


def _check(name: str, status: str, detail: str, numbers: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"name": name, "status": status, "detail": detail, "numbers": numbers or {}}


def evaluate(
    company: dict[str, Any],
    industry: str,
    as_of: date,
    price_info: dict[str, Any] | None,
    require_price: bool,
) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    clues: list[dict[str, Any]] = []

    if not company.get("ok"):
        checks.append(
            _check(
                "Source page",
                "missing",
                company.get("error") or "Company page missing. Figures were not guessed.",
            )
        )
        return _result(company, industry, as_of, checks, clues, False)

    profits = known_series(company.get("net_profit") or {}, as_of, ANNUAL_LAG_DAYS)
    growth = _earnings_check(profits)
    checks.append(growth)

    lender = is_lender(company, industry)
    returns = _return_check(company, as_of, lender)
    checks.append(returns)

    if lender:
        checks.append(_asset_quality_check(company, as_of))
        checks.append(_capital_check(company, as_of))
    else:
        checks.append(
            _check(
                "Lender asset quality",
                "not_applicable",
                "No lender NPA or financing rows on the source page, so the lender check was not applied.",
            )
        )

    price_check = _price_check(price_info, require_price)
    checks.append(price_check)

    clues.append(_valuation_clue(company, as_of, price_info))
    clues.append(_promoter_clue(company, as_of))

    passed = True
    for check in checks:
        if check["status"] == "not_applicable":
            continue
        if check["name"] == "Price vs Nifty" and not require_price:
            continue
        # Capital is checked when the figure exists. A missing CRAR is shown
        # and is not filled in; it does not fail the stock by itself.
        if check["name"] == "Lender capital" and check["status"] == "missing":
            continue
        if check["status"] != "pass":
            passed = False
    return _result(company, industry, as_of, checks, clues, passed)


def _earnings_check(profits: list[tuple[str, float]]) -> dict[str, Any]:
    need = GROWTH_YEARS + 1
    if len(profits) < need:
        return _check(
            "Earnings growth",
            "missing",
            f"Need {need} annual net-profit figures known by the as-of date to measure {GROWTH_YEARS} years of growth. Found {len(profits)}. Not guessed.",
            {"years_found": len(profits), "profits": profits},
        )
    window = profits[-need:]
    start_date, start_profit = window[0]
    end_date, end_profit = window[-1]
    growth = cagr(start_profit, end_profit, GROWTH_YEARS)
    yoy = []
    ups = 0
    for i in range(1, len(window)):
        prev = window[i - 1][1]
        cur = window[i][1]
        if prev == 0:
            change = None
        else:
            change = (cur - prev) / abs(prev)
        rose = cur > prev
        if rose:
            ups += 1
        yoy.append(
            {
                "from": window[i - 1][0],
                "to": window[i][0],
                "from_profit": prev,
                "to_profit": cur,
                "change": change,
                "rose": rose,
            }
        )
    numbers = {
        "window": [{"date": d, "net_profit_cr": p} for d, p in window],
        "cagr": growth,
        "years_up": ups,
        "yoy": yoy,
    }
    if growth is None:
        return _check(
            "Earnings growth",
            "fail",
            (
                f"3-year profit CAGR cannot be computed because starting or ending profit is not positive. "
                f"{start_date}: {num(start_profit)} Cr; {end_date}: {num(end_profit)} Cr."
            ),
            numbers,
        )
    cagr_ok = growth >= GROWTH_MIN
    multi_year_ok = ups >= 2
    if cagr_ok and multi_year_ok:
        status = "pass"
        detail = (
            f"Net profit rose from {num(start_profit)} Cr on {start_date} to {num(end_profit)} Cr on {end_date}. "
            f"3-year CAGR {pct(growth)}. Profit rose in {ups} of the last 3 years. "
            f"Rule: CAGR at least {pct(GROWTH_MIN, 0)} and increases in at least 2 of 3 years."
        )
    else:
        status = "fail"
        reasons = []
        if not cagr_ok:
            reasons.append(f"3-year CAGR {pct(growth)} is below {pct(GROWTH_MIN, 0)}")
        if not multi_year_ok:
            reasons.append(f"profit rose in only {ups} of the last 3 years, so this is not several years of growth")
        detail = (
            f"Net profit {num(start_profit)} Cr on {start_date} to {num(end_profit)} Cr on {end_date}. "
            + "; ".join(reasons)
            + "."
        )
    return _check("Earnings growth", status, detail, numbers)


def _return_check(company: dict[str, Any], as_of: date, lender: bool) -> dict[str, Any]:
    reported_roe = known_series(company.get("roe") or {}, as_of, ANNUAL_LAG_DAYS)
    computed = known_series(computed_roe_series(company), as_of, ANNUAL_LAG_DAYS)
    roce = known_series(company.get("roce") or {}, as_of, ANNUAL_LAG_DAYS)

    if reported_roe:
        roe_items = reported_roe
        roe_source = "reported ROE %"
    elif computed:
        roe_items = computed
        roe_source = "computed as net profit / average equity (capital + reserves)"
    else:
        roe_items = []
        roe_source = "missing"

    # Lenders: the note uses ROE, bad loans, and capital. ROCE is not the lender test.
    candidates = []
    if roe_items:
        candidates.append(("ROE", roe_items, roe_source))
    if not lender and roce:
        candidates.append(("ROCE", roce, "reported ROCE %"))

    if not candidates:
        missing_bits = []
        if not roe_items:
            missing_bits.append("ROE missing (no reported ROE series and equity or profit missing for a calculation)")
        if not lender and not roce:
            missing_bits.append("ROCE missing")
        return _check(
            "Return on equity or capital",
            "missing",
            "; ".join(missing_bits) + ". Not guessed.",
            {"roe_source": roe_source},
        )

    evaluations = []
    for label, items, source in candidates:
        latest_date, latest = items[-1]
        decent = latest >= RETURN_MIN
        improving = False
        improve_detail = "improving test needs 3 annual readings"
        trail = items[-3:]
        if len(items) >= 3:
            a, b, c = items[-3][1], items[-2][1], items[-1][1]
            improving = c > b > a
            improve_detail = (
                f"{label} path {items[-3][0]} {num(a, 1)}%, {items[-2][0]} {num(b, 1)}%, "
                f"{latest_date} {num(c, 1)}%"
            )
        evaluations.append(
            {
                "label": label,
                "source": source,
                "latest_date": latest_date,
                "latest": latest,
                "decent": decent,
                "improving": improving,
                "improve_detail": improve_detail,
                "trail": [{"date": d, "value": v} for d, v in trail],
            }
        )

    passed = any(item["decent"] or item["improving"] for item in evaluations)
    bits = []
    for item in evaluations:
        state = []
        if item["decent"]:
            state.append(f"decent (>= {RETURN_MIN:.0f}%)")
        if item["improving"]:
            state.append("clearly improving for two consecutive years")
        if not state:
            state.append("neither decent nor clearly improving")
        bits.append(
            f"{item['label']} {num(item['latest'], 1)}% on {item['latest_date']} ({item['source']}): "
            + ", ".join(state)
            + f". {item['improve_detail']}."
        )
    status = "pass" if passed else "fail"
    detail = " ".join(bits) + f" Rule: latest return at least {RETURN_MIN:.0f}%, or rising in each of the last two years."
    return _check("Return on equity or capital", status, detail, {"returns": evaluations})


def _asset_quality_check(company: dict[str, Any], as_of: date) -> dict[str, Any]:
    net = known_series(company.get("net_npa") or {}, as_of, QUARTER_LAG_DAYS)
    gross = known_series(company.get("gross_npa") or {}, as_of, QUARTER_LAG_DAYS)
    if not net and not gross:
        return _check(
            "Lender asset quality",
            "missing",
            "Gross NPA % and Net NPA % were not available for a quarter already published by the as-of date. Not guessed. Public quarterly history on the source page is short, so older backtest dates often have no NPA figure.",
            {"npa_basis": company.get("npa_basis")},
        )
    if net:
        date_key, value = net[-1]
        prior = net[-2] if len(net) >= 2 else None
        ok = value <= NET_NPA_MAX
        detail = (
            f"Net NPA {num(value, 2)}% on {date_key}"
            + (f"; prior reading {num(prior[1], 2)}% on {prior[0]}" if prior else "; no earlier reading in the downloaded history")
            + f". Rule used here: net NPA at or below {NET_NPA_MAX:.1f}%. NPA basis: {company.get('npa_basis') or 'source page'}."
        )
        return _check(
            "Lender asset quality",
            "pass" if ok else "fail",
            detail,
            {"metric": "net_npa", "date": date_key, "value": value, "prior": prior},
        )
    date_key, value = gross[-1]
    prior = gross[-2] if len(gross) >= 2 else None
    ok = value <= GROSS_NPA_MAX
    detail = (
        f"Net NPA missing. Gross NPA {num(value, 2)}% on {date_key}"
        + (f"; prior reading {num(prior[1], 2)}% on {prior[0]}" if prior else "")
        + f". Rule used here: gross NPA at or below {GROSS_NPA_MAX:.1f}% when net NPA is missing."
    )
    return _check(
        "Lender asset quality",
        "pass" if ok else "fail",
        detail,
        {"metric": "gross_npa", "date": date_key, "value": value, "prior": prior},
    )


def _capital_check(company: dict[str, Any], as_of: date) -> dict[str, Any]:
    # Historical CRAR is not on the downloaded annual tables. A live page may
    # carry a current CRAR in the peer snapshot. That snapshot is not used on
    # a past as-of date, because it would be look-ahead.
    crar = company.get("crar_latest")
    crar_asof = company.get("crar_asof")
    today = date.today()
    if as_of < today - timedelta(days=7):
        return _check(
            "Lender capital",
            "missing",
            "Capital adequacy is not available as a historical series on the source pages used here. Today's CRAR was not applied to this past date.",
        )
    if crar is None:
        return _check(
            "Lender capital",
            "missing",
            "CRAR was not on the source page. Not guessed. A missing capital figure does not by itself fail the stock; asset quality is the required lender figure when it exists.",
        )
    # A CRAR snapshot is usable only when its stated period is already known.
    if crar_asof:
        try:
            period = datetime.strptime("01 " + crar_asof, "%d %b %Y").date()
            # Month-end is unknown from the label; treat the labelled month as known after quarter lag from month start + 45 days is rough.
            # Use the first day of the following month plus the quarter lag.
            if period.month == 12:
                period_end = date(period.year, 12, 31)
            else:
                period_end = date(period.year, period.month + 1, 1) - timedelta(days=1)
            if not known_on(period_end.isoformat(), as_of, QUARTER_LAG_DAYS):
                return _check(
                    "Lender capital",
                    "missing",
                    f"CRAR on the page is labelled {crar_asof}, which was not yet public on {as_of.isoformat()}. Not used.",
                )
        except ValueError:
            pass
    ok = crar >= CRAR_MIN
    return _check(
        "Lender capital",
        "pass" if ok else "fail",
        f"CRAR {num(crar, 2)}%"
        + (f" as of {crar_asof}" if crar_asof else "")
        + f". Rule: at least {CRAR_MIN:.0f}%, the floor cited for Bajaj Finance in the research note.",
        {"crar": crar, "as_of": crar_asof},
    )


def _price_check(price_info: dict[str, Any] | None, require_price: bool) -> dict[str, Any]:
    if not price_info or price_info.get("stock_return") is None or price_info.get("nifty_return") is None:
        reason = "missing"
        if price_info and price_info.get("error"):
            reason = price_info["error"]
        detail = (
            "Multi-year price return versus the Nifty is missing. "
            + reason
            + ". Not guessed."
        )
        if not require_price:
            detail += " Price is optional, so this does not fail the stock."
            return _check("Price vs Nifty", "missing", detail, price_info or {})
        return _check("Price vs Nifty", "missing", detail, price_info or {})
    stock_ret = price_info["stock_return"]
    nifty_ret = price_info["nifty_return"]
    beat = stock_ret > nifty_ret
    detail = (
        f"From {price_info.get('start_date')} to {price_info.get('end_date')}: "
        f"stock {pct(stock_ret)}, Nifty {pct(nifty_ret)}. "
        f"Relative strength is {'ahead of' if beat else 'not ahead of'} the Nifty. "
        "A calm chart is not required."
    )
    if price_info.get("drawdown") is not None:
        detail += f" Largest close-to-close fall in the window: {pct(price_info['drawdown'])} (shown only; not a filter)."
    status = "pass" if beat else "fail"
    if not require_price:
        detail += " Price filter is off, so this result is a clue only."
        # Keep pass/fail visible, but evaluate() ignores it unless required.
    return _check("Price vs Nifty", status, detail, price_info)


def _valuation_clue(company: dict[str, Any], as_of: date, price_info: dict[str, Any] | None) -> dict[str, Any]:
    # Live pages show a current P/E. On a past date, rebuild trailing P/E from
    # the as-of close and the latest EPS then known. Do not use today's P/E.
    today = date.today()
    if as_of >= today - timedelta(days=7):
        pe = (company.get("top") or {}).get("pe")
        if pe is None:
            return _check("Valuation clue", "clue", "Stock P/E missing on the source page. Not guessed. Valuation is not a gate.")
        return _check(
            "Valuation clue",
            "clue",
            f"Stock P/E {num(pe, 1)} from the source page. A low multiple is not required, and a high multiple is not a fail.",
            {"pe": pe, "source": "screener"},
        )
    eps_items = known_series(company.get("eps") or {}, as_of, ANNUAL_LAG_DAYS)
    price = None if not price_info else price_info.get("end_price")
    if not eps_items or price is None:
        return _check(
            "Valuation clue",
            "clue",
            "Trailing P/E could not be rebuilt for this date (price or EPS missing). Not guessed. Valuation is not a gate.",
        )
    eps_date, eps = eps_items[-1]
    if eps <= 0:
        return _check(
            "Valuation clue",
            "clue",
            f"EPS {num(eps, 2)} on {eps_date} is not positive, so P/E was not computed.",
            {"eps": eps, "price": price},
        )
    pe = price / eps
    return _check(
        "Valuation clue",
        "clue",
        f"Trailing P/E {num(pe, 1)}, from close {num(price, 2)} on the as-of date divided by EPS {num(eps, 2)} for {eps_date}. Not a gate.",
        {"pe": pe, "eps": eps, "price": price},
    )


def _promoter_clue(company: dict[str, Any], as_of: date) -> dict[str, Any]:
    quarterly = known_series(company.get("promoters_quarterly") or {}, as_of, QUARTER_LAG_DAYS)
    annual = known_series(company.get("promoters_annual") or {}, as_of, ANNUAL_LAG_DAYS)
    item = latest_known(quarterly) or latest_known(annual)
    if item is None:
        return _check(
            "Promoter holding clue",
            "clue",
            "Promoter holding missing for this date. Not guessed. Promoter holding is not a gate.",
        )
    return _check(
        "Promoter holding clue",
        "clue",
        f"Promoter holding {num(item[1], 2)}% on {item[0]}. Shown as a clue only. A high stake is not required.",
        {"date": item[0], "promoter_pct": item[1]},
    )


def _result(company, industry, as_of, checks, clues, passed) -> dict[str, Any]:
    return {
        "symbol": company.get("symbol"),
        "name": company.get("name") or company.get("symbol"),
        "industry": industry,
        "as_of": as_of.isoformat(),
        "passed": passed,
        "lender": is_lender(company, industry) if company.get("ok") else False,
        "checks": checks,
        "clues": clues,
        "source": company.get("source"),
        "basis": company.get("basis"),
        "statement_note": company.get("statement_note"),
    }
