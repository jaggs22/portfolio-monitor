"""Pipeline jobs. Each job is a function of injected clients and an output directory, so tests run offline."""
import datetime as dt
import json
import re
import time
from pathlib import Path

from . import config, history, news as newsmod, sec, yahoo, yf_extra


def write_json(path, obj, compact=True):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, separators=(",", ":") if compact else None, indent=None if compact else 1, allow_nan=False, default=str))
    tmp.replace(path)


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return default


def iso(ts=None):
    return dt.datetime.fromtimestamp(ts or time.time(), dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# Anything that looks like a credential is masked before errors are published to the public data branch.
_SECRET = re.compile(r"AIza[0-9A-Za-z_\-]{20,}|nvapi-[0-9A-Za-z_\-]{20,}|gsk_[0-9A-Za-z]{20,}|sk-[0-9A-Za-z_\-]{20,}|gh[pousr]_[0-9A-Za-z]{20,}|(?<=[?&]key=)[^&\s'\"]+")


def redact(text):
    return _SECRET.sub("<redacted>", str(text))


def record(out, job, ok, errors, count, now=None):
    h = read_json(Path(out) / "health.json", {}) or {}
    h[job] = {"last_run": iso(now), "ok": ok, "count": count, "errors": [redact(e) for e in errors[:20]]}
    h["generated_at"] = iso(now)
    write_json(Path(out) / "health.json", h, compact=False)


def job_quotes(http, out, tickers=None, now=None, stooq_http=None):
    tickers = tickers or config.TICKERS
    out = Path(out)
    prev = read_json(out / "quotes.json", {}) or {}
    quotes, markets, errors = dict(prev.get("quotes") or {}), dict(prev.get("markets_by_symbol") or {}), []
    fresh = 0
    for sym in tickers:
        try:
            parsed = yahoo.fetch_chart(http, sym, "1d", "5m")
            q = yahoo.quote_from_chart(parsed, now)
            if not q:
                raise ValueError("no quote in response")
            quotes[sym] = q
            fresh += 1
            write_json(out / "intraday" / f"{sym}.json", {"ticker": sym, "asof": iso(now), "prev_close": q["prev_close"], "bars": [b[:6] for b in parsed["bars"]]})
        except Exception as e:  # noqa: BLE001
            errors.append(f"{sym}: {e}")
            q = None
            if stooq_http is not None:  # Yahoo sometimes refuses cloud runners: fall back to Stooq's end-of-day bars
                try:
                    q = yahoo.quote_from_bars(yahoo.stooq_history(stooq_http, sym))
                except Exception as e2:  # noqa: BLE001
                    errors.append(f"{sym} stooq: {e2}")
            if q and not (quotes.get(sym) and quotes[sym].get("provider") == "yahoo" and quotes[sym].get("asof", 0) > q["asof"]):
                quotes[sym] = q
                fresh += 1
            elif sym in quotes:
                quotes[sym]["stale"] = True
    for sym, label in config.MARKET_SYMBOLS.items():
        try:
            parsed = yahoo.fetch_chart(http, sym, "1d", "15m")
            q = yahoo.quote_from_chart(parsed, now)
            if not q:
                raise ValueError("no quote in response")
            markets[sym] = dict(q, label=label, symbol=sym)
        except Exception as e:  # noqa: BLE001
            errors.append(f"{sym}: {e}")
            if sym in markets:
                markets[sym]["stale"] = True
    doc = {"asof": iso(now), "provider": "Yahoo Finance chart feed", "delayed": True, "quotes": quotes,
           "markets": [markets[s] for s in config.MARKET_SYMBOLS if s in markets], "markets_by_symbol": markets}
    write_json(out / "quotes.json", doc)
    record(out, "quotes", fresh > 0, errors, fresh, now)
    return doc


def job_history(http, stooq_http, out, tickers=None, now=None, job="history"):
    tickers = tickers or (config.TICKERS + config.BENCH)
    errors, done = [], 0
    for sym in tickers:
        bars, source = [], "yahoo"
        try:
            bars = yahoo.fetch_chart(http, sym, "5y", "1d")["bars"]
        except Exception as e:  # noqa: BLE001
            errors.append(f"{sym} yahoo: {e}")
        if len(bars) < 30:
            try:
                bars, source = yahoo.stooq_history(stooq_http, sym), "stooq"
            except Exception as e:  # noqa: BLE001
                errors.append(f"{sym} stooq: {e}")
        if len(bars) < 30:
            continue
        doc = history.build_history(bars)
        doc.update({"ticker": sym, "asof": iso(now), "source": source})
        try:  # full listing history, monthly, for long-period total shareholder return
            mo = history.monthly_series(yahoo.fetch_chart(http, sym, "max", "1mo")["bars"])
            if len(mo) >= 12:
                doc["monthly"] = mo
        except Exception as e:  # noqa: BLE001
            errors.append(f"{sym} yahoo monthly: {e}")
        write_json(Path(out) / "history" / f"{sym}.json", doc)
        done += 1
    record(out, job, done > 0, errors, done, now)
    return done


def job_news(yf_fetch, rss_http, out, tickers=None, now=None):
    tickers = tickers or config.TICKERS
    per, errors = {}, []
    for sym in tickers:
        items = []
        try:
            items = newsmod.parse_yf_news(yf_fetch(sym)[2])
        except Exception as e:  # noqa: BLE001
            errors.append(f"{sym} yfinance: {e}")
        if not items:
            try:
                items = newsmod.parse_rss(rss_http.text(f"https://feeds.finance.yahoo.com/rss/2.0/headline?s={sym}&region=US&lang=en-US"))
            except Exception as e:  # noqa: BLE001
                errors.append(f"{sym} rss: {e}")
        per[sym] = newsmod.drop_offtopic(sym, items)[:12]
        write_json(Path(out) / "news" / f"{sym}.json", {"ticker": sym, "asof": iso(now), "items": per[sym]})
    merged = newsmod.merge(per)
    write_json(Path(out) / "news.json", {"asof": iso(now), "items": merged})
    record(out, "news", bool(merged), errors, len(merged), now)
    return merged


def job_fundamentals(sec_http, yf_fetch, out, tickers=None, now=None, ciks=None):
    tickers = tickers or config.TICKERS
    ciks = ciks or config.ciks()
    errors, done = [], 0
    for sym in tickers:
        stmt, source, notes = None, [], []
        try:
            if sym in ciks:
                facts = sec_http.json(sec.FACTS.format(cik=ciks[sym]))
                pre = config.PREDECESSOR_CIKS.get(sym)
                if pre and pre != ciks[sym]:
                    try:
                        facts = sec.merge_facts(facts, sec_http.json(sec.FACTS.format(cik=pre)))
                        notes.append(f"History before the reorganisation from the predecessor filer (CIK {pre})")
                    except Exception as e:  # noqa: BLE001
                        errors.append(f"{sym} sec predecessor: {e}")
                stmt = sec.build_statements(facts)
                stmt["annual"]["provenance"] = sec.provenance(facts, stmt)
                stmt["meta"]["cik"] = ciks[sym]
                if not stmt["annual"]["period_ends"] or "revenue" in stmt["meta"]["missing"] and "net_income" in stmt["meta"]["missing"]:
                    stmt = None
                    notes.append("SEC returned no usable history")
                else:
                    source.append("SEC EDGAR XBRL companyfacts")
        except Exception as e:  # noqa: BLE001
            errors.append(f"{sym} sec: {e}")
        yfn, prof = {"annual": {}, "quarterly": {}}, {}
        try:
            yfn, prof, _news, yerrs = yf_fetch(sym)
            errors.extend(f"{sym} yfinance {x}" for x in yerrs)
        except Exception as e:  # noqa: BLE001
            errors.append(f"{sym} yfinance: {e}")
        if stmt:
            n = yf_extra.fill_missing(stmt, yfn)
            if n:
                source.append(f"Yahoo Finance (filled {n} empty cells)")
        elif yfn["annual"] or yfn["quarterly"] or yf_extra.load_curated(sym):
            cur = yf_extra.load_curated(sym)
            ppy = 4
            if cur:
                n = yf_extra.apply_curated(yfn, cur, prof.get("usd_rate"))
                if n:
                    ppy = cur.get("periods_per_year", 4)
                    source.append(f"Company results releases ({n} figures entered by hand; {cur.get('currency', 'USD')} converted at {prof.get('usd_rate')})")
                    notes.append(cur.get("basis", ""))
                    prof["curated_sources"] = cur.get("sources", [])
                else:
                    errors.append(f"{sym} curated statements skipped: no {cur.get('currency')} to USD rate")
            stmt = yf_extra.from_yf_only(yfn, periods_per_year=ppy)
            source.append("Yahoo Finance for other lines and earlier years" if cur else "Yahoo Finance (SEC history unavailable)")
        if not stmt:
            continue
        doc = {"ticker": sym, "asof": iso(now), "sources": source, "notes": notes, "profile": prof}
        doc.update(stmt)
        write_json(Path(out) / "fundamentals" / f"{sym}.json", doc)
        done += 1
    record(out, "fundamentals", done > 0, errors, done, now)
    return done


def job_filings(sec_http, out, tickers=None, now=None, ciks=None, bases=None):
    """Detect new 10-Q/10-K filings, compute growth ratios, and return the tickers whose filing changed."""
    tickers = tickers or config.TICKERS
    ciks = ciks or config.ciks()
    bases = bases or config.base_period_ends()
    out = Path(out)
    state = read_json(out / "filings.json", {}) or {}
    filings = dict(state.get("filings") or {})
    errors, changed = [], []
    for sym in tickers:
        if sym not in ciks or sym not in bases:
            continue
        try:
            latest = sec.latest_periodic(sec_http.json(sec.SUBMISSIONS.format(cik=ciks[sym])))
            known = filings.get(sym)
            if latest and latest["period"] > bases[sym] and (not known or known.get("accession") != latest["accession"]):
                f = sec.build_filing(sec_http.json(sec.FACTS.format(cik=ciks[sym])), latest, bases[sym])
                if f:
                    filings[sym] = f
                    changed.append(sym)
        except Exception as e:  # noqa: BLE001
            errors.append(f"{sym}: {e}")
    write_json(out / "filings.json", {"generated_at": iso(now), "source": "SEC EDGAR", "filings": filings}, compact=False)
    record(out, "filings", not errors or bool(filings), errors, len(changed), now)
    return changed


def job_evidence(out, research_dir=None, tickers=None, now=None):
    """Recompute tripwire readings, statistical driver checks and review flags from what the other jobs published."""
    from . import evidence
    out, research_dir = Path(out), Path(research_dir or config.RESEARCH_DIR)
    tickers = [t for t in (tickers or config.TICKERS) if (research_dir / f"{t}.json").exists()]
    filings = (read_json(out / "filings.json", {}) or {}).get("filings", {})
    quotes = (read_json(out / "quotes.json", {}) or {}).get("quotes", {})
    errors, done = [], 0
    for sym in tickers:
        try:
            research = read_json(research_dir / f"{sym}.json")
            stmts = read_json(out / "fundamentals" / f"{sym}.json")
            if not stmts:
                errors.append(f"{sym}: no statements yet")
                continue
            bars = (read_json(out / "history" / f"{sym}.json", {}) or {}).get("bars") or []
            price = (quotes.get(sym) or {}).get("price")
            write_json(out / "evidence" / f"{sym}.json", evidence.build_evidence(sym, research, stmts, bars, filings.get(sym), price, now or time.time()))
            done += 1
        except Exception as e:  # noqa: BLE001
            errors.append(f"{sym}: {e}")
    record(out, "evidence", done > 0, errors, done, now)
    return done


def job_mgmt(sec_http, yf_mgmt, llm_call, out, tickers=None, now=None, ciks=None, max_new_releases=3):
    """Management quality. Releases are parsed incrementally: only 8-K earnings releases not already in the cache are
    sent for extraction, so the free-tier model sees a few documents a day at most."""
    from . import llm, mgmt
    tickers = tickers or config.TICKERS
    ciks = ciks or config.ciks()
    out = Path(out)
    errors, done = [], 0
    cache = read_json(out / "mgmt_cache.json", {}) or {}
    for sym in tickers:
        yfm = {}
        try:
            yfm, errs = yf_mgmt(sym)
            errors.extend(f"{sym} yfinance {x}" for x in errs)
        except Exception as e:  # noqa: BLE001
            errors.append(f"{sym} yfinance: {e}")
        ex = cache.setdefault(sym, {})
        if llm_call and sec_http and sym in ciks:
            try:
                subs = sec_http.json(sec.SUBMISSIONS.format(cik=ciks[sym]))
                new = 0
                for f in llm.earnings_filings(subs):
                    if f["accession"] in ex or new >= max_new_releases:
                        continue
                    text = llm.fetch_release(sec_http, ciks[sym], f)
                    new += 1
                    if not text:
                        ex[f["accession"]] = {"date": f["filed"], "guidance": [], "reported": [], "rejected": 0, "note": "no exhibit found"}
                        continue
                    ex[f["accession"]] = llm.extract(llm_call, sym, f["filed"], text)
            except Exception as e:  # noqa: BLE001
                errors.append(f"{sym} releases: {e}")
        cur = yf_extra.load_curated(sym)
        extractions = list(ex.values()) + list((cur or {}).get("releases") or [])
        ledger = llm.build_ledger(extractions) if extractions else None
        stmts = read_json(out / "fundamentals" / f"{sym}.json")
        if not stmts and not yfm:
            continue
        doc = mgmt.build_mgmt(sym, stmts or {}, yfm, ledger if ledger and ledger["n"] else None, iso(now))
        doc["releases_parsed"] = len(ex)
        doc["llm"] = bool(llm_call)
        write_json(out / "mgmt" / f"{sym}.json", doc)
        done += 1
    write_json(out / "mgmt_cache.json", cache)
    record(out, "mgmt", done > 0, errors, done, now)
    return done


# ---------- peers and segments (core names) ----------
CORE = [t for t, tier in config.TIERS.items() if tier == "core"]


def job_peers(peer_fetch, out, tickers=None, now=None):
    """Peer valuation table per core name. peer_fetch(ticker) -> (row, errors). Each distinct ticker is fetched once."""
    from . import peers as P
    subjects = [t for t in (tickers or CORE) if t in P.PEERS]
    errors, cache, done = [], {}, 0
    prev = {t: read_json(Path(out) / "peers" / f"{t}.json", {}) or {} for t in subjects}
    for sub in subjects:
        cfg = P.PEERS[sub]
        rows = []
        for tk in [sub] + cfg["default"] + cfg["optional"]:
            if tk not in cache:
                try:
                    row, errs = peer_fetch(tk)
                    errors.extend(errs)
                except Exception as e:  # noqa: BLE001
                    row = None
                    errors.append(f"{tk}: {e}")
                if row is None:  # keep the last good row rather than drop the peer
                    old = next((r for r in prev[sub].get("rows", []) if r["ticker"] == tk), None)
                    if old:
                        row = dict(old, stale=True)
                cache[tk] = row
            if cache[tk]:
                rows.append(dict(cache[tk], role="subject" if tk == sub else "default" if tk in cfg["default"] else "optional"))
        if not rows:
            continue
        doc = {"ticker": sub, "asof": iso(now), "source": "Yahoo Finance via yfinance (statements, consensus estimates, FX)",
               "why": cfg["why"], "method": P.__doc__.split("Method, stated in the output so the app can show it:")[1].split("Pure functions")[0].strip(),
               "rows": rows, "summary": P.summarise(rows, sub, set(cfg["default"]))}
        write_json(Path(out) / "peers" / f"{sub}.json", doc)
        done += 1
    record(out, "peers", done > 0, errors, done, now)
    return done


def job_segments(sec_http, out, tickers=None, now=None, ciks=None):
    """Segment and revenue-mix views from each core name's latest 10-Q and 10-K, plus the plain-text MD&A and the
    latest earnings release saved under raw/ so the written analysis can be checked against the source."""
    from . import segments as S, llm
    ciks = ciks or config.ciks()
    errors, done = [], 0
    for sym in [t for t in (tickers or CORE) if t in CORE]:
        if sym not in ciks:
            continue
        try:
            subs = sec_http.json(sec.SUBMISSIONS.format(cik=ciks[sym]))
        except Exception as e:  # noqa: BLE001
            errors.append(f"{sym} submissions: {e}")
            continue
        res, errs = S.fetch_segments(sec_http, ciks[sym], subs)
        errors.extend(f"{sym} {x}" for x in errs)
        # a company reorganised under a new CIK has no annual report there yet: take the last one from its predecessor
        pre = config.PREDECESSOR_CIKS.get(sym)
        if pre and pre != ciks[sym] and not res["annual"]:
            try:
                res2, errs2 = S.fetch_segments(sec_http, pre, sec_http.json(sec.SUBMISSIONS.format(cik=pre)))
                if res2["annual"]:
                    res["annual"] = res2["annual"]
                    res.setdefault("inventory", {})["annual"] = (res2.get("inventory") or {}).get("annual")
                    res["filings"]["annual"] = res2["filings"].get("annual")
                errors.extend(f"{sym} predecessor {x}" for x in errs2)
            except Exception as e:  # noqa: BLE001
                errors.append(f"{sym} predecessor segments: {e}")
        if not (res["quarterly"] or res["annual"]):
            inv = res.get("inventory") or {}
            errors.append(f"{sym} segments: no revenue breakdown found; axes tagged: " + json.dumps({k: list((v or {}).keys())[:12] if isinstance(v, dict) else v for k, v in inv.items()})[:600])
        if res["quarterly"] or res["annual"]:
            write_json(Path(out) / "segments" / f"{sym}.json", dict(ticker=sym, asof=iso(now), source="SEC EDGAR XBRL instance (dimensional facts)", **res))
            done += 1
        # source text for the analysis
        lf = S.latest_filings(subs)
        f = max(lf.values(), key=lambda x: x["filed"]) if lf else None
        if f:
            try:
                acc = f["accession"].replace("-", "")
                html = sec_http.text(f"https://www.sec.gov/Archives/edgar/data/{int(ciks[sym])}/{acc}/{f['primary']}")
                (Path(out) / "raw").mkdir(parents=True, exist_ok=True)
                (Path(out) / "raw" / f"{sym}_mdna.txt").write_text(f"{f['form']} for period {f['period']}, filed {f['filed']}\n\n" + S.mdna_text(html))
            except Exception as e:  # noqa: BLE001
                errors.append(f"{sym} mdna: {e}")
        rel = llm.earnings_filings(subs, n=1)
        if rel:
            try:
                txt = llm.fetch_release(sec_http, ciks[sym], rel[0])
                if txt:
                    (Path(out) / "raw" / f"{sym}_release.txt").write_text(f"8-K earnings release filed {rel[0]['filed']}\n\n" + txt[:150000])
            except Exception as e:  # noqa: BLE001
                errors.append(f"{sym} release: {e}")
    record(out, "segments", done > 0, errors, done, now)
    return done


def job_baserates(sec_http, out, now=None, max_age_days=30, last_year=None):
    """Revenue-growth and margin-change base rates from SEC XBRL frames. Rebuilt monthly (history barely moves)."""
    from . import baserates as B
    path = Path(out) / "baserates.json"
    cur = read_json(path)
    t = now or time.time()
    if cur and cur.get("version") == B.VERSION and cur.get("built_ts") and t - cur["built_ts"] < max_age_days * 86400:
        return cur
    last = last_year or dt.datetime.fromtimestamp(t, dt.timezone.utc).year - 1
    first = 2009
    rev, ni, errors = B.fetch(sec_http, first, last)
    ok = len(rev) > 1000
    if ok:
        res = B.build(rev, ni, first, last)
        res.update(asof=iso(now), built_ts=t, source="SEC EDGAR XBRL frames API", filers=len(rev))
        write_json(path, res)
    record(out, "baserates", ok, errors if not ok else [e for e in errors if "Revenues" in e or "NetIncome" in e], len(rev), now)
    return read_json(path)


# ---------- consensus EPS revisions (all names) ----------
def job_consensus(fetch, out, tickers=None, now=None):
    """consensus.json: today's consensus EPS for the current and next fiscal year, Yahoo's 7/30/60/90-day trend and
    revision counts, and a growing daily history so revisions can be measured over longer periods."""
    from . import consensus as C
    tickers = tickers or config.TICKERS
    prev = read_json(Path(out) / "consensus.json", {}) or {}
    names = dict(prev.get("tickers") or {})
    today = dt.datetime.fromtimestamp(now or time.time(), dt.timezone.utc).date().isoformat()
    errors, done = [], 0
    for sym in tickers:
        fund = read_json(Path(out) / "fundamentals" / f"{sym}.json", {}) or {}
        ends = ((fund.get("annual") or {}).get("period_ends")) or []
        labels = C.fy_labels(ends[-1] if ends else None)
        if not labels:
            errors.append(f"{sym}: no fiscal year end to label the estimates")
            continue
        try:
            got, errs = fetch(sym)
            errors.extend(errs)
        except Exception as e:  # noqa: BLE001
            errors.append(f"{sym}: {e}")
            continue
        trend = got.get("trend") or {}
        if not trend:
            continue
        old = names.get(sym) or {}
        hist = C.update_history(old.get("history"), today, labels, trend)
        names[sym] = {"labels": labels, "trend": {k: {str(d): v for d, v in x.items()} for k, x in trend.items()},
                      "revisions": got.get("revisions") or {}, "analysts": got.get("analysts") or {},
                      "history": hist, "oldest_days": C.oldest_days(hist), "asof": iso(now)}
        done += 1
    doc = {"asof": iso(now), "source": "Yahoo Finance consensus EPS (eps_trend, eps_revisions) via yfinance; daily archive from the first run",
           "method": C.__doc__.split("Pure functions")[0].strip(), "tickers": names}
    write_json(Path(out) / "consensus.json", doc)
    record(out, "consensus", done > 0, errors, done, now)
    return done


# ---------- downloadable Excel models ----------
def _model_inputs(out, sym, research_dir=None):
    research_dir = Path(research_dir or Path(__file__).resolve().parent.parent / "public" / "data" / "research")
    fund = read_json(Path(out) / "fundamentals" / f"{sym}.json")
    if not fund:
        return None
    quotes = read_json(Path(out) / "quotes.json", {}) or {}
    market = read_json(Path(__file__).resolve().parent.parent / "public" / "data" / "market.json", {}) or {}
    rates = dict(market.get("rates") or {})
    tnx = ((quotes.get("markets_by_symbol") or {}).get("^TNX") or {})
    if tnx.get("price") and 0.5 < tnx["price"] < 15:
        when = dt.datetime.fromtimestamp(tnx["asof"], dt.timezone.utc).strftime("%d %b %Y") if tnx.get("asof") else ""
        rates.update({"rf": round(tnx["price"], 3), "rf_src": f"US 10-year Treasury yield, Yahoo ^TNX, {when}"})
    rates["erp_src"] = (rates.get("erp_src") or "") + (f" (as of {market.get('as_of')})" if market.get("as_of") else "")
    peers = read_json(Path(out) / "peers" / f"{sym}.json", {}) or {}
    prow = next((r for r in peers.get("rows") or [] if r.get("role") == "subject"), {}) or {}
    prow = dict(prow, asof=peers.get("asof", ""))
    return {"fund": fund, "seg": read_json(Path(out) / "segments" / f"{sym}.json", {}) or {}, "peer": prow,
            "research": read_json(research_dir / f"{sym}.json", {}) or {}, "quote": (quotes.get("quotes") or {}).get(sym) or {},
            "rates": rates, "consensus": read_json(Path(out) / "consensus.json", {}) or {},
            "cik": ((market.get("stocks") or {}).get(sym) or {}).get("cik", "").lstrip("0")}


def job_models(xlmodel, out, tickers=None, now=None, research_dir=None, recalc=True):
    """models/<T>.xlsx per covered name, plus models/index.json (built time, method, value, gaps) for the app."""
    from . import xlrecalc
    tickers = tickers or config.TICKERS
    idx = read_json(Path(out) / "models" / "index.json", {}) or {}
    names = dict(idx.get("models") or {})
    errors, done = [], 0
    (Path(out) / "models").mkdir(parents=True, exist_ok=True)
    for sym in tickers:
        try:
            d = _model_inputs(out, sym, research_dir)
            if not d:
                continue
            d["asof"] = iso(now)
            wb, summary = xlmodel.build(sym, d)
            path = Path(out) / "models" / f"{sym}.xlsx"
            wb.save(path)
            check = xlrecalc.recalc(str(path)) if recalc else None
            if check and check["errors"]:
                errors.append(f"{sym} model: {len(check['errors'])} formula errors, first {check['errors'][:3]}")
            vps = None
            ex = {}
            if check is not None:
                from openpyxl import load_workbook
                v = load_workbook(path, data_only=True)
                sh, cell = summary["value_cell"].split("!")
                vps = v[sh][cell.replace("$", "")].value
                ex = xlmodel.extract(str(path), summary)
                ex.update({"ticker": sym, "asof": iso(now)})
                write_json(Path(out) / "models" / f"{sym}.json", ex)
            names[sym] = {"asof": iso(now), "method": summary.get("method"), "value_per_share": round(vps, 2) if isinstance(vps, (int, float)) else None,
                          "history": f"{summary['fy_hist'][0]}-{summary['fy_hist'][-1]}", "forecast": f"{summary['fy_fc'][0]}-{summary['fy_fc'][-1]}",
                          "gaps": summary.get("gaps") or [], "needs_input": bool(summary.get("needs_input")), "bytes": path.stat().st_size, "recalculated": check is not None,
                          "formula_errors": len(check["errors"]) if check else None,
                          # the app reruns this exact valuation from these inputs and the research drivers (engine.js)
                          "dcf": ex.get("dcf"), "call": {k: (ex.get("stages") or {}).get(k) for k in ("pt", "tret", "hurdle", "rating", "dps1")}}
            done += 1
        except Exception as e:  # noqa: BLE001
            errors.append(f"{sym} model: {e}")
    write_json(Path(out) / "models" / "index.json", {"asof": iso(now), "models": names}, compact=False)
    record(out, "models", done > 0, errors, done, now)
    return done
