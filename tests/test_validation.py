import math

import pandas as pd
import pytest

from mm_engine import synth
from mm_engine.validation import (
    calibrate_sigma,
    sigma_mismatch_warning,
    stage2_acceptance,
    stage3_acceptance,
)


@pytest.mark.parametrize("data_sigma", [0.006, 0.01, 0.019])
def test_no_sigma_warning_within_a_factor_of_two(data_sigma):
    assert sigma_mismatch_warning(0.01, data_sigma) is None


@pytest.mark.parametrize("data_sigma", [0.004, 0.03, 0.0001])
def test_sigma_warning_names_the_data_estimate(data_sigma):
    warning = sigma_mismatch_warning(0.01, data_sigma)
    assert warning is not None and f"{data_sigma:.4g}" in warning


@pytest.mark.parametrize("quoter_sigma, data_sigma, ratio_text", [(0.01, 0.2, "0.05x"), (0.2, 0.01, "20x")])
def test_sigma_warning_ratio_is_quoter_over_data(quoter_sigma, data_sigma, ratio_text):
    # The text reads "quoter.sigma=... is Nx the data's": N must be quoter / data.
    assert f" is {ratio_text} the data's" in sigma_mismatch_warning(quoter_sigma, data_sigma)


def test_calibrate_sigma_is_rms_of_one_step_mid_changes():
    df = pd.DataFrame({"mid": [100.00, 100.01, 100.00, 100.02]})
    assert calibrate_sigma(df) == pytest.approx(math.sqrt((1e-4 + 1e-4 + 4e-4) / 3))


@pytest.mark.parametrize("sigma", [0.005, 0.01, 0.05])
def test_calibrate_sigma_recovers_known_synthetic_sigma(sigma):
    # A fine tick makes rounding noise negligible, so the latent sigma is recoverable.
    df = synth.generate(n=20000, seed=4, sigma=sigma, info_strength=0.0, mo_rate=1.0, tick_size=1e-5)
    assert calibrate_sigma(df) == pytest.approx(sigma, rel=0.03)


def test_calibrate_sigma_needs_two_rows():
    with pytest.raises(ValueError):
        calibrate_sigma(pd.DataFrame({"mid": [100.0]}))


def test_sigma_warning_names_what_it_compares_against():
    warning = sigma_mismatch_warning(0.01, 0.066, "mid vol at the 60-s horizon")
    assert "the data's mid vol at the 60-s horizon 0.066" in warning


# --- Stage 2 acceptance verdicts --------------------------------------------------

ACCEPT = dict(fill_rate_band=[0.05, 0.20], max_abs_clock_mean_inventory=0.1,
              max_share_at_cap=0.05, max_half_life=1800, max_holding_tau_ratio=2.0)


def curve_row(horizon, realized):
    return {"horizon": horizon, "market": {"realized_half_spread": realized}}


def run_acceptance(curve=None, tau=60.0, **overrides):
    parts = dict(
        attr={"residual": 1e-11, "total_pnl_net": 10.0},
        risk={"fill_rate": 0.007},
        inventory={"clock_mean": 5.0, "share_steps_at_cap": 0.0, "half_life": 20.0,
                   "ar1_phi": 0.1, "interval": 60.0},
        holding={"mean_holding_time": 45.0, "median_holding_time": 30.0},
        ours={"realized_half_spread": 0.004, "effective_half_spread": 0.005, "n_fills": 100,
              "adverse_selection": 0.001, "adverse_selection_se": 0.002},
        market={"effective_half_spread": 0.005, "realized_half_spread": 0.002,
                "adverse_selection": 0.003, "adverse_selection_se": 0.0005, "horizon": 60.0},
    )
    for key, value in overrides.items():
        parts[key] = {**parts[key], **value}
    if curve is None:
        curve = [curve_row(1, 0.004), curve_row(60, 0.002), curve_row(300, 0.001)]
    out = stage2_acceptance(**parts, market_curve=curve, tau=tau, acceptance=ACCEPT,
                            max_inventory=1000)
    return {v["check"]: v for v in out}


def verdicts(**overrides):
    return {check: v["status"] for check, v in run_acceptance(**overrides).items()}


def test_acceptance_passes_a_healthy_run_and_only_informs_on_ungated_checks():
    status = verdicts()
    assert set(status.values()) <= {"PASS", "INFO"}
    assert status["fill rate per step"] == "INFO"          # step-size dependent: reported
    assert status["our effective vs realized"] == "INFO"    # flow-blind: Stage 3 gate
    assert status["market realized half-spread"] == "INFO"  # level is a diagnostic
    assert status["holding time vs tau"] == "INFO"
    assert status["net PnL"] == "INFO"


