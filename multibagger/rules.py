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
# A full annual step is about one year. Allow a shorter or longer year when a
# company changes its year end (about 9 to 16 months). A gap past that is a
# missing year, not a year of growth.
ANNUAL_GAP_MIN_DAYS = 270
ANNUAL_GAP_MAX_DAYS = 500


def parse_iso(value: str) -> date:
    return datetime.strptime(value[:10], "%Y-%m-%d").date()


def public_on(period_end: str, lag_days: int, listing_date: date | None = None) -> date:
    """Date a figure is treated as public.

    The usual lag still applies. A period that ended before the NSE listing
    date is not treated as public before that listing date, unless a checked
    prospectus date is stored later. This build stores no prospectus dates.
    """
    published = parse_iso(period_end) + timedelta(days=lag_days)
    if listing_date is not None and parse_iso(period_end) < listing_date and published < listing_date:
        return listing_date
    return published


def known_on(
    period_end: str,
    as_of: date,
    lag_days: int,
    listing_date: date | None = None,
) -> bool:
    return public_on(period_end, lag_days, listing_date) <= as_of


def known_series(
    series: dict[str, float | None],
    as_of: date,
    lag_days: int,
    listing_date: date | None = None,
) -> list[tuple[str, float]]:
    items = []
    for key, value in series.items():
        if value is None:
            continue
        if known_on(key, as_of, lag_days, listing_date):
            items.append((key, value))
    items.sort(key=lambda item: item[0])
    return items


def _gap_days(earlier: str, later: str) -> int:
    return (parse_iso(later) - parse_iso(earlier)).days


def is_annual_step(earlier: str, later: str) -> bool:
    gap = _gap_days(earlier, later)
    return ANNUAL_GAP_MIN_DAYS <= gap <= ANNUAL_GAP_MAX_DAYS


def latest_annual_chain(
    items: list[tuple[str, float]],
) -> tuple[list[tuple[str, float]], list[str]]:
    """Latest run of consecutive annual figures, ending at the latest full year.

    A trailing stub shorter than an annual step is left out. A longer gap
    stops the chain, so missing years are not treated as one year of growth.
    """
    notes: list[str] = []
    usable = list(items)
    while len(usable) >= 2 and _gap_days(usable[-2][0], usable[-1][0]) < ANNUAL_GAP_MIN_DAYS:
        gap = _gap_days(usable[-2][0], usable[-1][0])
        notes.append(
            f"{usable[-1][0]} is {gap} days after {usable[-2][0]}, so it was not treated as a full annual year."
        )
        usable.pop()
    if not usable:
        return [], notes
    chain = [usable[-1]]
    for prev in reversed(usable[:-1]):
        if is_annual_step(prev[0], chain[0][0]):
            chain.insert(0, prev)
        else:
            break
    return chain, notes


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
    for key in sorted(equity):
        eq = equity.get(key)
        profit = profits.get(key)
        if profit is None or eq is None:
            out[key] = None
            continue
        # Average with the prior year only. A missing year is not filled by
        # averaging across the gap; ending equity is used for that year.
        prior = _prior_year_equity(equity, key)
        base = eq if prior is None else (eq + prior) / 2.0
        if base == 0:
            out[key] = None
        else:
            out[key] = (profit / base) * 100.0
    return {k: out.get(k) for k in dates}


def _prior_year_equity(equity: dict[str, float | None], key: str) -> float | None:
    earlier = [item for item in equity if item < key and equity.get(item) is not None]
    if not earlier:
        return None
    prev = max(earlier)
    if not is_annual_step(prev, key):
        return None
    return equity[prev]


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
    listing_date: date | None = None,
    listing_context: dict[str, Any] | None = None,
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
        result = _result(company, industry, as_of, checks, clues, False)
        return _attach_listing(result, listing_date, listing_context)

    profits = known_series(company.get("net_profit") or {}, as_of, ANNUAL_LAG_DAYS, listing_date)
    growth = _earnings_check(profits)
    checks.append(growth)

    lender = is_lender(company, industry)
    returns = _return_check(company, as_of, lender, listing_date)
    checks.append(returns)

    if lender:
        checks.append(_asset_quality_check(company, as_of, listing_date))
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

    clues.append(_sales_clue(company, as_of, listing_date))
    clues.append(_valuation_clue(company, as_of, price_info, listing_date))
    clues.append(_promoter_clue(company, as_of, listing_date))
    if listing_context is not None:
        clues.append(_listing_price_clue(listing_context))
        clues.append(_issue_price_clue(listing_context))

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
    result = _result(company, industry, as_of, checks, clues, passed)
    return _attach_listing(result, listing_date, listing_context)


