import json

from pipeline import consensus as C


class DF:
    """Minimal stand-in for the yfinance DataFrames: .index, .columns, .loc[row, col]."""
    def __init__(self, rows):
        self.rows = rows
        self.index = list(rows)
        self.columns = list(next(iter(rows.values())))
        outer = self

        class L:
            def __getitem__(self, k):
                return outer.rows[k[0]][k[1]]
        self.loc = L()


TREND = DF({"0q": {"current": 3.0, "7daysAgo": 3.0, "30daysAgo": 2.9, "60daysAgo": 2.9, "90daysAgo": 2.8},
            "0y": {"current": 15.0, "7daysAgo": 14.9, "30daysAgo": 14.8, "60daysAgo": 14.5, "90daysAgo": 14.0},
            "+1y": {"current": 17.0, "7daysAgo": 17.0, "30daysAgo": 16.8, "60daysAgo": 16.5, "90daysAgo": 16.0}})


def test_trend_seeds_history_and_change():
    tr = C.normalize_trend(TREND)
    assert tr["fy0"][90] == 14.0 and tr["fy1"][0] == 17.0 and "0q" not in json.dumps(tr)
    labels = C.fy_labels("2026-09-30")
    assert labels["fy0"] == "FY2027" and labels["fy1"] == "FY2028"
    h = C.update_history([], "2026-12-23", labels, tr)
    assert [x["d"] for x in h] == ["2026-09-24", "2026-10-24", "2026-11-23", "2026-12-16", "2026-12-23"]
    assert h[-1]["src"] == "daily" and h[0]["src"] == "trend"
    c = C.change(h, 90)
    assert c["label"] == "FY2027" and abs(c["pct"] - (15.0 / 14.0 - 1)) < 1e-5 and c["start_date"] == "2026-09-24"
    assert C.change(h, 365) is None  # nothing that old is stored: no extrapolation
    assert C.oldest_days(h) == 90


def test_daily_append_does_not_reseed_and_keeps_fiscal_year():
    labels = C.fy_labels("2026-09-30")
    h = C.update_history([], "2026-12-23", labels, C.normalize_trend(TREND))
    h = C.update_history(h, "2026-12-24", labels, {"fy0": {0: 15.3, 7: 15.0}, "fy1": {0: 17.1}})
    assert h[-1] == {"d": "2026-12-24", "eps": {"FY2027": 15.3, "FY2028": 17.1}, "src": "daily"}
    assert sum(1 for x in h if x["d"] == "2026-12-17") == 0  # trend points only seed the first run
    c = C.change(h, 1)
    assert abs(c["pct"] - (15.3 / 15.0 - 1)) < 1e-5
    assert C.change(h, 90, label="FY2028")["from"] == 16.0


def test_job_consensus(tmp_path):
    from pipeline import jobs
    (tmp_path / "fundamentals").mkdir()
    (tmp_path / "fundamentals" / "V.json").write_text(json.dumps({"annual": {"period_ends": ["2025-09-30", "2026-09-30"]}}))
    fetch = lambda s: ({"trend": C.normalize_trend(TREND), "revisions": {"fy0": {"up30": 5}}, "analysts": {"fy0": 30}}, [])
    n = jobs.job_consensus(fetch, tmp_path, ["V", "LIN"], now=1797984000)
    d = json.loads((tmp_path / "consensus.json").read_text())
    assert n == 1 and d["tickers"]["V"]["oldest_days"] == 90 and d["tickers"]["V"]["labels"]["fy0"] == "FY2027"
    assert "LIN" not in d["tickers"]