@pytest.mark.parametrize("override, check", [
    ({"attr": {"residual": 1e-3}}, "pnl reconciles"),
    ({"inventory": {"clock_mean": 200.0}}, "inventory around zero"),
    ({"inventory": {"share_steps_at_cap": 0.2}}, "cap not pinned"),
    ({"inventory": {"half_life": float("inf")}}, "inventory mean-reverts"),
    ({"market": {"realized_half_spread": 0.006}}, "market effective >= realized"),
])
def test_each_gated_check_fails_on_its_own(override, check):
    status = verdicts(**override)
    assert status[check] == "FAIL"
    assert sum(s == "FAIL" for s in status.values()) == 1


@pytest.mark.parametrize("realized", [0.005, 0.0, -0.001, -0.05])
def test_market_realized_level_is_reported_not_gated(realized):
    # Effective >= realized is the decomposition's sign; a negative realized
    # half-spread at 60 s is a fact about the market, not a failure.
    status = verdicts(market={"realized_half_spread": realized})
    assert status["market effective >= realized"] == "PASS"
    assert status["market realized half-spread"] == "INFO"
    assert "FAIL" not in status.values()


def test_market_realized_line_reports_the_zero_crossing():
    curve = [curve_row(1, 0.004), curve_row(15, 0.002), curve_row(60, -0.001)]
    detail = run_acceptance(curve=curve)["market realized half-spread"]["detail"]
    assert "reaches zero at ~45" in detail          # 15 + 45 * 0.002 / 0.003
    assert "positive again" not in detail
    detail = run_acceptance()["market realized half-spread"]["detail"]
    assert "stays positive out to 300" in detail
    # Main-venue AAPL's shape: negative from the first markout, reverting by 300.
    curve = [curve_row(1, -0.004), curve_row(60, -0.0002), curve_row(300, 0.0046)]
    detail = run_acceptance(curve=curve)["market realized half-spread"]["detail"]
    assert "already <= 0 at the first markout (1); positive again by 300" in detail
    assert "no markout curve" in run_acceptance(curve=[])["market realized half-spread"]["detail"]


@pytest.mark.parametrize("realized", [0.004, 0.0, -0.003])
def test_our_realized_half_spread_is_no_longer_gated(realized):
    # Removed at Stage 3: queue fills are adversely selected for real.
    status = verdicts(ours={"realized_half_spread": realized})
    assert "our realized half-spread > 0" not in status
    assert status["our effective vs realized"] == "INFO"
    assert "FAIL" not in status.values()


@pytest.mark.parametrize("held, near", [(45.0, True), (31.0, True), (10.0, False), (200.0, False)])
def test_holding_time_vs_tau_is_informational_and_flags_a_mismatch(held, near):
    v = run_acceptance(holding={"mean_holding_time": held})["holding time vs tau"]
    assert v["status"] == "INFO"
    assert ("OUTSIDE" in v["detail"]) is not near
    assert ("re-estimate sigma at the holding time" in v["detail"]) is not near


def test_no_round_trips_is_reported_as_such():
    v = run_acceptance(holding={"mean_holding_time": math.nan,
                                "median_holding_time": math.nan})["holding time vs tau"]
    assert v["status"] == "INFO" and "no round trips" in v["detail"]


# --- Stage 3: the queue model against IntensityFill -----------------------------

STAGE3 = dict(stage3_min_z=2.0)


def split(adverse, se, realized=-0.001, n=500):
    return {"adverse_selection": adverse, "adverse_selection_se": se, "n_fills": n,
            "effective_half_spread": realized + adverse, "realized_half_spread": realized,
            "horizon": 60.0}


def run_stage3(queue=None, baseline=None, curve=None, anomalies=None):
    q = {"fill_rate": 0.01, "ours": split(0.004, 0.001),
         "holding": {"mean_holding_time": 30.0, "median_holding_time": 9.0},
         "priority_anomalies": anomalies}
    b = {"fill_rate": 0.05, "ours": split(0.0, 0.0005, realized=0.004),
         "holding": {"mean_holding_time": 3.0, "median_holding_time": 1.5}}
    q.update(queue or {})
    b.update(baseline or {})
    if curve is None:
        curve = [{"horizon": h, "ours": {"realized_half_spread": r}}
                 for h, r in ((1, -0.002), (60, -0.003), (300, 0.001))]
    return {v["check"]: v for v in stage3_acceptance(q, b, curve, STAGE3)}


def test_stage3_passes_when_the_queue_fills_less_and_more_adversely():
    v = run_stage3()
    assert v["fill rate below IntensityFill's"]["status"] == "PASS"
    assert v["adverse selection above IntensityFill's"]["status"] == "PASS"
    info = set(v) - {"fill rate below IntensityFill's", "adverse selection above IntensityFill's"}
    assert info == {"our adverse selection vs its s.e.", "our effective vs realized",
                    "our realized half-spread", "holding time"}
    assert all(v[c]["status"] == "INFO" for c in info)  # docs/03 item 7: report only


