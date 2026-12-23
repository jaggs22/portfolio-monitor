"""D&A filed under an uncommon or company-specific tag is still found (Exxon's case)."""
from pipeline import sec


def fy(start, end, val, form="10-K"):
    return {"start": start, "end": end, "val": val, "form": form, "filed": end[:4] + "-02-20", "fy": int(end[:4]), "fp": "FY"}


def test_discover_company_tag():
    years = [("2023-01-01", "2023-12-31"), ("2024-01-01", "2024-12-31"), ("2025-01-01", "2025-12-31")]
    usg = {
        "Revenues": {"units": {"USD": [fy(a, b, 300e9 + i * 10e9) for i, (a, b) in enumerate(years)]}},
        "NetIncomeLoss": {"units": {"USD": [fy(a, b, 30e9) for a, b in years]}},
        "NetCashProvidedByUsedInOperatingActivities": {"units": {"USD": [fy(a, b, 50e9) for a, b in years]}},
        "AccumulatedDepreciationDepletionAndAmortizationPropertyPlantAndEquipment": {"units": {"USD": [{"end": b, "val": 1e12, "form": "10-K", "filed": "x"} for _, b in years]}},
    }
    xom = {"DepreciationAndDepletionIncludingImpairments": {"units": {"USD": [fy(a, b, 20e9 + i * 1e9) for i, (a, b) in enumerate(years)]}}}
    facts = {"facts": {"us-gaap": usg, "xom": xom}}
    assert sec.discover_da(facts) == [("xom", "DepreciationAndDepletionIncludingImpairments")]
    st = sec.build_statements(facts)
    da = st["annual"]["rows"]["da"]
    assert da[-1] == 22000.0 and da[0] == 20000.0, da
