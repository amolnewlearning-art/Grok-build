const scanState = { rows: [] };
const btState = { picks: [] };

function esc(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function pct(value) {
  if (value === null || value === undefined || Number.isNaN(value)) return "missing";
  return (value * 100).toFixed(1) + "%";
}

function showStatus(id, text) {
  document.getElementById(id).textContent = text;
}

let csrfToken = null;

async function csrfHeader() {
  if (!csrfToken) {
    const res = await fetch("/api/csrf");
    const data = await res.json();
    csrfToken = data.token;
  }
  return csrfToken;
}

async function postJson(url, body) {
  const token = await csrfHeader();
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-CSRFToken": token },
    body: JSON.stringify(body),
  });
  if (res.status === 400) {
    csrfToken = null;
  }
  return res;
}

async function poll(kind, statusId, jobId) {
  const query = "?job_id=" + encodeURIComponent(jobId);
  while (true) {
    const res = await fetch("/api/status/" + kind + query);
    const job = await res.json();
    if (!res.ok) {
      showStatus(statusId, job.error || "This run could not be followed.");
      return null;
    }
    if (job.status === "running") {
      const p = job.progress;
      showStatus(
        statusId,
        p ? `Working: ${p.stage} ${p.done} of ${p.total} (${p.symbol})` : "Starting…"
      );
      await new Promise((r) => setTimeout(r, 700));
      continue;
    }
    if (job.status === "error") {
      showStatus(statusId, "Stopped: " + (job.error || "unknown error"));
      return null;
    }
    if (job.status === "done") {
      const result = await fetch("/api/result/" + kind + query);
      const payload = await result.json();
      if (!result.ok) {
        showStatus(statusId, payload.error || "The finished result could not be read.");
        return null;
      }
      return payload;
    }
    showStatus(statusId, "No result yet.");
    return null;
  }
}

function checkValue(row, name) {
  const check = (row.checks || []).find((c) => c.name === name);
  if (!check) return "—";
  return check.status;
}

function renderScan() {
  const filter = document.getElementById("scan-filter").value;
  const q = document.getElementById("scan-search").value.trim().toLowerCase();
  const rows = scanState.rows.filter((row) => {
    if (filter === "pass" && !row.passed) return false;
    if (filter === "fail" && row.passed) return false;
    if (!q) return true;
    return (row.symbol + " " + row.name).toLowerCase().includes(q);
  });
  const host = document.getElementById("scan-table");
  if (!scanState.rows.length) {
    host.innerHTML = '<p class="empty">The scan returned no stocks.</p>';
    return;
  }
  if (!rows.length) {
    host.innerHTML = '<p class="empty">No stocks match this filter. Clear the search or change the pass/fail filter.</p>';
    return;
  }
  const listingView = rows.some((row) => row.nse_listing_date);
  const body = rows.map((row, idx) => {
    const growth = (row.checks || []).find((c) => c.name === "Earnings growth");
    const cagr = growth && growth.numbers && growth.numbers.cagr;
    const ret = (row.checks || []).find((c) => c.name === "Return on equity or capital");
    let retText = "missing";
    if (ret && ret.numbers && ret.numbers.returns && ret.numbers.returns.length) {
      retText = ret.numbers.returns.map((r) => r.label + " " + r.latest.toFixed(1) + "%").join(", ");
    } else if (ret && ret.status === "missing") {
      retText = "missing";
    }
    const ctx = row.listing_context || {};
    const since = ctx.ok ? pct(ctx.stock_return) : "missing";
    const listingCells = listingView
      ? `<td>${esc(row.nse_listing_date || "missing")}</td>
         <td>${row.listing_age_days === null || row.listing_age_days === undefined ? "missing" : esc(row.listing_age_days + " days")}</td>
         <td>${since}</td>`
      : "";
    return `<tr class="stock" data-idx="${scanState.rows.indexOf(row)}">
      <td>${esc(row.symbol)}</td>
      <td>${esc(row.name || "")}</td>
      ${listingCells}
      <td class="${row.passed ? "pass" : "fail"}">${row.passed ? "Pass" : "Fail"}</td>
      <td>${growth ? esc(growth.status) : "missing"}</td>
      <td>${cagr === null || cagr === undefined ? "missing" : pct(cagr)}</td>
      <td>${retText}</td>
      <td>${checkValue(row, "Lender asset quality")}</td>
      <td>${checkValue(row, "Price vs Nifty")}</td>
    </tr>`;
  }).join("");
  const listingHead = listingView
    ? "<th>NSE listing date</th><th>Age</th><th>Since first close</th>"
    : "";
  host.innerHTML = `<table>
    <thead><tr>
      <th>Symbol</th><th>Name</th>${listingHead}<th>Result</th><th>Earnings</th><th>3y profit CAGR</th>
      <th>Return</th><th>Lender NPA</th><th>Price vs Nifty</th>
    </tr></thead>
    <tbody>${body}</tbody>
  </table>`;
  host.querySelectorAll("tr.stock").forEach((tr) => {
    tr.addEventListener("click", () => openDetail(scanState.rows[Number(tr.dataset.idx)]));
  });
}