def _earnings_check(profits: list[tuple[str, float]]) -> dict[str, Any]:
    need = GROWTH_YEARS + 1
    chain, notes = latest_annual_chain(profits)
    note = (" " + " ".join(notes)) if notes else ""
    if len(chain) < need:
        return _check(
            "Earnings growth",
            "missing",
            (
                f"Need {need} consecutive annual net-profit figures known by the as-of date "
                f"to measure {GROWTH_YEARS} years of growth. Found {len(chain)} in the latest consecutive run. "
                f"Missing years were not treated as one year of growth. Not guessed.{note}"
            ),
            {"years_found": len(chain), "profits": chain, "notes": notes},
        )
    window = chain[-need:]
    start_date, start_profit = window[0]
    end_date, end_profit = window[-1]
    span_years = _gap_days(start_date, end_date) / 365.25
    growth = cagr(start_profit, end_profit, span_years)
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
                f"Profit CAGR cannot be computed because starting or ending profit is not positive. "
                f"{start_date}: {num(start_profit)} Cr; {end_date}: {num(end_profit)} Cr.{note}"
            ),
            numbers,
        )
    cagr_ok = growth >= GROWTH_MIN
    multi_year_ok = ups >= 2
    if cagr_ok and multi_year_ok:
        status = "pass"
        detail = (
            f"Net profit rose from {num(start_profit)} Cr on {start_date} to {num(end_profit)} Cr on {end_date}. "
            f"CAGR {pct(growth)} over {span_years:.2f} years across 3 consecutive annual steps. "
            f"Profit rose in {ups} of those 3 years. "
            f"Rule: CAGR at least {pct(GROWTH_MIN, 0)} and increases in at least 2 of 3 years.{note}"
        )
    else:
        status = "fail"
        reasons = []
        if not cagr_ok:
            reasons.append(f"CAGR {pct(growth)} over {span_years:.2f} years is below {pct(GROWTH_MIN, 0)}")
        if not multi_year_ok:
            reasons.append(f"profit rose in only {ups} of the last 3 consecutive annual years, so this is not several years of growth")
        detail = (
            f"Net profit {num(start_profit)} Cr on {start_date} to {num(end_profit)} Cr on {end_date}. "
            + "; ".join(reasons)
            + "."
            + note
        )
    numbers["span_years"] = span_years
    return _check("Earnings growth", status, detail, numbers)


