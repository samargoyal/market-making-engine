"""Stage 6 (scripts/robustness/walk_forward.py): out-of-sample parameters come
from earlier days only, with the pre-registered fallback for a missing
previous day."""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def W():
    sys.path.insert(0, str(ROOT / "scripts" / "robustness"))
    spec = importlib.util.spec_from_file_location("walk_forward", ROOT / "scripts" / "robustness" / "walk_forward.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def params(x):
    return {"tau": x, "sigma": 0.01 * x, "target_half_spread": 0.005, "gamma": 0.02 * x, "kappa": 200.0,
            "touch_hit_probability": 0.02, "intensity_A": 0.05}


def day(tmp, date, records, ticker_map=None):
    """A day config whose universe out_dir holds ``records`` ({symbol: params,
    'skipped' or None for no file})."""
    out = tmp / date
    out.mkdir(parents=True, exist_ok=True)
    for sym, p in records.items():
        if p is None:
            continue
        rec = {"status": "skipped", "skip_reason": "export checks failed"} if p == "skipped" else \
            {"status": "ok", "backtest": {"calibration": p, "tau": p["tau"]}}
        (out / f"{sym}.json").write_text(json.dumps(rec))
    return date, {"universe": {"date": date, "out_dir": str(out), "ticker_map": ticker_map or {}}}


def test_the_previous_day_and_the_median_of_earlier_days(W, tmp_path):
    days = [day(tmp_path, "2019-01-30", {"A": params(1.0)}), day(tmp_path, "2019-03-27", {"A": params(3.0)}),
            day(tmp_path, "2019-07-30", {"A": params(8.0)})]
    t = W.train_params("2019-07-30", "A", days)
    assert t["primary"]["source"] == "previous day" and t["primary"]["dates"] == ["2019-03-27"]
    assert t["primary"]["params"]["tau"] == 3.0
    assert t["expanding"]["dates"] == ["2019-01-30", "2019-03-27"] and t["expanding"]["params"]["tau"] == 2.0
    first = W.train_params("2019-01-30", "A", days)
    assert first == {"skipped": "no earlier sample day"}


def test_a_missing_previous_day_falls_back_to_the_median_of_earlier_days(W, tmp_path):
    days = [day(tmp_path, "2019-01-30", {"A": params(1.0), "B": None}),
            day(tmp_path, "2019-03-27", {"A": params(5.0), "B": None}),
            day(tmp_path, "2019-07-30", {"A": "skipped", "B": None}),
            day(tmp_path, "2019-08-30", {"A": params(9.0), "B": params(9.0)})]
    t = W.train_params("2019-08-30", "A", days)
    p = t["primary"]
    assert p["source"] == "fallback: median of earlier days"
    assert p["dates"] == ["2019-01-30", "2019-03-27"] and p["params"]["tau"] == 3.0
    assert "export checks failed" in p["previous_missing"]
    none = W.train_params("2019-08-30", "B", days)  # no saved calibration on any earlier day
    assert "skipped" in none and "no saved calibration on any earlier day" in none["skipped"]


def test_corrupting_the_test_day_leaves_its_out_of_sample_parameters_unchanged(W, tmp_path):
    days = [day(tmp_path, "2019-01-30", {"A": params(1.0)}), day(tmp_path, "2019-03-27", {"A": params(2.0)})]
    before = W.train_params("2019-03-27", "A", days)
    (tmp_path / "2019-03-27" / "A.json").write_text("not json at all")
    assert W.train_params("2019-03-27", "A", days) == before


def test_renamed_tickers_match_by_their_fixed_list_name(W, tmp_path):
    days = [day(tmp_path, "2019-01-30", {"FB": params(1.0)}),
            day(tmp_path, "2025-12-08", {"META": params(2.0)}, ticker_map={"META": "FB"})]
    assert W.fixed_name(days[1][1], "META") == "FB"
    assert W.train_params("2025-12-08", "FB", days)["primary"]["params"]["tau"] == 1.0
    assert W.record_params(days[1][1], "FB")[0]["tau"] == 2.0


def test_a_renamed_ticker_trains_the_next_day_and_an_exclusion_note_is_the_reason(W, tmp_path):
    """VXX traded as VXXB on 2019-03-27 (a rename, docs/02); on 2019-01-30 it
    is excluded with the day's note."""
    d0 = day(tmp_path, "2019-01-30", {"VXX": "skipped"})
    d0[1]["universe"]["exclusion_notes"] = {"VXX": "VXXB not checked"}
    days = [d0, day(tmp_path, "2019-03-27", {"VXXB": params(2.0)}, ticker_map={"VXXB": "VXX"}),
            day(tmp_path, "2019-07-30", {"VXX": params(5.0)})]
    assert W.train_params("2019-07-30", "VXX", days)["primary"]["params"]["tau"] == 2.0
    skipped = W.train_params("2019-03-27", "VXX", days)["skipped"]
    assert skipped == ("no saved calibration on any earlier day (previous day 2019-01-30: excluded: "
                       "VXXB not checked (the run: skipped: export checks failed))")
    assert W.train_params("2019-08-30", "VXX", days)["expanding"]["dates"] == ["2019-03-27", "2019-07-30"]
