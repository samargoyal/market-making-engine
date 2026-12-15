"""scripts/robustness/universe_report.py: the cross-day aggregation (Phase 3)."""
import importlib.util
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def U():
    sys.path.insert(0, str(ROOT / "scripts" / "robustness"))
    spec = importlib.util.spec_from_file_location("universe_report", ROOT / "scripts" / "robustness" / "universe_report.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def row(sym, x, holds=True, stress=False, tick="large-tick"):
    return {"symbol": sym, "stress": stress, "tick_type": tick, "realized_bps": x,
            "adverse_over_half_spread": x, "pnl_bps_of_notional": x, "conclusion_holds": holds,
            "join_touch_holds": True, "placebo_holds": [True, False], "time_of_day_holds": {"a": True},
            "adverse": 0.01, "realized_ci": [-0.02, -0.01], "pnl_ci": [-5.0, -1.0]}


def test_cluster_bootstrap_resamples_stocks_with_all_their_days(U):
    rows = [row("A", 1.0), row("A", 3.0), row("B", 10.0)]
    s = U.cluster_bootstrap(rows, "realized_bps")
    assert s["mean"] == pytest.approx(14.0 / 3)          # mean over stock-days
    assert s["n"] == 3 and s["n_stocks"] == 2
    # any resample is all-A (mean 2), all-B (10) or a mix: the interval stays inside [2, 10]
    assert 2.0 - 1e-12 <= s["ci"][0] <= s["ci"][1] <= 10.0 + 1e-12
    assert U.cluster_bootstrap(rows, "realized_bps") == s   # seeded


def test_cluster_bootstrap_skips_missing_values_and_needs_two_stocks(U):
    s = U.cluster_bootstrap([row("A", 1.0), row("A", math.nan)], "realized_bps")
    assert s["mean"] == 1.0 and s["n"] == 1 and all(math.isnan(v) for v in s["ci"])
    assert U.cluster_bootstrap([], "realized_bps")["n"] == 0


def test_group_stats_counts_and_groups_keep_the_stress_case_apart(U):
    rows = [row("A", -1.0), row("B", -2.0, holds=False, tick="small-tick"), row("Z", -9.0, stress=True)]
    s = U.group_stats(rows[:2])
    assert (s["holds"], s["evaluated"], s["stock_days"], s["stocks"]) == (1, 2, 2, 2)
    assert s["placebo_holds"] == [2, 4] and s["time_of_day_holds"] == [2, 2]
    names = dict(U.groups(rows))
    assert [r["symbol"] for r in names["all but the stress case"]] == ["A", "B"]
    assert [r["symbol"] for r in names["stress case (BYND)"]] == ["Z"]


def test_exclusion_reason_carries_the_evidence(U):
    rec = {"skip_details": ["executions away from the touch: 10"],
           "export_checks": {"displayed_below_one_dollar": 27977, "halt_messages": 8}}
    why = U.exclusion_reason("skipped: export checks failed", rec)
    assert why == ("skipped: export checks failed; executions away from the touch: 10; "
                   "27,977 displayed messages below $1 (sub-penny tick); 8 halt messages")
    assert U.exclusion_reason("skipped: x", None) == "skipped: x"


def test_an_exclusion_note_comes_first_and_keeps_the_run_reason(U):
    assert U.with_note("skipped: not in the file", None) == "skipped: not in the file"
    assert U.with_note("skipped: not in the file", "VXXB not checked") == \
        "excluded: VXXB not checked (the run: skipped: not in the file)"


def test_a_miss_is_inconclusive_unless_its_intervals_contradict(U):
    base = {"conclusion_holds": False, "n_fills": 400, "realized": 0.001,
            "realized_ci": [-0.01, 0.02], "adverse": 0.01, "adverse_ci": [-0.001, 0.03]}
    assert U.verdict(base, 3000) == "inconclusive (low fill count, CI includes 0)"
    assert U.verdict(base, 100) == "inconclusive (CI includes 0)"
    sig = {**base, "realized_ci": [0.0005, 0.002]}
    assert U.verdict(sig, 3000).startswith("contradicted (realized > 0 (significant)")
    assert U.verdict({**base, "adverse_ci": [-0.03, -0.001]}, 3000).startswith("contradicted")
    assert U.verdict({**base, "conclusion_holds": True}, 3000) == "holds"


def ablation(d_real, ci_adv, on_dd=1.0, on_holds=True):
    """A toxicity results row (both variants the same): ON - OFF realized
    ``d_real`` ($), the paired adverse-selection interval ``ci_adv``."""
    off = {"adverse_over_half_spread": 1.5, "pnl_bps_of_notional": -2.0, "conclusion_holds": True,
           "max_drawdown": 2.0, "n_fills": 100}
    on = {"adverse_over_half_spread": 1.2, "pnl_bps_of_notional": -1.0, "conclusion_holds": on_holds,
          "max_drawdown": on_dd, "n_fills": 60}
    v = {"eval": on, "widened_share_time": 0.1,
         "diff": {"realized": d_real, "realized_ci": [d_real - 0.01, d_real + 0.01],
                  "adverse": -0.001, "adverse_ci": ci_adv, "pnl_net": 5.0, "pnl_net_ci": [1.0, 9.0]}}
    return {"off": off, "warmup_seconds": 120.0, "variants": {"primary": v, "one_sided": v}}


def test_toxicity_fields_normalize_and_read_the_paired_intervals(U):
    f = U.toxicity_fields(ablation(0.002, [-0.002, -0.0005]), open_mid=50.0)
    for name in ("primary", "one_sided"):
        assert f[f"tox_{name}_d_realized_bps"] == pytest.approx(0.4)          # 1e4 * 0.002 / 50
        assert f[f"tox_{name}_d_adverse_over_half_spread"] == pytest.approx(-0.3)
        assert f[f"tox_{name}_d_pnl_bps_of_notional"] == pytest.approx(1.0)
        assert f[f"tox_{name}"]["sig"] == {"adverse": "lower", "realized": "n.s.", "pnl_net": "higher"}
        assert f[f"tox_{name}"]["drawdown_lower"] and f[f"tox_{name}"]["fills"] == [100, 60]
    none = U.toxicity_fields(None, 50.0)
    assert not none["has_toxicity"] and math.isnan(none["tox_primary_d_realized_bps"])
    # a day from before the random-timing control has no control fields
    assert f["tox_random"] is None and math.isnan(f["tox_timed_vs_random_d_realized_bps"])


def test_timed_vs_random_is_measured_against_the_random_run(U):
    t = ablation(0.002, [-0.002, -0.0005])
    rnd = {**t["off"], "adverse_over_half_spread": 1.3, "pnl_bps_of_notional": -1.5,
           "max_drawdown": 0.5, "n_fills": 70, "conclusion_holds": False}
    t["variants"]["random"] = {**t["variants"]["primary"], "eval": rnd}
    t["variants"]["timed_vs_random"] = {**t["variants"]["primary"], "base_eval": rnd}
    f = U.toxicity_fields(t, open_mid=50.0)
    assert f["tox_random_d_adverse_over_half_spread"] == pytest.approx(1.3 - 1.5)   # vs OFF
    assert f["tox_timed_vs_random_d_adverse_over_half_spread"] == pytest.approx(1.2 - 1.3)
    assert f["tox_timed_vs_random_d_pnl_bps_of_notional"] == pytest.approx(-1.0 + 1.5)
    tv = f["tox_timed_vs_random"]
    assert tv["fills"] == [70, 60] and not tv["drawdown_lower"] and tv["off_holds"] is False


def test_toxicity_stats_count_only_stock_days_with_the_ablation(U):
    rows = []
    for sym, t in (("A", ablation(0.002, [-0.002, -0.0005])), ("B", ablation(0.0, [-0.001, 0.001], 3.0, False)),
                   ("C", None)):
        r = row(sym, -1.0)
        r.update(U.toxicity_fields(t, 50.0))
        rows.append(r)
    s = U.toxicity_stats(rows, "primary")
    assert (s["stock_days"], s["stocks"]) == (2, 2)
    assert s["adverse"] == {"lower": 1, "higher": 0, "n.s.": 1, "n/a": 0}
    assert s["on_holds"] == [1, 2] and s["off_holds"] == [2, 2] and s["drawdown_lower"] == 1
    assert s["d_realized_bps"]["n"] == 2
    assert s["warmup_reached"] == [2, 2] and s["warmup_median_seconds"] == 120.0
    lines, stats = U.toxicity_lines(rows)
    assert lines[0].startswith("### Stage 4") and set(stats["all but the stress case"]) == {"primary", "one_sided"}
    assert U.toxicity_lines(rows[2:]) == ([], {})


def mp_record(d_real=0.002, ci_adv=(-0.002, -0.0005)):
    """A Stage 5 microprice results row: every comparison the same."""
    ev = {"max_drawdown": 1.0, "conclusion_holds": True, "n_fills": 50,
          "presence": {"bid": {"at_touch": 0.6, "inside": 0.0, "behind": 0.3, "not_quoted": 0.1},
                       "ask": {"at_touch": 0.5, "inside": 0.1, "behind": 0.3, "not_quoted": 0.1}}}
    d = {"realized": d_real, "realized_ci": [d_real - 0.01, d_real + 0.01], "adverse": -0.001,
         "adverse_ci": list(ci_adv), "pnl_net": 5.0, "pnl_net_ci": [1.0, 9.0],
         "adverse_over_half_spread": -0.3, "pnl_bps_of_notional": 1.0, "fills_base_run": [100, 60]}
    off = {**ev, "max_drawdown": 2.0, "n_fills": 100}
    keys = ("signal_vs_off", "placebo_vs_off", "signal_vs_placebo", "threshold_vs_off",
            "signal_toxicity_vs_toxicity", "signal_toxicity_vs_off")
    return {"off": off, "runs": {k: ev for k in ("signal", "placebo", "threshold", "toxicity", "signal_toxicity")},
            "comparisons": {k: d for k in keys}}


def test_microprice_fields_and_lines(U):
    f = U.microprice_fields(mp_record(), open_mid=50.0)
    assert f["has_microprice"]
    assert f["mp_signal_vs_placebo_d_realized_bps"] == pytest.approx(0.4)
    assert f["mp_signal_vs_placebo"]["sig"] == {"adverse": "lower", "realized": "n.s.", "pnl_net": "higher"}
    assert f["mp_signal_vs_placebo"]["fills"] == [100, 60]
    assert f["mp_signal_vs_off"]["drawdown_lower"] and not f["mp_signal_vs_placebo"]["drawdown_lower"]
    assert f["mp_presence_signal_ask_inside"] == 0.1
    none = U.microprice_fields(None, 50.0)
    assert not none["has_microprice"] and none["mp_signal_vs_off"] is None
    rows = []
    for sym in ("A", "B"):
        r = row(sym, -1.0)
        r.update(U.microprice_fields(mp_record(), 50.0))
        rows.append(r)
    lines, stats = U.microprice_lines(rows)
    assert lines[0] == "### Stage 5: the microprice skew"
    s = stats["all but the stress case"]["signal_vs_placebo"]
    assert s["fills"] == [200, 120] and s["adverse"]["lower"] == 2
    assert any("Quoting presence" in x for x in lines)
    assert U.microprice_lines([row("C", -1.0) | U.microprice_fields(None, 50.0)]) == ([], {})


def test_signal_power_fields_and_lines(U):
    h = {"slope": 0.8, "corr": 0.1, "hit": 0.6}
    p = {"horizons": [{"horizon": 1.0, "signal": h, "placebo": {"slope": 0.0, "corr": 0.0, "hit": 0.5}}],
         "event": {"signal": {"hit": 0.7}, "placebo": {"hit": 0.5}}, "autocorr_at_lag": 0.01}
    f = U.signal_power_fields(p)
    assert f["sp_1_signal_slope"] == 0.8 and f["sp_1_placebo_hit"] == 0.5 and f["sp_event_signal_hit"] == 0.7
    rows = []
    for sym in ("A", "B"):
        r = row(sym, -1.0)
        r.update(f)
        rows.append(r)
    lines, stats = U.signal_power_lines(rows)
    assert lines[0].startswith("### Stage 5, step 1")
    assert stats["all but the stress case"]["1"]["signal_slope"]["mean"] == pytest.approx(0.8)


def qp_record(back_off=2.0, back_sig=4.0, share_off=0.2, share_sig=0.5, seed=0):
    """A queue-position results row: front adverse 1 bps; back as given."""
    def run(back, share):
        def bucket(n, share_n, adv):
            return {"n": n, "volume": 100.0 * n, "share_n": share_n, "share_volume": share_n,
                    "effective_bps": 2.0, "realized_bps": 2.0 - adv, "adverse_bps": adv,
                    "adverse_ci": [adv - 0.5, adv + 0.5]}
        at = {"front": bucket(60, 1 - share - 0.1, 1.0), "middle": bucket(10, 0.1, 2.0),
              "back": bucket(30, share, back),
              "back_minus_front": {"d": back - 1.0, "ci": [back - 1.5, back - 0.5]}}
        pl = {"front": bucket(10, 0.1, 1.0), "middle": bucket(0, 0.0, math.nan), "back": bucket(90, 0.9, 2.0),
              "back_minus_front": {"d": 1.0, "ci": [0.2, 1.8]}}
        return {"n_fills": 100, "n_fills_markout": 100, "pnl_net": -5.0, "adverse": 0.01,
                "adverse_bps": 1.5, "clipped": 0, "unknown_level": 0, "priority_anomalies": 0,
                "matches_saved": True, "at_fill": at, "at_placement": pl,
                "imbalance": {f"{b}_{lean}": {"n": 5, "adverse_bps": 1.0}
                              for b in ("front", "middle", "back") for lean in ("against", "not_against")}}
    return {"runs": {"off": run(back_off, share_off), "signal": run(back_sig, share_sig)},
            "mix_only_bps": 1.8, "back_share_diff": share_sig - share_off + 0.01 * seed}


def test_queue_position_fields_lines_and_the_pre_declared_reading(U):
    f = U.queue_position_fields(qp_record())
    assert f["has_queue_position"] and f["qp_signal_at_fill_bmf"] == 3.0
    assert f["qp_signal_at_fill_bmf_sig"] == "higher" and f["qp_off_at_fill_back_n"] == 30
    assert not U.queue_position_fields(None)["has_queue_position"]

    def rows(**kw):
        out = []
        for i, sym in enumerate(("A", "B", "C")):
            r = row(sym, -1.0)
            r.update(U.queue_position_fields(qp_record(seed=i, **kw)))
            out.append(r)
        return out

    lines, stats = U.queue_position_lines(rows())
    assert lines[0] == "### Stage 5 diagnostic: the queue position of our fills"
    assert stats["reading"] == {"a_back_worse": True, "b_more_back_fills": True, "verdict": "supported"}
    assert stats["large-tick"]["signal_at_fill_back"]["fills"] == 90
    assert any("The explanation is **supported**" in x for x in lines)
    # back no worse than front in the signal runs, and no shift: not supported
    _, stats = U.queue_position_lines(rows(back_sig=1.0, share_sig=0.2))
    assert stats["reading"]["verdict"] == "not supported"
    _, stats = U.queue_position_lines(rows(share_sig=0.2))  # (a) only
    assert stats["reading"]["verdict"] == "partly supported"
    assert U.queue_position_lines([row("C", -1.0) | U.queue_position_fields(None)]) == ([], {})


def wf_record(d_aoh=0.0, ci_adv=(-0.001, 0.001), source="previous day", skipped=None):
    """A Stage 6 walk-forward results row: in-sample vs out-of-sample."""
    if skipped:
        return {"skipped": skipped, "previous_date": "2019-03-27"}
    ev = {"realized": -0.002, "adverse_over_half_spread": 1.8, "pnl_bps_of_notional": -1.5, "n_fills": 100,
          "conclusion_holds": True}
    out_ev = {**ev, "adverse_over_half_spread": 1.8 + d_aoh, "n_fills": 90}
    d = {"realized": 0.0, "realized_ci": [-0.001, 0.001], "adverse": 0.0, "adverse_ci": list(ci_adv),
         "pnl_net": 1.0, "pnl_net_ci": [-2.0, 4.0], "adverse_over_half_spread": d_aoh,
         "pnl_bps_of_notional": 0.1, "fills_base_run": [100, 90]}
    p = {"sigma": 0.01, "tau": 6.0, "gamma": 0.02, "kappa": 200.0, "target_half_spread": 0.005}
    run = {"source": source, "dates": ["2019-03-27"] if source == "previous day" else ["2019-01-30"],
           "params": p, "eval": out_ev, "diff": d}
    if source != "previous day":
        run["previous_missing"] = "skipped: export checks failed"
    return {"fixed_name": "X", "tick": 0.01, "previous_date": "2019-03-27",
            "in_sample_params": {**p, "gamma": 0.05}, "in_sample_matches_record": True,
            "in_sample": ev, "primary": run, "expanding": {**run, "reused": "primary"}}


def test_walk_forward_fields_lines_and_the_pre_declared_reading(U):
    f = U.walk_forward_fields(wf_record(), open_mid=50.0)
    assert f["has_walk_forward"] and f["wf_source"] == "previous day"
    assert f["wf_ratio_gamma"] == pytest.approx(2.5) and f["wf_ratio_h"] == pytest.approx(1.0)
    assert f["wf_primary_sig"]["adverse"] == "n.s."
    skipped = U.walk_forward_fields(wf_record(skipped="no saved calibration on any earlier day"), 50.0)
    assert skipped["wf_skipped"] and "wf_source" not in skipped

    def rows(rec_of):
        out = []
        for i, sym in enumerate(("A", "B", "C")):
            r = row(sym, -1.0) | {"date": "2019-07-30", "open_mid": 50.0}
            r.update(U.walk_forward_fields(rec_of(i), 50.0))
            out.append(r)
            out.append(row(sym, -2.0) | {"date": "2019-03-27", "has_walk_forward": False})  # the train day
        return out

    lines, stats = U.walk_forward_lines(rows(lambda i: wf_record()))
    assert lines[0] == "### Stage 6: walk-forward"
    assert stats["reading"] == {"changes": False, "moved": []}
    assert any("does not depend" in x for x in lines)
    s = stats["all but the stress case"]
    assert s["ratio_gamma"]["outside"] == 3 and s["ratio_sigma"]["outside"] == 0
    assert s["gap_realized_bps"]["mean"] == pytest.approx(-2.0 - (-0.4))  # train row − out-of-sample
    _, stats = U.walk_forward_lines(rows(lambda i: wf_record(d_aoh=0.2 + 0.01 * i)))
    assert stats["reading"]["moved"] == [("adverse_over_half_spread", "higher")]
    lines, _ = U.walk_forward_lines(rows(lambda i: wf_record(source="fallback") if i == 0 else
                                         wf_record(skipped="no saved calibration on any earlier day")
                                         if i == 1 else wf_record()))
    listed = lines[lines.index("**Listed stock-days** (no saved calibration on the previous sample day)"):]
    assert any("| A | median of 2019-01-30 |" in x for x in listed)
    assert any("| B | skipped |" in x for x in listed)


def uw_record(d_y1=-0.5, flip=False, fitted=True):
    models = {k: {"cost": 10.0, "pnl_net": -100.0, "d_net_bps": d_y1 * f, "sign_flip": flip and k == "sqrt_Y1"}
              for k, f in (("sqrt_Y0.5", 0.5), ("sqrt_Y1", 1.0), ("sqrt_Y2", 2.0), ("propagator", 0.1))}
    if not fitted:
        models["propagator"] = {"cost": None, "pnl_net": None, "d_net_bps": None, "sign_flip": None}
    return {"q_share_of_volume": 1e-4, "q_notional": 20000.0, "linear": 2.0, "propagator_fitted": fitted,
            "linear_matches_record": True, "models": models}


def test_unwind_fields_lines_and_the_pre_declared_reading(U):
    f = U.unwind_fields(uw_record())
    assert f["has_unwind"] and f["uw_sqrt_Y1_d_bps"] == -0.5 and f["uw_propagator_d_bps"] == pytest.approx(-0.05)
    assert not U.unwind_fields(None)["has_unwind"]

    def rows(rec_of):
        out = []
        for i, sym in enumerate(("A", "B", "C", "D")):
            r = row(sym, -1.0)
            r.update(U.unwind_fields(rec_of(i)))
            out.append(r)
        return out

    lines, stats = U.unwind_lines(rows(lambda i: uw_record(d_y1=-0.5 - 0.01 * i, flip=i == 0, fitted=i != 3)))
    assert lines[0] == "### Stage 7: the unwind cost"
    s = stats["all but the stress case"]
    assert s["d_bps"]["sqrt_Y1"]["mean"] == pytest.approx(-0.515)
    assert s["flips"]["sqrt_Y1"] == 1 and s["d_bps"]["propagator"]["n"] == 3
    assert stats["reading"][0].startswith("square-root law, Y = 1 (primary): matters (lowers")
    _, stats = U.unwind_lines(rows(lambda i: uw_record(d_y1=(-1) ** i * 0.5)))
    assert "does not matter" in stats["reading"][0]


def test_paper_fields_read_what_the_paper_assumes_away(U):
    rec = {"backtest": {"queue": {"ours": {"n_fills": 4, "volume": 100.0},
                                  "activity": {"fills_per_market_hit_step": 0.2}},
                        "intensity": {"activity": {"fills_per_market_hit_step": 0.8}},
                        "sizing": {"quote_size": 50}},
           "volatility_signature": [{"interval": 1800.0, "sigma": 0.01, "n_intervals": 12},
                                    {"interval": 1.0, "sigma": 0.012, "n_intervals": 23399},
                                    {"interval": 60.0, "sigma": math.nan, "n_intervals": 389}],
           "facts": {"spread": {"share_1_tick": 0.75}}}
    f = U.paper_fields(rec)
    assert f["as1_fill_share_of_quote"] == pytest.approx(100.0 / 4 / 50)   # mean fill 25 of a 50-share quote
    assert f["as1_sigma_short_over_long"] == pytest.approx(1.2)            # sorted by interval; NaN skipped
    assert f["as1_sigma_long_n"] == 12 and f["as1_sigma_intervals"] == [1.0, 1800.0]
    assert (f["as1_fills_per_hit_queue"], f["as1_fills_per_hit_intensity"], f["as1_share_1_tick"]) == (0.2, 0.8, 0.75)
    empty = U.paper_fields({})
    assert all(math.isnan(empty[k]) for k in ("as1_fill_share_of_quote", "as1_sigma_short_over_long"))


def test_paper_lines_put_each_assumption_beside_its_measure(U):
    rows = []
    for i, (sym, tick) in enumerate((("A", "large-tick"), ("B", "large-tick"), ("C", "small-tick"))):
        r = row(sym, -1.0 - i, tick=tick)
        r.update(U.paper_fields({}), intensity={"adverse_over_half_spread": 0.0}, wf_ratio_sigma=1.0 + i,
                 as1_fills_per_hit_queue=0.1, as1_fills_per_hit_intensity=0.5, as1_fill_share_of_quote=0.3,
                 as1_quote_shares=100.0 * (i + 1), as1_share_1_tick=0.9 if tick == "large-tick" else 0.1)
        rows.append(r)
    lines, stats = U.paper_lines(rows)
    assert lines[0] == "### AS-1: the paper's assumptions on real data"
    main = stats["all but the stress case"]
    assert main["queue model ÷ IntensityFill"] == pytest.approx(0.2)
    assert main["large-tick stock-days (median spread one tick: the quote sits at the touch)"] == 2
    assert main["quote size, shares ($20,000 at the open)"] == pytest.approx(200.0)
    assert stats["large-tick"]["share of time the spread is one tick"] == pytest.approx(0.9)
    assert U.paper_lines([]) == ([], {})


def qpr_record(aseff_sticky, aseff_placebo, pnl_sticky, pnl_off):
    run = lambda aseff, pnl, kept: {"n_fills": 100, "realized_bps": -1.0, "adverse_over_half_spread": aseff,
                                    "pnl_bps_of_notional": pnl, "kept_share": kept, "time_at_touch": 0.5,
                                    "half_life": 30.0, "share_steps_at_cap": 0.01}
    return {"off": run(1.8, pnl_off, None), "sticky": run(aseff_sticky, pnl_sticky, 0.2),
            "placebo": run(aseff_placebo, pnl_sticky, 0.2)}


def test_queue_priority_fields_and_the_pre_declared_outcomes(U):
    f = U.queue_priority_fields(qpr_record(1.7, 1.9, -1.0, -1.5))
    assert f["has_qprio"] and f["qpr_d_aseff"] == pytest.approx(-0.2) and f["qpr_d_pnl"] == pytest.approx(0.5)
    assert math.isnan(f["qpr_off_kept_share"])
    assert not U.queue_priority_fields(None)["has_qprio"]
    assert U.queue_priority_outcome(True, True) == "PASSES"
    assert U.queue_priority_outcome(True, False) == "priority helps, but the strategy does not"
    assert U.queue_priority_outcome(False, True) == "the strategy gains, but not from priority"
    assert U.queue_priority_outcome(False, False) == "no evidence"

    def rows(rec_of):
        out = []
        for i, sym in enumerate(("A", "B", "C", "D")):
            r = {**row(sym, -1.0), "date": "2025-12-08"}
            r.update(U.queue_priority_fields(rec_of(i)))
            out.append(r)
        return out

    lines, stats = U.queue_priority_lines(rows(lambda i: qpr_record(1.7 - 0.01 * i, 1.9, -1.0 + 0.1 * i, -1.5)))
    assert lines[0] == "### Queue-priority-aware quoting (preliminary (1 day))"
    assert stats["pass_a"] and stats["pass_b"] and stats["outcome"] == "PASSES"
    _, stats = U.queue_priority_lines(rows(lambda i: qpr_record(1.9 + (-1) ** i * 0.1, 1.9, -1.0, -1.5)))
    assert stats["outcome"] == "the strategy gains, but not from priority"
    assert U.queue_priority_lines([row("A", 1.0)]) == ([], {})