def _return_check(
    company: dict[str, Any],
    as_of: date,
    lender: bool,
    listing_date: date | None = None,
) -> dict[str, Any]:
    reported_roe = known_series(company.get("roe") or {}, as_of, ANNUAL_LAG_DAYS, listing_date)
    computed = known_series(computed_roe_series(company), as_of, ANNUAL_LAG_DAYS, listing_date)
    roce = known_series(company.get("roce") or {}, as_of, ANNUAL_LAG_DAYS, listing_date)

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
        chain, notes = latest_annual_chain(items)
        if not chain:
            continue
        latest_date, latest = chain[-1]
        decent = latest >= RETURN_MIN
        improving = False
        improve_detail = "improving test needs 3 consecutive annual readings"
        trail = chain[-3:]
        if len(chain) >= 3:
            a, b, c = chain[-3][1], chain[-2][1], chain[-1][1]
            improving = c > b > a
            improve_detail = (
                f"{label} path {chain[-3][0]} {num(a, 1)}%, {chain[-2][0]} {num(b, 1)}%, "
                f"{latest_date} {num(c, 1)}%"
            )
        elif notes or len(items) >= 3:
            improve_detail = (
                "improving test needs 3 consecutive annual readings; "
                "a gap or a short stub was not treated as a year of improvement"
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

    if not evaluations:
        return _check(
            "Return on equity or capital",
            "missing",
            "No annual return reading was left after short stubs were set aside. Not guessed.",
            {"roe_source": roe_source},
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


def _asset_quality_check(
    company: dict[str, Any], as_of: date, listing_date: date | None = None
) -> dict[str, Any]:
    net = known_series(company.get("net_npa") or {}, as_of, QUARTER_LAG_DAYS, listing_date)
    gross = known_series(company.get("gross_npa") or {}, as_of, QUARTER_LAG_DAYS, listing_date)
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


def _sales_clue(
    company: dict[str, Any], as_of: date, listing_date: date | None = None
) -> dict[str, Any]:
    sales = known_series(company.get("sales") or {}, as_of, ANNUAL_LAG_DAYS, listing_date)
    if not sales:
        sales = known_series(company.get("revenue") or {}, as_of, ANNUAL_LAG_DAYS, listing_date)
    chain, notes = latest_annual_chain(sales)
    note = (" " + " ".join(notes)) if notes else ""
    need = GROWTH_YEARS + 1
    if len(chain) < need:
        return _check(
            "Sales growth clue",
            "clue",
            (
                f"Sales growth needs {need} consecutive annual figures known by the as-of date. "
                f"Found {len(chain)}. Not guessed. Sales growth is a clue only.{note}"
            ),
            {"years_found": len(chain)},
        )
    window = chain[-need:]
    start_date, start_sales = window[0]
    end_date, end_sales = window[-1]
    span_years = _gap_days(start_date, end_date) / 365.25
    growth = cagr(start_sales, end_sales, span_years)
    if growth is None:
        return _check(
            "Sales growth clue",
            "clue",
            (
                f"Sales CAGR cannot be computed because starting or ending sales is not positive. "
                f"{start_date}: {num(start_sales)} Cr; {end_date}: {num(end_sales)} Cr. Clue only.{note}"
            ),
        )
    return _check(
        "Sales growth clue",
        "clue",
        (
            f"Sales rose from {num(start_sales)} Cr on {start_date} to {num(end_sales)} Cr on {end_date}. "
            f"CAGR {pct(growth)} over {span_years:.2f} years. Shown beside profit growth. Not a gate.{note}"
        ),
        {"cagr": growth, "window": [{"date": d, "sales_cr": v} for d, v in window]},
    )


def _listing_price_clue(context: dict[str, Any]) -> dict[str, Any]:
    if not context.get("ok"):
        return _check(
            "Price since NSE listing",
            "clue",
            (context.get("error") or "Listing price path missing.") + " Not guessed. Not a gate.",
            context,
        )
    stock = context.get("stock_return")
    nifty = context.get("nifty_return")
    drawdown = context.get("drawdown")
    detail = (
        f"First available close {num(context.get('first_close'), 2)} on {context.get('first_close_date')}. "
        f"Latest close {num(context.get('latest_close'), 2)} on {context.get('latest_close_date')}. "
        f"Return since that first close: {pct(stock) if stock is not None else 'missing'}. "
    )
    if nifty is None:
        detail += "Nifty return over the same dates is missing. "
    else:
        detail += f"Nifty return over the same dates: {pct(nifty)}. "
    if drawdown is None:
        detail += "Largest fall since the first close is missing. "
    else:
        detail += f"Largest close-to-close fall since the first close: {pct(drawdown)}. "
    detail += "This price path is context only. It does not pass or fail the stock."
    return _check("Price since NSE listing", "clue", detail, context)


def _issue_price_clue(context: dict[str, Any]) -> dict[str, Any]:
    issue = context.get("issue_price")
    if issue is None:
        return _check(
            "Issue price clue",
            "clue",
            "Issue price missing. It is stored only when a filing or prospectus states it. Not guessed. Not a gate.",
        )
    latest = context.get("latest_close")
    if latest is None or issue <= 0:
        return _check(
            "Issue price clue",
            "clue",
            f"Issue price {num(issue, 2)} is stored, but the latest close is missing, so price versus issue price was not computed.",
            {"issue_price": issue},
        )
    change = latest / issue - 1.0
    return _check(
        "Issue price clue",
        "clue",
        (
            f"Latest close {num(latest, 2)} versus issue price {num(issue, 2)}: {pct(change)}. "
            "Shown as a clue only. Not a gate."
        ),
        {"issue_price": issue, "latest_close": latest, "change": change},
    )


def _valuation_clue(
    company: dict[str, Any],
    as_of: date,
    price_info: dict[str, Any] | None,
    listing_date: date | None = None,
) -> dict[str, Any]:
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
    eps_items = known_series(company.get("eps") or {}, as_of, ANNUAL_LAG_DAYS, listing_date)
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


def _promoter_clue(
    company: dict[str, Any], as_of: date, listing_date: date | None = None
) -> dict[str, Any]:
    quarterly = known_series(company.get("promoters_quarterly") or {}, as_of, QUARTER_LAG_DAYS, listing_date)
    annual = known_series(company.get("promoters_annual") or {}, as_of, ANNUAL_LAG_DAYS, listing_date)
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


def _attach_listing(
    result: dict[str, Any],
    listing_date: date | None,
    listing_context: dict[str, Any] | None,
) -> dict[str, Any]:
    if listing_date is not None:
        result["nse_listing_date"] = listing_date.isoformat()
        result["listing_age_days"] = (parse_iso(result["as_of"]) - listing_date).days
    if listing_context is not None:
        result["listing_context"] = listing_context
    return result
