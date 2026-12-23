"""Downloadable Excel financial model for one covered company.

Everything a reader needs to audit the model is inside the workbook:
  * history: up to ten fiscal years from SEC XBRL (each figure's concept and filing on the Sources sheet), with cells
    Yahoo filled and figures derived from quarterly filings shaded and commented;
  * a ten-year business forecast driven line by line from the Assumptions sheet, every driver defaulting to a formula
    over the company's own history, to consensus, or to the research engine's base case, with the basis written beside it;
  * three statements (the balance sheet is a roll-forward of the lines the forecast needs, not a full balancing model),
    ratios with a DuPont decomposition, a valuation suited to the business type and a sensitivity grid;
  * the consensus cross-check and the research engine's own drivers for comparison.

Colour code: blue = hard-coded historical or market input; black = formula; green = link to another sheet;
yellow fill = key forecast driver you can overwrite; orange fill = figure not taken directly from the SEC filing.

Formulas only use functions Excel 2007 and LibreOffice both evaluate, so the file recalculates anywhere."""
import datetime as dt
import math
import re

from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter as L

FONT = "Arial"
BLUE, BLACK, GREEN, GREY, WHITE = "0000FF", "000000", "008000", "808080", "FFFFFF"
NAVY = "1F2A44"
YELLOW = PatternFill("solid", fgColor="FFF2CC")
ORANGE = PatternFill("solid", fgColor="FCE4D6")
HEAD = PatternFill("solid", fgColor=NAVY)
SUB = PatternFill("solid", fgColor="E7EAF0")
FC_FILL = PatternFill("solid", fgColor="F3F6FA")
THIN = Side(style="thin", color="BFC5D2")

F_MM = '#,##0;(#,##0);"-"'
F_MM1 = '#,##0.0;(#,##0.0);"-"'
F_PCT = '0.0%;(0.0%);"-"'
F_PS = '$#,##0.00;($#,##0.00);"-"'
F_X = '0.0"x";(0.0"x");"-"'
F_DATE = 'dd mmm yyyy'
F_NUM2 = '0.00;(0.00);"-"'

N_FC = 10
FIRST = 3  # first period column (C)

LINE_NAMES = {
    "revenue": "Revenue", "cogs": "Cost of revenue", "gross_profit": "Gross profit", "rnd": "Research and development",
    "sga": "Selling, general and administrative", "op_income": "Operating income (EBIT)", "interest_expense": "Interest expense",
    "pretax": "Pre-tax income", "tax": "Income tax", "net_income": "Net income attributable to shareholders",
    "eps_diluted": "Diluted EPS", "shares_diluted": "Diluted shares (weighted average)", "cfo": "Cash from operations",
    "capex": "Capital expenditure", "cfi": "Cash from investing", "cff": "Cash from financing", "da": "Depreciation and amortisation",
    "sbc": "Stock-based compensation", "dividends": "Dividends paid", "buybacks": "Share repurchases", "cash": "Cash and equivalents",
    "st_investments": "Short-term investments", "receivables": "Receivables", "inventory": "Inventory", "current_assets": "Current assets",
    "ppe": "Property, plant and equipment", "goodwill": "Goodwill", "intangibles": "Intangible assets", "total_assets": "Total assets",
    "payables": "Payables", "current_liabilities": "Current liabilities", "st_debt": "Short-term debt", "lt_debt": "Long-term debt",
    "total_liabilities": "Total liabilities", "equity": "Shareholders' equity",
}


def _num(x):
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) and x == x and not math.isinf(x) else None


