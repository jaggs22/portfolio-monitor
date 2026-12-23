import json
import shutil

import pytest

from pipeline import sec, xlmodel, xlrecalc
from pipeline.tests.fixtures import facts_company


def fund_fixture():
    st = sec.build_statements(facts_company())
    rows = st["annual"]["rows"]
    # give the fixture an operating line and costs so the EBIT-mode model is exercised
    rows["op_income"] = [r * 0.3 for r in rows["revenue"]]
    rows["cogs"] = [r * 0.4 for r in rows["revenue"]]
    rows["pretax"] = [r * 0.28 for r in rows["revenue"]]
    rows["tax"] = [r * 0.28 * 0.2 for r in rows["revenue"]]
    rows["da"] = [r * 0.05 for r in rows["revenue"]]
    rows["interest_expense"] = [5.0, 5.0]
    st.update({"ticker": "ABC", "sources": ["SEC EDGAR XBRL companyfacts"], "notes": [], "profile": {"beta": 1.1}})
    return st


def inputs(fund, method="pe"):
    return {"fund": fund, "seg": {}, "peer": {"consensus": {"rev0_m": 580.0, "rev1_m": 630.0, "eps0": 2.4, "eps1": 2.7, "fy0_end": "2026-12-31"}},
            "research": {"name": "ABC Corp", "as_of": "2026-12-01", "valuation": {"method": method},
                         "drivers": {"rev_cagr": {"base": 7, "source": "test", "why": "test"}, "exit_pe": {"base": 20}}},
            "quote": {"price": 50.0, "asof": 1797973203}, "rates": {"rf": 4.5, "erp": 4.5}, "consensus": {}, "asof": "2026-12-23T00:00:00Z"}


def test_model_structure_and_drivers():
    wb, summary = xlmodel.build("ABC", inputs(fund_fixture()))
    assert wb.sheetnames == ["Cover", "Inputs", "Assumptions", "Income Statement", "Cash Flow", "Balance Sheet", "Ratios",
                             "Valuation", "Greenwald", "Segments", "Consensus", "Research", "Sources"]
    assert summary["method"].startswith("DCF") and summary["fy_fc"] == [f"FY{y}" for y in range(2026, 2036)]
    a = wb["Assumptions"]
    # first forecast year's revenue growth comes from consensus revenue
    g_row = next(r for r in range(1, 60) if a.cell(r, 1).value == "Revenue growth")
    assert "Inputs!" in a.cell(g_row, 3 + 2).value
    # every forecast revenue cell is a formula, never a typed number
    is_ = wb["Income Statement"]
    rev_row = next(r for r in range(1, 60) if is_.cell(r, 1).value == "Revenue" and is_.cell(r, 2).value == "$m")
    assert all(str(is_.cell(rev_row, 3 + i).value).startswith("=") for i in range(2, 12))


def test_bank_uses_residual_income():
    _, summary = xlmodel.build("ABC", inputs(fund_fixture(), method="book"))
    assert summary["method"].startswith("Residual income")


def test_share_count_reconciles_with_eps():
    rows = {"net_income": [100.0, 120.0], "eps_diluted": [2.0, 2.5], "shares_diluted": [50.0, 60.0]}
    flag = {}
    xlmodel.reconcile_shares(rows, flag)
    assert rows["shares_diluted"] == [50.0, 48.0] and flag["shares_diluted"] == [None, "implied"]


def test_ttm_spine_is_rebuilt_from_quarters():
    q_ends = ["2024-03-31", "2024-06-30", "2024-09-30", "2024-12-31", "2025-03-31", "2025-06-30", "2025-09-30", "2025-12-31"]
    fund = {"annual": {"period_ends": ["2025-06-30", "2025-09-30", "2025-12-31"], "rows": {"revenue": [None, None, 400.0]}},
            "quarterly": {"period_ends": q_ends, "rows": {"revenue": [90.0, 95.0, 100.0, 105.0, 95.0, 100.0, 100.0, 105.0], "cash": list(range(8))}}}
    h = xlmodel.annual_history(fund)
    assert h["rebuilt"] and h["ends"] == ["2024-12-31", "2025-12-31"]
    assert h["rows"]["revenue"] == [390.0, 400.0] and h["rows"]["cash"] == [3, 7]


