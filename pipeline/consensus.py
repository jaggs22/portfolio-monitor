"""Consensus EPS and its revisions over time.

Yahoo publishes, for the current and next fiscal year, today's mean EPS estimate and what it was 7, 30, 60 and 90
days ago (the "EPS trend"), plus how many analysts raised or cut in the last 7 and 30 days. That gives at most 90 days of
look-back. To go further, every run appends today's estimate to an archive, so the revision history grows by one point
a day from the first run onward. Nothing is extrapolated: a change is only reported between two stored points for the
same fiscal year.

Pure functions; the live yfinance call is fetch()."""
import datetime as dt

TREND_COLS = {"current": 0, "7daysAgo": 7, "30daysAgo": 30, "60daysAgo": 60, "90daysAgo": 90}
REV_COLS = {"upLast7days": "up7", "upLast30days": "up30", "downLast7Days": "down7", "downLast7days": "down7", "downLast30days": "down30"}
PERIODS = {"0y": "fy0", "+1y": "fy1"}
MAX_DAYS = 3660  # keep ten years of daily points


def _f(x):
    try:
        x = float(x)
        return x if x == x else None
    except (TypeError, ValueError):
        return None


def normalize_trend(df):
    """yfinance eps_trend frame -> {"fy0": {0: v, 7: v, 30: v, 60: v, 90: v}, "fy1": {...}}."""
    out = {}
    try:
        for row, key in PERIODS.items():
            if row not in df.index:
                continue
            vals = {}
            for col, days in TREND_COLS.items():
                if col in df.columns:
                    v = _f(df.loc[row, col])
                    if v is not None:
                        vals[days] = v
            if vals:
                out[key] = vals
    except Exception:  # noqa: BLE001
        return {}
    return out


def normalize_revisions(df):
    out = {}
    try:
        for row, key in PERIODS.items():
            if row not in df.index:
                continue
            vals = {}
            for col, name in REV_COLS.items():
                if col in df.columns:
                    v = _f(df.loc[row, col])
                    if v is not None:
                        vals[name] = int(v)
            if vals:
                out[key] = vals
    except Exception:  # noqa: BLE001
        return {}
    return out


def fy_labels(last_fy_end):
    """Fiscal-year labels for Yahoo's 0y and +1y rows, from the last reported fiscal year end (ISO date)."""
    if not last_fy_end:
        return None
    d = dt.date.fromisoformat(last_fy_end)
    return {"fy0": f"FY{d.year + 1}", "fy1": f"FY{d.year + 2}", "fy0_end": (d + dt.timedelta(days=365)).isoformat()}


def update_history(history, today, labels, trend):
    """Append today's estimates to a ticker's history. On the first run, seed it with Yahoo's 7/30/60/90-day points
    (marked src="trend") so a three-month change is available at once. history: [{"d": ISO, "eps": {label: v}, "src"}]."""
    hist = [h for h in (history or []) if h.get("d")]
    by_date = {h["d"]: h for h in hist}
    t0 = dt.date.fromisoformat(today)
    seed = not any(h.get("src") == "daily" for h in hist)
    for days in sorted({d for v in trend.values() for d in v}, reverse=True):
        d = (t0 - dt.timedelta(days=days)).isoformat()
        eps = {labels[k]: v[days] for k, v in trend.items() if days in v and k in labels}
        if not eps:
            continue
        if days == 0:
            row = by_date.get(d) or {"d": d, "eps": {}}
            row["eps"].update(eps)
            row["src"] = "daily"
            by_date[d] = row
        elif seed and d not in by_date:
            by_date[d] = {"d": d, "eps": eps, "src": "trend"}
    keep = (t0 - dt.timedelta(days=MAX_DAYS)).isoformat()
    return [by_date[k] for k in sorted(by_date) if k >= keep]


def change(history, days, label=None, tol=None):
    """Percent change in consensus EPS for one fiscal year over the last `days` days, between two stored points.
    Uses the fiscal year of the latest point (its nearest year, fy0) unless label is given. Returns
    {"pct", "from", "to", "label", "start_date", "end_date"} or None when no stored point is old enough."""
    if not history:
        return None
    last = history[-1]
    label = label or (sorted(last["eps"])[0] if last.get("eps") else None)
    if label not in (last.get("eps") or {}):
        return None
    end = dt.date.fromisoformat(last["d"])
    target = end - dt.timedelta(days=days)
    tol = tol if tol is not None else max(3, days // 10)
    best = None
    for h in history[:-1]:
        if label not in (h.get("eps") or {}):
            continue
        gap = abs((dt.date.fromisoformat(h["d"]) - target).days)
        if gap <= tol and (best is None or gap < best[0]):
            best = (gap, h)
    if not best:
        return None
    a, b = best[1]["eps"][label], last["eps"][label]
    if not a:
        return None
    return {"pct": round(b / a - 1, 6), "from": a, "to": b, "label": label, "start_date": best[1]["d"], "end_date": last["d"]}


def oldest_days(history, label=None):
    """How many days back the stored history reaches for one fiscal year (what the ranker can offer)."""
    if not history:
        return 0
    last = history[-1]
    label = label or (sorted(last["eps"])[0] if last.get("eps") else None)
    firsts = [h for h in history if label in (h.get("eps") or {})]
    if not firsts:
        return 0
    return (dt.date.fromisoformat(last["d"]) - dt.date.fromisoformat(firsts[0]["d"])).days


def fetch(ticker):
    """Live yfinance call. Returns ({"trend", "revisions", "analysts"}, errors)."""
    import yfinance as yf
    t = yf.Ticker(ticker)
    out, errors = {}, []
    try:
        out["trend"] = normalize_trend(t.eps_trend)
    except Exception as e:  # noqa: BLE001
        errors.append(f"{ticker} eps_trend: {e}")
    try:
        out["revisions"] = normalize_revisions(t.eps_revisions)
    except Exception as e:  # noqa: BLE001
        errors.append(f"{ticker} eps_revisions: {e}")
    try:
        ee = t.earnings_estimate
        out["analysts"] = {k: int(_f(ee.loc[r, "numberOfAnalysts"]) or 0) for r, k in PERIODS.items() if r in ee.index}
    except Exception as e:  # noqa: BLE001
        errors.append(f"{ticker} analysts: {e}")
    return out, errors