# ---------------------------------------------------------------- data preparation
def _gap_days(a, b):
    return (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days


def annual_history(fund):
    """Fiscal-year history as {"ends", "rows", "flag"}; flag[key][i] in (None, "yahoo", "quarterly", "release").
    If the annual spine is not one period a year (a trailing-twelve-month disclosure taken as a year, as Amazon's
    10-Qs caused before the SEC parser fix), the years are rebuilt from four quarterly figures each."""
    a = fund.get("annual") or {}
    ends = list(a.get("period_ends") or [])
    rows = {k: list(v) for k, v in (a.get("rows") or {}).items()}
    filled = a.get("filled") or {}
    release = any("hand" in s or "release" in s.lower() for s in fund.get("sources") or [])
    flag = {k: [("release" if release else None)] * len(ends) for k in rows}
    for k, v in filled.items():
        for i, f in enumerate(v):
            if f and k in flag and i < len(flag[k]):
                flag[k][i] = "yahoo"
    rebuilt = False
    if len(ends) > 1 and any(_gap_days(ends[i - 1], ends[i]) < 330 for i in range(1, len(ends))):
        ends, rows, flag = _rebuild_from_quarters(fund, ends, rows)
        rebuilt = True
    if not rebuilt:
        fill_from_quarters(fund, ends, rows, flag)
    reconcile_shares(rows, flag)
    return {"ends": ends, "rows": rows, "flag": flag, "rebuilt": rebuilt}


def fill_from_quarters(fund, ends, rows, flag):
    """An annual flow figure missing from the SEC annual data (an untagged or renamed concept) is filled with the sum of
    the four quarterly figures that make up that fiscal year, when all four exist. Flagged "quarterly"."""
    q = fund.get("quarterly") or {}
    qe, qr = q.get("period_ends") or [], q.get("rows") or {}
    ppy = ((fund.get("meta") or {}).get("periods_per_year")) or 4
    for k in FLOW_KEYS:
        if k not in qr:
            continue
        vals = rows.setdefault(k, [None] * len(ends))
        fl = flag.setdefault(k, [None] * len(ends))
        for i, end in enumerate(ends):
            if i >= len(vals) or _num(vals[i]) is not None:
                continue
            j = next((n for n, e in enumerate(qe) if abs(_gap_days(e, end)) <= 10), None)
            if j is None or j < ppy - 1:
                continue
            w = qr[k][j - ppy + 1:j + 1]
            if len(w) == ppy and all(_num(x) is not None for x in w):
                vals[i] = round(sum(w), 3)
                fl[i] = "quarterly"


def reconcile_shares(rows, flag, tol=0.03):
    """Diluted EPS is the filed figure; the share count behind it must reconcile. Where net income / EPS differs from the
    share count by more than 3% (multi-class filers such as Visa, or a share count filled from Yahoo), the share count is
    replaced by net income / EPS and flagged "implied"."""
    ni, eps = rows.get("net_income") or [], rows.get("eps_diluted") or []
    sh = rows.setdefault("shares_diluted", [None] * len(ni))
    fl = flag.setdefault("shares_diluted", [None] * len(ni))
    for i in range(min(len(ni), len(eps), len(sh))):
        n, e = _num(ni[i]), _num(eps[i])
        if n is None or not e or n <= 0 or e <= 0:
            continue
        implied = n / e
        if _num(sh[i]) is None or abs(sh[i] / implied - 1) > tol:
            sh[i] = round(implied, 3)
            fl[i] = "implied"


def latest_shares(fund):
    """Diluted shares for valuation: latest quarter's net income / diluted EPS when that reconciles poorly with the
    reported count (see reconcile_shares), else the reported count. Returns (value, period end, basis text)."""
    q = fund.get("quarterly") or {}
    rr, ends = q.get("rows") or {}, q.get("period_ends") or []
    for i in range(len(ends) - 1, -1, -1):
        n = _num((rr.get("net_income") or [None] * len(ends))[i])
        e = _num((rr.get("eps_diluted") or [None] * len(ends))[i])
        s_ = _num((rr.get("shares_diluted") or [None] * len(ends))[i])
        if n and e and n > 0 and e > 0:
            imp = n / e
            if s_ is None or abs(s_ / imp - 1) > 0.03:
                return round(imp, 3), ends[i], f"Net income / diluted EPS for the quarter ending {ends[i]} (the reported share count, {s_}, does not reconcile with EPS)"
            return s_, ends[i], f"Weighted average diluted shares, quarter ending {ends[i]} (SEC XBRL); reconciles with net income / EPS"
        if s_:
            return s_, ends[i], f"Weighted average diluted shares, quarter ending {ends[i]}"
    return None, None, "not available"


FLOW_KEYS = ["revenue", "cogs", "gross_profit", "rnd", "sga", "op_income", "interest_expense", "pretax", "tax", "net_income",
             "cfo", "capex", "cfi", "cff", "da", "sbc", "dividends", "buybacks", "ebitda", "fcf"]


def _rebuild_from_quarters(fund, bad_ends, bad_rows):
    q = fund.get("quarterly") or {}
    qe, qr = q.get("period_ends") or [], q.get("rows") or {}
    # fiscal year-end month: the month of the annual ends that carried revenue (the genuine fiscal years)
    months = [dt.date.fromisoformat(e).month for e, v in zip(bad_ends, bad_rows.get("revenue") or []) if v is not None]
    fy_month = max(set(months), key=months.count) if months else 12
    ends = [e for i, e in enumerate(qe) if dt.date.fromisoformat(e).month == fy_month and i >= 3]
    rows, flag = {}, {}
    for k in set(qr) | set(bad_rows):
        vals = []
        for e in ends:
            i = qe.index(e)
            if k in FLOW_KEYS:
                w = (qr.get(k) or [None] * len(qe))[i - 3:i + 1]
                vals.append(round(sum(w), 3) if len(w) == 4 and all(x is not None for x in w) else None)
            elif k == "eps_diluted":
                w = (qr.get(k) or [None] * len(qe))[i - 3:i + 1]
                vals.append(round(sum(w), 4) if len(w) == 4 and all(x is not None for x in w) else None)
            elif k == "shares_diluted":
                w = [x for x in (qr.get(k) or [None] * len(qe))[i - 3:i + 1] if x is not None]
                vals.append(round(sum(w) / len(w), 3) if len(w) == 4 else None)
            else:  # balance sheet: the fiscal year-end quarter
                vals.append((qr.get(k) or [None] * len(qe))[i])
        rows[k] = vals
        flag[k] = ["quarterly"] * len(ends)
    return ends, rows, flag


def ttm_value(fund, key):
    """Trailing-twelve-month figure: the pipeline's TTM when present, else the sum of the last four (or two, for a
    half-yearly filer) quarterly figures, e.g. a line Yahoo filled after the pipeline computed its TTM."""
    v = _num((fund.get("ttm") or {}).get(key))
    if v is not None:
        return v
    q = fund.get("quarterly") or {}
    n = ((fund.get("meta") or {}).get("periods_per_year")) or 4
    w = ((q.get("rows") or {}).get(key) or [])[-n:]
    return round(sum(w), 3) if len(w) == n and all(_num(x) is not None for x in w) else None


def fy_label(end):
    return f"FY{dt.date.fromisoformat(end).year}"


def latest_quarter(fund, key):
    q = fund.get("quarterly") or {}
    vals = (q.get("rows") or {}).get(key) or []
    ends = q.get("period_ends") or []
    for i in range(len(vals) - 1, -1, -1):
        if vals[i] is not None:
            return vals[i], ends[i]
    return None, None


# ---------------------------------------------------------------- workbook helpers
class Sheet:
    def __init__(self, wb, title, n_hist, ends, fc_labels, width_a=46):
        self.ws = wb.create_sheet(title)
        self.title = title
        self.n_hist = n_hist
        self.rows = {}
        self.r = 1
        ws = self.ws
        ws.sheet_view.showGridLines = False
        ws.column_dimensions["A"].width = width_a
        ws.column_dimensions["B"].width = 12
        self.ncols = n_hist + N_FC
        for i in range(self.ncols):
            ws.column_dimensions[L(FIRST + i)].width = 11.5
        self.src_col = FIRST + self.ncols + 1
        ws.column_dimensions[L(self.src_col - 1)].width = 2
        ws.column_dimensions[L(self.src_col)].width = 70
        self.ends, self.fc_labels = ends, fc_labels

    def col(self, i):
        return L(FIRST + i)

    def ref(self, name, i, absolute=False, from_sheet=None):
        r = self.rows[name]
        c = self.col(i)
        a = f"${c}${r}" if absolute else f"{c}{r}"
        return a if from_sheet == self.title else f"'{self.title}'!{a}"

    def title_block(self, company, ticker, subtitle):
        ws = self.ws
        ws["A1"] = f"{company} ({ticker})"
        ws["A1"].font = Font(name=FONT, size=14, bold=True, color=NAVY)
        ws["A2"] = subtitle
        ws["A2"].font = Font(name=FONT, size=9, italic=True, color=GREY)
        self.r = 4

    def period_header(self, label="USD millions unless stated"):
        ws, r = self.ws, self.r
        ws.cell(r, 1, label).font = Font(name=FONT, size=9, bold=True, color=WHITE)
        ws.cell(r, 2, "Unit").font = Font(name=FONT, size=9, bold=True, color=WHITE)
        for i in range(self.ncols):
            c = ws.cell(r, FIRST + i, (fy_label(self.ends[i]) if i < self.n_hist else self.fc_labels[i - self.n_hist]) + ("A" if i < self.n_hist else "E"))
            c.font = Font(name=FONT, size=9, bold=True, color=WHITE)
            c.alignment = Alignment(horizontal="right")
        ws.cell(r, self.src_col, "Source / basis").font = Font(name=FONT, size=9, bold=True, color=WHITE)
        for cc in range(1, self.src_col + 1):
            ws.cell(r, cc).fill = HEAD
        r += 1
        ws.cell(r, 1, "Fiscal year end").font = Font(name=FONT, size=8, color=GREY)
        for i in range(self.ncols):
            c = ws.cell(r, FIRST + i)
            if i < self.n_hist:
                c.value = dt.date.fromisoformat(self.ends[i])
            else:
                c.value = f"=EDATE({L(FIRST + i - 1)}{r},12)"
            c.number_format = F_DATE
            c.font = Font(name=FONT, size=8, color=BLUE if i < self.n_hist else GREY)
            c.alignment = Alignment(horizontal="right")
        self.rows["_fy_end"] = r
        self.r = r + 1

    def section(self, text):
        ws = self.ws
        self.r += 1
        ws.cell(self.r, 1, text).font = Font(name=FONT, size=10, bold=True, color=NAVY)
        for cc in range(1, self.src_col + 1):
            ws.cell(self.r, cc).fill = SUB
        self.r += 1

    def line(self, name, label, unit, hist=None, fc=None, fmt=F_MM, src="", flags=None, hist_formula=None, bold=False,
             key_driver=False, link_hist=False, link_fc=False, comments=None):
        """hist: list of values (blue) or None; hist_formula(i) -> formula string for history columns (black/green);
        fc(i) -> formula for forecast column i (absolute period index)."""
        ws, r = self.ws, self.r
        self.rows[name] = r
        ws.cell(r, 1, label).font = Font(name=FONT, size=10, bold=bold)
        ws.cell(r, 2, unit).font = Font(name=FONT, size=8, color=GREY)
        for i in range(self.ncols):
            c = ws.cell(r, FIRST + i)
            c.number_format = fmt
            c.alignment = Alignment(horizontal="right")
            if i < self.n_hist:
                v = None
                if hist is not None:
                    v = _num(hist[i]) if i < len(hist) else None
                    if v is not None:
                        c.value = v
                        c.font = Font(name=FONT, size=10, color=BLUE, bold=bold)
                        fl = flags[i] if flags and i < len(flags) else None
                        if fl in ("yahoo", "quarterly", "implied"):
                            c.fill = ORANGE
                            c.comment = Comment({"yahoo": "Not in the SEC annual filing data: filled from Yahoo Finance.",
                                                 "quarterly": "Rebuilt as the sum of four quarterly SEC figures (annual figure not usable).",
                                                 "implied": "Net income / diluted EPS as filed. The reported or filled share count did not reconcile with EPS within 3%."}[fl], "Moat Monitor")
                elif hist_formula is not None:
                    f = hist_formula(i)
                    if f is not None:
                        c.value = f
                        c.font = Font(name=FONT, size=10, color=GREEN if link_hist else BLACK, bold=bold)
            else:
                c.fill = FC_FILL
                if fc is not None:
                    f = fc(i)
                    if f is not None:
                        c.value = f
                        c.font = Font(name=FONT, size=10, color=GREEN if link_fc else BLACK, bold=bold)
                        if key_driver:
                            c.fill = YELLOW
            if comments and i in comments:
                c.comment = Comment(comments[i], "Moat Monitor")
        s = ws.cell(r, self.src_col, src)
        s.font = Font(name=FONT, size=8, color=GREY)
        s.alignment = Alignment(wrap_text=False)
        if bold:
            for cc in range(1, FIRST + self.ncols):
                ws.cell(r, cc).border = Border(top=THIN)
        self.r += 1
        return r

    def blank(self, n=1):
        self.r += n


def kv(ws, r, label, value, fmt=None, src="", color=BLUE, key=False, bold=False, col=2):
    """Label in A, value in B (or col), source in C. Returns the absolute reference to the value cell."""
    ws.cell(r, 1, label).font = Font(name=FONT, size=10, bold=bold)
    c = ws.cell(r, col, value)
    c.font = Font(name=FONT, size=10, color=color, bold=bold)
    if fmt:
        c.number_format = fmt
    c.alignment = Alignment(horizontal="right")
    if key:
        c.fill = YELLOW
    s = ws.cell(r, col + 1, src)
    s.font = Font(name=FONT, size=8, color=GREY)
    return f"${L(col)}${r}"


FADE_DEFAULT = {"wide": 15, "narrow": 10, "none": 1}
MAX_FADE = 20
UNC_LEVELS = ("Low", "Medium", "High", "Very high", "Extreme")
MOS_FORMULA = 'IF({c}="Low",0.2,IF({c}="Medium",0.3,IF({c}="High",0.4,IF({c}="Very high",0.5,0.75))))'
PREM_FORMULA = 'IF({c}="Low",0.25,IF({c}="Medium",0.35,IF({c}="High",0.55,IF({c}="Very high",0.75,1.25))))'


def ratings_of(res):
    """Moat width, fade length, uncertainty and capital allocation from the research file, with defaults."""
    rt = res.get("ratings") or {}
    moat = (rt.get("moat") or {}).get("width") if isinstance(rt.get("moat"), dict) else rt.get("moat")
    if moat not in FADE_DEFAULT:
        n = ((res.get("review") or {}).get("moat") or {}).get("rating") or (res.get("moat") or {}).get("rating")
        moat = "wide" if (n or 0) >= 5 else "narrow" if (n or 0) >= 3 else "none"
        msrc = f"Not rated in the research file: inferred from the {n}/5 moat score"
    else:
        m = rt.get("moat") if isinstance(rt.get("moat"), dict) else {}
        msrc = "Research file: " + (m.get("why") or "")
    fade = (rt.get("moat") or {}).get("fade_years") if isinstance(rt.get("moat"), dict) else None
    fade = int(fade) if isinstance(fade, (int, float)) else FADE_DEFAULT[moat]
    u = rt.get("uncertainty") or {}
    unc = u.get("level") if u.get("level") in UNC_LEVELS else "Medium"
    ca = rt.get("capital_allocation") or {}
    return {"moat": moat, "moat_src": msrc[:900], "fade_years": max(0, min(MAX_FADE, fade)),
            "uncertainty": unc, "uncertainty_src": ("Research file: " + (u.get("why") or "")) if u else "Not rated in the research file: Medium assumed",
            "capital_allocation": ca.get("level") or "Not rated", "capital_allocation_src": ("Research file: " + (ca.get("why") or ""))[:900] if ca else ""}


# ---------------------------------------------------------------- the model
def build(ticker, d):
    """d: {fund, seg, peer, research, quote, rates, consensus, asof, name}. Returns (Workbook, summary dict)."""
    fund, res = d["fund"], d.get("research") or {}
    name = d.get("name") or res.get("name") or ticker
    hist = annual_history(fund)
    ends, rows, flag = hist["ends"], hist["rows"], hist["flag"]
    # keep only fiscal years with revenue or net income
    keep = [i for i in range(len(ends)) if _num((rows.get("revenue") or [None] * len(ends))[i]) is not None
            or _num((rows.get("net_income") or [None] * len(ends))[i]) is not None]
    ends = [ends[i] for i in keep]
    rows = {k: [v[i] if i < len(v) else None for i in keep] for k, v in rows.items()}
    flag = {k: [v[i] if i < len(v) else None for i in keep] for k, v in flag.items()}
    nh = len(ends)
    if nh < 2:
        raise ValueError(f"{ticker}: fewer than two fiscal years of history")
    last_end = dt.date.fromisoformat(ends[-1])
    fc_labels = [f"FY{last_end.year + k}" for k in range(1, N_FC + 1)]
    H = lambda k: rows.get(k) or [None] * nh  # noqa: E731
    has = lambda k, n=3: sum(1 for v in H(k)[-n:] if _num(v) is not None) >= min(2, n)  # noqa: E731
    method = (res.get("valuation") or {}).get("method") or "pe"
    bank = method == "book"
    ebit_mode = has("op_income") and not bank
    asof = d.get("asof") or dt.datetime.now(dt.timezone.utc).isoformat()
    model_date = dt.date.fromisoformat(asof[:10])
    prov = (fund.get("annual") or {}).get("provenance") or {}
    gaps = []

    wb = Workbook()
    wb.remove(wb.active)
    cover = wb.create_sheet("Cover")
    inputs = wb.create_sheet("Inputs")
    A = Sheet(wb, "Assumptions", nh, ends, fc_labels)
    IS = Sheet(wb, "Income Statement", nh, ends, fc_labels)
    CF = Sheet(wb, "Cash Flow", nh, ends, fc_labels)
    BS = Sheet(wb, "Balance Sheet", nh, ends, fc_labels)
    RT = Sheet(wb, "Ratios", nh, ends, fc_labels)
    VAL = wb.create_sheet("Valuation")
    GWS = wb.create_sheet("Greenwald")
    SEG = wb.create_sheet("Segments")
    CONS = wb.create_sheet("Consensus")
    RES = wb.create_sheet("Research")
    SRC = wb.create_sheet("Sources")
    for ws in (cover, inputs, VAL, SEG, CONS, RES, SRC):
        ws.sheet_view.showGridLines = False

    fcs = list(range(nh, nh + N_FC))
    last = nh - 1

    def prev_col(sh, i):
        return sh.col(i - 1)

    # ------------------------------------------------ Inputs (market, valuation, consensus, research)
    ws = inputs
    ws.column_dimensions["A"].width = 52
    ws.column_dimensions["B"].width = 16
    ws.column_dimensions["C"].width = 90
    ws["A1"] = f"{name} ({ticker}) · market, valuation and consensus inputs"
    ws["A1"].font = Font(name=FONT, size=14, bold=True, color=NAVY)
    ws["A2"] = "Blue = hard-coded input with its source; black = formula; yellow = judgment you can change."
    ws["A2"].font = Font(name=FONT, size=9, italic=True, color=GREY)
    I = {}
    r = 4

    def sec_head(t):
        nonlocal r
        r += 1
        ws.cell(r, 1, t).font = Font(name=FONT, size=10, bold=True, color=NAVY)
        for cc in (1, 2, 3):
            ws.cell(r, cc).fill = SUB
        r += 1

    q = d.get("quote") or {}
    rates = d.get("rates") or {}
    prof = fund.get("profile") or {}
    sec_head("Market")
    I["date"] = kv(ws, r, "Model date (valuation date)", model_date, F_DATE, "Date the pipeline built this workbook"); r += 1
    price = _num(q.get("price"))
    qt = dt.datetime.fromtimestamp(q["asof"], dt.timezone.utc).strftime("%d %b %Y %H:%M UTC") if q.get("asof") else "n/a"
    I["price"] = kv(ws, r, "Share price (USD)", price, F_PS, f"Yahoo Finance delayed quote, {qt}" + (" (ADR, one ordinary share)" if ticker == "RYCEY" else "")); r += 1
    sh_q, sh_end, sh_src = latest_shares(fund)
    I["shares"] = kv(ws, r, "Diluted shares (millions)", sh_q, F_MM1, sh_src); r += 1
    I["mcap"] = kv(ws, r, "Market capitalisation", f"={I['price']}*{I['shares']}", F_MM, "Price x diluted shares", BLACK); r += 1
    # Cost of equity, Morningstar's practice: a long-run 4.5% risk-free rate and 4.5% equity risk premium (not today's
    # Treasury yield), and the company placed in one of four systematic-risk bands (7.5%, 9.0%, 11.0%, 13.5%).
    rf_live = _num(rates.get("rf"))
    I["rf_live"] = kv(ws, r, "US 10-year Treasury yield today (memo)", rf_live / 100 if rf_live is not None else None, F_PCT,
                      (rates.get("rf_src", "") + ". Used only to read the company's credit spread; valuation uses the long-run rate below").strip(". ")); r += 1
    I["rf"] = kv(ws, r, "Risk-free rate, long-run (Morningstar)", 0.045, F_PCT, "Morningstar's normalised assumption: a long-run rate, not today's yield", key=True); r += 1
    I["erp"] = kv(ws, r, "Equity risk premium (Morningstar)", 0.045, F_PCT, "Morningstar's long-run equity risk premium", key=True); r += 1
    beta = _num(prof.get("beta"))
    I["beta"] = kv(ws, r, "Five-year beta", beta, F_NUM2, "Yahoo Finance (5-year monthly against the S&P 500); places the company in a band"); r += 1
    named = str(((res.get("valuation") or {}).get("systematic_risk")) or "")
    I["band_named"] = kv(ws, r, "Systematic-risk band set by the research (optional)", named, None,
                         "Below average, Average, Above average or Very high. Blank: the band nearest the five-year beta", key=True); r += 1
    I["band"] = kv(ws, r, "Systematic-risk band used",
                   f'=IF({I["band_named"]}<>"",{I["band_named"]},IF(N({I["beta"]})<0.835,"Below average",IF(N({I["beta"]})<1.22,"Average",IF(N({I["beta"]})<1.72,"Above average","Very high"))))',
                   None, "Nearest of Morningstar's implied betas 0.67, 1.00, 1.44, 2.00 (cut-offs halfway between)", BLACK); r += 1
    I["band_coe"] = kv(ws, r, "Band cost of equity (Morningstar)",
                       f'=IF({I["band"]}="Below average",0.075,IF({I["band"]}="Average",0.09,IF({I["band"]}="Above average",0.11,0.135)))',
                       F_PCT, "Morningstar's bands: 7.5%, 9.0%, 11.0%, 13.5% (long-run real market return plus 2.0-2.5% inflation, plus or minus the systematic premium)", BLACK); r += 1
    I["abeta"] = kv(ws, r, "Implied beta", f"=({I['band_coe']}-{I['rf']})/{I['erp']}", F_NUM2, "Band cost of equity less the risk-free rate, over the equity risk premium", BLACK); r += 1
    I["crp"] = kv(ws, r, "Country risk premium", 0, F_PCT, "Morningstar adds one for companies reporting outside the US where the country warrants it; 0 for the US and UK", key=True); r += 1
    I["coe"] = kv(ws, r, "Cost of equity", f"={I['band_coe']}+{I['crp']}", F_PCT, "Band cost of equity plus any country risk premium; the hurdle for the rating", BLACK, bold=True); r += 1

    sec_head("Balance sheet at the latest reported quarter (USD millions)")
    for k, lab in (("total_debt", "Total debt"), ("cash", "Cash and equivalents"), ("st_investments", "Short-term investments"),
                   ("equity", "Shareholders' equity"), ("goodwill", "Goodwill"), ("intangibles", "Intangible assets")):
        v, e = latest_quarter(fund, k)
        I["q_" + k] = kv(ws, r, lab, v if v is not None else 0, F_MM, f"SEC XBRL, period ending {e}" if v is not None else "Not reported in the data: set to 0"); r += 1
        if v is None and k in ("total_debt", "cash"):
            gaps.append(f"{lab} at the latest quarter is missing and set to 0.")
    _, bs_end = latest_quarter(fund, "total_assets")
    I["bs_date"] = kv(ws, r, "Balance-sheet date used", dt.date.fromisoformat(bs_end) if bs_end else model_date, F_DATE, "Latest reported quarter end (SEC XBRL)"); r += 1
    I["ttm_rev"] = kv(ws, r, "Revenue, last twelve months", ttm_value(fund, "revenue"), F_MM, "Sum of the last four quarters (SEC XBRL)"); r += 1
    I["ttm_da"] = kv(ws, r, "D&A, last twelve months", ttm_value(fund, "da"), F_MM, "Sum of the last four quarters (SEC XBRL); used for the D&A driver when the last fiscal year lacks it"); r += 1
    I["q_netdebt"] = kv(ws, r, "Net debt", f"={I['q_total_debt']}-{I['q_cash']}-{I['q_st_investments']}", F_MM, "Debt less cash and short-term investments", BLACK, bold=True); r += 1
    I["mi"] = kv(ws, r, "Non-controlling interests and other claims", 0, F_MM,
                 "Not in the extracted SEC lines. Enter the latest 10-Q figure if material; it is deducted from enterprise value.", key=True); r += 1
    I["inv"] = kv(ws, r, "Equity-method and other non-operating investments", 0, F_MM,
                  "Not in the extracted SEC lines. Their income sits below EBIT, so the DCF leaves them out: enter the 10-Q carrying value (e.g. bottler stakes) to add them.", key=True); r += 1
    I["pref"] = kv(ws, r, "Preferred stock", 0, F_MM, "Not in the extracted SEC lines. For a bank enter the 10-Q figure; it is deducted from equity.", key=True); r += 1
    I["q_tbv"] = kv(ws, r, "Tangible common equity", f"={I['q_equity']}-{I['q_goodwill']}-{I['q_intangibles']}-{I['pref']}", F_MM, "Equity less goodwill, intangibles and preferred", BLACK); r += 1

    sec_head("Cost of capital and long-run growth")
    I["kd_raw"] = kv(ws, r, "Pre-tax cost of debt, last fiscal year", None, F_PCT, "Interest expense / average total debt (filled below)", BLACK); r_kd = r; r += 1
    I["kd"] = kv(ws, r, "Pre-tax cost of debt used", None, F_PCT, "Long-run risk-free rate plus the company's credit spread (its borrowing cost over today's Treasury, bounded 0.5 to 4 points)", BLACK); r_kd2 = r; r += 1
    I["tax_wacc"] = kv(ws, r, "Tax rate for the debt shield", None, F_PCT, "First forecast year's tax rate (Assumptions)", GREEN); r_tw = r; r += 1
    I["we"] = kv(ws, r, "Equity weight", f"=IFERROR({I['mcap']}/({I['mcap']}+{I['q_total_debt']}),1)", F_PCT, "Market value of equity / (equity + debt), the long-run capital structure proxy", BLACK); r += 1
    I["wacc"] = kv(ws, r, "WACC", None, F_PCT, "Equity weight x cost of equity + debt weight x after-tax cost of debt", BLACK, bold=True); r_wacc = r; r += 1
    I["g"] = kv(ws, r, "Terminal growth", ((res.get("valuation") or {}).get("dcf") or {}).get("terminal_g", 3) / 100, F_PCT,
                "3% unless the research file sets one: the engine's reverse-DCF default, below long-run nominal GDP", key=True); r += 1
    I["ronic"] = kv(ws, r, "Return on new invested capital at the start of the fade (RONIC)", None, F_PCT,
                    "Company-adjusted return on tangible invested capital: research-year adjusted earnings plus after-tax interest, over tangible equity plus net debt (what new investment earns, acquisition premiums excluded; the same non-GAAP basis as the cash flows), bounded between the WACC and 40%. It falls in a straight line to the WACC over the "
                    "Stage II fade (below); after that new investment earns only its cost, so growth adds no value (Koller, Goedhart and Wessels, Valuation)", BLACK, key=True); r_ronic = r; r += 1
    I["anchor"] = kv(ws, r, "Long-run growth anchor for the revenue fade", 0.04, F_PCT, "Long-run nominal US GDP growth (pipeline/models.py GDP_ANCHOR)", key=True); r += 1
    I["decay"] = kv(ws, r, "Share of the growth gap that survives each year", 0.75, F_PCT, "pipeline/models.py DECAY: growth beyond year 3 fades toward the anchor", key=True); r += 1
    I["mid"] = kv(ws, r, "Mid-year discounting (1 = on, 0 = year end)", 1, "0", "Cash flows arrive through the year", key=True); r += 1

    rt = ratings_of(res)
    sec_head("Moat, fade and margin of safety (research file; method: moat sets how long excess returns last)")
    I["moat"] = kv(ws, r, "Economic moat", rt["moat"].capitalize(), None, rt["moat_src"]); r += 1
    I["fade"] = kv(ws, r, "Stage II fade length (years after year 10)", rt["fade_years"], "0",
                   "Years over which the return on new capital falls to the WACC. Default by moat: wide 15, narrow 10, none 1 (research file can override). "
                   "Wide-moat firms earn excess returns for longer; set 0 to assume none after year 10", key=True); r += 1
    I["g2"] = kv(ws, r, "Stage II growth in NOPAT a year", None, F_PCT,
                 "Default: the model's year-10 revenue growth, bounded between terminal growth and 8%", BLACK, key=True); r_g2 = r; r += 1
    I["unc"] = kv(ws, r, "Uncertainty", rt["uncertainty"], None, rt["uncertainty_src"]); r += 1
    I["mos"] = kv(ws, r, "Margin of safety required below model value", f"={MOS_FORMULA.format(c=I['unc'])}", F_PCT,
                  "Low 20%, Medium 30%, High 40%, Very high 50%, Extreme 75%: the wider the range of outcomes, the bigger the discount needed", BLACK); r += 1
    I["prem"] = kv(ws, r, "Premium above model value that looks stretched", f"={PREM_FORMULA.format(c=I['unc'])}", F_PCT,
                   "Low 25%, Medium 35%, High 55%, Very high 75%, Extreme 125%", BLACK); r += 1
    I["capal"] = kv(ws, r, "Capital allocation", rt["capital_allocation"], None, rt["capital_allocation_src"]); r += 1

    peer = d.get("peer") or {}
    cons = peer.get("consensus") or {}
    sec_head("Consensus (Yahoo Finance mean of analysts; company-adjusted basis)")
    I["c_rev0"] = kv(ws, r, f"Revenue {fc_labels[0]}E (USD millions)", _num(cons.get("rev0_m")), F_MM, f"Yahoo Finance revenue estimate, fiscal year ending about {cons.get('fy0_end')}, read {peer.get('asof', '')[:10]}"); r += 1
    I["c_rev1"] = kv(ws, r, f"Revenue {fc_labels[1]}E (USD millions)", _num(cons.get("rev1_m")), F_MM, "Yahoo Finance revenue estimate, following fiscal year"); r += 1
    I["c_eps0"] = kv(ws, r, f"EPS {fc_labels[0]}E", _num(cons.get("eps0")), F_PS, f"Yahoo Finance EPS estimate ({cons.get('eps_currency', 'USD')}); usually excludes items the company adjusts out"); r += 1
    I["c_eps1"] = kv(ws, r, f"EPS {fc_labels[1]}E", _num(cons.get("eps1")), F_PS, "Yahoo Finance EPS estimate, following fiscal year"); r += 1
    if cons.get("rev0_m") is None:
        gaps.append("No consensus revenue: the first two forecast years use the three-year revenue CAGR instead.")
    if (cons.get("fy0_end") or "")[:4] and (cons.get("fy0_end") or "")[:4] != fc_labels[0][2:]:
        gaps.append(f"Consensus fiscal year ({cons.get('fy0_end')}) does not line up with the first forecast year {fc_labels[0]}: check the revenue drivers.")

    drv = res.get("drivers") or {}
    base = res.get("base") or {}
    sec_head(f"Research engine base case (research file as of {res.get('as_of', 'n/a')})")
    rc = drv.get("rev_cagr") or {}
    I["r_rev"] = kv(ws, r, "Revenue growth a year, base case", (_num(rc.get("base")) or 0) / 100 if rc else None, F_PCT, f"{rc.get('source', '')}: {rc.get('why', '')}"[:900], key=True); r += 1
    sc = drv.get("share_chg") or {}
    I["r_sh"] = kv(ws, r, "Change in share count a year, base case", (_num(sc.get("base")) or 0) / 100 if sc else None, F_PCT, f"{sc.get('source', '')}: {sc.get('why', '')}"[:900]); r += 1
    me = drv.get("margin_end") or {}
    I["r_m"] = kv(ws, r, "Net margin at year 3, base case (company-adjusted basis)", (_num(me.get("base")) or 0) / 100 if me else None, F_PCT, f"{me.get('source', '')}: {me.get('why', '')}"[:900]); r += 1
    ep = drv.get("exit_pe") or {}
    I["r_pe"] = kv(ws, r, "Exit P/E, base case", _num(ep.get("base")), F_X, f"{ep.get('source', '')}: {ep.get('why', '')}"[:900]); r += 1
    I["r_eps0"] = kv(ws, r, f"Research EPS for {base.get('fy0', '')} (company-adjusted)", _num(base.get("eps0")), F_PS, base.get("eps_label", "")); r += 1
    I["r_rev0"] = kv(ws, r, f"Research revenue for {base.get('fy0', '')} (USD millions)", (_num(base.get("rev0")) or 0) * 1000 or None, F_MM, base.get("rev_label", "")); r += 1
    I["r_sh0"] = kv(ws, r, f"Research diluted shares for {base.get('fy0', '')} (millions)", (_num(base.get("shares0")) or 0) * 1000 or None, F_MM, "Research file"); r += 1
    I["r_div"] = kv(ws, r, f"Research dividend per share for {base.get('fy0', '')}", _num(base.get("div")) or 0, F_PS, "Research file; grows at 60% of revenue growth"); r += 1
    I["r_n"] = kv(ws, r, "Research horizon (years over which the drivers apply)", int(res.get("horizon") or 3), "0", "Revenue grows at the driver and margin moves to its year-N level over these years"); r += 1
    I["m0"] = kv(ws, r, f"Company-adjusted net margin, {base.get('fy0', '')}", f"=IFERROR({I['r_eps0']}*{I['r_sh0']}/{I['r_rev0']},0)", F_PCT,
                 "Research EPS x shares / revenue: the starting point of the margin path", BLACK); r += 1
    if ticker == "RYCEY":
        gaps.append("Rolls-Royce reports in GBP under IFRS, half-yearly. Figures are the company's statutory results converted to USD at one rate; the ADR represents one ordinary share.")

    # ------------------------------------------------ Assumptions (drivers)
    A.title_block(name, ticker, "Forecast drivers. Yellow cells are the levers: each defaults to a formula, and the basis is written beside it. Overwrite any of them.")
    A.period_header("Driver (history shown for reference)")

    def avg3(sh_row, i_last=last, n=3, sheet=None):
        cs = [sheet.col(j) if sheet else A.col(j) for j in range(max(0, i_last - n + 1), i_last + 1)]
        rr = sh_row
        return f"IFERROR(AVERAGE({cs[0]}{rr}:{cs[-1]}{rr}),0)"

    is_ref = lambda k, i: IS.ref(k, i)  # noqa: E731

    # IS rows are referenced before IS is written; fix row numbers by pre-planning IS layout
    # Plan IS rows (row numbers known up front so Assumptions can point at them)
    is_plan = ["revenue", "rev_g"]
    if ebit_mode:
        is_plan += ["cogs", "gross_profit", "gm", "rnd", "sga", "other_opex", "op_income", "ebit_m", "da", "ebitda", "ebitda_m", "sbc",
                    "interest_expense", "nonop", "pretax"]
    else:
        is_plan += ["interest_expense", "pretax", "pretax_m", "da", "sbc"]
    is_plan += ["tax", "tax_rate", "mi", "net_income", "net_m", "shares_diluted", "eps_diluted", "eps_g", "dps"]
    # header occupies rows 4-5; sections add a blank + section row; compute rows deterministically below by writing IS first
    # (simplest correct approach: write IS with forecast formulas pointing at Assumption rows planned by name).
    A_rows_plan = ["g", "cogs_pct", "rnd_pct", "sga_pct", "other_pct", "da_pct", "sbc_pct", "int_rate", "nonop_pct", "pretax_m",
                   "tax", "mi_pct", "sh_chg", "payout", "capex_pct", "nwc_pct", "buyback_pct", "debt_g", "adj_m"]
    # Assumptions layout: fixed rows starting after header
    a_row0 = A.r + 2
    a_row = {k: a_row0 + i for i, k in enumerate(A_rows_plan)}
    ar = lambda k, i: f"Assumptions!{A.col(i)}{a_row[k]}"  # noqa: E731

    # ------------------------------------------------ Income Statement
    IS.title_block(name, ticker, "Income statement. History from SEC XBRL (GAAP); forecast driven by the Assumptions sheet.")
    IS.period_header()
    IS.section("Revenue")
    IS.line("revenue", "Revenue", "$m", H("revenue"), lambda i: f"={IS.col(i - 1)}{IS.r}*(1+{ar('g', i)})", flags=flag.get("revenue"),
            src=_src_line("revenue", prov, hist), bold=True)
    IS.line("rev_g", "  Revenue growth", "%", None, lambda i: f"=IFERROR({IS.col(i)}{IS.rows['revenue']}/{IS.col(i - 1)}{IS.rows['revenue']}-1,0)",
            fmt=F_PCT, hist_formula=lambda i: f"=IFERROR({IS.col(i)}{IS.rows['revenue']}/{IS.col(i - 1)}{IS.rows['revenue']}-1,\"\")" if i else None)
    R = lambda k, i: f"{IS.col(i)}{IS.rows[k]}"  # noqa: E731
    if ebit_mode:
        IS.section("Operating costs")
        IS.line("cogs", "Cost of revenue", "$m", H("cogs"), lambda i: f"={R('revenue', i)}*{ar('cogs_pct', i)}", flags=flag.get("cogs"), src=_src_line("cogs", prov, hist))
        IS.line("gross_profit", "Gross profit", "$m", None, lambda i: f"={R('revenue', i)}-{R('cogs', i)}",
                hist_formula=lambda i: f"=IF(ISNUMBER({R('cogs', i)}),{R('revenue', i)}-{R('cogs', i)},\"\")", src="Revenue less cost of revenue", bold=True)
        IS.line("gm", "  Gross margin", "%", None, lambda i: f"=IFERROR({R('gross_profit', i)}/{R('revenue', i)},0)", fmt=F_PCT,
                hist_formula=lambda i: f"=IFERROR({R('gross_profit', i)}/{R('revenue', i)},\"\")")
        IS.line("rnd", "Research and development", "$m", H("rnd"), lambda i: f"={R('revenue', i)}*{ar('rnd_pct', i)}", flags=flag.get("rnd"), src=_src_line("rnd", prov, hist))
        IS.line("sga", "Selling, general and administrative", "$m", H("sga"), lambda i: f"={R('revenue', i)}*{ar('sga_pct', i)}", flags=flag.get("sga"), src=_src_line("sga", prov, hist))
        IS.rows["op_income_x"] = IS.r + 1  # EBIT is the next row
        IS.line("other_opex", "Other operating costs, net (to reported EBIT)", "$m", None, lambda i: f"={R('revenue', i)}*{ar('other_pct', i)}",
                hist_formula=lambda i: f"=IF(ISNUMBER({R('op_income_x', i)}),{R('revenue', i)}-N({R('cogs', i)})-N({R('rnd', i)})-N({R('sga', i)})-{R('op_income_x', i)},\"\")",
                src="Plug: revenue less the itemised costs less reported operating income (absorbs any line not tagged, e.g. cost of revenue in years it is missing, amortisation, litigation)")
        IS.line("op_income", "Operating income (EBIT)", "$m", H("op_income"),
                lambda i: f"={R('revenue', i)}-{R('cogs', i)}-{R('rnd', i)}-{R('sga', i)}-{R('other_opex', i)}", flags=flag.get("op_income"),
                src=_src_line("op_income", prov, hist), bold=True)
        IS.line("ebit_m", "  EBIT margin", "%", None, lambda i: f"=IFERROR({R('op_income', i)}/{R('revenue', i)},0)", fmt=F_PCT,
                hist_formula=lambda i: f"=IFERROR({R('op_income', i)}/{R('revenue', i)},\"\")")
        IS.line("da", "Depreciation and amortisation", "$m", H("da"), lambda i: f"={R('revenue', i)}*{ar('da_pct', i)}", flags=flag.get("da"), src=_src_line("da", prov, hist))
        IS.line("ebitda", "EBITDA", "$m", None, lambda i: f"={R('op_income', i)}+{R('da', i)}",
                hist_formula=lambda i: f"=IF(AND(ISNUMBER({R('op_income', i)}),ISNUMBER({R('da', i)})),{R('op_income', i)}+{R('da', i)},\"\")", src="EBIT plus D&A", bold=True)
        IS.line("ebitda_m", "  EBITDA margin", "%", None, lambda i: f"=IFERROR({R('ebitda', i)}/{R('revenue', i)},0)", fmt=F_PCT,
                hist_formula=lambda i: f"=IFERROR({R('ebitda', i)}/{R('revenue', i)},\"\")")
        IS.line("sbc", "Memo: stock-based compensation (inside costs above)", "$m", H("sbc"), lambda i: f"={R('revenue', i)}*{ar('sbc_pct', i)}", flags=flag.get("sbc"), src=_src_line("sbc", prov, hist))
        IS.section("Below operating income")
        IS.line("interest_expense", "Interest expense", "$m", H("interest_expense"), None, flags=flag.get("interest_expense"), src=_src_line("interest_expense", prov, hist))
        IS.line("nonop", "Other non-operating income, net", "$m", None, lambda i: f"={R('revenue', i)}*{ar('nonop_pct', i)}",
                hist_formula=lambda i: f"=IF(AND(ISNUMBER({R('op_income', i)}),ISNUMBER({IS.col(i)}{IS.r + 1})),{IS.col(i)}{IS.r + 1}-{R('op_income', i)}+N({R('interest_expense', i)}),\"\")",
                src="Plug: pre-tax income less EBIT plus interest (investment income, equity-method results, one-offs)")
        IS.line("pretax", "Pre-tax income", "$m", H("pretax"), lambda i: f"={R('op_income', i)}-{R('interest_expense', i)}+{R('nonop', i)}", flags=flag.get("pretax"),
                src=_src_line("pretax", prov, hist), bold=True)
    else:
        IS.section("Earnings before tax")
        IS.line("interest_expense", "Interest expense", "$m", H("interest_expense"), None, flags=flag.get("interest_expense"), src=_src_line("interest_expense", prov, hist))
        IS.line("pretax", "Pre-tax income", "$m", H("pretax"), lambda i: f"={R('revenue', i)}*{ar('pretax_m', i)}", flags=flag.get("pretax"), src=_src_line("pretax", prov, hist), bold=True)
        IS.line("pretax_m", "  Pre-tax margin", "%", None, lambda i: f"=IFERROR({R('pretax', i)}/{R('revenue', i)},0)", fmt=F_PCT,
                hist_formula=lambda i: f"=IFERROR({R('pretax', i)}/{R('revenue', i)},\"\")")
        IS.line("da", "Memo: depreciation and amortisation", "$m", H("da"), lambda i: f"={R('revenue', i)}*{ar('da_pct', i)}", flags=flag.get("da"), src=_src_line("da", prov, hist))
        IS.line("sbc", "Memo: stock-based compensation", "$m", H("sbc"), lambda i: f"={R('revenue', i)}*{ar('sbc_pct', i)}", flags=flag.get("sbc"), src=_src_line("sbc", prov, hist))
    IS.line("tax", "Income tax", "$m", H("tax"), lambda i: f"={R('pretax', i)}*{ar('tax', i)}", flags=flag.get("tax"), src=_src_line("tax", prov, hist))
    IS.line("tax_rate", "  Effective tax rate", "%", None, lambda i: f"=IFERROR({R('tax', i)}/{R('pretax', i)},0)", fmt=F_PCT,
            hist_formula=lambda i: f"=IFERROR({R('tax', i)}/{R('pretax', i)},\"\")")
    IS.line("mi", "Non-controlling interests and other", "$m", None, lambda i: f"=({R('pretax', i)}-{R('tax', i)})*{ar('mi_pct', i)}",
            hist_formula=lambda i: f"=IF(AND(ISNUMBER({R('pretax', i)}),ISNUMBER({R('tax', i)}),ISNUMBER({IS.col(i)}{IS.r + 1})),{R('pretax', i)}-{R('tax', i)}-{IS.col(i)}{IS.r + 1},\"\")",
            src="Plug: pre-tax income less tax less net income attributable (minority interests, discontinued operations, preferred dividends where included)")
    IS.line("net_income", "Net income attributable to shareholders", "$m", H("net_income"), lambda i: f"={R('pretax', i)}-{R('tax', i)}-{R('mi', i)}",
            flags=flag.get("net_income"), src=_src_line("net_income", prov, hist), bold=True)
    IS.line("net_m", "  Net margin", "%", None, lambda i: f"=IFERROR({R('net_income', i)}/{R('revenue', i)},0)", fmt=F_PCT,
            hist_formula=lambda i: f"=IFERROR({R('net_income', i)}/{R('revenue', i)},\"\")")
    IS.section("Per share")
    IS.line("shares_diluted", "Diluted shares (weighted average)", "m", H("shares_diluted"), lambda i: f"={IS.col(i - 1)}{IS.r}*(1+{ar('sh_chg', i)})",
            fmt=F_MM1, flags=flag.get("shares_diluted"), src=_src_line("shares_diluted", prov, hist))
    IS.line("eps_diluted", "Diluted EPS (GAAP)", "$", H("eps_diluted"), lambda i: f"=IFERROR({R('net_income', i)}/{R('shares_diluted', i)},0)", fmt=F_PS,
            flags=flag.get("eps_diluted"), src=_src_line("eps_diluted", prov, hist), bold=True)
    IS.line("eps_g", "  EPS growth", "%", None, lambda i: f"=IFERROR({R('eps_diluted', i)}/{IS.col(i - 1)}{IS.rows['eps_diluted']}-1,0)", fmt=F_PCT,
            hist_formula=lambda i: f"=IFERROR(IF({IS.col(i - 1)}{IS.rows['eps_diluted']}>0,{R('eps_diluted', i)}/{IS.col(i - 1)}{IS.rows['eps_diluted']}-1,\"n/m\"),\"\")" if i else None)
    IS.rows["dps"] = IS.r  # written after CF exists (needs dividends); placeholder row
    IS.r += 1

    # ------------------------------------------------ Balance Sheet (needed by cash flow and assumptions)
    BS.title_block(name, ticker, "Balance sheet lines the model needs. Forecast is a roll-forward (cash, debt, equity), not a full balancing model.")
    BS.period_header()
    RB = lambda k, i: f"{BS.col(i)}{BS.rows[k]}"  # noqa: E731
    RBn = lambda k, i: f"N({BS.col(i)}{BS.rows[k]})" if k in BS.rows else "0"  # noqa: E731
    BS.section("Assets")
    for k in ("cash", "st_investments", "receivables", "inventory", "current_assets", "ppe", "goodwill", "intangibles", "total_assets"):
        if not any(_num(v) is not None for v in H(k)):
            continue
        fc = None
        if k in ("goodwill", "intangibles"):
            fc = (lambda kk: lambda i: f"={BS.col(i - 1)}{BS.rows[kk]}")(k)
        elif k == "st_investments":
            fc = (lambda kk: lambda i: f"={BS.col(i - 1)}{BS.rows[kk]}")(k)
        elif k == "total_assets":
            fc = (lambda kk: lambda i: f"={BS.col(i - 1)}{BS.rows[kk]}*(1+{ar('g', i)})")(k)
        BS.line(k, LINE_NAMES[k], "$m", H(k), fc, flags=flag.get(k),
                src=_src_line(k, prov, hist) + {"goodwill": "; forecast held flat (no acquisitions assumed)", "intangibles": "; forecast held flat",
                                                 "st_investments": "; forecast held flat", "total_assets": "; forecast grows with revenue (constant asset turnover)",
                                                 "cash": "; forecast: prior cash + free cash flow - dividends - buybacks + change in debt"}.get(k, ""),
                bold=k == "total_assets")
    BS.section("Liabilities and equity")
    for k in ("payables", "current_liabilities", "st_debt", "lt_debt", "total_liabilities"):
        if any(_num(v) is not None for v in H(k)):
            BS.line(k, LINE_NAMES[k], "$m", H(k), None, flags=flag.get(k), src=_src_line(k, prov, hist))
    td = [(_num(a) or 0) + (_num(b) or 0) if (_num(a) is not None or _num(b) is not None) else None for a, b in zip(H("st_debt"), H("lt_debt"))]
    BS.line("total_debt", "Total debt", "$m", td, lambda i: f"={BS.col(i - 1)}{BS.r}*(1+{ar('debt_g', i)})", src="Short-term plus long-term debt (SEC XBRL); forecast grows at the debt driver", bold=True)
    BS.line("equity", "Shareholders' equity", "$m", H("equity"), None, flags=flag.get("equity"), src=_src_line("equity", prov, hist) + "; forecast: prior + net income - dividends - buybacks", bold=True)
    BS.section("Derived")
    BS.line("nwc", "Operating working capital (receivables + inventory - payables)", "$m", None, lambda i: f"={IS.ref('revenue', i)}*{ar('nwc_pct', i)}",
            hist_formula=lambda i: (f"=IF(ISNUMBER({RB('receivables', i)}),{RBn('receivables', i)}+{RBn('inventory', i)}-{RBn('payables', i)},\"\")"
                                    if "receivables" in BS.rows else None),
            src="Trade working capital only; cash, debt and taxes excluded")
    BS.line("net_debt", "Net debt", "$m", None, lambda i: f"={RB('total_debt', i)}-{RBn('cash', i)}-{RBn('st_investments', i)}",
            hist_formula=lambda i: f"=IF(ISNUMBER({RB('total_debt', i)}),{RB('total_debt', i)}-{RBn('cash', i)}-{RBn('st_investments', i)},\"\")",
            src="Total debt less cash and short-term investments")
    gw = lambda i: (f"-N({RB('goodwill', i)})" if "goodwill" in BS.rows else "") + (f"-N({RB('intangibles', i)})" if "intangibles" in BS.rows else "")  # noqa: E731
    BS.line("tang_eq", "Tangible equity (equity - goodwill - intangibles)", "$m", None, lambda i: f"={RB('equity', i)}{gw(i)}",
            hist_formula=lambda i: f"=IF(ISNUMBER({RB('equity', i)}),{RB('equity', i)}{gw(i)},\"\")", src="Before preferred stock (see Inputs)")

    # ------------------------------------------------ Cash Flow
    CF.title_block(name, ticker, "Cash flow. History as reported (SEC XBRL); forecast built from the income statement and the drivers.")
    CF.period_header()
    RC = lambda k, i: f"{CF.col(i)}{CF.rows[k]}"  # noqa: E731
    CF.section("As reported")
    CF.line("cfo", "Cash from operations", "$m", H("cfo"), None, flags=flag.get("cfo"), src=_src_line("cfo", prov, hist))
    CF.line("capex", "Capital expenditure", "$m", H("capex"), lambda i: f"={IS.ref('revenue', i)}*{ar('capex_pct', i)}", flags=flag.get("capex"),
            src=_src_line("capex", prov, hist) + "; shown as a positive outflow")
    CF.line("dividends", "Dividends paid", "$m", H("dividends"), lambda i: f"={IS.ref('dps', i)}*{IS.ref('shares_diluted', i)}", flags=flag.get("dividends"),
            src=_src_line("dividends", prov, hist) + "; forecast = DPS x diluted shares")
    CF.line("buybacks", "Share repurchases", "$m", H("buybacks"), None, flags=flag.get("buybacks"), src=_src_line("buybacks", prov, hist))
    CF.section("Free cash flow")
    if bank:
        CF.line("fcfe", "Free cash flow (not meaningful for a bank)", "$m", None, None,
                hist_formula=lambda i: None, src="A bank's operating cash flow includes deposit and loan flows; capital returns are driven off earnings")
    else:
        CF.line("fcfe", "Free cash flow to equity", "$m", None,
                lambda i: f"={IS.ref('net_income', i)}+{IS.ref('da', i)}-{RC('capex', i)}-({BS.ref('nwc', i)}-{BS.ref('nwc', i - 1)})",
                hist_formula=lambda i: f"=IF(AND(ISNUMBER({RC('cfo', i)}),ISNUMBER({RC('capex', i)})),{RC('cfo', i)}-{RC('capex', i)},\"\")",
                src="History: cash from operations less capex as reported. Forecast: net income + D&A - capex - increase in working capital (SBC treated as a real cost, not added back)",
                bold=True)
        CF.line("fcf_m", "  FCF margin", "%", None, lambda i: f"=IFERROR({RC('fcfe', i)}/{IS.ref('revenue', i)},0)", fmt=F_PCT,
                hist_formula=lambda i: f"=IFERROR({RC('fcfe', i)}/{IS.ref('revenue', i)},\"\")")
    if ebit_mode:
        CF.section("Unlevered free cash flow (for the DCF)")
        CF.line("nopat", "EBIT x (1 - tax rate)", "$m", None, lambda i: f"={IS.ref('op_income', i)}*(1-{ar('tax', i)})",
                hist_formula=lambda i: f"=IF(ISNUMBER({IS.ref('op_income', i)}),IFERROR({IS.ref('op_income', i)}*(1-MIN(MAX({IS.ref('tax_rate', i)},0),0.5)),\"\"),\"\")", src="Net operating profit after tax")
        CF.line("u_da", "+ Depreciation and amortisation", "$m", None, lambda i: f"={IS.ref('da', i)}", hist_formula=lambda i: f"=IF(ISNUMBER({IS.ref('da', i)}),{IS.ref('da', i)},\"\")", link_fc=True, link_hist=True)
        CF.line("u_capex", "- Capital expenditure", "$m", None, lambda i: f"=-{RC('capex', i)}", hist_formula=lambda i: f"=IF(ISNUMBER({RC('capex', i)}),-{RC('capex', i)},\"\")")
        CF.line("u_nwc", "- Increase in working capital", "$m", None, lambda i: f"=-({BS.ref('nwc', i)}-{BS.ref('nwc', i - 1)})",
                hist_formula=lambda i: f"=IFERROR(-({BS.ref('nwc', i)}-{BS.ref('nwc', i - 1)}),\"\")" if i else None)
        CF.line("fcff", "Unlevered free cash flow", "$m", None, lambda i: f"={RC('nopat', i)}+{RC('u_da', i)}+{RC('u_capex', i)}+{RC('u_nwc', i)}",
                hist_formula=lambda i: f"=IFERROR({RC('nopat', i)}+{RC('u_da', i)}+{RC('u_capex', i)}+{RC('u_nwc', i)},\"\")", bold=True,
                src="Before interest; what the whole capital base earns in cash")
    # buybacks forecast now that fcfe exists
    for i in fcs:
        c = CF.ws.cell(CF.rows["buybacks"], FIRST + i)
        if bank:
            c.value = f"=MAX(0,{IS.ref('net_income', i)}-{RC('dividends', i)})*{ar('buyback_pct', i)}"
        else:
            c.value = f"=MAX(0,{RC('fcfe', i)}-{RC('dividends', i)})*{ar('buyback_pct', i)}"
        c.font = Font(name=FONT, size=10, color=BLACK)
    # balance-sheet roll-forward formulas that need the cash flow
    for i in fcs:
        if "cash" in BS.rows:
            if bank:
                f = f"={BS.col(i - 1)}{BS.rows['cash']}"
            else:
                f = f"={BS.col(i - 1)}{BS.rows['cash']}+{CF.ref('fcfe', i)}-{CF.ref('dividends', i)}-{CF.ref('buybacks', i)}+({RB('total_debt', i)}-{BS.col(i - 1)}{BS.rows['total_debt']})"
            c = BS.ws.cell(BS.rows["cash"], FIRST + i, f)
            c.font = Font(name=FONT, size=10)
        c = BS.ws.cell(BS.rows["equity"], FIRST + i, f"={BS.col(i - 1)}{BS.rows['equity']}+{IS.ref('net_income', i)}-{CF.ref('dividends', i)}-{CF.ref('buybacks', i)}")
        c.font = Font(name=FONT, size=10)

    # DPS row on the income statement
    ws_is, rr = IS.ws, IS.rows["dps"]
    ws_is.cell(rr, 1, "Dividends per share").font = Font(name=FONT, size=10)
    ws_is.cell(rr, 2, "$").font = Font(name=FONT, size=8, color=GREY)
    for i in range(nh + N_FC):
        c = ws_is.cell(rr, FIRST + i)
        c.number_format = F_PS
        c.alignment = Alignment(horizontal="right")
        if i < nh:
            c.value = f"=IFERROR(IF(ISNUMBER({CF.ref('dividends', i)}),{CF.ref('dividends', i)}/{R('shares_diluted', i)},\"\"),\"\")"
            c.font = Font(name=FONT, size=10, color=GREEN)
        else:
            c.value = f"=MAX(0,{R('eps_diluted', i)})*{ar('payout', i)}"
            c.font = Font(name=FONT, size=10)
            c.fill = FC_FILL
    ws_is.cell(rr, IS.src_col, "History: cash dividends paid / diluted shares. Forecast: EPS x payout ratio").font = Font(name=FONT, size=8, color=GREY)

    # ------------------------------------------------ Assumptions sheet content (rows fixed by a_row)
    A.r = a_row0 - 1
    A.ws.cell(A.r, 1, "Drivers (forecast columns are the levers; history columns show the same ratio as reported)").font = Font(name=FONT, size=10, bold=True, color=NAVY)
    A.r = a_row0
    hist_ratio = lambda num, den: (lambda i: f"=IFERROR({num(i)}/{den(i)},\"\")")  # noqa: E731
    rev = lambda i: IS.ref("revenue", i)  # noqa: E731

    def drv_line(key, label, hist_f, fc_first, fc_rest, src, fmt=F_PCT):
        assert A.r == a_row[key], (key, A.r, a_row[key])
        A.line(key, label, "%" if fmt == F_PCT else "", None, lambda i: fc_first if i == nh else fc_rest(i), fmt=fmt, src=src, hist_formula=hist_f,
               key_driver=True, link_hist=True)

    hold = lambda key: (lambda i: f"={A.col(i - 1)}{a_row[key]}")  # noqa: E731
    have_cons = cons.get("rev0_m") is not None and cons.get("rev1_m") is not None

    # revenue growth
    assert A.r == a_row["g"]
    cagr3 = f"IFERROR(({IS.ref('revenue', last)}/{IS.ref('revenue', max(0, last - 3))})^(1/{min(3, last)})-1,0)"
    g_fc = {}
    research_path = bool(rc) and _num(base.get("rev0")) and _num(base.get("eps0")) and _num(base.get("shares0"))
    if research_path:
        # One set of numbers: the research drivers set revenue and the adjusted margin, and the call is this model's value.
        g_fc[nh] = f"=IFERROR(Inputs!{I['r_rev0']}/{IS.ref('revenue', last)}-1,{cagr3})"
        for k in range(nh + 1, nh + N_FC):
            j = k - nh
            g_fc[k] = (f"=IF({j}<=Inputs!{I['r_n']},Inputs!{I['r_rev']},Inputs!{I['anchor']}+({A.col(k - 1)}{a_row['g']}-Inputs!{I['anchor']})*Inputs!{I['decay']})")
        g_src = (f"{fc_labels[0]}: research revenue estimate (Inputs). Next years up to the research horizon: the research revenue driver. "
                 f"After that: the gap to the long-run anchor shrinks by the decay each year (Inputs)")
    else:
        g_fc[nh] = f"=IFERROR(Inputs!{I['c_rev0']}/{IS.ref('revenue', last)}-1,{cagr3})" if have_cons else f"={cagr3}"
        g_fc[nh + 1] = f"=IFERROR(Inputs!{I['c_rev1']}/Inputs!{I['c_rev0']}-1,{A.col(nh)}{a_row['g']})" if have_cons else f"={A.col(nh)}{a_row['g']}"
        g_fc[nh + 2] = f"=Inputs!{I['r_rev']}" if rc else f"={A.col(nh + 1)}{a_row['g']}"
        for k in range(nh + 3, nh + N_FC):
            g_fc[k] = f"=Inputs!{I['anchor']}+({A.col(k - 1)}{a_row['g']}-Inputs!{I['anchor']})*Inputs!{I['decay']}"
        g_src = ((f"{fc_labels[0]}-{fc_labels[1]}: consensus revenue (Inputs). " if have_cons else "First two years: three-year revenue CAGR (no consensus). ")
                 + (f"{fc_labels[2]}: research engine base case (Inputs). " if rc else "") + f"{fc_labels[3]}-{fc_labels[-1]}: fades toward the long-run anchor (Inputs)")
    A.line("g", "Revenue growth", "%", None, lambda i: g_fc[i], fmt=F_PCT, key_driver=True, link_hist=True,
           hist_formula=lambda i: f"={IS.ref('rev_g', i)}" if i else None, src=g_src)
    cogs_src = "Three-year average share of revenue, held flat"
    drv_line("cogs_pct", "Cost of revenue, % of revenue", hist_ratio(lambda i: IS.ref("cogs", i), rev) if ebit_mode else None,
             f"={avg3(a_row['cogs_pct'])}", hold("cogs_pct"), cogs_src if ebit_mode else "Not used (no operating-cost lines for this business)")
    drv_line("rnd_pct", "R&D, % of revenue", hist_ratio(lambda i: IS.ref("rnd", i), rev) if ebit_mode else None, f"={avg3(a_row['rnd_pct'])}", hold("rnd_pct"),
             "Three-year average, held flat" if ebit_mode and has("rnd") else "Not reported separately: 0 (costs sit in the other lines)")
    drv_line("sga_pct", "SG&A, % of revenue", hist_ratio(lambda i: IS.ref("sga", i), rev) if ebit_mode else None, f"={avg3(a_row['sga_pct'])}", hold("sga_pct"),
             "Three-year average, held flat" if ebit_mode else "Not used")
    drv_line("other_pct", "Other operating costs, % of revenue", hist_ratio(lambda i: IS.ref("other_opex", i), rev) if ebit_mode else None,
             f"={avg3(a_row['other_pct'])}", hold("other_pct"), "Three-year average of the plug to reported EBIT, held flat" if ebit_mode else "Not used")
    da_ttm = _num(H("da")[-1]) is None and ttm_value(fund, "da") and ttm_value(fund, "revenue")
    drv_line("da_pct", "D&A, % of revenue", hist_ratio(lambda i: IS.ref("da", i), rev),
             f"=Inputs!{I['ttm_da']}/Inputs!{I['ttm_rev']}" if da_ttm else f"={avg3(a_row['da_pct'])}", hold("da_pct"),
             ("Last twelve months from quarterly filings (the last fiscal year has no D&A figure), held flat" if da_ttm else "Three-year average, held flat")
             + ("" if has("da") or da_ttm else ". D&A is missing in recent years: enter a figure from the cash flow statement"))
    needs = []
    if not bank and _num(H("da")[-1]) is None and _num(H("capex")[-1]) is not None and not ttm_value(fund, "da"):
        needs.append("Depreciation and amortisation is missing for the latest fiscal year, so the cash flow omits a large add-back. Enter D&A % of revenue on the Assumptions sheet before using the valuation.")
    if not has("da") and not bank and not needs:
        gaps.append("Depreciation and amortisation is missing for recent years, so EBITDA and the unlevered cash flow understate add-backs: enter D&A % of revenue on the Assumptions sheet.")
    drv_line("sbc_pct", "Stock-based compensation, % of revenue", hist_ratio(lambda i: IS.ref("sbc", i), rev), f"={avg3(a_row['sbc_pct'])}", hold("sbc_pct"), "Three-year average, held flat (memo only)")
    drv_line("int_rate", "Interest rate on average debt", (lambda i: f"=IFERROR({IS.ref('interest_expense', i)}/AVERAGE({BS.ref('total_debt', i)},{BS.ref('total_debt', i - 1)}),\"\")" if i else None),
             f"={avg3(a_row['int_rate'])}", hold("int_rate"), "Three-year average of interest expense / average debt" + ("" if ebit_mode else " (memo; interest sits inside the pre-tax margin)"))
    drv_line("nonop_pct", "Other non-operating income, % of revenue", hist_ratio(lambda i: IS.ref("nonop", i), rev) if ebit_mode else None,
             f"={avg3(a_row['nonop_pct'])}", hold("nonop_pct"), "Three-year average, held flat. Includes one-offs: set to 0 to model core earnings only" if ebit_mode else "Not used")
    drv_line("pretax_m", "Pre-tax margin", hist_ratio(lambda i: IS.ref("pretax", i), rev) if not ebit_mode else None,
             f"={avg3(a_row['pretax_m'])}", hold("pretax_m"), "Three-year average, held flat (used because this business has no operating-income line)" if not ebit_mode else "Not used (EBIT is built line by line)")
    drv_line("tax", "Effective tax rate", lambda i: f"={IS.ref('tax_rate', i)}", f"=MIN(MAX({avg3(a_row['tax'])},0),0.4)", hold("tax"),
             "Three-year average effective rate, bounded 0-40%, held flat")
    drv_line("mi_pct", "Minority interests and other, % of after-tax income", (lambda i: f"=IFERROR({IS.ref('mi', i)}/({IS.ref('pretax', i)}-{IS.ref('tax', i)}),\"\")"),
             f"={avg3(a_row['mi_pct'])}", hold("mi_pct"), "Three-year average, held flat")
    sh_src = "Three-year CAGR of diluted shares" + (f"; research base case is {sc.get('base')}% a year ({sc.get('source', '')})" if sc else "")
    drv_line("sh_chg", "Change in diluted shares a year", (lambda i: f"=IFERROR({IS.ref('shares_diluted', i)}/{IS.ref('shares_diluted', i - 1)}-1,\"\")" if i else None),
             f"=IFERROR(({IS.ref('shares_diluted', last)}/{IS.ref('shares_diluted', max(0, last - 3))})^(1/{min(3, last)})-1,0)", hold("sh_chg"), sh_src)
    drv_line("payout", "Dividend payout ratio", (lambda i: f"=IFERROR({CF.ref('dividends', i)}/{IS.ref('net_income', i)},\"\")"),
             f"=MIN(MAX({avg3(a_row['payout'])},0),1.5)", hold("payout"), "Three-year average of dividends paid / net income, held flat")
    drv_line("capex_pct", "Capex, % of revenue", hist_ratio(lambda i: CF.ref("capex", i), rev), f"={avg3(a_row['capex_pct'])}", hold("capex_pct"), "Three-year average, held flat")
    drv_line("nwc_pct", "Working capital, % of revenue", hist_ratio(lambda i: BS.ref("nwc", i), rev), f"={avg3(a_row['nwc_pct'])}", hold("nwc_pct"), "Three-year average, held flat")
    if bank:
        drv_line("buyback_pct", "Buybacks, % of earnings after dividends", (lambda i: f"=IFERROR({CF.ref('buybacks', i)}/({IS.ref('net_income', i)}-{CF.ref('dividends', i)}),\"\")"),
                 f"=MIN(MAX({avg3(a_row['buyback_pct'])},0),1)", hold("buyback_pct"), "Three-year average, bounded 0-100%")
    else:
        drv_line("buyback_pct", "Buybacks, % of free cash flow after dividends", (lambda i: f"=IFERROR({CF.ref('buybacks', i)}/({CF.ref('fcfe', i)}-{CF.ref('dividends', i)}),\"\")"),
                 f"=MIN(MAX({avg3(a_row['buyback_pct'])},0),1)", hold("buyback_pct"), "Three-year average, bounded 0-100%; the rest builds cash")
    drv_line("debt_g", "Change in total debt a year", (lambda i: f"=IFERROR({BS.ref('total_debt', i)}/{BS.ref('total_debt', i - 1)}-1,\"\")" if i else None),
             "=0", hold("debt_g"), "Held flat: no new borrowing assumed. Change to model leverage")
    assert A.r == a_row["adj_m"]
    A.line("adj_m", "Net margin, company-adjusted basis (drives the valuation)", "%", None,
           lambda i: f"=Inputs!{I['m0']}+(Inputs!{I['r_m']}-Inputs!{I['m0']})*MIN({i - nh},Inputs!{I['r_n']})/Inputs!{I['r_n']}" if research_path else f"={IS.ref('net_m', i)}",
           fmt=F_PCT, key_driver=True, link_hist=True, hist_formula=lambda i: f"={IS.ref('net_m', i)}",
           src=("Non-GAAP, on the company's own adjusted basis (before amortisation of acquired intangibles, stock-based pay and one-off items): "
                "moves in a straight line from the research starting margin to the research year-N margin, then holds. History shown is GAAP"
                if research_path else "No research path: GAAP net margin"))

    # Inputs that needed IS/BS rows
    ws = inputs
    ws[I["kd_raw"].replace("$", "")] = f"=IFERROR({IS.ref('interest_expense', last)}/AVERAGE({BS.ref('total_debt', last)},{BS.ref('total_debt', max(0, last - 1))}),N({I['rf_live']})+0.01)"
    # Morningstar: the same long-run risk-free rate plus a credit spread that reflects the company's credit risk. The spread
    # is read from what the company actually pays over today's Treasury, bounded 0.5 to 4 points.
    ws[I["kd"].replace("$", "")] = f"={I['rf']}+MIN(MAX({I['kd_raw']}-N({I['rf_live']}),0.005),0.04)"
    ws[I["tax_wacc"].replace("$", "")] = f"=Assumptions!{A.col(nh)}{a_row['tax']}"
    ws[I["wacc"].replace("$", "")] = f"={I['we']}*{I['coe']}+(1-{I['we']})*{I['kd']}*(1-{I['tax_wacc']})"
    ws[I["g2"].replace("$", "")] = f"=MIN(MAX(Assumptions!{A.col(nh + N_FC - 1)}{a_row['g']},{I['g']}),0.08)"
    for k in ("kd_raw", "kd", "wacc"):
        ws[I[k].replace("$", "")].font = Font(name=FONT, size=10, color=GREEN if k == "kd_raw" else BLACK, bold=k == "wacc")
    ws[I["tax_wacc"].replace("$", "")].font = Font(name=FONT, size=10, color=GREEN)

    # ------------------------------------------------ Ratios
    RT.title_block(name, ticker, "Returns, margins and the DuPont decomposition, on history and forecast alike.")
    RT.period_header("Ratio")
    avg = lambda sh, k, i: f"AVERAGE({sh.ref(k, i)},{sh.ref(k, i - 1)})" if i else sh.ref(k, i)  # noqa: E731
    RT.section("Margins")
    if ebit_mode:
        RT.line("gm", "Gross margin", "%", None, lambda i: f"={IS.ref('gm', i)}", fmt=F_PCT, hist_formula=lambda i: f"={IS.ref('gm', i)}", link_hist=True, link_fc=True)
        RT.line("em", "EBIT margin", "%", None, lambda i: f"={IS.ref('ebit_m', i)}", fmt=F_PCT, hist_formula=lambda i: f"={IS.ref('ebit_m', i)}", link_hist=True, link_fc=True)
        RT.line("ebm", "EBITDA margin", "%", None, lambda i: f"={IS.ref('ebitda_m', i)}", fmt=F_PCT, hist_formula=lambda i: f"={IS.ref('ebitda_m', i)}", link_hist=True, link_fc=True)
    RT.line("nm", "Net margin", "%", None, lambda i: f"={IS.ref('net_m', i)}", fmt=F_PCT, hist_formula=lambda i: f"={IS.ref('net_m', i)}", link_hist=True, link_fc=True)
    if not bank:
        RT.line("fcfm", "Free cash flow margin", "%", None, lambda i: f"={CF.ref('fcf_m', i)}", fmt=F_PCT, hist_formula=lambda i: f"={CF.ref('fcf_m', i)}", link_hist=True, link_fc=True)
        RT.line("conv", "FCF conversion (FCF / net income)", "x", None, lambda i: f"=IFERROR({CF.ref('fcfe', i)}/{IS.ref('net_income', i)},0)", fmt=F_X,
                hist_formula=lambda i: f"=IFERROR({CF.ref('fcfe', i)}/{IS.ref('net_income', i)},\"\")")
    RT.section("Returns")
    RT.line("roe", "Return on equity (net income / average equity)", "%", None, lambda i: f"=IFERROR({IS.ref('net_income', i)}/{avg(BS, 'equity', i)},0)", fmt=F_PCT,
            hist_formula=lambda i: f"=IFERROR(IF({avg(BS, 'equity', i)}>0,{IS.ref('net_income', i)}/{avg(BS, 'equity', i)},\"n/m\"),\"\")", bold=True,
            src="Average of opening and closing equity (closing only in the first year). n/m when equity is negative")
    RT.line("rote", "Return on tangible equity", "%", None, lambda i: f"=IFERROR({IS.ref('net_income', i)}/{avg(BS, 'tang_eq', i)},0)", fmt=F_PCT,
            hist_formula=lambda i: f"=IFERROR(IF({avg(BS, 'tang_eq', i)}>0,{IS.ref('net_income', i)}/{avg(BS, 'tang_eq', i)},\"n/m\"),\"\")")
    if "total_assets" in BS.rows:
        RT.line("roa", "Return on assets", "%", None, lambda i: f"=IFERROR({IS.ref('net_income', i)}/{avg(BS, 'total_assets', i)},0)", fmt=F_PCT,
                hist_formula=lambda i: f"=IFERROR({IS.ref('net_income', i)}/{avg(BS, 'total_assets', i)},\"\")")
    if ebit_mode:
        ic = lambda i: f"({BS.ref('total_debt', i)}+{BS.ref('equity', i)}-{nref(BS, 'cash', i)}-{nref(BS, 'st_investments', i)})"  # noqa: E731
        RT.line("roic", "Return on invested capital (NOPAT / average debt + equity - cash)", "%", None,
                lambda i: f"=IFERROR({CF.ref('nopat', i)}/AVERAGE({ic(i)},{ic(i - 1)}),0)", fmt=F_PCT,
                hist_formula=lambda i: f"=IFERROR({CF.ref('nopat', i)}/" + (f"AVERAGE({ic(i)},{ic(i - 1)})" if i else ic(i)) + ",\"\")", bold=True)
        ict = lambda i: f"({ic(i)}-{nref(BS, 'goodwill', i)}-{nref(BS, 'intangibles', i)})"  # noqa: E731
        avt = lambda i: f"AVERAGE({ict(i)},{ict(i - 1)})" if i else ict(i)  # noqa: E731
        RT.line("roic_t", "Return on tangible invested capital (excluding goodwill and intangibles)", "%", None,
                lambda i: f"=IFERROR(IF({avt(i)}>0,{CF.ref('nopat', i)}/{avt(i)},0),0)", fmt=F_PCT,
                hist_formula=lambda i: f"=IFERROR(IF({avt(i)}>0,{CF.ref('nopat', i)}/{avt(i)},\"n/m\"),\"\")",
                src="What the operating assets earn, before the premiums paid in acquisitions: the measure Greenwald's barrier test needs. n/m when tangible capital is negative")
    if "total_assets" in BS.rows:
        RT.section("DuPont: ROE = net margin x asset turnover x equity multiplier")
        RT.line("dp_nm", "Net margin", "%", None, lambda i: f"={IS.ref('net_m', i)}", fmt=F_PCT, hist_formula=lambda i: f"={IS.ref('net_m', i)}", link_hist=True, link_fc=True)
        RT.line("dp_at", "Asset turnover (revenue / average assets)", "x", None, lambda i: f"=IFERROR({IS.ref('revenue', i)}/{avg(BS, 'total_assets', i)},0)", fmt='0.00"x"',
                hist_formula=lambda i: f"=IFERROR({IS.ref('revenue', i)}/{avg(BS, 'total_assets', i)},\"\")")
        RT.line("dp_em", "Equity multiplier (average assets / average equity)", "x", None, lambda i: f"=IFERROR({avg(BS, 'total_assets', i)}/{avg(BS, 'equity', i)},0)", fmt='0.00"x"',
                hist_formula=lambda i: f"=IFERROR({avg(BS, 'total_assets', i)}/{avg(BS, 'equity', i)},\"\")")
        RT.line("dp_roe", "ROE (product, ties to the line above)", "%", None, lambda i: f"=IFERROR({RT.col(i)}{RT.rows['dp_nm']}*{RT.col(i)}{RT.rows['dp_at']}*{RT.col(i)}{RT.rows['dp_em']},0)",
                fmt=F_PCT, hist_formula=lambda i: f"=IFERROR({RT.col(i)}{RT.rows['dp_nm']}*{RT.col(i)}{RT.rows['dp_at']}*{RT.col(i)}{RT.rows['dp_em']},\"\")", bold=True)
    RT.section("Growth")
    RT.line("rg", "Revenue growth", "%", None, lambda i: f"={IS.ref('rev_g', i)}", fmt=F_PCT, hist_formula=lambda i: f"={IS.ref('rev_g', i)}" if i else None, link_hist=True, link_fc=True)
    RT.line("eg", "EPS growth", "%", None, lambda i: f"={IS.ref('eps_g', i)}", fmt=F_PCT, hist_formula=lambda i: f"={IS.ref('eps_g', i)}" if i else None, link_hist=True, link_fc=True)
    RT.line("dg", "DPS growth", "%", None, lambda i: f"=IFERROR({IS.ref('dps', i)}/{IS.ref('dps', i - 1)}-1,0)", fmt=F_PCT,
            hist_formula=lambda i: f"=IFERROR({IS.ref('dps', i)}/{IS.ref('dps', i - 1)}-1,\"\")" if i else None)
    RT.section("Balance sheet and capital returns")
    if ebit_mode:
        RT.line("lev", "Net debt / EBITDA", "x", None, lambda i: f"=IFERROR({BS.ref('net_debt', i)}/{IS.ref('ebitda', i)},0)", fmt=F_X,
                hist_formula=lambda i: f"=IFERROR({BS.ref('net_debt', i)}/{IS.ref('ebitda', i)},\"\")")
        RT.line("cov", "Interest cover (EBIT / interest)", "x", None, lambda i: f"=IFERROR({IS.ref('op_income', i)}/{IS.ref('interest_expense', i)},0)", fmt=F_X,
                hist_formula=lambda i: f"=IFERROR({IS.ref('op_income', i)}/{IS.ref('interest_expense', i)},\"\")")
        RT.line("capda", "Capex / D&A", "x", None, lambda i: f"=IFERROR({CF.ref('capex', i)}/{IS.ref('da', i)},0)", fmt=F_X,
                hist_formula=lambda i: f"=IFERROR({CF.ref('capex', i)}/{IS.ref('da', i)},\"\")")
    RT.line("pay", "Payout (dividends / net income)", "%", None, lambda i: f"=IFERROR({CF.ref('dividends', i)}/{IS.ref('net_income', i)},0)", fmt=F_PCT,
            hist_formula=lambda i: f"=IFERROR({CF.ref('dividends', i)}/{IS.ref('net_income', i)},\"\")")
    RT.line("tot", "Total cash returned (dividends + buybacks) / net income", "%", None, lambda i: f"=IFERROR(({CF.ref('dividends', i)}+{CF.ref('buybacks', i)})/{IS.ref('net_income', i)},0)",
            fmt=F_PCT, hist_formula=lambda i: f"=IFERROR((N({CF.ref('dividends', i)})+N({CF.ref('buybacks', i)}))/{IS.ref('net_income', i)},\"\")")

    if ebit_mode:
        # New investment earns what the operating assets earn (return on tangible capital), not the return on the
        # premiums paid in past acquisitions; negative tangible capital (not measurable) takes the 40% cap.
        rr_ = RT.rows["roic_t"]
        c3 = [RT.col(j) for j in range(max(0, last - 2), last + 1)]
        if research_path:
            # Same basis as the cash flows: company-adjusted earnings plus after-tax interest, over tangible invested
            # capital (tangible equity + net debt). GAAP returns understate it where adjusted earnings exclude amortisation,
            # stock pay or mark-to-market swings (NextEra), which would value growth at the wrong return.
            adj = (f"({I['r_eps0']}*{I['r_sh0']}+{I['kd']}*{I['q_total_debt']}*(1-{I['tax_wacc']}))"
                   f"/({I['q_tbv']}+{I['q_netdebt']})")
            inputs[I["ronic"].replace("$", "")] = f"=MIN(MAX(IF(({I['q_tbv']}+{I['q_netdebt']})>0,{adj},0.4),{I['wacc']}),0.4)"
        else:
            inputs[I["ronic"].replace("$", "")] = f"=MIN(MAX(IFERROR(AVERAGE(Ratios!{c3[0]}{rr_}:{c3[-1]}{rr_}),0.4),{I['wacc']}),0.4)"
    else:
        inputs[I["ronic"].replace("$", "")] = f"={I['coe']}"
    # ------------------------------------------------ Valuation
    summary = _valuation(VAL, name, ticker, IS, CF, BS, A, a_row, I, nh, fcs, fc_labels, bank, ebit_mode, method, res, adjusted=research_path)
    summary["gw_cells"] = _greenwald(GWS, name, ticker, IS, CF, BS, RT, A, a_row, I, nh, bank, ebit_mode, res, summary["val_out"])

    # ------------------------------------------------ Segments, consensus, research, sources, cover
    rev_by_end = {str(e)[:10]: _num(v) for e, v in zip(ends, H("revenue"))}
    summary["seg_refs"] = _segments(SEG, name, ticker, d.get("seg") or {}, IS, A, a_row, nh, rev_by_end)
    _consensus(CONS, name, ticker, d.get("consensus") or {}, cons, IS, nh, fc_labels, I, peer)
    _research(RES, name, ticker, res)
    _sources(SRC, name, ticker, fund, hist, prov, ends, d, rows, flag)
    _cover(cover, name, ticker, model_date, asof, fund, res, method, bank, ebit_mode, summary, gaps, hist, nh, ends, fc_labels, I, q)
    wb.active = 0
    for ws in wb.worksheets:
        ws.sheet_properties.tabColor = {"Cover": NAVY, "Inputs": "4472C4", "Assumptions": "FFC000", "Valuation": "70AD47", "Greenwald": "70AD47"}.get(ws.title, "BFC5D2")
        if ws.title in ("Income Statement", "Cash Flow", "Balance Sheet", "Ratios", "Assumptions"):
            ws.freeze_panes = "C6"
    if needs:
        gaps[:0] = needs
        c = VAL.cell(3, 1, "NEEDS INPUT: " + " ".join(needs))
        c.font = Font(name=FONT, size=10, bold=True, color="C00000")
    summary.update({"ticker": ticker, "method": summary.get("method"), "needs_input": needs, "fy_hist": [fy_label(e) for e in ends], "fy_fc": fc_labels,
                    "gaps": gaps, "rebuilt_from_quarters": hist["rebuilt"]})
    return wb, summary


def nref(sh, k, i):
    return f"N({sh.ref(k, i)})" if k in sh.rows else "0"


def _src_line(key, prov, hist):
    p = [x for x in (prov.get(key) or []) if x]
    flags = (hist["flag"].get(key) or [])
    base = "SEC XBRL"
    if p:
        tags = sorted({x["tag"] for x in p})
        base = "SEC XBRL " + ", ".join(tags)
    if hist.get("rebuilt"):
        base += " (sum of four quarterly figures)"
    if "yahoo" in flags:
        base += "; orange cells filled from Yahoo Finance"
    if "release" in flags:
        base = "Company results releases (statutory figures, entered by hand) and Yahoo Finance"
    return base + "; filing per cell on the Sources sheet"


def _valuation(ws, name, ticker, IS, CF, BS, A, a_row, I, nh, fcs, fc_labels, bank, ebit_mode, method, res, adjusted=False):
    ws.column_dimensions["A"].width = 50
    ws.column_dimensions["B"].width = 16
    for i in range(N_FC + 2):
        ws.column_dimensions[L(3 + i)].width = 13
    ws.column_dimensions[L(3 + N_FC + 1)].width = 70
    ws["A1"] = f"{name} ({ticker}) · valuation"
    ws["A1"].font = Font(name=FONT, size=14, bold=True, color=NAVY)
    method_text = {
        "book": "Residual income on tangible equity: a bank is worth its tangible book plus the present value of what it earns above its cost of equity.",
        "normalised mid-cycle earnings": "Discounted unlevered cash flow. The research engine values this cyclical business on mid-cycle earnings; a ten-year DCF from today's point in the cycle is a cross-check, not the call.",
    }.get(method, "Discounted unlevered free cash flow (FCFF) at the WACC, with a Gordon-growth terminal value. "
                  + ("The research engine values this business on price to " + (((res.get('valuation') or {}).get('dcf') or {}).get('basis') or "earnings") + "; the DCF is the cash-flow check on that."))
    ws["A2"] = method_text
    ws["A2"].font = Font(name=FONT, size=9, italic=True, color=GREY)
    ws["A2"].alignment = Alignment(wrap_text=True, vertical="top")
    ws.merge_cells("A2:H2")
    ws.row_dimensions[2].height = 30
    r = 4
    ws.cell(r, 1, "USD millions unless stated").font = Font(name=FONT, size=9, bold=True, color=WHITE)
    for k, lab in enumerate(fc_labels):
        c = ws.cell(r, 3 + k, lab + "E")
        c.font = Font(name=FONT, size=9, bold=True, color=WHITE)
        c.alignment = Alignment(horizontal="right")
    for cc in range(1, 3 + N_FC):
        ws.cell(r, cc).fill = HEAD
    r += 1
    V = {}
    vc = lambda k: L(3 + k)  # noqa: E731
    src_c = 3 + N_FC + 1

    def vrow(key, label, f_of_k, fmt=F_MM, bold=False, src="", color=BLACK):
        nonlocal r
        V[key] = r
        ws.cell(r, 1, label).font = Font(name=FONT, size=10, bold=bold)
        for k in range(N_FC):
            c = ws.cell(r, 3 + k, f_of_k(k))
            c.number_format = fmt
            c.font = Font(name=FONT, size=10, bold=bold, color=color)
            c.alignment = Alignment(horizontal="right")
        ws.cell(r, src_c, src).font = Font(name=FONT, size=8, color=GREY)
        r += 1

    # timing
    vrow("end", "Fiscal year end", lambda k: f"={IS.ref('_fy_end', nh + k)}", F_DATE, color=GREEN)
    vrow("yf", "Years from valuation date to year end", lambda k: f"=MAX(0,YEARFRAC(Inputs!{I['date']},{vc(k)}{V['end']},1))", F_NUM2)
    vrow("w", "Share of the year after the balance-sheet date (cash flow counted)",
         lambda k: f"=MAX(0,MIN(1,YEARFRAC(Inputs!{I['bs_date']},{vc(0)}{V['end']},1)))" if k == 0 else "=1", F_PCT,
         src="Cash generated before the latest balance sheet is already in net debt, so only the rest of the first year counts")
    vrow("t", "Discount period (years from the valuation date)",
         lambda k: (f"=MAX(0,{vc(0)}{V['yf']}-IF(Inputs!{I['mid']}=1,{vc(0)}{V['w']}/2,0))" if k == 0
                    else f"=MAX(0,{vc(k)}{V['yf']}-IF(Inputs!{I['mid']}=1,0.5,0))"), F_NUM2,
         src="Middle of each year's cash-flow period when mid-year discounting is on, else its end")
    summary = {}
    last = vc(N_FC - 1)
    out = {}

    def kvv(key, label, f, fmt=F_MM, bold=False, src=""):
        nonlocal r
        out[key] = f"$B${r}"
        kv(ws, r, label, f, fmt, src, BLACK, bold=bold)
        r += 1

    def head(t):
        nonlocal r
        ws.cell(r, 1, t).font = Font(name=FONT, size=10, bold=True, color=NAVY)
        for cc in range(1, 3 + N_FC):
            ws.cell(r, cc).fill = SUB
        r += 1

    def fade_table(cols, cell_f, src):
        """Twenty-row Stage II table; cols: list of (header, fmt); cell_f(name, row, j_ref) -> formula. Returns (first, last) rows."""
        nonlocal r
        for j, (hname, _) in enumerate(cols):
            c = ws.cell(r, 2 + j, hname)
            c.font = Font(name=FONT, size=8, bold=True, color=WHITE)
            c.fill = HEAD
            c.alignment = Alignment(horizontal="right", wrap_text=True)
        ws.cell(r, 1, "Stage II year (fade year j)").font = Font(name=FONT, size=8, bold=True, color=WHITE)
        ws.cell(r, 1).fill = HEAD
        ws.row_dimensions[r].height = 26
        ws.cell(r, src_c, src).font = Font(name=FONT, size=8, color=GREY)
        r += 1
        r0 = r
        for j in range(1, MAX_FADE + 1):
            ws.cell(r, 1, f"Year {N_FC + j}").font = Font(name=FONT, size=9, color=GREY)
            jr = f"$B{r}"
            for k, (hname, fmt) in enumerate(cols):
                v = j if k == 0 else cell_f(k, r, jr)
                c = ws.cell(r, 2 + k, v)
                c.number_format = fmt
                c.font = Font(name=FONT, size=9)
                c.alignment = Alignment(horizontal="right")
            r += 1
        return r0, r - 1

    if bank:
        rate = f"Inputs!{I['coe']}"
        if adjusted:
            vrow("rev", "Revenue", lambda k: f"={IS.ref('revenue', nh + k)}", color=GREEN)
            vrow("ni", "Net income, company-adjusted (revenue x adjusted margin)", lambda k: f"={vc(k)}{V['rev']}*Assumptions!{A.col(nh + k)}{a_row['adj_m']}", bold=True,
                 src="Non-GAAP: the research margin path on the company's adjusted basis (Assumptions)")
            vrow("ret", "Share of earnings kept (after dividends and buybacks)", lambda k: f"=MAX(0,(1-Assumptions!{A.col(nh + k)}{a_row['payout']})*(1-Assumptions!{A.col(nh + k)}{a_row['buyback_pct']}))", F_PCT,
                 src="Payout and buyback ratios (Assumptions)")
        vrow("tbv0", "Opening tangible common equity", (lambda k: f"=Inputs!{I['q_tbv']}" if k == 0 else f"={vc(k - 1)}{r}+{vc(k - 1)}{V['ni']}*{vc(k - 1)}{V['ret']}") if adjusted else
             (lambda k: f"=Inputs!{I['q_tbv']}" if k == 0 else f"={BS.ref('tang_eq', nh + k - 1)}-Inputs!{I['pref']}"), color=GREEN,
             src="Year 1: latest quarter (Inputs). Later years: balance-sheet roll-forward less preferred")
        if not adjusted:
            vrow("ni", "Net income", lambda k: f"={IS.ref('net_income', nh + k)}", color=GREEN)
        vrow("chg", "Equity charge (cost of equity x opening tangible equity)", lambda k: f"={rate}*{vc(k)}{V['tbv0']}")
        vrow("ri", "Residual income", lambda k: f"={vc(k)}{V['ni']}-{vc(k)}{V['chg']}", bold=True)
        vrow("df", "Discount factor", lambda k: f"=1/(1+{rate})^{vc(k)}{V['t']}", '0.0000')
        vrow("pv", "Present value", lambda k: f"={vc(k)}{V['ri']}*{vc(k)}{V['w']}*{vc(k)}{V['df']}")
        r += 1
        head("Stage I: explicit forecast, years 1-10")
        kvv("sum", f"Present value of residual income, years 1-{N_FC}", f"=SUM({vc(0)}{V['pv']}:{last}{V['pv']})")
        r += 1
        head("Stage II: the return on tangible equity fades to the cost of equity")
        kvv("n", "Fade length used (years)", f"=MIN(MAX(ROUND(Inputs!{I['fade']},0),0),{MAX_FADE})", "0", src="From Inputs (set by the moat rating), capped at 20")
        kvv("g2", "Growth in residual income before the fade", f"=Inputs!{I['g']}", F_PCT, src="Terminal growth (Inputs)")
        n_, g2_ = out["n"], out["g2"]
        f0, f1 = fade_table([("j", "0"), ("Residual income", F_MM), ("Discount period", F_NUM2), ("Discount factor", "0.0000"), ("Present value", F_MM)],
                            lambda k, rr, jr: {1: f"=IF({jr}<={n_},{last}{V['ri']}*(1+{g2_})^{jr}*(1-{jr}/MAX({n_},1)),0)",
                                               2: f"={last}{V['yf']}+{jr}-IF(Inputs!{I['mid']}=1,0.5,0)",
                                               3: f"=1/(1+{rate})^D{rr}",
                                               4: f"=C{rr}*E{rr}"}[k],
                            "Year-10 residual income grown at terminal growth, cut in a straight line to zero by the end of the fade: competition and regulation compete the excess return away")
        kvv("sum2", "Present value of Stage II residual income", f"=SUM(F{f0}:F{f1})", bold=True)
        r += 1
        head("Stage III: no excess return after the fade, so nothing is added")
        kvv("eq", "Equity value", f"=Inputs!{I['q_tbv']}+{out['sum']}+{out['sum2']}", bold=True, src="Tangible common equity + present value of residual income in Stages I and II")
        kvv("vps", "Value per share (USD)", f"={out['eq']}/Inputs!{I['shares']}", F_PS, bold=True)
        kvv("price", "Share price (USD)", f"=Inputs!{I['price']}", F_PS)
        kvv("up", "Upside / (downside)", f"=IFERROR({out['vps']}/{out['price']}-1,0)", F_PCT, bold=True)
        kvv("ptbv", "Implied price / tangible book", f"=IFERROR({out['eq']}/Inputs!{I['q_tbv']},0)", F_X)
        kvv("tvx", "Cross-check: value per share with residual income growing forever (no fade)",
            f"=(Inputs!{I['q_tbv']}+{out['sum']}+{last}{V['ri']}*(1+Inputs!{I['g']})/({rate}-Inputs!{I['g']})/(1+{rate})^{last}{V['yf']})/Inputs!{I['shares']}", F_PS,
            src="What the bank is worth if its year-10 excess return never erodes")
        kvv("jptbv", "Cross-check: justified P/TBV = (ROTE year 2 - g) / (COE - g)",
            f"=IFERROR(({IS.ref('net_income', nh + 1)}/AVERAGE({BS.ref('tang_eq', nh + 1)},{BS.ref('tang_eq', nh)})-Inputs!{I['g']})/({rate}-Inputs!{I['g']}),0)", F_X)
        rv = (res.get("valuation") or {})
        if rv.get("bvps0"):
            kvv("rtbv", "Research file: tangible book per share", rv["bvps0"], F_PS, src=rv.get("bvps_label", ""))
            ws[out["rtbv"].replace("$", "")].font = Font(name=FONT, size=10, color=BLUE)
            kvv("mtbv", "Model: tangible book per share (latest quarter)", f"=Inputs!{I['q_tbv']}/Inputs!{I['shares']}", F_PS,
                src="SEC equity includes preferred stock unless entered on Inputs; a gap to the research figure is usually preferred")
        summary = {"method": "Residual income, three-stage moat fade (tangible equity)", "value_cell": f"Valuation!{out['vps']}", "upside_cell": f"Valuation!{out['up']}"}
        sens_rate_label = "Cost of equity"
        sens = "coe"
    else:
        rate = f"Inputs!{I['wacc']}"
        if ebit_mode and adjusted:
            vrow("rev", "Revenue", lambda k: f"={IS.ref('revenue', nh + k)}", color=GREEN)
            vrow("adjni", "Net income, company-adjusted (revenue x adjusted margin)", lambda k: f"={vc(k)}{V['rev']}*Assumptions!{A.col(nh + k)}{a_row['adj_m']}",
                 src="Non-GAAP, the company's own basis: before amortisation of acquired intangibles, stock-based pay and one-off items (Assumptions)")
            vrow("aint", "+ Interest after tax (value the business before financing)",
                 lambda k: f"=IFERROR(Assumptions!{A.col(nh + k)}{a_row['int_rate']}*AVERAGE({BS.ref('total_debt', nh + k)},{BS.ref('total_debt', nh + k - 1)})*(1-Assumptions!{A.col(nh + k)}{a_row['tax']}),0)",
                 src="Interest rate on average debt x average debt (Assumptions, Balance Sheet), after tax: adjusted earnings are after interest, the enterprise value is before it")
            vrow("nopat", "NOPAT, company-adjusted", lambda k: f"={vc(k)}{V['adjni']}+{vc(k)}{V['aint']}", bold=True)
            vrow("u_da", "+ Depreciation and amortisation", lambda k: f"={CF.ref('u_da', nh + k)}", color=GREEN)
            vrow("u_capex", "- Capital expenditure", lambda k: f"={CF.ref('u_capex', nh + k)}", color=GREEN)
            vrow("u_nwc", "- Increase in working capital", lambda k: f"={CF.ref('u_nwc', nh + k)}", color=GREEN)
            vrow("netinv", "Net investment (capex - D&A + working capital)", lambda k: (f"=IF({k}<1,-({vc(k)}{V['u_da']}+{vc(k)}{V['u_capex']}+{vc(k)}{V['u_nwc']}),"
                 f"{vc(k)}{V['nopat']}*MAX(Assumptions!{A.col(nh + k)}{a_row['g']},0)/MAX(Inputs!{I['ronic']},Inputs!{I['wacc']}))"),
                 src="Up to the research horizon: the capex, D&A and working-capital lines above. After it: growth / return on new capital x NOPAT, so investment falls as growth fades")
            vrow("fcff", "Unlevered free cash flow, company-adjusted", lambda k: f"={vc(k)}{V['nopat']}-{vc(k)}{V['netinv']}", bold=True)
            vrow("fcff_gaap", "Memo: GAAP unlevered free cash flow (Cash Flow sheet)", lambda k: f"={CF.ref('fcff', nh + k)}", color=GREEN,
                 src="Lower by stock-based pay, amortisation of acquired intangibles and one-offs, after tax")
        elif ebit_mode:
            vrow("fcff", "Unlevered free cash flow", lambda k: f"={CF.ref('fcff', nh + k)}", color=GREEN)
        else:
            vrow("fcff", "Free cash flow to equity (no EBIT line: discounted at the cost of equity)", lambda k: f"={CF.ref('fcfe', nh + k)}", color=GREEN)
            rate = f"Inputs!{I['coe']}"
        vrow("df", "Discount factor", lambda k: f"=1/(1+{rate})^{vc(k)}{V['t']}", '0.0000')
        vrow("pv", "Present value", lambda k: f"={vc(k)}{V['fcff']}*{vc(k)}{V['w']}*{vc(k)}{V['df']}")
        if ebit_mode:
            if not adjusted:
                vrow("nopat", "NOPAT (EBIT x (1 - tax))", lambda k: f"={CF.ref('nopat', nh + k)}", color=GREEN)
            vrow("ebitda", "EBITDA (for implied multiples)", lambda k: f"={IS.ref('ebitda', nh + k)}", color=GREEN)
        r += 1
        head("Stage I: explicit forecast, years 1-10")
        kvv("sum", f"Present value of free cash flow, years 1-{N_FC}", f"=SUM({vc(0)}{V['pv']}:{last}{V['pv']})", bold=True)
        r += 1
        if ebit_mode:
            head("Stage II: excess returns fade (the return on new capital falls to the WACC)")
            kvv("n", "Fade length used (years)", f"=MIN(MAX(ROUND(Inputs!{I['fade']},0),0),{MAX_FADE})", "0", src="From Inputs (set by the moat rating), capped at 20")
            kvv("r0", "Return on new capital at the start of the fade", f"=MAX(Inputs!{I['ronic']},{rate})", F_PCT, src="RONIC (Inputs), never below the WACC")
            kvv("g2", "Growth in NOPAT during the fade", f"=Inputs!{I['g2']}", F_PCT, src="Inputs")
            n_, r0_, g2_ = out["n"], out["r0"], out["g2"]
            f0, f1 = fade_table([("j", "0"), ("NOPAT", F_MM), ("Return on new capital", F_PCT), ("Reinvestment rate", F_PCT), ("Free cash flow", F_MM),
                                 ("Discount period", F_NUM2), ("Discount factor", "0.0000"), ("Present value", F_MM)],
                                lambda k, rr, jr: {1: f"=IF({jr}<={n_},{last}{V['nopat']}*(1+{g2_})^{jr},0)",
                                                   2: f"=IF({jr}<={n_},{rate}+({r0_}-{rate})*(1-{jr}/MAX({n_},1)),0)",
                                                   3: f"=IF({jr}<={n_},IFERROR({g2_}/D{rr},0),0)",
                                                   4: f"=C{rr}*(1-E{rr})",
                                                   5: f"={last}{V['yf']}+{jr}-IF(Inputs!{I['mid']}=1,0.5,0)",
                                                   6: f"=1/(1+{rate})^G{rr}",
                                                   7: f"=F{rr}*H{rr}"}[k],
                                "Reinvestment = growth / return on new capital: the faster returns fall, the more of NOPAT growth must retain. Rows past the fade length are zero")
            kvv("sum2", "Present value of Stage II free cash flow", f"=SUM(I{f0}:I{f1})", bold=True)
            r += 1
            head("Stage III: perpetuity, new investment earns only the WACC")
            kvv("nopat3", "NOPAT in the first year after the fade", f"={last}{V['nopat']}*(1+{g2_})^{n_}*(1+Inputs!{I['g']})", src="Grows at terminal growth (Inputs) from here")
            kvv("tv", "Stage III value at the end of the fade = NOPAT / WACC", f"={out['nopat3']}/{rate}",
                src="With return on new capital equal to the WACC, growth neither adds nor destroys value, so the growth rate drops out")
            kvv("pvtv", "Present value of Stage III", f"={out['tv']}/(1+{rate})^({last}{V['yf']}+{n_})", bold=True)
            r += 1
            head("Value")
            kvv("ev", "Enterprise value (Stages I + II + III)", f"={out['sum']}+{out['sum2']}+{out['pvtv']}", bold=True)
            kvv("nd", "Less: net debt (latest quarter)", f"=Inputs!{I['q_netdebt']}")
            kvv("mi", "Less: non-controlling interests and other claims", f"=Inputs!{I['mi']}")
            kvv("inv", "Plus: equity-method and other non-operating investments", f"=Inputs!{I['inv']}")
            kvv("eq", "Equity value", f"={out['ev']}-{out['nd']}-{out['mi']}+{out['inv']}", bold=True)
        else:
            kvv("tv", "Terminal value", f"={last}{V['fcff']}*(1+Inputs!{I['g']})/({rate}-Inputs!{I['g']})", src=f"Gordon growth on year-{N_FC} cash flow")
            kvv("pvtv", "Present value of terminal value", f"={out['tv']}/(1+{rate})^{last}{V['yf']}", src=f"Discounted from the end of year {N_FC}")
            kvv("eq", "Equity value", f"={out['sum']}+{out['pvtv']}", bold=True)
        kvv("vps", "Value per share (USD)", f"={out['eq']}/Inputs!{I['shares']}", F_PS, bold=True)
        kvv("price", "Share price (USD)", f"=Inputs!{I['price']}", F_PS)
        kvv("up", "Upside / (downside)", f"=IFERROR({out['vps']}/{out['price']}-1,0)", F_PCT, bold=True)
        if ebit_mode:
            kvv("tvshare", "Value beyond year 10, share of enterprise value", f"=IFERROR(({out['sum2']}+{out['pvtv']})/{out['ev']},0)", F_PCT)
            kvv("s1", "Stage I share of enterprise value", f"=IFERROR({out['sum']}/{out['ev']},0)", F_PCT)
            kvv("s2", "Stage II share of enterprise value", f"=IFERROR({out['sum2']}/{out['ev']},0)", F_PCT)
            kvv("s3", "Stage III share of enterprise value", f"=IFERROR({out['pvtv']}/{out['ev']},0)", F_PCT)
            less = f"-{out['nd']}-{out['mi']}+{out['inv']}"
            kvv("vd", "Cross-check: value per share, value-driver terminal value at year 10 (no fade)",
                f"=({out['sum']}+{last}{V['nopat']}*(1+Inputs!{I['g']})*(1-Inputs!{I['g']}/Inputs!{I['ronic']})/({rate}-Inputs!{I['g']})/(1+{rate})^{last}{V['yf']}{less})/Inputs!{I['shares']}",
                F_PS, src="Assumes today's return on new capital lasts forever: the upper bound on what the moat is worth")
            kvv("gordon", "Cross-check: value per share, Gordon growth on year-10 cash flow",
                f"=({out['sum']}+{last}{V['fcff']}*(1+Inputs!{I['g']})/({rate}-Inputs!{I['g']})/(1+{rate})^{last}{V['yf']}{less})/Inputs!{I['shares']}",
                F_PS, src="Assumes year-10 reinvestment continues forever; far from steady state when capex is high")
            kvv("tvx", f"Implied EV / EBITDA at the end of year {N_FC}", f"=IFERROR(({out['ev']}-{out['sum']})*(1+{rate})^{last}{V['yf']}/{last}{V['ebitda']},0)", F_X,
                src="Value of Stages II and III at the end of year 10 over year-10 EBITDA: sanity check against where the sector trades")
            kvv("evx", f"Implied EV / EBITDA {fc_labels[0]}E at model value", f"=IFERROR({out['ev']}/{vc(0)}{V['ebitda']},0)", F_X)
            kvv("mkx", f"Market EV / EBITDA {fc_labels[0]}E at today's price", f"=IFERROR((Inputs!{I['mcap']}+Inputs!{I['q_netdebt']}+Inputs!{I['mi']})/{vc(0)}{V['ebitda']},0)", F_X)
        else:
            kvv("tvshare", "Terminal value share of value", f"=IFERROR({out['pvtv']}/({out['sum']}+{out['pvtv']}),0)", F_PCT)
        kvv("pe", f"Implied P/E {fc_labels[0]}E (model GAAP EPS) at model value", f"=IFERROR({out['vps']}/{IS.ref('eps_diluted', nh)},0)", F_X)
        kvv("mpe", f"Market P/E {fc_labels[0]}E (model GAAP EPS)", f"=IFERROR({out['price']}/{IS.ref('eps_diluted', nh)},0)", F_X)
        ep = ((res.get("drivers") or {}).get("exit_pe") or {}).get("base")
        if ep:
            kvv("pex", f"Cross-check: research exit P/E x model {fc_labels[2]}E EPS, discounted", f"=Inputs!{I['r_pe']}*{IS.ref('eps_diluted', nh + 2)}/(1+Inputs!{I['coe']})^{vc(2)}{V['t']}",
                F_PS, src="Research base-case exit multiple on the model's GAAP EPS, discounted at the cost of equity (research uses adjusted EPS, so this reads low if adjusted > GAAP)")
        summary = {"method": ("DCF, three-stage moat fade (company-adjusted earnings, WACC)" if adjusted else "DCF, three-stage moat fade (unlevered FCF, WACC)") if ebit_mode else "DCF (free cash flow to equity, cost of equity)",
                   "value_cell": f"Valuation!{out['vps']}", "upside_cell": f"Valuation!{out['up']}"}
        sens_rate_label = "WACC" if ebit_mode else "Cost of equity"
        sens = "wacc" if ebit_mode else "coe"

    # the call: twelve-month target and rating from this valuation (the app shows exactly these)
    r += 1
    head("The call: 12-month target and rating from this model")
    kvv("dps1", "Next year's dividend per share", f"=Inputs!{I['r_div']}*(1+MAX(Inputs!{I['r_rev']},0)*0.6)", F_PS,
        src="Research dividend, grown at 60% of the revenue driver")
    kvv("pt", "12-month target price = value today x (1 + cost of equity) - next year's dividend", f"={out['vps']}*(1+Inputs!{I['coe']})-{out['dps1']}", F_PS, bold=True,
        src="Where the value should be in a year if the assumptions hold: it earns the cost of equity, less the dividend paid out")
    kvv("tret", "Expected total return (target and dividend against today's price)", f"=IFERROR(({out['pt']}+{out['dps1']})/{out['price']}-1,0)", F_PCT, bold=True)
    kvv("hurdle", "Cost of equity (the hurdle)", f"=Inputs!{I['coe']}", F_PCT)
    kvv("rating", "Rating", f'=IF({out["tret"]}-{out["hurdle"]}>=0.05,"Overweight",IF({out["tret"]}-{out["hurdle"]}<=-0.05,"Underweight","Equal weight"))', None, bold=True,
        src="Overweight if the expected return beats the cost of equity by 5 points or more, Underweight if it falls 5 points or more short")

    # value bands: margin of safety set by the uncertainty rating
    r += 1
    head("Value bands (margin of safety set by the uncertainty rating)")
    kvv("unc", "Uncertainty", f"=Inputs!{I['unc']}", None)
    kvv("buy", "Price that meets the margin of safety (USD)", f"={out['vps']}*(1-Inputs!{I['mos']})", F_PS)
    kvv("sell", "Price above which the shares look stretched (USD)", f"={out['vps']}*(1+Inputs!{I['prem']})", F_PS)
    kvv("pfv", "Price / model value", f"=IFERROR({out['price']}/{out['vps']},0)", '0.00"x"')
    kvv("band", "Value band", f'=IF({out["price"]}<={out["buy"]},"Below the margin-of-safety price",IF({out["price"]}<={out["vps"]},"Below model value, inside the margin of safety",'
        f'IF({out["price"]}<={out["sell"]},"Above model value","Well above model value")))', None, bold=True)

    # sensitivity grid
    r += 1
    fade_axis = bank or ebit_mode
    ws.cell(r, 1, f"Sensitivity: value per share (USD), {sens_rate_label} down the side, "
            + ("years of fade (moat durability) across" if fade_axis else "terminal growth across")).font = Font(name=FONT, size=10, bold=True, color=NAVY)
    for cc in range(1, 9):
        ws.cell(r, cc).fill = SUB
    r += 1
    base_rate = f"Inputs!{I['wacc'] if sens == 'wacc' else I['coe']}"
    rsteps = [-0.01, -0.005, 0, 0.005, 0.01]
    ws.cell(r, 2, "Fade years →" if fade_axis else "Growth →").font = Font(name=FONT, size=8, color=GREY)
    for j, s in enumerate([-10, -5, 0, 5, 10] if fade_axis else [-0.01, -0.005, 0, 0.005, 0.01]):
        f = (f"=MIN(MAX({out['n']}+{s},0),{MAX_FADE})" if fade_axis else f"=Inputs!{I['g']}+{s}")
        c = ws.cell(r, 3 + j, f)
        c.number_format = "0" if fade_axis else F_PCT
        c.font = Font(name=FONT, size=10, bold=True)
    hdr = r
    r += 1
    first_pv = f"{vc(0)}{V['w']}:{vc(N_FC - 1)}{V['w']}"
    cf_row = V["ri"] if bank else V["fcff"]
    cfr = f"{vc(0)}{cf_row}:{vc(N_FC - 1)}{cf_row}"
    tr = f"{vc(0)}{V['t']}:{vc(N_FC - 1)}{V['t']}"
    lastc = f"{vc(N_FC - 1)}{cf_row}"
    tvt = f"{vc(N_FC - 1)}{V['yf']}"
    if fade_axis:
        jr = f"$B${f0}:$B${f1}"
        mid = f"IF(Inputs!{I['mid']}=1,0.5,0)"
    for i_, rs in enumerate(rsteps):
        rc = ws.cell(r, 2, f"={base_rate}+{rs}")
        rc.number_format = F_PCT
        rc.font = Font(name=FONT, size=10, bold=True)
        for j in range(5):
            w = f"$B{r}"
            hv = f"{L(3 + j)}${hdr}"
            if bank:
                ri = f"({vc(0)}{V['ni']}:{vc(N_FC - 1)}{V['ni']}-{w}*{vc(0)}{V['tbv0']}:{vc(N_FC - 1)}{V['tbv0']})"
                last_ri = f"({vc(N_FC - 1)}{V['ni']}-{w}*{vc(N_FC - 1)}{V['tbv0']})"
                s2 = (f"SUMPRODUCT(({jr}<={hv})*{last_ri}*(1+{out['g2']})^{jr}*(1-{jr}/MAX({hv},1))/(1+{w})^({tvt}+{jr}-{mid}))")
                f = f"=IFERROR((Inputs!{I['q_tbv']}+SUMPRODUCT({ri}*{first_pv}/(1+{w})^{tr})+{s2})/Inputs!{I['shares']},0)"
            elif ebit_mode:
                less = f"-Inputs!{I['q_netdebt']}-Inputs!{I['mi']}+Inputs!{I['inv']}"
                nop = f"{vc(N_FC - 1)}{V['nopat']}"
                g2 = out["g2"]
                r0 = f"MAX(Inputs!{I['ronic']},{w})"
                ron = f"({w}+({r0}-{w})*(1-{jr}/MAX({hv},1))*({jr}<={hv}))"
                s2 = f"SUMPRODUCT(({jr}<={hv})*{nop}*(1+{g2})^{jr}*(1-{g2}/{ron})/(1+{w})^({tvt}+{jr}-{mid}))"
                s3 = f"{nop}*(1+{g2})^{hv}*(1+Inputs!{I['g']})/{w}/(1+{w})^({tvt}+{hv})"
                f = f"=IFERROR((SUMPRODUCT({cfr}*{first_pv}/(1+{w})^{tr})+{s2}+{s3}{less})/Inputs!{I['shares']},0)"
            else:
                f = (f"=IFERROR((SUMPRODUCT({cfr}*{first_pv}/(1+{w})^{tr})"
                     f"+{lastc}*(1+{hv})/({w}-{hv})/(1+{w})^{tvt})/Inputs!{I['shares']},0)")
            c = ws.cell(r, 3 + j, f)
            c.number_format = F_PS
            c.font = Font(name=FONT, size=10, bold=(i_ == 2 and j == 2))
            if i_ == 2 and j == 2:
                c.fill = YELLOW
        r += 1
    ws.cell(r, 1, "The centre cell equals the value per share above; each cell recomputes the full valuation at that rate and fade length.").font = Font(name=FONT, size=8, italic=True, color=GREY)
    summary["sens_center"] = f"Valuation!{L(3 + 2)}{hdr + 3}"
    summary["sens_axis"] = "fade" if fade_axis else "growth"
    summary["val_out"] = {k: f"Valuation!{v}" for k, v in out.items()}
    # Everything the app needs to rerun this exact valuation when a driver changes (engine.js dcfValue).
    rowref = lambda key: [f"Valuation!{vc(k)}{V[key]}" for k in range(N_FC)] if key in V else None  # noqa: E731
    arow = lambda key: [f"Assumptions!{A.col(nh + k)}{a_row[key]}" for k in range(N_FC)]  # noqa: E731
    summary["dcf_refs"] = {k: v for k, v in {
        "bank": bank, "adjusted": adjusted, "ebit": ebit_mode,
        "t": rowref("t"), "w": rowref("w"), "yf": rowref("yf"), "aint": rowref("aint"), "ret": rowref("ret"),
        "tax": arow("tax"), "da_pct": arow("da_pct"), "capex_pct": arow("capex_pct"), "nwc_pct": arow("nwc_pct"),
        "rev_last": IS.ref("revenue", nh - 1), "nwc_last": BS.ref("nwc", nh - 1),
        "rate": rate.replace("Inputs!", "Inputs!"), "coe": f"Inputs!{I['coe']}", "wacc": f"Inputs!{I['wacc']}", "g": f"Inputs!{I['g']}",
        "anchor": f"Inputs!{I['anchor']}", "decay": f"Inputs!{I['decay']}", "n": f"Inputs!{I['r_n']}", "ronic": f"Inputs!{I['ronic']}",
        "fade": f"Inputs!{I['fade']}", "mid": f"Inputs!{I['mid']}", "shares": f"Inputs!{I['shares']}", "nd": f"Inputs!{I['q_netdebt']}",
        "mi": f"Inputs!{I['mi']}", "inv": f"Inputs!{I['inv']}", "tbv0": f"Inputs!{I['q_tbv']}" if "q_tbv" in I else None,
        "rev0": f"Inputs!{I['r_rev0']}", "sh0": f"Inputs!{I['r_sh0']}", "eps0": f"Inputs!{I['r_eps0']}", "div": f"Inputs!{I['r_div']}",
        "vps": f"Valuation!{out['vps']}", "pt": f"Valuation!{out['pt']}",
    }.items() if v is not None}
    return summary



GW_TESTS = (("captivity", "Customer captivity (habit, switching costs, search costs)"),
            ("cost", "Cost advantage (proprietary technology, process, cheaper inputs)"),
            ("scale", "Economies of scale combined with captivity"),
            ("share", "Market-share stability (the barrier test)"),
            ("returns", "Sustained returns above the cost of capital (the profitability test)"))


def _greenwald(ws, name, ticker, IS, CF, BS, RT, A, a_row, I, nh, bank, ebit_mode, res, val_out):
    """Greenwald, Kahn, Sonkin and van Biema (Value Investing; Competition Demystified): asset value, earnings power value,
    growth value, and the evidence that a competitive advantage exists."""
    ws.sheet_view.showGridLines = False
    ws.column_dimensions["A"].width = 58
    ws.column_dimensions["B"].width = 15
    ws.column_dimensions["C"].width = 12
    ws.column_dimensions["D"].width = 15
    ws.column_dimensions["E"].width = 80
    ws["A1"] = f"{name} ({ticker}) · Greenwald: asset value, earnings power, growth"
    ws["A1"].font = Font(name=FONT, size=14, bold=True, color=NAVY)
    ws["A2"] = ("Value in three layers, most reliable first. Asset value is what it would cost a new entrant to rebuild the business. Earnings power value (EPV) "
                "is today's sustainable earnings with no growth, capitalised at the cost of capital. EPV well above asset value means the firm earns more on "
                "its assets than an entrant could: evidence of a barrier to entry. Growth is worth paying for only behind such a barrier.")
    ws["A2"].font = Font(name=FONT, size=9, italic=True, color=GREY)
    ws["A2"].alignment = Alignment(wrap_text=True, vertical="top")
    ws.merge_cells("A2:E2")
    ws.row_dimensions[2].height = 52
    last = nh - 1
    win = list(range(max(0, last - 4), last + 1))  # normalisation window: up to five fiscal years
    w0, w1 = win[0], win[-1]
    rng = lambda sh, k: f"'{sh.title}'!{sh.col(w0)}{sh.rows[k]}:{sh.col(w1)}{sh.rows[k]}"  # noqa: E731
    hist10 = lambda sh, k: f"'{sh.title}'!{sh.col(max(0, last - 9))}{sh.rows[k]}:{sh.col(last)}{sh.rows[k]}"  # noqa: E731
    fy = fy_label(IS.ends[last])
    G = {}
    r = 4

    def head(t, cols=("", "Book", "Factor", "Value")):
        nonlocal r
        r += 1
        for j, x in enumerate((t,) + tuple(cols[1:]) + ("Basis",)):
            c = ws.cell(r, 1 + j, x)
            c.font = Font(name=FONT, size=9, bold=True, color=WHITE)
            c.fill = HEAD
            if j:
                c.alignment = Alignment(horizontal="right" if j < 4 else "left")
        r += 1

    def item(key, label, book, factor, value=None, src="", fmt=F_MM, bold=False, factor_fmt='0.00"x"'):
        """Label | book (green link) | factor (yellow lever) | value | basis."""
        nonlocal r
        ws.cell(r, 1, label).font = Font(name=FONT, size=10, bold=bold)
        if book is not None:
            c = ws.cell(r, 2, book); c.number_format = fmt; c.font = Font(name=FONT, size=10, color=GREEN); c.alignment = Alignment(horizontal="right")
        if factor is not None:
            c = ws.cell(r, 3, factor); c.number_format = factor_fmt; c.font = Font(name=FONT, size=10, color=BLUE); c.fill = YELLOW; c.alignment = Alignment(horizontal="right")
        v = value if value is not None else f"=B{r}*C{r}"
        c = ws.cell(r, 4, v); c.number_format = fmt or "General"; c.font = Font(name=FONT, size=10, bold=bold); c.alignment = Alignment(horizontal="right")
        if bold:
            for cc in range(1, 5):
                ws.cell(r, cc).border = Border(top=THIN)
        s = ws.cell(r, 5, src); s.font = Font(name=FONT, size=8, color=GREY)
        G[key] = f"$D${r}"
        r += 1
        return f"$D${r - 1}"

    bsn = lambda k: f"N({BS.ref(k, last)})" if k in BS.rows else "0"  # noqa: E731
    if bank:
        head(f"1. Asset value (tangible equity, latest quarter)")
        item("av", "Tangible common equity", f"=Inputs!{I['q_tbv']}", 1, src="A bank's assets are mostly financial and marked close to value; goodwill and intangibles are excluded", bold=True)
        head("2. Earnings power value (no growth)")
        item("rote", f"Average return on tangible equity, FY{fy_label(IS.ends[w0])[2:]}-{fy[2:]}", None, None,
             f"=IFERROR(AVERAGE('{RT.title}'!{RT.col(w0)}{RT.rows['rote']}:{RT.col(w1)}{RT.rows['rote']}),0)", "Ratios sheet; a full credit cycle would be better than five years", F_PCT)
        item("earn", "Normalised earnings = average ROTE x tangible equity", None, None, f"={G['rote']}*{G['av']}")
        item("k", "Cost of equity", None, None, f"=Inputs!{I['coe']}", "Inputs", F_PCT)
        item("epv", "Earnings power value of equity", None, None, f"=IFERROR({G['earn']}/{G['k']},0)", "Normalised earnings / cost of equity", bold=True)
        head("3. Franchise and growth", ("", "", "", "Value"))
        item("fv", "Franchise value = EPV - asset value", None, None, f"={G['epv']}-{G['av']}", bold=True)
        item("ratio", "EPV / asset value", None, None, f"=IF({G['av']}>0,IFERROR({G['epv']}/{G['av']},0),\"n/m\")", "Above about 1.25x: the bank earns more on its equity than a new entrant could", '0.00"x"')
        item("model", "Model equity value (residual income, Valuation sheet)", None, None, f"={val_out['eq']}", "Valuation", )
        item("gv", "Growth value = model value - EPV", None, None, f"={G['model']}-{G['epv']}", bold=True)
        eq_av, eq_epv = G["av"], G["epv"]
    else:
        head(f"1. Asset value: cost to reproduce the operating assets (FY{fy[2:]} balance sheet)")
        item("rec", "Receivables", f"={bsn('receivables')}", 0.95, src="Small haircut for doubtful accounts")
        item("invt", "Inventory", f"={bsn('inventory')}", 1.0, src="At book; a LIFO reserve, where the company has one, would raise this")
        oca = f"=MAX(0,{bsn('current_assets')}-{bsn('cash')}-{bsn('st_investments')}-{bsn('receivables')}-{bsn('inventory')})" if "current_assets" in BS.rows else "=0"
        item("oca", "Other current assets (excluding cash)", oca, 1.0, src="Prepaid items and other current assets at book")
        item("ppe", "Property, plant and equipment, net", f"={bsn('ppe')}", 1.0,
             src="At book. Old assets (land, pipelines, depots, fabs bought years ago) usually cost more to rebuild: raise the factor if so")
        onca = (f"=MAX(0,{bsn('total_assets')}-{bsn('current_assets')}-{bsn('ppe')}-{bsn('goodwill')}-{bsn('intangibles')})"
                if "total_assets" in BS.rows and "current_assets" in BS.rows else "=0")
        item("onca", "Other non-current assets (excluding goodwill and intangibles)", onca, 1.0, src="Leases, deferred tax, long-term investments and other at book")
        item("gwi", "Goodwill and acquired intangibles", f"={bsn('goodwill')}+{bsn('intangibles')}", 0,
             src="Excluded: what an acquirer once paid is not what an entrant must spend. The two lines below estimate the intangibles an entrant must build")
        rnd = f"N({IS.ref('rnd', last)})" if "rnd" in IS.rows else "0"
        sga = f"N({IS.ref('sga', last)})" if "sga" in IS.rows else "0"
        item("rd", "Product and technology (years of R&D spending to rebuild)", f"={rnd}", 2.0,
             src="Latest R&D x years. Two years is a three-year straight-line life on the spending stream; raise it for long-cycle research (drugs, chips)", factor_fmt='0.0"yrs"')
        item("cust", "Customer relationships and brand (years of SG&A to rebuild)", f"={sga}", 0.5,
             src="Latest SG&A x years: judgment. Greenwald capitalises part of selling cost as the price of building a customer base", factor_fmt='0.0"yrs"')
        tl = bsn("total_liabilities")
        item("nidl", "Less: liabilities that are not debt (payables, accruals, deferred revenue, leases, other)", f"=-MAX(0,{tl}-{BS.ref('total_debt', last)})", 1.0,
             src="Supplier and customer financing an entrant would also get; debt is dealt with below")
        r_ = r
        ws.cell(r, 1, "Reproduction value of the operations (enterprise)").font = Font(name=FONT, size=10, bold=True)
        c = ws.cell(r, 4, f"=SUM(D{r_ - 9}:D{r_ - 1})"); c.number_format = F_MM; c.font = Font(name=FONT, size=10, bold=True)
        for cc in range(1, 5):
            ws.cell(r, cc).border = Border(top=THIN)
        G["av"] = f"$D${r}"
        r += 1
        head("2. Earnings power value: sustainable earnings with no growth", ("", "", "", "Value"))
        span = f"FY{fy_label(IS.ends[w0])[2:]}-FY{fy[2:]}"
        if ebit_mode:
            item("m", f"Average EBIT margin, {span}", None, None, f"=IFERROR(AVERAGE({rng(IS, 'ebit_m')}),0)", "Averaging over the window evens out the cycle", F_PCT)
            item("rev", f"Revenue, FY{fy[2:]}", None, None, f"={IS.ref('revenue', last)}", "Income Statement")
            item("ebit", "Normalised EBIT", None, None, f"={G['m']}*{G['rev']}")
            item("da", "Normalised D&A (average % of revenue x revenue)", None, None, f"=IFERROR(AVERAGE({rng(A, 'da_pct')}),0)*{G['rev']}" if "da_pct" in A.rows else "=0")
            item("capex", "Normalised capex (average % of revenue x revenue)", None, None, f"=IFERROR(AVERAGE({rng(A, 'capex_pct')}),0)*{G['rev']}")
            ppe_r = (f"IFERROR(AVERAGE({rng(BS, 'ppe')})/AVERAGE({rng(IS, 'revenue')}),0)" if "ppe" in BS.rows else "0")
            dg = f"({IS.ref('revenue', w1)}-{IS.ref('revenue', w0)})/{max(1, w1 - w0)}"
            item("gcap", "Growth capex = PP&E / revenue x average yearly revenue increase", None, None, f"=MAX(0,{ppe_r}*{dg})",
                 "Greenwald's split: the capex needed to carry more sales is growth, not upkeep")
            ws.cell(r, 1, "Floor on maintenance capex, % of D&A").font = Font(name=FONT, size=10)
            c = ws.cell(r, 3, 0.75); c.number_format = F_PCT; c.font = Font(name=FONT, size=10, color=BLUE); c.fill = YELLOW
            ws.cell(r, 5, "Judgment: replacing worn assets usually costs at least most of their depreciation, as prices rise").font = Font(name=FONT, size=8, color=GREY)
            floor = f"$C${r}"
            r += 1
            item("mcap", "Maintenance capex = capex - growth capex (floored)", None, None, f"=MAX({G['capex']}-{G['gcap']},{floor}*{G['da']})")
            item("t", "Tax rate", None, None, f"=Assumptions!{A.col(nh)}{a_row['tax']}", "First forecast year (Assumptions)", F_PCT)
            item("nopat", "Normalised NOPAT = EBIT x (1 - tax) + (D&A - maintenance capex)", None, None,
                 f"={G['ebit']}*(1-{G['t']})+({G['da']}-{G['mcap']})", "Depreciation above true upkeep is cash the business does not need to keep running", bold=True)
            item("k", "Cost of capital (WACC)", None, None, f"=Inputs!{I['wacc']}", "Inputs", F_PCT)
            item("epv", "Earnings power value of the operations", None, None, f"=IFERROR({G['nopat']}/{G['k']},0)", "Normalised NOPAT / WACC", bold=True)
            model = val_out.get("ev")
        else:
            item("m", f"Average net margin, {span}", None, None, f"=IFERROR(AVERAGE({rng(IS, 'net_m')}),0)", "", F_PCT)
            item("nopat", "Normalised earnings", None, None, f"={G['m']}*{IS.ref('revenue', last)}", bold=True)
            item("k", "Cost of equity", None, None, f"=Inputs!{I['coe']}", "Inputs", F_PCT)
            item("epv", "Earnings power value of equity", None, None, f"=IFERROR({G['nopat']}/{G['k']},0)", bold=True)
            model = val_out.get("eq")
        head("3. Franchise and growth", ("", "", "", "Value"))
        item("fv", "Franchise value = EPV - asset value", None, None, f"={G['epv']}-{G['av']}", bold=True)
        item("ratio", "EPV / asset value", None, None, f"=IF({G['av']}>0,IFERROR({G['epv']}/{G['av']},0),\"n/m\")",
             "Above about 1.25x: the firm earns more on its assets than an entrant could; near 1x: competition has done its work. n/m when asset value is zero or negative", '0.00"x"')
        item("model", "Model enterprise value (three-stage DCF, Valuation sheet)" if ebit_mode else "Model equity value", None, None, f"={model}", "Valuation")
        item("gv", "Growth value = model value - EPV", None, None, f"={G['model']}-{G['epv']}", bold=True)
        claims = f"Inputs!{I['q_netdebt']}+Inputs!{I['mi']}-Inputs!{I['inv']}" if ebit_mode else "0"
        item("av_eq", "Asset value of equity (less net debt and other claims)", None, None, f"={G['av']}-({claims})")
        item("epv_eq", "EPV of equity (less net debt and other claims)", None, None, f"={G['epv']}-({claims})")
        eq_av, eq_epv = G["av_eq"], G["epv_eq"]

    head("4. Per share: what the price pays for", ("", "", "", "USD"))
    sh = f"Inputs!{I['shares']}"
    item("ps_av", "Asset value per share", None, None, f"={eq_av}/{sh}", "", F_PS)
    item("ps_epv", "Earnings power value per share", None, None, f"={eq_epv}/{sh}", "", F_PS, bold=True)
    item("ps_fv", "  of which franchise (EPV - asset value)", None, None, f"={G['ps_epv']}-{G['ps_av']}", "", F_PS)
    item("ps_gv", "Growth value per share", None, None, f"={G['gv']}/{sh}", "", F_PS)
    item("ps_model", "Model value per share", None, None, f"={val_out['vps']}", "Valuation", F_PS, bold=True)
    item("price", "Share price", None, None, f"=Inputs!{I['price']}", "Inputs", F_PS)
    item("paid_growth", "Price paid for growth = price - EPV per share", None, None, f"={G['price']}-{G['ps_epv']}", "", F_PS)
    item("paid_growth_pct", "Share of the price that depends on growth", None, None, f"=IFERROR({G['paid_growth']}/{G['price']},0)",
         "Greenwald's caution: the more of the price rests on growth, the more the franchise must last", F_PCT, bold=True)

    head("5. Evidence of a competitive advantage in the filings (up to ten fiscal years)", ("", "", "", "Value"))
    if bank:
        item("e_avg", "Average return on tangible equity", None, None, f"=IFERROR(AVERAGE({hist10(RT, 'rote')}),0)", "", F_PCT)
        item("e_min", "Lowest return on tangible equity", None, None, f"=IFERROR(MIN({hist10(RT, 'rote')}),0)", "", F_PCT)
        item("e_above", "Years above the cost of equity", None, None, f'=COUNTIF({hist10(RT, "rote")},">"&Inputs!{I["coe"]})', "", "0")
        item("e_n", "Years with data", None, None, f"=COUNT({hist10(RT, 'rote')})", "", "0")
    elif ebit_mode:
        item("e_avg_gw", "Average ROIC including goodwill (what shareholders' capital earns)", None, None, f"=IFERROR(AVERAGE({hist10(RT, 'roic')}),0)", "Ratios sheet", F_PCT)
        item("e_avg", "Average return on tangible invested capital", None, None, f"=IFERROR(AVERAGE({hist10(RT, 'roic_t')}),\"n/m\")", "Ratios sheet: the operating assets, before acquisition premiums", F_PCT)
        item("e_min", "Lowest return on tangible invested capital", None, None, f"=IFERROR(MIN({hist10(RT, 'roic_t')}),0)", "", F_PCT)
        item("e_above", "Years with tangible returns above today's WACC (n/m years count as above: tangible capital is negative)", None, None,
             f'=COUNTIF({hist10(RT, "roic_t")},">"&Inputs!{I["wacc"]})+COUNTIF({hist10(RT, "roic_t")},"n/m")', "", "0")
        item("e_n", "Years with data", None, None, f'=COUNT({hist10(RT, "roic_t")})+COUNTIF({hist10(RT, "roic_t")},"n/m")', "", "0")
        if "gm" in IS.rows:
            item("e_gm", "Average gross margin", None, None, f"=IFERROR(AVERAGE({hist10(IS, 'gm')}),0)", "", F_PCT)
            item("e_gmsd", "Variability of gross margin (standard deviation, points)", None, None, f"=IFERROR(STDEV({hist10(IS, 'gm')}),0)",
                 "Stable gross margins through a cycle point to pricing power or captive customers", F_PCT)
        item("e_emsd", "Variability of EBIT margin (standard deviation, points)", None, None, f"=IFERROR(STDEV({hist10(IS, 'ebit_m')}),0)", "", F_PCT)
    item("e_verdict", "What the numbers say", None, None,
         f'=IF({G["av"]}<=0.1*{G["epv"]},IF({G["e_above"]}>={G["e_n"]}*0.8,"Almost nothing to reproduce: customers and suppliers fund the operations, so earnings power is nearly all franchise, and returns cleared the cost of capital in most years",'
         f'"Almost nothing to reproduce, but returns have not cleared the cost of capital consistently"),IF({G["ratio"]}>=1.25,IF({G["e_above"]}>={G["e_n"]}*0.8,"Earnings power well above reproduction cost, and returns above the cost of capital in most years: consistent with a barrier to entry",'
         f'"Earnings power above reproduction cost, but returns have not cleared the cost of capital consistently"),IF({G["ratio"]}>=0.8,"Earnings power close to reproduction cost: little sign of a franchise in the numbers",'
         f'"Earnings power below reproduction cost: the assets earn less than they would cost to rebuild")))', "Thresholds: EPV/AV 1.25x and 0.8x; 80% of years above the cost of capital", None, bold=True)
    ws.cell(r - 1, 4).alignment = Alignment(horizontal="left")

    gw = res.get("greenwald") or {}
    head("6. Judgment: the Greenwald tests and industry structure (research file)", ("", "Verdict", "", ""))
    if not gw:
        ws.cell(r, 1, "No Greenwald assessment in the research file yet.").font = Font(name=FONT, size=9, italic=True)
        r += 1
    else:
        for k, lab in (("market", "Market and its boundaries"), ("structure", "Industry structure")):
            if gw.get(k):
                ws.cell(r, 1, lab).font = Font(name=FONT, size=10, bold=True)
                c = ws.cell(r, 2, gw[k]); c.font = Font(name=FONT, size=9); c.alignment = Alignment(wrap_text=True, vertical="top")
                ws.merge_cells(start_row=r, start_column=2, end_row=r, end_column=5)
                ws.row_dimensions[r].height = 40
                r += 1
        for k, lab in GW_TESTS:
            t = (gw.get("tests") or {}).get(k) or {}
            if not t:
                continue
            ws.cell(r, 1, lab).font = Font(name=FONT, size=10)
            c = ws.cell(r, 2, (t.get("verdict") or "").capitalize()); c.font = Font(name=FONT, size=10, bold=True, color=BLUE)
            c = ws.cell(r, 3, t.get("why", "")); c.font = Font(name=FONT, size=9); c.alignment = Alignment(wrap_text=True, vertical="top")
            ws.merge_cells(start_row=r, start_column=3, end_row=r, end_column=5)
            ws.row_dimensions[r].height = 40
            r += 1
        for k, lab in (("verdict", "Verdict"), ("strategy", "What the strategy must do")):
            if gw.get(k):
                ws.cell(r, 1, lab).font = Font(name=FONT, size=10, bold=True)
                c = ws.cell(r, 2, gw[k]); c.font = Font(name=FONT, size=9, bold=k == "verdict"); c.alignment = Alignment(wrap_text=True, vertical="top")
                ws.merge_cells(start_row=r, start_column=2, end_row=r, end_column=5)
                ws.row_dimensions[r].height = 40
                r += 1
    r += 1
    ws.cell(r, 1, "Sources: Greenwald, Kahn, Sonkin and van Biema, Value Investing: From Graham to Buffett and Beyond (2001); Greenwald and Kahn, Competition Demystified (2005). "
                  "Figures from the other sheets of this workbook.").font = Font(name=FONT, size=8, italic=True, color=GREY)
    return {k: f"Greenwald!{v}" for k, v in G.items()}

_AGG = re.compile(r"^(total|consolidated|all other segments combined)\b|\btotal\b|^outside us$|^international$|^product$|^products$|^service$|^services$|^service other$|^property$|^property revenue$|^non us$", re.I)


def partition_rows(rows, total, tol=0.02):
    """The set of reported lines that splits revenue without overlap: a filing often tags a subtotal and its parts
    together (Property and its regions; Product and Xbox; Outside US and Europe). Picks the subset that sums to total
    revenue within tol, preferring the finest split. Returns [] when no subset adds up."""
    import itertools
    xs = [x for x in rows if (_num(x.get("revenue")) or 0) > 0]
    xs = sorted(xs, key=lambda x: -x["revenue"])[:14]
    if not total or len(xs) < 2:
        return []
    best = None
    n = len(xs)
    for mask in range(1, 1 << n):
        if bin(mask).count("1") < 2:
            continue
        sub = [xs[i] for i in range(n) if mask >> i & 1]
        err = abs(sum(x["revenue"] for x in sub) - total) / total
        if err > tol:
            continue
        aggs = sum(1 for x in sub if _AGG.search(str(x.get("name") or "")))
        key = (aggs == 0, len(sub), -err)
        if best is None or key > best[0]:
            best = (key, sub)
    if not best:
        return []
    keep = {id(x) for x in best[1]}
    return [x for x in rows if id(x) in keep]


def _segments(ws, name, ticker, seg, IS, A, a_row, nh, rev_by_end=None):
    """Revenue by segment (and product and geography), reported and forecast, with the reason for each line's path.
    Returns cell references for the app (extract)."""
    ws.column_dimensions["A"].width = 40
    for c in "BCDEFGHIJKLMNOPQ":
        ws.column_dimensions[c].width = 12
    ws.column_dimensions["R"].width = 70
    ws["A1"] = f"{name} ({ticker}) · revenue by segment, product and geography"
    ws["A1"].font = Font(name=FONT, size=14, bold=True, color=NAVY)
    ws["A2"] = ("Reported: as tagged in the latest annual SEC filing. Forecast: each line starts from its latest year-on-year growth, and its gap "
                "to group growth halves every year. Where the lines add up to group revenue (within 3%), they are scaled each year so they sum exactly "
                "to the group revenue that drives the valuation. Where a filing tags a subtotal and its parts together, only the lines that split revenue without overlap are used. "
                "Group revenue itself comes from the research drivers (Assumptions).")
    ws["A2"].font = Font(name=FONT, size=9, italic=True, color=GREY)
    ws["A2"].alignment = Alignment(wrap_text=True, vertical="top")
    ws.merge_cells("A2:R2")
    ws.row_dimensions[2].height = 44
    refs = []
    groups = seg.get("annual") or []
    if not groups:
        ws["A4"] = "No segment data tagged in the SEC filing for this company (or a non-SEC filer)."
        ws["A4"].font = Font(name=FONT, size=10)
        return refs
    order = {"segment": 0, "product": 1, "geography": 2}
    groups = sorted(groups, key=lambda g: order.get(g.get("kind"), 9))
    skipped = []
    r = 4
    for g in groups:
        rows = [x for x in (g.get("rows") or []) if _num(x.get("revenue")) is not None]
        if not rows:
            continue
        per = g.get("period") or {}
        tot = _num(g.get("total_revenue"))
        if not tot and rev_by_end:  # the filing tagged no total for this axis: use reported revenue for the same year
            end = str(per.get("end") or "")[:10]
            tot = rev_by_end.get(end) or next((v for e, v in rev_by_end.items() if v and end and abs((dt.date.fromisoformat(e) - dt.date.fromisoformat(end)).days) <= 7), None)
        rows = partition_rows(rows, tot)
        if len(rows) < 2:
            skipped.append(f"{g.get('axis')} ({g.get('kind')}): the tagged lines do not split revenue cleanly, so this breakdown is not forecast")
            continue
        ssum = sum(_num(x.get("revenue")) or 0 for x in rows)
        scaled = True
        group_yoy = None
        prior_sum = sum(_num(x.get("revenue_prior")) or 0 for x in rows)
        if prior_sum:
            group_yoy = ssum / prior_sum - 1
        ws.cell(r, 1, f"{g.get('axis')} ({g.get('kind')}), fiscal year ending {per.get('end')}" + ("" if scaled else " · lines overlap: shown unscaled")).font = Font(name=FONT, size=10, bold=True, color=NAVY)
        for cc in range(1, 19):
            ws.cell(r, cc).fill = SUB
        r += 1
        heads = ["Line", "Prior year", "Latest year", "Growth", "Share", "Profit", "Margin"] + [f"{IS.fc_labels[k]}E" for k in range(N_FC)] + ["Why this path"]
        for j, hname in enumerate(heads):
            c = ws.cell(r, 1 + j, hname)
            c.font = Font(name=FONT, size=9, bold=True, color=WHITE)
            c.fill = HEAD
            c.alignment = Alignment(horizontal="right" if 0 < j < 17 else "left")
        r += 1
        n = len(rows)
        r0, rg = r, r + n           # main rows, group row
        rh0 = rg + 3                # helper rows (path before scaling)
        gref = lambda k: f"{IS.ref('revenue', nh + k)}"  # noqa: E731
        ggr = lambda k: f"Assumptions!{IS.col(nh + k)}{a_row['g']}"  # noqa: E731
        grp_refs = []
        for i, row in enumerate(rows):
            rr, rh = r0 + i, rh0 + i
            ws.cell(rr, 1, row.get("name")).font = Font(name=FONT, size=10)
            for j, (k, fmt) in enumerate((("revenue_prior", F_MM), ("revenue", F_MM))):
                c = ws.cell(rr, 2 + j, _num(row.get(k)))
                c.number_format = fmt
                c.font = Font(name=FONT, size=10, color=BLUE)
            c = ws.cell(rr, 4, f"=IFERROR(C{rr}/B{rr}-1,\"\")"); c.number_format = F_PCT; c.font = Font(name=FONT, size=10)
            c = ws.cell(rr, 5, f"=IFERROR(C{rr}/SUM($C${r0}:$C${r0 + n - 1}),\"\")"); c.number_format = F_PCT; c.font = Font(name=FONT, size=10)
            if _num(row.get("profit")) is not None:
                c = ws.cell(rr, 6, _num(row.get("profit"))); c.number_format = F_MM; c.font = Font(name=FONT, size=10, color=BLUE)
                c = ws.cell(rr, 7, f"=IFERROR(F{rr}/C{rr},\"\")"); c.number_format = F_PCT; c.font = Font(name=FONT, size=10)
            # helper path: growth = group growth + (latest growth - group growth) x 0.5^k
            ws.cell(rh, 1, f"  {row.get('name')}: path before scaling").font = Font(name=FONT, size=8, italic=True, color=GREY)
            for k in range(N_FC):
                col = 8 + k
                prev = f"{L(col - 1)}{rh}" if k else f"C{rr}"
                yoy = f"IFERROR(C{rr}/B{rr}-1,{ggr(k)})"
                c = ws.cell(rh, col, f"={prev}*(1+{ggr(k)}+({yoy}-{ggr(k)})*0.5^{k})")
                c.number_format = F_MM; c.font = Font(name=FONT, size=8, italic=True, color=GREY)
                main = (f"={L(col)}{rh}*{gref(k)}/SUM({L(col)}{rh0}:{L(col)}{rh0 + n - 1})" if scaled else f"={L(col)}{rh}")
                c = ws.cell(rr, col, main)
                c.number_format = F_MM; c.font = Font(name=FONT, size=10); c.fill = FC_FILL
            # why
            yoy_v = (_num(row.get("revenue")) / _num(row.get("revenue_prior")) - 1) if _num(row.get("revenue_prior")) else None
            if yoy_v is None or group_yoy is None:
                why = "No prior-year figure in the filing: grows with the group."
            else:
                gap = (yoy_v - group_yoy) * 100
                lead = "ahead of" if gap > 0.5 else "behind" if gap < -0.5 else "in line with"
                why = ((f"Grew {yoy_v * 100:+.1f}% in the latest year, {abs(gap):.1f} points {lead} the group's {group_yoy * 100:+.1f}%. " if lead != "in line with"
                        else f"Grew {yoy_v * 100:+.1f}% in the latest year, in line with the group's {group_yoy * 100:+.1f}%. ")
                       + ("The gap halves each year, so it keeps gaining share early and converges with the group by the end of the forecast."
                          if gap > 0.5 else "The gap halves each year, so it loses share early and converges with the group by the end of the forecast."
                          if gap < -0.5 else "Assumed to keep growing with the group.")
                       + (f" Margin {(_num(row.get('profit')) / _num(row.get('revenue'))) * 100:.1f}%." if _num(row.get("profit")) is not None and _num(row.get("revenue")) else ""))
            c = ws.cell(rr, 18, why); c.font = Font(name=FONT, size=8, color=GREY); c.alignment = Alignment(wrap_text=True, vertical="top")
            ws.row_dimensions[rr].height = 30
            grp_refs.append({"name": row.get("name"), "latest": f"Segments!C{rr}", "growth": f"Segments!D{rr}", "share": f"Segments!E{rr}",
                             "margin": f"Segments!G{rr}" if _num(row.get("profit")) is not None else None,
                             "fc": [f"Segments!{L(8 + k)}{rr}" for k in range(N_FC)], "why": why})
        ws.cell(rg, 1, "Group revenue (drives the valuation)").font = Font(name=FONT, size=10, bold=True)
        c = ws.cell(rg, 3, tot); c.number_format = F_MM; c.font = Font(name=FONT, size=10, color=BLUE, bold=True)
        for k in range(N_FC):
            c = ws.cell(rg, 8 + k, f"={gref(k)}"); c.number_format = F_MM; c.font = Font(name=FONT, size=10, color=GREEN, bold=True)
        ws.cell(rg + 1, 1, "Check: group less the lines above").font = Font(name=FONT, size=9, italic=True)
        for col in [3] + [8 + k for k in range(N_FC)]:
            c = ws.cell(rg + 1, col, f"={L(col)}{rg}-SUM({L(col)}{r0}:{L(col)}{r0 + n - 1})"); c.number_format = F_MM; c.font = Font(name=FONT, size=9, italic=True)
        refs.append({"axis": g.get("axis"), "kind": g.get("kind"), "period_end": per.get("end"), "scaled": scaled, "rows": grp_refs,
                     "group": [f"Segments!{L(8 + k)}{rg}" for k in range(N_FC)], "labels": [f"{IS.fc_labels[k]}E" for k in range(N_FC)],
                     "check": [f"Segments!{L(col)}{rg + 1}" for col in [3] + [8 + k for k in range(N_FC)]]})
        r = rh0 + n + 2
    for msg in skipped:
        ws.cell(r, 1, "Not shown: " + msg).font = Font(name=FONT, size=9, italic=True, color=GREY)
        r += 1
    return refs


def _consensus(ws, name, ticker, cdoc, cons, IS, nh, fc_labels, I, peer):
    ws.column_dimensions["A"].width = 48
    for c in "BCDEFG":
        ws.column_dimensions[c].width = 15
    ws.column_dimensions["H"].width = 60
    ws["A1"] = f"{name} ({ticker}) · consensus and the model"
    ws["A1"].font = Font(name=FONT, size=14, bold=True, color=NAVY)
    ws["A2"] = ("Consensus EPS is usually on the company's adjusted basis (before amortisation of acquired intangibles, restructuring and similar items); "
                "the model is GAAP. A persistent gap is the adjustment, not an error. Revenue is on the same basis.")
    ws["A2"].font = Font(name=FONT, size=9, italic=True, color=GREY)
    ws["A2"].alignment = Alignment(wrap_text=True)
    ws.merge_cells("A2:G2")
    ws.row_dimensions[2].height = 30
    r = 4
    for j, hname in enumerate(["", f"{fc_labels[0]}E", f"{fc_labels[1]}E"]):
        c = ws.cell(r, 1 + j, hname)
        c.font = Font(name=FONT, size=9, bold=True, color=WHITE)
        c.fill = HEAD
    r += 1
    rows = [("Consensus revenue (USD m)", f"=Inputs!{I['c_rev0']}", f"=Inputs!{I['c_rev1']}", F_MM, GREEN),
            ("Model revenue (USD m)", f"={IS.ref('revenue', nh)}", f"={IS.ref('revenue', nh + 1)}", F_MM, GREEN),
            ("Model vs consensus", f"=IFERROR(B{r + 1}/B{r}-1,\"\")", f"=IFERROR(C{r + 1}/C{r}-1,\"\")", F_PCT, BLACK),
            ("Consensus EPS (adjusted basis)", f"=Inputs!{I['c_eps0']}", f"=Inputs!{I['c_eps1']}", F_PS, GREEN),
            ("Model EPS (GAAP)", f"={IS.ref('eps_diluted', nh)}", f"={IS.ref('eps_diluted', nh + 1)}", F_PS, GREEN),
            ("Model vs consensus", f"=IFERROR(B{r + 4}/B{r + 3}-1,\"\")", f"=IFERROR(C{r + 4}/C{r + 3}-1,\"\")", F_PCT, BLACK)]
    for lab, a, b, fmt, col in rows:
        ws.cell(r, 1, lab).font = Font(name=FONT, size=10)
        for j, v in enumerate((a, b)):
            c = ws.cell(r, 2 + j, v)
            c.number_format = fmt
            c.font = Font(name=FONT, size=10, color=col)
        r += 1
    t = (cdoc.get("tickers") or {}).get(ticker) if cdoc else None
    r += 1
    ws.cell(r, 1, "Consensus EPS revisions").font = Font(name=FONT, size=10, bold=True, color=NAVY)
    for cc in range(1, 8):
        ws.cell(r, cc).fill = SUB
    r += 1
    if not t:
        ws.cell(r, 1, "Revision history starts with the first pipeline run of the consensus job; until then only the snapshot above is available.").font = Font(name=FONT, size=9, italic=True)
        return
    labels = t.get("labels") or {}
    for j, hname in enumerate(["Date", labels.get("fy0", "FY0") + " EPS", labels.get("fy1", "FY1") + " EPS", "Source"]):
        c = ws.cell(r, 1 + j, hname)
        c.font = Font(name=FONT, size=9, bold=True, color=WHITE)
        c.fill = HEAD
    r += 1
    for h in t.get("history") or []:
        ws.cell(r, 1, dt.date.fromisoformat(h["d"])).number_format = F_DATE
        for j, lab in enumerate((labels.get("fy0"), labels.get("fy1"))):
            c = ws.cell(r, 2 + j, (h.get("eps") or {}).get(lab))
            c.number_format = F_PS
            c.font = Font(name=FONT, size=10, color=BLUE)
        ws.cell(r, 4, "Yahoo trend (seeded)" if h.get("src") == "trend" else "Daily archive").font = Font(name=FONT, size=8, color=GREY)
        r += 1


def _research(ws, name, ticker, res):
    ws.column_dimensions["A"].width = 30
    for c in "BCD":
        ws.column_dimensions[c].width = 10
    ws.column_dimensions["E"].width = 12
    ws.column_dimensions["F"].width = 110
    ws["A1"] = f"{name} ({ticker}) · research engine base case, for comparison"
    ws["A1"].font = Font(name=FONT, size=14, bold=True, color=NAVY)
    hdr = res.get("header") or {}
    ws["A2"] = hdr.get("one_liner", "")
    ws["A2"].font = Font(name=FONT, size=10, italic=True)
    ws["A3"] = hdr.get("thesis", "")
    ws["A3"].font = Font(name=FONT, size=9)
    ws["A3"].alignment = Alignment(wrap_text=True, vertical="top")
    ws.merge_cells("A3:F3")
    ws.row_dimensions[3].height = 60
    r = 5
    for j, hname in enumerate(["Driver", "Bear", "Base", "Bull", "Kind", "Why, and source"]):
        c = ws.cell(r, 1 + j, hname)
        c.font = Font(name=FONT, size=9, bold=True, color=WHITE)
        c.fill = HEAD
    r += 1
    labels = {"rev_cagr": "Revenue growth, % a year", "margin_end": "Net margin at year 3, %", "share_chg": "Share count change, % a year", "exit_pe": "Exit P/E, x"}
    for k, v in (res.get("drivers") or {}).items():
        ws.cell(r, 1, labels.get(k, k)).font = Font(name=FONT, size=10)
        for j, s in enumerate(("bear", "base", "bull")):
            c = ws.cell(r, 2 + j, _num(v.get(s)))
            c.font = Font(name=FONT, size=10, color=BLUE)
            c.number_format = "0.0"
        ws.cell(r, 5, v.get("kind", "")).font = Font(name=FONT, size=9)
        c = ws.cell(r, 6, f"{v.get('why', '')} Source: {v.get('source', '')}")
        c.font = Font(name=FONT, size=9)
        c.alignment = Alignment(wrap_text=True, vertical="top")
        ws.row_dimensions[r].height = 64
        r += 1
    r += 1
    ws.cell(r, 1, f"Research file as of {res.get('as_of', 'n/a')}. The engine works on company-adjusted figures; this model is GAAP, so compare direction and size, not decimals.").font = Font(name=FONT, size=9, italic=True, color=GREY)


def _sources(ws, name, ticker, fund, hist, prov, ends, d, rows, flag):
    ws.column_dimensions["A"].width = 38
    ws.column_dimensions["B"].width = 10
    ws.column_dimensions["C"].width = 70
    ws.column_dimensions["D"].width = 24
    ws.column_dimensions["E"].width = 9
    ws.column_dimensions["F"].width = 12
    ws["A1"] = f"{name} ({ticker}) · sources"
    ws["A1"].font = Font(name=FONT, size=14, bold=True, color=NAVY)
    r = 3
    cik = (fund.get("meta") or {}).get("cik") or (d.get("cik") or "")
    gen = [
        ("Financial statements", "; ".join(fund.get("sources") or []) + (f" · https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json" if cik else "")),
        ("Filing index", f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik}&type=10-K" if cik else "n/a"),
        ("Notes on the statements", " ".join(x for x in (fund.get("notes") or []) if x) or "None"),
        ("Share price", "Yahoo Finance chart feed (delayed), via the Moat Monitor pipeline"),
        ("Risk-free rate and equity risk premium", "US 10-year Treasury yield (Yahoo ^TNX) and the market risk premium in the app's market file"),
        ("Consensus", "Yahoo Finance analyst estimates via yfinance (mean of contributing analysts)"),
        ("Segments", (d.get("seg") or {}).get("source") or "n/a"),
        ("Research drivers", f"Moat Monitor research file for {ticker}, as of {(d.get('research') or {}).get('as_of', 'n/a')}"),
    ]
    for k, v in gen:
        ws.cell(r, 1, k).font = Font(name=FONT, size=10, bold=True)
        c = ws.cell(r, 3, v)
        c.font = Font(name=FONT, size=9)
        c.alignment = Alignment(wrap_text=True, vertical="top")
        r += 1
    r += 1
    for j, hname in enumerate(["Line", "Fiscal year", "XBRL concept", "Accession number", "Form", "Filed"]):
        c = ws.cell(r, 1 + j, hname)
        c.font = Font(name=FONT, size=9, bold=True, color=WHITE)
        c.fill = HEAD
    r += 1
    any_prov = bool(prov)
    for key in LINE_NAMES:
        vals = rows.get(key) or []
        if not any(_num(v) is not None for v in vals):
            continue
        p = prov.get(key) or []
        for i, end in enumerate(ends):
            if i >= len(vals) or _num(vals[i]) is None:
                continue
            ws.cell(r, 1, LINE_NAMES[key]).font = Font(name=FONT, size=9)
            ws.cell(r, 2, fy_label(end)).font = Font(name=FONT, size=9)
            fl = (flag.get(key) or [None] * len(ends))[i]
            pi = None
            if not hist["rebuilt"]:
                # provenance is indexed by the original annual spine; match by period end
                orig = (fund.get("annual") or {}).get("period_ends") or []
                if end in orig and orig.index(end) < len(p):
                    pi = p[orig.index(end)]
            if fl == "yahoo":
                txt = "Yahoo Finance (cell was empty in the SEC data)"
            elif fl == "quarterly":
                txt = "Sum of four quarterly SEC figures"
            elif fl == "release":
                txt = "Company results release (entered by hand) / Yahoo Finance"
            elif fl == "implied":
                txt = "Net income / diluted EPS (reported share count did not reconcile)"
            elif pi:
                txt = pi.get("tag")
            else:
                txt = "SEC XBRL companyfacts" + ("" if any_prov else " (concept and filing recorded from the next pipeline run)")
            ws.cell(r, 3, txt).font = Font(name=FONT, size=9)
            if pi and fl not in ("yahoo", "quarterly", "release"):
                ws.cell(r, 4, pi.get("accn")).font = Font(name=FONT, size=9)
                ws.cell(r, 5, pi.get("form")).font = Font(name=FONT, size=9)
                ws.cell(r, 6, pi.get("filed")).font = Font(name=FONT, size=9)
            r += 1


def _cover(ws, name, ticker, model_date, asof, fund, res, method, bank, ebit_mode, summary, gaps, hist, nh, ends, fc_labels, I, q):
    ws.column_dimensions["A"].width = 40
    ws.column_dimensions["B"].width = 18
    ws.column_dimensions["C"].width = 90
    ws["A1"] = f"{name} ({ticker})"
    ws["A1"].font = Font(name=FONT, size=18, bold=True, color=NAVY)
    ws["A2"] = "Moat Monitor financial model"
    ws["A2"].font = Font(name=FONT, size=11, color=GREY)
    r = 4
    kv(ws, r, "Built", model_date, F_DATE, f"Data as of {asof[:16].replace('T', ' ')} UTC; rebuilt by the daily pipeline and on each new filing", BLUE); r += 1
    kv(ws, r, "History", f"{fy_label(ends[0])}-{fy_label(ends[-1])}", None, f"{nh} fiscal years" + (" (rebuilt from quarterly filings)" if hist["rebuilt"] else ""), BLACK); r += 1
    kv(ws, r, "Forecast", f"{fc_labels[0]}-{fc_labels[-1]}", None, "Ten fiscal years", BLACK); r += 1
    kv(ws, r, "Valuation method", summary.get("method"), None, "See the Valuation sheet for why this method fits the business", BLACK); r += 1
    r += 1
    ws.cell(r, 1, "Outputs").font = Font(name=FONT, size=11, bold=True, color=NAVY)
    for cc in (1, 2, 3):
        ws.cell(r, cc).fill = SUB
    r += 1
    kv(ws, r, "Model value per share (USD)", f"={summary['value_cell']}", F_PS, "Valuation sheet", GREEN, bold=True); r += 1
    kv(ws, r, "Share price (USD)", f"=Inputs!{I['price']}", F_PS, "Inputs sheet", GREEN); r += 1
    kv(ws, r, "Upside / (downside)", f"={summary['upside_cell']}", F_PCT, "", GREEN, bold=True); r += 1
    kv(ws, r, "Value band", f"={summary['val_out']['band']}", None, "Margin of safety set by the uncertainty rating (Valuation sheet)", GREEN, bold=True); r += 1
    kv(ws, r, "Economic moat / fade years", f"=Inputs!{I['moat']}&\" / \"&Inputs!{I['fade']}", None, "Inputs", GREEN); r += 1
    kv(ws, r, "Uncertainty", f"=Inputs!{I['unc']}", None, "Inputs", GREEN); r += 1
    kv(ws, r, "Capital allocation", f"=Inputs!{I['capal']}", None, "Inputs", GREEN); r += 1
    if summary.get("gw_cells"):
        kv(ws, r, "Earnings power value per share (Greenwald)", f"={summary['gw_cells']['ps_epv']}", F_PS, "Greenwald sheet: value with no growth", GREEN); r += 1
        kv(ws, r, "Share of the price that depends on growth", f"={summary['gw_cells']['paid_growth_pct']}", F_PCT, "Greenwald sheet", GREEN); r += 1
    kv(ws, r, "Cost of equity", f"=Inputs!{I['coe']}", F_PCT, "", GREEN); r += 1
    if not bank:
        kv(ws, r, "WACC", f"=Inputs!{I['wacc']}", F_PCT, "", GREEN); r += 1
    kv(ws, r, f"Model EPS {fc_labels[0]}E (GAAP)", f"='Income Statement'!{L(FIRST + nh)}{_row_of(ws.parent['Income Statement'], 'Diluted EPS (GAAP)')}", F_PS, "", GREEN); r += 1
    kv(ws, r, f"Consensus EPS {fc_labels[0]}E (adjusted)", f"=Inputs!{I['c_eps0']}", F_PS, "", GREEN); r += 1
    r += 1
    ws.cell(r, 1, "How to read this workbook").font = Font(name=FONT, size=11, bold=True, color=NAVY)
    for cc in (1, 2, 3):
        ws.cell(r, cc).fill = SUB
    r += 1
    legend = [("Blue text", "Hard-coded figure: a reported number or a market input, with its source", Font(name=FONT, size=10, color=BLUE), None),
              ("Black text", "Formula", Font(name=FONT, size=10, color=BLACK), None),
              ("Green text", "Link to another sheet", Font(name=FONT, size=10, color=GREEN), None),
              ("Yellow cell", "Forecast lever or judgment: overwrite it and the whole model updates", Font(name=FONT, size=10), YELLOW),
              ("Orange cell", "Not taken directly from the SEC annual data (Yahoo fill, or rebuilt from quarters); see its comment", Font(name=FONT, size=10), ORANGE)]
    for a, b, f, fill in legend:
        c = ws.cell(r, 1, a)
        c.font = f
        if fill:
            c.fill = fill
        ws.cell(r, 3, b).font = Font(name=FONT, size=9)
        r += 1
    r += 1
    flow = [("Inputs", "Price, shares, cost of capital, consensus and the research base case, each with its source"),
            ("Assumptions", "Every forecast driver in one place, history beside it"),
            ("Income Statement / Cash Flow / Balance Sheet", "Up to ten years reported, ten forecast. Balance sheet is a roll-forward of cash, debt and equity, not a full balancing model"),
            ("Ratios", "Margins, ROE, ROIC, DuPont, leverage, capital returns"),
            ("Valuation", "Three stages: ten explicit years, a fade whose length the moat sets, then a perpetuity where new investment earns only its cost; value bands, cross-checks, sensitivity"),
            ("Greenwald", "Asset value, earnings power value and growth value, the franchise tests, and what share of the price rests on growth"),
            ("Segments", "Revenue by segment, product and geography as filed, with a forecast"),
            ("Consensus", "Model against consensus, and the consensus EPS revision history"),
            ("Research / Sources", "The research engine's base case, and the filing behind every historical figure")]
    for a, b in flow:
        ws.cell(r, 1, a).font = Font(name=FONT, size=10, bold=True)
        ws.cell(r, 3, b).font = Font(name=FONT, size=9)
        r += 1
    r += 1
    ws.cell(r, 1, "Data gaps and judgment calls").font = Font(name=FONT, size=11, bold=True, color=NAVY)
    for cc in (1, 2, 3):
        ws.cell(r, cc).fill = SUB
    r += 1
    notes = list(gaps)
    notes.append("History is GAAP as filed; consensus and the research engine use company-adjusted figures (see the Consensus sheet).")
    if not ebit_mode and not bank:
        notes.append("No operating-income line in the filings: the forecast runs on pre-tax margin and the DCF on free cash flow to equity.")
    if bank:
        notes.append("Bank: revenue is net revenue; costs, credit losses and interest sit inside the pre-tax margin. Free cash flow is not meaningful.")
    for n_ in notes:
        c = ws.cell(r, 1, "• " + n_)
        c.font = Font(name=FONT, size=9)
        c.alignment = Alignment(wrap_text=True, vertical="top")
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=3)
        ws.row_dimensions[r].height = 26
        r += 1
    r += 1
    ws.cell(r, 1, "Not investment advice. Built automatically from public data; check figures against the filings before relying on them.").font = Font(name=FONT, size=8, italic=True, color=GREY)