function openDetail(row) {
  const blocks = [...(row.checks || []), ...(row.clues || [])].map((check) => {
    return `<div class="check-block">
      <strong>${esc(check.name)}</strong>
      <span class="${check.status === "pass" ? "pass" : check.status === "fail" ? "fail" : "missing"}"> ${esc(check.status)}</span>
      <p>${esc(check.detail)}</p>
    </div>`;
  }).join("");
  document.getElementById("detail-body").innerHTML =
    `<h2>${esc(row.symbol)}</h2>
     <p>${esc(row.name || "")} · ${esc(row.industry || "industry missing")}</p>
     <p class="${row.passed ? "pass" : "fail"}">${row.passed ? "Passed the required checks" : "Did not pass"} as of ${esc(row.as_of)}</p>
     ${row.nse_listing_date ? `<p>NSE listing date: ${esc(row.nse_listing_date)}. Age on the as-of date: ${esc(row.listing_age_days)} days. A watch row is not a buy call.</p>` : ""}
     <p>Source: ${esc(row.source || "missing")} · figures basis: ${esc(row.basis || "missing")}</p>
     <p>${esc(row.statement_note || "")}</p>
     ${blocks}`;
  document.getElementById("detail").hidden = false;
}

function renderBacktest(result) {
  const limits = document.getElementById("bt-limits");
  limits.hidden = false;
  limits.innerHTML = "<strong>Limits</strong><ul>" + result.limits.map((x) => `<li>${esc(x)}</li>`).join("") + "</ul>";
  const s = result.summary;
  const summary = document.getElementById("bt-summary");
  summary.hidden = false;
  if (!result.picks.length) {
    summary.innerHTML = `<p class="empty">No stock passed the rules on ${result.as_of}. Nothing is shown as a forward return.</p>`;
    document.getElementById("bt-table").innerHTML = "";
    return;
  }
  summary.innerHTML = `
    <p><strong>${s.picks}</strong> names passed as of ${result.as_of}. Holding period: ${result.hold_years} years.</p>
    <p>Forward price available for ${s.with_forward_price}. Missing forward price: ${s.missing_forward_price}.</p>
    <p>Median stock return: ${pct(s.median_stock_return)}. Mean stock return: ${pct(s.mean_stock_return)}.
       Nifty return: ${pct(s.nifty_return)}. Median excess vs Nifty: ${pct(s.median_excess)}.
       Beat the Nifty: ${s.beat_nifty} of ${s.with_forward_price}.</p>
    <p>Nifty window: ${result.nifty.start_date || "missing"} to ${result.nifty.end_date || "missing"}.</p>`;
  const rows = result.picks.map((pick, idx) => {
    const fwd = pick.forward || {};
    return `<tr class="stock" data-idx="${idx}">
      <td>${esc(pick.symbol)}</td>
      <td>${esc(pick.name || "")}</td>
      <td>${fwd.ok ? pct(fwd.return) : "missing"}</td>
      <td>${pick.nifty_return === null || pick.nifty_return === undefined ? "missing" : pct(pick.nifty_return)}</td>
      <td>${pick.excess === null || pick.excess === undefined ? "missing" : pct(pick.excess)}</td>
      <td>${fwd.ok ? esc(fwd.start_date + " → " + fwd.end_date) : esc(fwd.error || "missing")}</td>
    </tr>`;
  }).join("");
  document.getElementById("bt-table").innerHTML = `<table>
    <thead><tr>
      <th>Symbol</th><th>Name</th><th>Stock return</th><th>Nifty return</th><th>Excess</th><th>Price window</th>
    </tr></thead>
    <tbody>${rows}</tbody>
  </table>`;
  document.querySelectorAll("#bt-table tr.stock").forEach((tr) => {
    tr.addEventListener("click", () => {
      const pick = result.picks[Number(tr.dataset.idx)];
      openDetail({
        symbol: pick.symbol,
        name: pick.name,
        industry: pick.industry,
        passed: true,
        as_of: result.as_of,
        source: "Same rules as the scanner",
        basis: "",
        checks: pick.checks,
        clues: pick.clues,
        nse_listing_date: pick.nse_listing_date,
        listing_age_days: pick.listing_age_days,
      });
    });
  });
}

