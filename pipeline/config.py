"""Shared configuration for the data pipeline."""
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PUBLIC = ROOT / "public"
MARKET_JSON = PUBLIC / "data" / "market.json"
RESEARCH_DIR = PUBLIC / "data" / "research"

# SEC fair access requires a User-Agent that identifies the operator.
SEC_USER_AGENT = os.environ.get("SEC_USER_AGENT", "")
YAHOO_UA = os.environ.get(
    "YAHOO_UA",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
)

# The 16 covered names, all with full research. Rolls-Royce is covered through its US ADR (RYCEY, one ordinary share each),
# so prices stay in dollars; it files no SEC statements, so its fundamentals come from Yahoo, converted from sterling.
TIERS = {t: "core" for t in ["V", "LIN", "LLY", "MU", "PG", "MSFT", "JPM", "GOOGL", "WM", "COST", "KO", "AMZN", "XOM", "NEE", "AMT", "RYCEY"]}
BASIC = []
TICKERS = list(TIERS) + BASIC

# Benchmarks for relative performance: the S&P 500 and the SPDR sector funds (price history only).
BENCH = ["SPY", "XLB", "XLV", "XLF", "XLK", "XLP", "XLY", "XLC", "XLE", "XLU", "XLRE", "XLI"]
SECTOR_BENCH = {"Materials": "XLB", "Health care": "XLV", "Financials": "XLF", "Technology": "XLK",
                "Consumer staples": "XLP", "Consumer discretionary": "XLY", "Communication services": "XLC",
                "Energy": "XLE", "Utilities": "XLU", "Real estate": "XLRE", "Industrials": "XLI"}

# Index, rates, FX and commodity symbols for the markets strip.
MARKET_SYMBOLS = {
    "^GSPC": "S&P 500",
    "^NDX": "Nasdaq 100",
    "^DJI": "Dow Jones",
    "^RUT": "Russell 2000",
    "^VIX": "VIX",
    "^TNX": "US 10Y yield",
    "DX-Y.NYB": "US dollar index",
    "GC=F": "Gold",
    "CL=F": "WTI crude",
    "BTC-USD": "Bitcoin",
}


# A company that reorganised under a new holding company files under a new CIK whose XBRL history starts at the
# change. Its earlier filings stay under the predecessor's CIK, so both are read and merged (newer filings win).
PREDECESSOR_CIKS = {"XOM": "0000034088"}  # Exxon Mobil before its 2026 reorganisation


def ciks():
    """CIK per ticker, from the committed market file so the app and the pipeline agree."""
    try:
        stocks = json.loads(MARKET_JSON.read_text())["stocks"]
        return {t: s["cik"] for t, s in stocks.items() if s.get("cik")}
    except Exception:
        return {}


def base_period_ends():
    """Period end each research file was built from, used to detect a newer filing."""
    out = {}
    for t in TICKERS:
        p = RESEARCH_DIR / f"{t}.json"
        if p.exists():
            try:
                out[t] = json.loads(p.read_text()).get("base_period_end")
            except Exception:
                pass
    return {k: v for k, v in out.items() if v}
