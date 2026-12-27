"""Download public pages and cache parsed company records."""

from __future__ import annotations

import csv
import io
import json
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import requests

from multibagger.parse import parse_company_page

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "data" / "cache"
COMPANY_CACHE = CACHE / "companies"
PRICE_CACHE = CACHE / "prices"
UNIVERSE_CACHE = CACHE / "universe"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/json,text/csv,*/*",
}

NIFTY500_URL = "https://archives.nseindia.com/content/indices/ind_nifty500list.csv"
NIFTY50_URL = "https://archives.nseindia.com/content/indices/ind_nifty50list.csv"
LISTING_URL = "https://archives.nseindia.com/content/equities/EQUITY_L.csv"

_LOCAL = threading.local()


def _session() -> requests.Session:
    """One session per thread. Scan and backtest can run at the same time."""
    session = getattr(_LOCAL, "session", None)
    if session is None:
        session = requests.Session()
        session.headers.update(HEADERS)
        _LOCAL.session = session
    return session


def _ensure_dirs() -> None:
    for path in (COMPANY_CACHE, PRICE_CACHE, UNIVERSE_CACHE):
        path.mkdir(parents=True, exist_ok=True)


def _get(url: str, timeout: int = 30, retries: int = 4) -> requests.Response:
    last_error: Exception | None = None
    for attempt in range(retries):
        try:
            response = _session().get(url, timeout=timeout)
            if response.status_code in {429, 500, 502, 503, 504}:
                time.sleep(1.5 * (attempt + 1))
                continue
            if response.status_code == 404:
                response.raise_for_status()
            response.raise_for_status()
            return response
        except requests.HTTPError as exc:
            last_error = exc
            if exc.response is not None and exc.response.status_code == 404:
                break
            time.sleep(1.2 * (attempt + 1))
        except requests.RequestException as exc:
            last_error = exc
            time.sleep(1.2 * (attempt + 1))
    raise RuntimeError(f"Could not download {url}: {last_error}")


def load_listing_rows() -> list[dict[str, str]]:
    """Download the NSE equity master. Do not invent listing dates from prices."""
    from multibagger.listings import parse_listing_csv

    _ensure_dirs()
    cache_path = UNIVERSE_CACHE / "nse_listings.json"
    try:
        response = _get(LISTING_URL)
        rows = parse_listing_csv(response.text)
        if not rows:
            raise RuntimeError("NSE listing file had no EQ rows with a listing date")
        _write_json(cache_path, {"fetched_at": _now(), "source": LISTING_URL, "rows": rows})
        return rows
    except Exception as exc:
        if cache_path.exists():
            payload = json.loads(cache_path.read_text())
            return payload["rows"]
        raise RuntimeError(
            "NSE listing file could not be downloaded, and no cached listing dates are available. "
            "Listing dates were not guessed from prices. "
            + str(exc)
        ) from exc


def load_universe(name: str) -> list[dict[str, str]]:
    _ensure_dirs()
    if name not in {"nifty50", "nifty500"}:
        raise ValueError("Universe must be nifty50 or nifty500")
    cache_path = UNIVERSE_CACHE / f"{name}.json"
    url = NIFTY50_URL if name == "nifty50" else NIFTY500_URL
    try:
        response = _get(url)
        rows = list(csv.DictReader(io.StringIO(response.text)))
        cleaned = []
        for row in rows:
            symbol = (row.get("Symbol") or "").strip()
            if not symbol:
                continue
            cleaned.append(
                {
                    "symbol": symbol,
                    "name": (row.get("Company Name") or "").strip(),
                    "industry": (row.get("Industry") or "").strip(),
                    "series": (row.get("Series") or "").strip(),
                }
            )
        _write_json(cache_path, {"fetched_at": _now(), "rows": cleaned})
        return cleaned
    except Exception:
        if cache_path.exists():
            payload = json.loads(cache_path.read_text())
            return payload["rows"]
        raise


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload))
    tmp.replace(path)


def _company_path(symbol: str) -> Path:
    safe = symbol.replace("/", "_")
    return COMPANY_CACHE / f"{safe}.json"


def _fetch_html(symbol: str, consolidated: bool) -> tuple[str, str] | None:
    path = f"/company/{symbol}/consolidated/" if consolidated else f"/company/{symbol}/"
    url = "https://www.screener.in" + path
    try:
        response = _get(url)
    except Exception:
        return None
    if "Profit" not in response.text and "profit-loss" not in response.text:
        return None
    return response.text, "consolidated" if consolidated else "standalone"


def fetch_company(symbol: str, max_age_hours: float = 24 * 14) -> dict[str, Any]:
    """Return a parsed company record. Uses cache when it is fresh enough."""
    _ensure_dirs()
    path = _company_path(symbol)
    if path.exists():
        cached = json.loads(path.read_text())
        fetched = cached.get("fetched_at")
        if fetched:
            age_h = (datetime.now(timezone.utc) - datetime.fromisoformat(fetched)).total_seconds() / 3600
            if age_h <= max_age_hours and cached.get("ok") and cached.get("parser_version") == 3:
                return cached

    record: dict[str, Any] = {
        "symbol": symbol,
        "ok": False,
        "fetched_at": _now(),
        "source": "https://www.screener.in/company/" + symbol + "/",
        "error": None,
    }
    consolidated = _fetch_html(symbol, consolidated=True)
    time.sleep(0.2)
    standalone = _fetch_html(symbol, consolidated=False)
    time.sleep(0.2)
    if consolidated is None and standalone is None:
        record["error"] = "Screener page was not available"
        _write_json(path, record)
        return record

    parsed_cons = parse_company_page(consolidated[0], "consolidated") if consolidated else None
    parsed_stand = parse_company_page(standalone[0], "standalone") if standalone else None
    parsed = _choose_statements(parsed_cons, parsed_stand)

    # Banks often publish the current NPA series on the standalone page.
    # Use that series when it is newer than the NPA on the chosen page.
    _use_newer_npa(parsed, parsed_stand)
    if parsed_cons and parsed.get("crar_latest") is None and parsed_cons.get("crar_latest") is not None:
        parsed["crar_latest"] = parsed_cons["crar_latest"]
        parsed["crar_asof"] = parsed_cons.get("crar_asof")
    if parsed_stand and parsed.get("crar_latest") is None and parsed_stand.get("crar_latest") is not None:
        parsed["crar_latest"] = parsed_stand["crar_latest"]
        parsed["crar_asof"] = parsed_stand.get("crar_asof")

    record.update(parsed)
    record["ok"] = True
    record["parser_version"] = 3
    record["npa_basis"] = parsed.get("npa_basis") or parsed.get("basis")
    _write_json(path, record)
    return record


def _latest_npa_date(parsed: dict[str, Any] | None) -> str:
    if not parsed:
        return ""
    dates = []
    for key in ("net_npa", "gross_npa"):
        for period, value in (parsed.get(key) or {}).items():
            if value is not None:
                dates.append(period)
    return max(dates) if dates else ""


def _use_newer_npa(parsed: dict[str, Any], standalone: dict[str, Any] | None) -> None:
    """Replace NPA when the standalone page has a newer reading.

    A consolidated page can keep an old NPA series. That older series must not
    hide a later standalone reading.
    """
    if not standalone:
        return
    standalone_latest = _latest_npa_date(standalone)
    if not standalone_latest:
        return
    if standalone_latest <= _latest_npa_date(parsed):
        return
    parsed["gross_npa"] = standalone.get("gross_npa") or {}
    parsed["net_npa"] = standalone.get("net_npa") or {}
    parsed["npa_basis"] = "standalone"
    parsed["has_npa_row"] = True


def _latest_annual(parsed: dict[str, Any] | None) -> str:
    if not parsed:
        return ""
    years = [key for key, value in (parsed.get("net_profit") or {}).items() if value is not None]
    return max(years) if years else ""


def _choose_statements(consolidated: dict[str, Any] | None, standalone: dict[str, Any] | None) -> dict[str, Any]:
    """Use the page whose latest annual profit year is newer.

    Some consolidated pages stop years ago. Those figures are not treated as current.
    """
    if consolidated and standalone:
        if _latest_annual(standalone) > _latest_annual(consolidated):
            chosen = standalone
            chosen["statement_note"] = (
                "Standalone figures used because the consolidated page's latest annual year is older ("
                + (_latest_annual(consolidated) or "none")
                + ")."
            )
            return chosen
        chosen = consolidated
        chosen["statement_note"] = "Consolidated figures used."
        return chosen
    chosen = consolidated or standalone
    chosen["statement_note"] = chosen["basis"].capitalize() + " figures used."
    return chosen


def _chart_points(yahoo_symbol: str) -> list[list]:
    url = (
        "https://query2.finance.yahoo.com/v8/finance/chart/"
        + requests.utils.quote(yahoo_symbol, safe="")
        + "?period1=1262304000&period2=1893456000&interval=1d&events=div%2Csplit"
    )
    response = _get(url, timeout=30)
    payload = response.json()
    result = (payload.get("chart") or {}).get("result") or []
    if not result:
        raise RuntimeError("Yahoo chart returned no result")
    block = result[0]
    stamps = block.get("timestamp") or []
    quote = ((block.get("indicators") or {}).get("quote") or [{}])[0]
    closes = quote.get("close") or []
    adj = ((block.get("indicators") or {}).get("adjclose") or [{}])[0].get("adjclose")
    points = []
    for i, stamp in enumerate(stamps):
        close = None
        if adj and i < len(adj) and adj[i] is not None:
            close = adj[i]
        elif i < len(closes):
            close = closes[i]
        if close is None:
            continue
        day = datetime.fromtimestamp(stamp, tz=timezone.utc).date().isoformat()
        points.append([day, float(close)])
    if not points:
        raise RuntimeError("Yahoo chart had no closes")
    return points


def fetch_prices(yahoo_symbol: str, max_age_hours: float = 24) -> dict[str, Any]:
    _ensure_dirs()
    safe = yahoo_symbol.replace("^", "IDX_").replace("/", "_")
    path = PRICE_CACHE / f"{safe}.json"
    if path.exists():
        cached = json.loads(path.read_text())
        fetched = cached.get("fetched_at")
        if fetched:
            age_h = (datetime.now(timezone.utc) - datetime.fromisoformat(fetched)).total_seconds() / 3600
            if age_h <= max_age_hours and cached.get("ok"):
                return cached

    record: dict[str, Any] = {
        "symbol": yahoo_symbol,
        "ok": False,
        "fetched_at": _now(),
        "source": "Yahoo Finance chart",
        "points": [],
        "error": None,
    }
    symbols = [yahoo_symbol]
    # A few NSE names are missing on Yahoo under .NS but present under .BO.
    if yahoo_symbol.endswith(".NS"):
        symbols.append(yahoo_symbol[:-3] + ".BO")
    errors = []
    for candidate in symbols:
        try:
            record["points"] = _chart_points(candidate)
            record["ok"] = True
            record["price_symbol"] = candidate
            record["source"] = "Yahoo Finance chart " + candidate
            record["error"] = None
            break
        except Exception as exc:
            errors.append(f"{candidate}: {exc}")
    if not record["ok"]:
        record["error"] = "; ".join(errors)
    _write_json(path, record)
    time.sleep(0.12)
    return record


def warm_companies(symbols: list[str], progress: Callable[[int, int, str], None] | None = None) -> None:
    total = len(symbols)
    for i, symbol in enumerate(symbols, start=1):
        fetch_company(symbol)
        if progress:
            progress(i, total, symbol)