@pytest.mark.parametrize("queue, check", [
    ({"fill_rate": 0.05}, "fill rate below IntensityFill's"),          # equal is not lower
    ({"ours": split(0.002, 0.001)}, "adverse selection above IntensityFill's"),  # z = 1.79
    ({"ours": split(-0.004, 0.001)}, "adverse selection above IntensityFill's"),
])
def test_stage3_each_gate_fails_on_its_own(queue, check):
    v = run_stage3(queue=queue)
    assert v[check]["status"] == "FAIL"
    assert sum(x["status"] == "FAIL" for x in v.values()) == 1


def test_stage3_adverse_selection_is_measured_against_the_baselines():
    # Clearly adverse on its own (z = 4), but no more than IntensityFill's.
    v = run_stage3(baseline={"ours": split(0.004, 0.0005)})
    assert v["adverse selection above IntensityFill's"]["status"] == "FAIL"
    assert v["our adverse selection vs its s.e."]["status"] == "INFO"


def test_stage3_adverse_selection_gate_needs_more_than_the_margin():
    # difference 0.002 over combined s.e. 0.001 is z = 2.0: not > 2
    v = run_stage3(queue={"ours": split(0.002, 0.0006)}, baseline={"ours": split(0.0, 0.0008)})
    assert v["adverse selection above IntensityFill's"]["status"] == "FAIL"
    assert "z = 2" in v["adverse selection above IntensityFill's"]["detail"]


def test_stage3_never_gates_profitability_or_our_own_adverse_selection():
    # A losing queue run whose own adverse selection is within its s.e. still
    # passes, as long as it beats the baseline on both gates.
    v = run_stage3(queue={"ours": split(0.001, 0.0002, realized=-0.02)},
                   baseline={"ours": split(-0.002, 0.0002)})
    assert {x["status"] for x in v.values()} == {"PASS", "INFO"}


def test_stage3_without_fills_fails_instead_of_crashing():
    nan = math.nan
    v = run_stage3(queue={"fill_rate": 0.0, "ours": split(nan, nan, realized=nan, n=0)},
                   baseline={"fill_rate": 0.0})
    assert v["fill rate below IntensityFill's"]["status"] == "FAIL"
    assert v["adverse selection above IntensityFill's"]["status"] == "FAIL"


def test_stage3_reports_our_realized_curve_and_priority_anomalies_when_given():
    v = run_stage3()
    assert "already <= 0 at the first markout (1); positive again by 300" in         v["our realized half-spread"]["detail"]
    assert "queue priority anomalies" not in v
    v = run_stage3(anomalies=3, curve=[])
    assert v["queue priority anomalies"]["status"] == "INFO"
    assert v["queue priority anomalies"]["detail"].startswith("3 executions")
    assert "no markout curve" in v["our realized half-spread"]["detail"]


# --- Stage 6: the walk-forward plan ----------------------------------------------------

def test_walk_forward_plan_trains_only_on_earlier_days():
    from mm_engine.validation import walk_forward_plan

    dates = ["2019-08-30", "2019-01-30", "2019-03-27", "2019-03-27"]
    prev = walk_forward_plan(dates)
    assert prev == [{"test": "2019-03-27", "train": ["2019-01-30"]},
                    {"test": "2019-08-30", "train": ["2019-03-27"]}]
    grow = walk_forward_plan(dates, window="expanding")
    assert grow[-1] == {"test": "2019-08-30", "train": ["2019-01-30", "2019-03-27"]}
    for plan in (prev, grow):
        for p in plan:
            assert all(d < p["test"] for d in p["train"])
    with pytest.raises(ValueError):
        walk_forward_plan(dates, window="rolling")


def test_pool_params_takes_the_median_per_key_and_skips_missing_values():
    from mm_engine.validation import pool_params

    days = [{"sigma": 1.0, "tau": 5.0}, {"sigma": 3.0, "tau": float("nan")}, {"sigma": 2.0, "tau": 7.0}]
    assert pool_params(days, ("sigma", "tau")) == {"sigma": 2.0, "tau": 6.0}
    with pytest.raises(ValueError):
        pool_params([], ("sigma",))


def test_parameter_ratios_flag_moves_of_more_than_two_x():
    from mm_engine.validation import parameter_ratios

    rows = parameter_ratios({"2019-03-27": {"gamma": 0.03}, "2019-01-30": {"gamma": 0.01},
                             "2019-07-30": {"gamma": 0.045}}, ("gamma",))
    assert [(r["from"], r["to"]) for r in rows] == [("2019-01-30", "2019-03-27"), ("2019-03-27", "2019-07-30")]
    assert rows[0]["gamma"] == pytest.approx(3.0) and rows[0]["gamma_outside"]
    assert rows[1]["gamma"] == pytest.approx(1.5) and not rows[1]["gamma_outside"]