def _row_of(ws, label):
    for row in ws.iter_rows(min_col=1, max_col=1):
        if row[0].value == label:
            return row[0].row
    return 1


def extract(path, summary):
    """Key lines from a recalculated workbook, for the app's model preview: {periods, actual, lines, drivers, valuation, sensitivity}."""
    from openpyxl import load_workbook
    wb = load_workbook(path, data_only=True)
    out = {"periods": [], "actual": [], "lines": {}, "drivers": {}, "valuation": {}, "inputs": {}, "sensitivity": None}
    ws = wb["Income Statement"]
    hdr = [ws.cell(4, c).value for c in range(FIRST, ws.max_column + 1)]
    labels = [x for x in hdr if isinstance(x, str) and x.startswith("FY")]
    out["periods"] = [x[:-1] for x in labels]
    out["actual"] = [x.endswith("A") for x in labels]
    n = len(labels)

    def grab(sheet, wanted):
        sh = wb[sheet]
        res = {}
        for r in range(1, sh.max_row + 1):
            lab = sh.cell(r, 1).value
            if lab in wanted and sh.cell(r, 2).value not in (None,) and wanted[lab] not in res:
                vals = [sh.cell(r, FIRST + i).value for i in range(n)]
                res[wanted[lab]] = [round(v, 6) if isinstance(v, (int, float)) and not isinstance(v, bool) else None for v in vals]
        return res
    out["lines"].update(grab("Income Statement", {"Revenue": "revenue", "Operating income (EBIT)": "ebit", "EBITDA": "ebitda", "Pre-tax income": "pretax",
                                                  "Net income attributable to shareholders": "net_income", "Diluted EPS (GAAP)": "eps", "Dividends per share": "dps",
                                                  "Diluted shares (weighted average)": "shares", "  EBIT margin": "ebit_margin", "  Net margin": "net_margin", "  Revenue growth": "rev_growth"}))
    out["lines"].update(grab("Cash Flow", {"Free cash flow to equity": "fcf", "Unlevered free cash flow": "fcff", "Capital expenditure": "capex",
                                           "Share repurchases": "buybacks", "Dividends paid": "dividends", "  FCF margin": "fcf_margin"}))
    out["lines"].update(grab("Ratios", {"Return on equity (net income / average equity)": "roe", "Return on invested capital (NOPAT / average debt + equity - cash)": "roic"}))
    out["drivers"] = grab("Assumptions", {"Revenue growth": "rev_growth", "Effective tax rate": "tax", "Capex, % of revenue": "capex_pct",
                                          "Change in diluted shares a year": "share_chg", "Dividend payout ratio": "payout", "Pre-tax margin": "pretax_m"})
    vs = wb["Valuation"]
    for r in range(1, vs.max_row + 1):
        lab, v = vs.cell(r, 1).value, vs.cell(r, 2).value
        if isinstance(lab, str) and not lab.startswith("Year ") and isinstance(v, (int, float)) and not isinstance(v, bool):
            out["valuation"][lab] = round(v, 6)
        if isinstance(lab, str) and lab.startswith("Sensitivity"):
            g = [vs.cell(r + 1, 3 + j).value for j in range(5)]
            rows = [[vs.cell(r + 2 + i, 2).value] + [vs.cell(r + 2 + i, 3 + j).value for j in range(5)] for i in range(5)]
            out["sensitivity"] = {"label": lab, "growth": g, "rows": rows}
    iv = wb["Inputs"]
    for r in range(1, iv.max_row + 1):
        lab, v = iv.cell(r, 1).value, iv.cell(r, 2).value
        if isinstance(lab, str) and isinstance(v, (int, float)) and not isinstance(v, bool):
            out["inputs"][lab] = round(v, 6)
        elif lab == "Systematic-risk band used" and isinstance(v, str):
            out["inputs"][lab] = v
    def cellval(ref):
        sh_, c_ = ref.rsplit("!", 1)
        sh_ = sh_.strip("'")
        v = wb[sh_][c_.replace("$", "")].value
        return round(v, 10) if isinstance(v, (int, float)) and not isinstance(v, bool) else v
    out["greenwald"] = {k: cellval(v) for k, v in (summary.get("gw_cells") or {}).items()}
    out["segments"] = [{"axis": g["axis"], "kind": g["kind"], "period_end": g["period_end"], "scaled": g["scaled"], "labels": g["labels"],
                        "group": [cellval(x) for x in g["group"]], "check": [cellval(x) for x in g.get("check") or []],
                        "rows": [{"name": x["name"], "latest": cellval(x["latest"]), "growth": cellval(x["growth"]), "share": cellval(x["share"]),
                                  "margin": cellval(x["margin"]) if x.get("margin") else None, "fc": [cellval(y) for y in x["fc"]], "why": x["why"]} for x in g["rows"]]}
                       for g in (summary.get("seg_refs") or [])]
    dr = summary.get("dcf_refs") or {}
    if dr.get("adjusted"):
        dcf = {}
        for k, v in dr.items():
            if isinstance(v, bool):
                dcf[k] = v
            elif isinstance(v, list):
                dcf[k] = [cellval(x) for x in v]
            elif isinstance(v, str) and "!" in v:
                dcf[k] = cellval(v)
        out["dcf"] = dcf
    out["stages"] = {k: cellval(v) for k, v in (summary.get("val_out") or {}).items()}
    if out["sensitivity"]:
        out["sensitivity"]["axis"] = summary.get("sens_axis", "growth")
    inp = out["inputs"]
    ws_i = wb["Inputs"]
    for r in range(1, ws_i.max_row + 1):
        lab = ws_i.cell(r, 1).value
        if lab in ("Economic moat", "Uncertainty", "Capital allocation"):
            inp[lab] = ws_i.cell(r, 2).value
    out.update({k: summary.get(k) for k in ("method", "gaps", "needs_input", "rebuilt_from_quarters")})
    return out