def test_missing_annual_flow_filled_from_quarters():
    q_ends = ["2025-03-31", "2025-06-30", "2025-09-30", "2025-12-31"]
    fund = {"annual": {"period_ends": ["2024-12-31", "2025-12-31"], "rows": {"revenue": [300.0, 400.0], "da": [20.0, None]}},
            "quarterly": {"period_ends": q_ends, "rows": {"da": [5.0, 6.0, 7.0, 8.0]}}}
    h = xlmodel.annual_history(fund)
    assert h["rows"]["da"] == [20.0, 26.0] and h["flag"]["da"][1] == "quarterly"


@pytest.mark.skipif(not shutil.which("soffice"), reason="LibreOffice not installed")
def test_recalculates_without_formula_errors(tmp_path):
    for method in ("pe", "book"):
        wb, summary = xlmodel.build("ABC", inputs(fund_fixture(), method))
        p = tmp_path / f"m_{method}.xlsx"
        wb.save(p)
        res = xlrecalc.recalc(str(p))
        assert res["status"] == "success", res["errors"][:5]
        from openpyxl import load_workbook
        v = load_workbook(p, data_only=True)
        sh, cell = summary["value_cell"].split("!")
        assert isinstance(v[sh][cell.replace("$", "")].value, float)
        # sensitivity centre ties to the headline value
        sh2, c2 = summary["sens_center"].split("!")
        assert abs(v[sh2][c2].value - v[sh][cell.replace("$", "")].value) < 1e-6
        # Greenwald layers are computed
        gw = {k: v[r.split("!")[0]][r.split("!")[1].replace("$", "")].value for k, r in summary["gw_cells"].items()}
        assert isinstance(gw["ps_epv"], float) and isinstance(gw["e_verdict"], str)


def test_ratings_defaults_from_research():
    rt = xlmodel.ratings_of({"ratings": {"moat": {"width": "narrow", "why": "x"}, "uncertainty": {"level": "High", "why": "y"}}})
    assert rt["moat"] == "narrow" and rt["fade_years"] == 10 and rt["uncertainty"] == "High"
    rt = xlmodel.ratings_of({"review": {"moat": {"rating": 5}}})
    assert rt["moat"] == "wide" and rt["fade_years"] == 15 and rt["uncertainty"] == "Medium"
    rt = xlmodel.ratings_of({"ratings": {"moat": {"width": "wide", "fade_years": 40}}})
    assert rt["fade_years"] == xlmodel.MAX_FADE


@pytest.mark.skipif(not shutil.which("soffice"), reason="LibreOffice not installed")
def test_zero_fade_is_nopat_over_wacc(tmp_path):
    """With no fade, value after year 10 is year-11 NOPAT / WACC: growth past the explicit years adds nothing."""
    d = inputs(fund_fixture())
    d["research"]["ratings"] = {"moat": {"width": "none", "fade_years": 0}}
    wb, summary = xlmodel.build("ABC", d)
    p = tmp_path / "z.xlsx"
    wb.save(p)
    xlrecalc.recalc(str(p))
    from openpyxl import load_workbook
    v = load_workbook(p, data_only=True)
    get = lambda ref: v[ref.split("!")[0]][ref.split("!")[1].replace("$", "")].value  # noqa: E731
    o = summary["val_out"]
    assert get(o["sum2"]) == 0
    assert abs(get(o["tv"]) - get(o["nopat3"]) / v["Inputs"][xlmodel_inputs_ref(v, "WACC")].value) < 1e-6


def xlmodel_inputs_ref(v, label):
    ws = v["Inputs"]
    for r in range(1, ws.max_row + 1):
        if ws.cell(r, 1).value == label:
            return f"B{r}"