function syncListingWindow(universeSelect, windowLabel) {
  windowLabel.hidden = universeSelect.value !== "recent";
}

const scanUniverse = document.getElementById("scan-universe");
const scanListingWindow = document.getElementById("scan-listing-window");
const btUniverse = document.querySelector("#bt-form select[name=universe]");
const btListingWindow = document.getElementById("bt-listing-window");
scanUniverse.addEventListener("change", () => syncListingWindow(scanUniverse, scanListingWindow));
btUniverse.addEventListener("change", () => syncListingWindow(btUniverse, btListingWindow));
syncListingWindow(scanUniverse, scanListingWindow);
syncListingWindow(btUniverse, btListingWindow);

document.querySelectorAll(".tab").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    document.getElementById("scanner").hidden = btn.dataset.tab !== "scanner";
    document.getElementById("backtest").hidden = btn.dataset.tab !== "backtest";
  });
});

document.getElementById("scan-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(event.target);
  showStatus("scan-status", "Starting scan…");
  const res = await postJson("/api/scan", {
    universe: form.get("universe"),
    as_of: form.get("as_of") || null,
    listing_years: Number(form.get("listing_years") || 5),
    require_price: form.get("require_price") === "on",
  });
  if (!res.ok) {
    const err = await res.json();
    showStatus("scan-status", err.error || "Scan could not start");
    return;
  }
  const started = await res.json();
  const result = await poll("scan", "scan-status", started.job_id);
  if (!result) return;
  scanState.rows = result.rows || [];
  document.getElementById("scan-toolbar").hidden = false;
  const summary = document.getElementById("scan-summary");
  summary.hidden = false;
  summary.innerHTML = `<p>Scanned ${result.counts.scanned}. Passed ${result.counts.passed}. Failed ${result.counts.failed}. Source page missing: ${result.counts.source_missing}. Earnings history missing: ${result.counts.earnings_missing ?? "missing"}.</p>
    <p>${result.coverage}</p>
    <p>Click a row to see why it passed or failed, with the figures used. Price since listing is context only.</p>`;
  showStatus("scan-status", "Scan finished as of " + result.as_of + ".");
  renderScan();
});

document.getElementById("bt-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(event.target);
  showStatus("bt-status", "Starting backtest…");
  const res = await postJson("/api/backtest", {
    universe: form.get("universe"),
    as_of: form.get("as_of"),
    hold_years: Number(form.get("hold_years")),
    listing_years: Number(form.get("listing_years") || 5),
    require_price: form.get("require_price") === "on",
  });
  if (!res.ok) {
    const err = await res.json();
    showStatus("bt-status", err.error || "Backtest could not start");
    return;
  }
  const started = await res.json();
  const result = await poll("backtest", "bt-status", started.job_id);
  if (!result) return;
  btState.picks = result.picks || [];
  showStatus("bt-status", "Backtest finished.");
  renderBacktest(result);
});

document.getElementById("scan-filter").addEventListener("change", renderScan);
document.getElementById("scan-search").addEventListener("input", renderScan);
document.getElementById("detail-close").addEventListener("click", () => {
  document.getElementById("detail").hidden = true;
});
document.getElementById("detail").addEventListener("click", (event) => {
  if (event.target.id === "detail") document.getElementById("detail").hidden = true;
});

fetch("/api/meta")
  .then((r) => r.json())
  .then((meta) => {
    document.getElementById("disclaimer").textContent = meta.disclaimer;
    document.getElementById("coverage").textContent = meta.coverage;
    const rules = [...(meta.rules || []), ...(meta.listing_rules || [])];
    document.getElementById("rules").innerHTML = rules.map((rule) => `<li>${esc(rule)}</li>`).join("");
  })
  .catch(() => {
    document.getElementById("disclaimer").textContent =
      "Research tool only. Not investment advice. The page could not load the rest of the note.";
  });
