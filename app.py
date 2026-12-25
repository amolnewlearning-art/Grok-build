"""Local web app for the research scanner and backtest."""

from __future__ import annotations

import secrets
import threading
from datetime import date
from typing import Any

from flask import Flask, jsonify, request, send_from_directory
from flask_wtf.csrf import CSRFError, CSRFProtect, generate_csrf

from multibagger.engine import parse_as_of, run_backtest, run_scan

app = Flask(__name__, static_folder="static", static_url_path="/static")
app.config["SECRET_KEY"] = secrets.token_hex(32)
app.config["WTF_CSRF_ENABLED"] = True
app.config["WTF_CSRF_TIME_LIMIT"] = None
csrf = CSRFProtect(app)

STATE: dict[str, Any] = {
    "scan": {"status": "idle", "job_id": None, "progress": None, "result": None, "error": None},
    "backtest": {"status": "idle", "job_id": None, "progress": None, "result": None, "error": None},
}
LOCK = threading.Lock()


def _set(kind: str, **fields: Any) -> None:
    with LOCK:
        STATE[kind].update(fields)


def _progress(kind: str):
    def callback(stage: str, done: int, total: int, symbol: str) -> None:
        _set(kind, progress={"stage": stage, "done": done, "total": total, "symbol": symbol})

    return callback


@app.get("/")
def index():
    return send_from_directory("static", "index.html")


@app.errorhandler(CSRFError)
def csrf_error(_error):
    return jsonify({"error": "The request was rejected because the security token was missing or stale. Reload the page and try again."}), 400


@app.get("/api/csrf")
def csrf_token():
    return jsonify({"token": generate_csrf()})


@app.get("/api/meta")
def meta():
    return jsonify(
        {
            "title": "Indian multibagger research scanner",
            "disclaimer": (
                "Research tool only. Not investment advice. "
                "A pass is not a recommendation to buy, and a past backtest does not predict future multibaggers."
            ),
            "rules": [
                "Earnings: annual net profit CAGR over 3 consecutive annual years at least 15%, and profit up in at least 2 of those 3 years. One strong year is not enough. A missing year is not treated as one year of growth.",
                "Returns: latest ROE or, for non-lenders, ROCE at least 15%, or that return rising in each of the last two consecutive annual years.",
                "Lenders: net NPA at or below 2% when reported (gross NPA at or below 3% only if net NPA is missing). CRAR at least 12% when the page shows it.",
                "Valuation and promoter holding are clues only. They do not pass or fail a stock.",
                "Price versus the Nifty over 3 years is shown. It is a gate only if you turn the optional price check on. A calm chart is not required.",
                "Missing figures are shown as missing and are not guessed.",
            ],
            "coverage": (
                "Default universe is the current Nifty 500, not every NSE listing. "
                "Recent NSE listings uses the NSE equity master and keeps names outside the Nifty 500. "
                "Fundamentals: public Screener pages. Prices: Yahoo Finance. "
                "Nifty 50 is available as a smaller, faster universe."
            ),
            "listing_rules": [
                "Recent listings are EQ rows from the NSE equity master. SME rows are left out.",
                "The date shown is the NSE listing date. It can be later than a BSE listing.",
                "A figure from a period that ended before the NSE listing date is not treated as public before that listing date.",
                "Price since the NSE listing date is context only. It does not pass or fail a stock.",
                "Issue price stays missing unless a filing or prospectus supplied it.",
            ],
        }
    )


def _job_mismatch(job: dict[str, Any]):
    requested = request.args.get("job_id")
    current = job.get("job_id")
    if not current:
        return None
    if not requested:
        return jsonify({"error": "job_id is required to read this run.", "status": "missing_job_id"}), 400
    if requested != current:
        return jsonify({"error": "This run was replaced by a newer one.", "status": "replaced"}), 409
    return None


@app.get("/api/status/<kind>")
def status(kind: str):
    if kind not in STATE:
        return jsonify({"error": "Unknown job"}), 404
    with LOCK:
        payload = dict(STATE[kind])
    mismatch = _job_mismatch(payload)
    if mismatch:
        return mismatch
    # Do not ship the full result on every poll.
    payload.pop("result", None)
    return jsonify(payload)


@app.get("/api/result/<kind>")
def result(kind: str):
    if kind not in STATE:
        return jsonify({"error": "Unknown job"}), 404
    with LOCK:
        job = dict(STATE[kind])
    mismatch = _job_mismatch(job)
    if mismatch:
        return mismatch
    if job["status"] != "done" or job["result"] is None:
        return jsonify({"error": "No finished result", "status": job["status"]}), 409
    return jsonify(job["result"])


def _start(kind: str, target) -> tuple[Any, int]:
    with LOCK:
        if STATE[kind]["status"] == "running":
            return jsonify({"error": f"{kind} already running"}), 409
        job_id = secrets.token_hex(8)
        STATE[kind] = {
            "status": "running",
            "job_id": job_id,
            "progress": None,
            "result": None,
            "error": None,
        }

    def worker():
        try:
            output = target()
            with LOCK:
                if STATE[kind].get("job_id") != job_id:
                    return
                STATE[kind].update(status="done", result=output, progress=None)
        except Exception as exc:
            with LOCK:
                if STATE[kind].get("job_id") != job_id:
                    return
                STATE[kind].update(status="error", error=str(exc), progress=None)

    threading.Thread(target=worker, daemon=True).start()
    return jsonify({"status": "running", "job_id": job_id}), 202


@app.post("/api/scan")
def scan():
    body = request.get_json(silent=True) or {}
    universe = body.get("universe") or "nifty500"
    require_price = bool(body.get("require_price"))
    try:
        as_of = parse_as_of(body.get("as_of"))
        listing_years = int(body.get("listing_years") or 5)
    except (ValueError, TypeError):
        return jsonify({"error": "as_of must be YYYY-MM-DD and listing_years must be 1, 3, or 5"}), 400
    if universe not in {"nifty50", "nifty500", "recent"}:
        return jsonify({"error": "universe must be nifty50, nifty500, or recent"}), 400
    if listing_years not in {1, 3, 5}:
        return jsonify({"error": "listing_years must be 1, 3, or 5"}), 400
    if as_of > date.today():
        return jsonify({"error": "as_of cannot be in the future"}), 400

    def target():
        return run_scan(universe, as_of, require_price, _progress("scan"), listing_years=listing_years)

    return _start("scan", target)


@app.post("/api/backtest")
def backtest():
    body = request.get_json(silent=True) or {}
    universe = body.get("universe") or "nifty50"
    require_price = bool(body.get("require_price"))
    try:
        as_of = parse_as_of(body.get("as_of") or "2024-12-02")
        hold_years = int(body.get("hold_years") or 1)
        listing_years = int(body.get("listing_years") or 5)
    except (ValueError, TypeError):
        return jsonify({"error": "Check as_of, hold_years, and listing_years"}), 400
    if universe not in {"nifty50", "nifty500", "recent"}:
        return jsonify({"error": "universe must be nifty50, nifty500, or recent"}), 400
    if listing_years not in {1, 3, 5}:
        return jsonify({"error": "listing_years must be 1, 3, or 5"}), 400
    if hold_years not in {1, 3, 5}:
        return jsonify({"error": "hold_years must be 1, 3, or 5"}), 400
    if as_of > date.today():
        return jsonify({"error": "as_of cannot be in the future"}), 400

    def target():
        return run_backtest(
            universe, as_of, hold_years, require_price, _progress("backtest"), listing_years=listing_years
        )

    return _start("backtest", target)


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5055, debug=False, threaded=True)
