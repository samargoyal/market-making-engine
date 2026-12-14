"""The Phase 2 robustness harness (scripts/robustness/): its pieces by hand,
and every test end to end on a fixture day (no real data)."""
import importlib.util
import json
import math
import sys
from pathlib import Path

import numpy as np
import pytest

from mm_engine import simulator, synth
from mm_engine.adverse_selection import block_bootstrap_se, spread_decomposition
from mm_engine.avellaneda_stoikov import ASQuoter
from mm_engine.fill_model import IntensityFill

REPO_ROOT = Path(__file__).resolve().parents[1]
ROBUSTNESS = REPO_ROOT / "scripts" / "robustness"


def load(name: str):
    sys.path.insert(0, str(ROBUSTNESS))
    spec = importlib.util.spec_from_file_location(name, ROBUSTNESS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def C():
    return load("common")


SIM = dict(quote_size=1.0, max_inventory=20, use_signal=False, use_toxicity=False)


def synthetic_run(seed=0):
    df = synth.generate(n=6000, seed=seed, sigma=0.001, info_strength=0.3, mo_rate=2.0)
    quoter = ASQuoter(gamma=0.1, kappa=250.0, sigma=0.01, horizon=9.0)
    return simulator.run(df, quoter, IntensityFill(A=2.8, kappa=250.0, rng=1), {**SIM, "tick_size": 0.01})


# --- pieces --------------------------------------------------------------------

def test_block_bootstrap_matches_the_engines_standard_error(C):
    rng = np.random.default_rng(3)
    t = np.sort(rng.uniform(0, 5000, 3000))
    x, w = rng.normal(size=3000), rng.integers(1, 5, 3000).astype(float)
    reps = C.block_bootstrap(t, w * x, w, 300.0, 2000, 0)
    assert np.array_equal(reps, C.block_bootstrap(t, w * x, w, 300.0, 2000, 0))
    assert np.std(reps, ddof=1) == pytest.approx(block_bootstrap_se(t, x, w, 300.0), rel=1e-12)
    total = C.block_bootstrap(t, x, None, 300.0, 500, 0)  # sums: centred on the total
    assert np.mean(total) == pytest.approx(x.sum(), abs=4 * np.std(total))
    assert np.isnan(C.block_bootstrap(t[:3], x[:3], None, 1e6, 10, 0)).all()  # one block


def test_fill_markouts_agree_with_the_engines_split(C):
    res = synthetic_run()
    m = C.fill_markouts(res, 5.0)
    eng = spread_decomposition(res, 5.0)
    w = m["volume"]
    assert len(w) == eng["n_fills"]
    assert w @ (m["effective"] - m["realized"]) / w.sum() == pytest.approx(eng["adverse_selection"], abs=1e-12)
    assert w @ m["realized"] / w.sum() == pytest.approx(eng["realized_half_spread"], abs=1e-12)


def test_join_touch_and_placebo_quoters(C):
    book = {"mid": 100.005, "best_bid": 100.0, "best_ask": 100.01, "bid_sz": 5.0, "ask_sz": 5.0}
    assert C.JoinTouchQuoter().quotes_for_book(book, 7.0, 3.0) == (100.0, 100.01)
    a, b = C.RandomSideQuoter(10.0, seed=5), C.RandomSideQuoter(10.0, seed=5)
    seen = [-math.inf] + list(np.arange(0.0, 200.0, 0.7))
    qa = [a.quotes_for_book(book, 0.0, s) for s in seen]
    assert qa == [b.quotes_for_book(book, 0.0, s) for s in seen]  # seeded
    assert all(math.isnan(bid) != math.isnan(ask) for bid, ask in qa)  # exactly one side
    sides = [math.isnan(bid) for bid, _ in qa[1:]]
    blocks = [math.floor(s / 10.0) for s in seen[1:]]
    for i in range(1, len(sides)):  # the side changes only when a new block starts
        if blocks[i] == blocks[i - 1]:
            assert sides[i] == sides[i - 1]
    assert 0.2 < np.mean(sides) < 0.8
    with pytest.raises(ValueError):
        C.RandomSideQuoter(0.0, 1)


def test_window_quoter_pulls_both_sides_outside_its_window(C):
    inner = ASQuoter(gamma=0.1, kappa=250.0, sigma=0.01, horizon=9.0)
    w = C.WindowQuoter(inner, 10.0, 20.0)
    book = {"mid": 100.0, "best_bid": 99.99, "best_ask": 100.01, "bid_sz": 1.0, "ask_sz": 1.0}
    assert all(math.isnan(v) for v in w.quotes_for_book(book, 0.0, 9.99))
    assert all(math.isnan(v) for v in w.quotes_for_book(book, 0.0, 20.0))
    assert w.quotes_for_book(book, 2.0, 10.0) == inner.quotes(100.0, 2.0, 0.0)
    with pytest.raises(ValueError):
        C.WindowQuoter(ASQuoter(gamma=0.1, kappa=250.0, sigma=0.01, mode="finite"), 0, 1)


def test_conclusion_rule(C):
    assert C.conclusion_holds(-0.001, [0.002, 0.004]) is True
    assert C.conclusion_holds(0.0, [0.002, 0.004]) is True
    assert C.conclusion_holds(0.0001, [0.002, 0.004]) is False   # realized above 0
    assert C.conclusion_holds(-0.001, [-0.0001, 0.004]) is False  # not significant
    assert C.conclusion_holds(math.nan, [math.nan, math.nan]) is None


# --- end to end on a fixture day -----------------------------------------------------

@pytest.fixture(scope="module")
def fixture_universe(tmp_path_factory):
    """A fixture stock run through the universe worker, and a robustness config."""
    from test_run_universe import load_script, universe_config, write_symbol

    ru = load_script()
    tmp = tmp_path_factory.mktemp("robust")
    lobster_dir = tmp / "lobster"
    write_symbol(lobster_dir, "TEST")
    cfg, _ = universe_config(tmp, lobster_dir, ["TEST"])
    (tmp / "out").mkdir()
    rec = ru.worker("TEST", cfg, tmp / "out")
    assert rec["status"] == "ok", rec.get("skip_reason")
    (tmp / "out" / "TEST.json").write_text(json.dumps(ru._jsonable(rec)))
    span = (rec["day"]["span_seconds"], rec["day"]["open_mid"])
    t0 = 34200.0
    third = span[0] / 3
    cfg["robustness"].update(
        out_dir=str(tmp / "robustness"), bootstrap_reps=200, block_seconds=60, se_blocks=[30, 60],
        sensitivity_factors=[0.5, 2.0], placebo_seeds=[0], trim_seconds=third / 2,
        windows={"first": [t0, t0 + third], "rest": [t0 + third, 57600]},
        toxicity_sensitivity={"triggers": [0.9, 0.8], "scales": [1.0]},
        signal_sensitivity=[0.0, 1.0],
    )
    # a short fixture day: a placebo lag inside it
    cfg["robustness"]["signal"] = {**cfg["robustness"]["signal"], "placebo_lag": third / 2}
    cfg["sim"]["toxicity_min_values"] = 20  # a short fixture day: let the trigger fire
    # day 2 = the same day under its own universe output: a self-check of the frozen path
    cfg2_path = tmp / "day2.yaml"
    import yaml

    cfg2 = json.loads(json.dumps(cfg))
    cfg2["universe"]["out_dir"] = str(tmp / "out")
    cfg2_path.write_text(yaml.safe_dump(cfg2))
    cfg["robustness"]["oos_config"] = str(cfg2_path)
    # Stage 6: an "earlier" day that is this same day's universe output, so the
    # walk-forward's out-of-sample run must reproduce the in-sample run exactly
    train = json.loads(json.dumps(cfg))
    train["universe"]["date"] = "2000-01-01"
    train_path = tmp / "train_day.yaml"
    train_path.write_text(yaml.safe_dump(train))
    cfg["robustness"]["walk_forward_configs"] = [str(train_path)]
    return cfg, tmp


def test_every_robustness_test_runs_end_to_end(C, fixture_universe):
    cfg, tmp = fixture_universe
    run_all = load("run_all")
    rows = C.run_tests(list(run_all.MODULES.values()), cfg)
    for name in run_all.MODULES:
        d = tmp / "robustness" / name
        assert (d / "summary.md").stat().st_size > 500 and (d / "results.json").is_file()
        assert len(rows[name]) == 1 and rows[name][0]["symbol"] == "TEST"
    boot = rows["bootstrap"][0]
    e = boot["eval"]
    assert e["reconciled"] and e["n_fills"] > 0
    assert e["adverse_ci"][0] <= e["adverse"] <= e["adverse_ci"][1]
    assert e["pnl_ci"][0] <= e["pnl_net"] <= e["pnl_ci"][1] or e["pnl_ci"][0] is None
    assert boot["se"]["block_60s"] > 0
    sens = rows["sensitivity"][0]
    assert {v["note"] for v in sens["variants"]["tau"]} == {"quotes bit-identical"}
    real = rows["realism"][0]
    assert [f["rebate"] for f in real["fees"]] == cfg["robustness"]["maker_rebates"]
    for f in real["fees"]:
        assert f["realized_net_of_rebate"] == pytest.approx(f["realized"] + f["rebate"])
        assert f["fees"] == pytest.approx(f["rebate"] * e["filled_volume"]
                                          - f["taker_fee"] * abs(e["final_inventory"]), abs=1e-6)
    tod = rows["time_of_day"][0]
    windows = tod["windows"]
    assert sum(w["pnl_gross"] for w in windows) == pytest.approx(e["pnl_gross"], abs=1e-6)
    tox = rows["toxicity"][0]  # Stage 4: OFF is the headline run itself
    for k in ("n_fills", "adverse", "realized", "pnl_net"):
        assert tox["off"][k] == e[k]
    assert set(tox["variants"]) == {"primary", "one_sided", "random", "timed_vs_random"}
    for name, v in tox["variants"].items():
        base = v.get("base_eval", tox["off"])
        assert v["diff"]["pnl_net"] == pytest.approx(v["eval"]["pnl_net"] - base["pnl_net"])
        assert v["diff"]["adverse"] == pytest.approx(v["eval"]["adverse"] - base["adverse"])
        assert 0.0 < v["widened_share_time"] <= 1.0
    assert tox["variants"]["primary"]["settings"]["use_toxicity"]
    # the random-timing control: as many widened steps as the primary, compared with it
    rnd, timed = tox["variants"]["random"], tox["variants"]["timed_vs_random"]
    assert rnd["settings"]["control"] == "random_timing" and not rnd["settings"]["use_toxicity"]
    assert rnd["widened_share_steps"] == pytest.approx(tox["variants"]["primary"]["widened_share_steps"],
                                                       abs=0.02)  # shares of QUOTED steps
    assert timed["base_eval"] == rnd["eval"] and timed["eval"] == tox["variants"]["primary"]["eval"]
    assert tox["variants"]["primary"]["settings"]["toxicity_side"] == "both"
    assert tox["variants"]["one_sided"]["settings"]["toxicity_side"] == "hit"
    # the grid: the cell equal to the primary spec reuses its run; the other is its own
    assert [g["settings"]["toxicity_trigger"] for g in tox["grid"]] == [0.9, 0.8]
    assert tox["grid"][0]["reused"] == "primary" and "reused" not in tox["grid"][1]
    assert tox["grid"][0]["eval"] == tox["variants"]["primary"]["eval"]
    assert tox["warmup_seconds"] is not None
    # Stage 5, step 1: the signal's predictive power, and the placebo
    sp = rows["signal_power"][0]
    assert [h["horizon"] for h in sp["horizons"]] == [float(h) for h in cfg["robustness"]["signal"]["horizons"]]
    for h in sp["horizons"]:
        assert h["signal"]["n"] > 0 and h["placebo"]["n"] > 0
        assert h["signal"]["n"] > h["placebo"]["n"]  # the placebo has no lagged book at first
    assert 0.0 <= sp["event"]["signal"]["hit"] <= 1.0
    # Stage 5, step 2: the runs, the comparisons, and coefficient 0 = OFF
    mp = rows["microprice"][0]
    for k in ("n_fills", "adverse", "realized", "pnl_net"):
        assert mp["off"][k] == e[k]
    assert set(mp["runs"]) == {"signal", "placebo", "threshold", "toxicity", "signal_toxicity"}
    evals = {"off": mp["off"], **mp["runs"]}
    mod = load("microprice")
    for key, run, base, _ in mod.COMPARISONS:
        d = mp["comparisons"][key]
        assert d["fills_base_run"] == [evals[base]["n_fills"], evals[run]["n_fills"]]
        assert d["pnl_net"] == pytest.approx(evals[run]["pnl_net"] - evals[base]["pnl_net"])
        assert d["adverse"] == pytest.approx(evals[run]["adverse"] - evals[base]["adverse"])
    for run in ("off", "signal", "placebo", "threshold"):
        for side in ("bid", "ask"):
            assert sum(evals[run]["presence"][side].values()) == pytest.approx(1.0)
    # the skew backs the ask off behind the touch more often than OFF does
    assert evals["signal"]["presence"]["ask"]["behind"] > evals["off"]["presence"]["ask"]["behind"]
    grid = mp["coef_grid"]
    assert [g["coef"] for g in grid] == [0.0, 1.0]
    assert grid[0]["equals_off"] is True and grid[1]["reused"] == "signal"
    # the Stage 5 queue-position diagnostic: the same OFF and signal runs, every fill bucketed
    qp = rows["queue_position"][0]
    for run in ("off", "signal"):
        r = qp["runs"][run]
        assert r["n_fills"] == evals[run]["n_fills"] and r["pnl_net"] == pytest.approx(evals[run]["pnl_net"])
        assert r["matches_saved"] is None  # run_tests writes the Stage 5 results after the loop
        assert r["priority_anomalies"] == 0 and r["clipped"] == 0 and r["unknown_level"] == 0
        assert 0 < r["n_fills_markout"] <= r["n_fills"]
        for key in ("at_fill", "at_placement"):
            assert sum(r[key][b]["n"] for b in ("front", "middle", "back")) == r["n_fills_markout"]
        assert r["at_placement"]["middle"]["n"] == 0  # we join at the back, or alone
    qmod = load("queue_position")
    st = C.prepare(cfg, "TEST")
    again = qmod.per_stock(st, cfg)  # now the Stage 5 results are saved: the runs match them
    assert all(again["runs"][run]["matches_saved"] for run in ("off", "signal"))
    assert (tmp / "robustness" / "queue_position" / "fills" / "TEST.npz").is_file()
    # Stage 6: parameters read back from the earlier day's record reproduce the run exactly
    wf = rows["walk_forward"][0]
    assert wf["in_sample_matches_record"] and "skipped" not in wf
    assert wf["primary"]["source"] == "previous day" and wf["primary"]["dates"] == ["2000-01-01"]
    for k in ("n_fills", "adverse", "realized", "pnl_net"):
        assert wf["in_sample"][k] == e[k]
        assert wf["primary"]["eval"][k] == wf["in_sample"][k]
    assert wf["primary"]["diff"]["fills_base_run"][0] == wf["primary"]["diff"]["fills_base_run"][1]
    assert wf["expanding"]["reused"] == "primary"
    # AS-2 / AS-3 (docs/02): the closed form / infinite run is the headline itself
    ax, af = rows["as_exact"][0], rows["as_finite"][0]
    for k in ("n_fills", "adverse", "realized", "pnl_net"):
        assert ax["approx"][k] == e[k] and af["infinite"][k] == e[k]
    assert ax["inputs"]["lot"] == ax["quote_size"]
    assert ax["inputs"]["max_lots"] * ax["quote_size"] == ax["max_inventory"]
    assert 0.0 <= ax["decisions"]["share_differ"] <= 1.0 and ax["decisions"]["decisions"] > 0
    # the fixture's calibration is degenerate for the exact model (gamma ~ 23, kappa ~ 2e-5:
    # it stays flat and quotes far away), so only the run's accounting is checked here
    assert ax["exact"]["reconciled"] is not False and ax["exact"]["n_fills"] >= 0
    hp, fp = af["headline_params"], af["finite_params"]
    assert fp["gamma"] == pytest.approx(hp["gamma"] * hp["tau"] / (fp["horizon"] / 2))
    assert af["finite"]["hours"] and af["finite"]["n_fills"] > 0
    assert sum(h["n_fills"] for h in af["infinite"]["hours"]) == e["n_fills"]
    oos = rows["out_of_sample"][0]
    # the same day with day 1's own parameters reproduces day 1 exactly
    for k in ("n_fills", "adverse", "realized", "pnl_net"):
        assert oos["day2_oos"][k] == pytest.approx(oos["day1"][k], abs=1e-12)
    # --summaries-only: a summary rebuilt from results.json is the fresh one, byte for byte
    for name, module in run_all.MODULES.items():
        path = tmp / "robustness" / name / "summary.md"
        fresh = path.read_bytes()
        path.unlink()
        assert C.write_summary(module, cfg) == path and path.read_bytes() == fresh
    real_summary = (tmp / "robustness" / "realism" / "summary.md").read_text(encoding="utf-8")
    assert "Which way each option moves the result" in real_summary
    # the defaults are framed as measured: best case on latency and post-only only,
    # hidden fills off as the conservative side, and the hidden-fills-ON row shown
    assert "BEST CASE" not in real_summary
    assert "best case for the maker on latency and post-only" in real_summary
    assert "hidden fills off (conservative)" in real_summary
    assert "hidden fills on" in real_summary
    tox_summary = (tmp / "robustness" / "toxicity" / "summary.md").read_text(encoding="utf-8")
    assert "pre-registered in docs/02" in tox_summary and "(primary)" in tox_summary
    assert "added after the Stage 4 results; not pre-registered" in tox_summary
    assert "timed (primary) − random timing" in tox_summary
    mp_summary = (tmp / "robustness" / "microprice" / "summary.md").read_text(encoding="utf-8")
    assert "pre-registered in docs/02" in mp_summary and "signal − placebo" in mp_summary
    assert "fills base → run" in mp_summary and "Quoting presence" in mp_summary


def test_paired_bootstrap_resamples_every_run_on_the_same_blocks(C):
    rng = np.random.default_rng(0)
    t = np.sort(rng.uniform(0, 1000, 300))
    x = rng.normal(size=300)
    w = rng.uniform(1, 2, 300)
    a, b = C.paired_bootstrap([(t, w * x, w), (t, w * x, w)], 0.0, 1000.0, 100.0, 500, 0)
    assert np.array_equal(a, b)  # identical runs: the paired difference is exactly 0
    # sums: the difference of two runs' replicates is the replicate of their difference
    y = rng.normal(size=300)
    sa, sb, sd = C.paired_bootstrap([(t, x, None), (t, y, None), (t, x - y, None)], 0.0, 1000.0,
                                    100.0, 500, 0)
    assert np.allclose(sa - sb, sd)
    # a run with fills in a few blocks only: empty blocks still count, NaN where none drawn
    (only,) = C.paired_bootstrap([(t[:5], x[:5], w[:5])], 0.0, 1000.0, 100.0, 500, 0)
    assert np.isnan(only).any() and np.isfinite(only).any()
    # the interval of the paired difference of a run against itself is [0, 0]
    assert C.ci_of(a - b, 0.95) == [0.0, 0.0]


def test_merge_replaces_the_run_stocks_and_drops_stocks_out_of_the_basket(C, fixture_universe):
    cfg, tmp = fixture_universe
    saved = [{"symbol": "GONE", "x": 1}, {"symbol": "TEST", "x": 2}]
    rows, excluded = C.merged_rows(cfg, saved, [{"symbol": "TEST", "x": 3}])
    assert rows == [{"symbol": "TEST", "x": 3}] and excluded == []
    rows, _ = C.merged_rows(cfg, saved, [])
    assert rows == [{"symbol": "TEST", "x": 2}]


def test_summary_cells_survive_a_no_fill_row(C):
    """JSON stores NaN as null: a no-fill row must print n/a, not crash."""
    e = {"n_fills": 0, "fill_rate": 0.0, "adverse": None, "adverse_ci": [None, None],
         "adverse_z": None, "realized": None, "realized_ci": [None, None],
         "adverse_over_half_spread": None, "pnl_net": 0.0, "pnl_ci": [None, None],
         "pnl_bps_of_notional": None, "conclusion_holds": None}
    cells = C.metric_cells(e)
    assert cells.count("n/a") == 8 and cells.endswith("no fills")
    assert C.num(math.nan, ".2f") == "n/a" and C.num(0.0123, ".3f", 100) == "1.230"



def test_run_error_reads_a_crashed_workers_reason(C, tmp_path):
    p = tmp_path / "X.run.json"
    p.write_text(json.dumps({"error": "worker exited 1: Traceback ...\n  raise ValueError(\n"
                                      "ValueError: only 4 intervals of 5264.08 in the data; need 10\n"}))
    assert C.run_error(p) == "worker error: ValueError: only 4 intervals of 5264.08 in the data; need 10"
    p.write_text(json.dumps({"status": "ok"}))
    assert C.run_error(p) is None and C.run_error(tmp_path / "missing.run.json") is None


def test_miss_reason_names_the_failed_half_of_the_rule(C):
    ok = {"realized": -0.001, "realized_ci": [-0.002, 0.0], "adverse_ci": [0.001, 0.003]}
    assert C.miss_reason(ok) == "n/a"
    assert C.miss_reason({**ok, "realized": 0.001}) == "realized > 0 (its interval includes 0)"
    assert C.miss_reason({**ok, "realized": 0.002, "realized_ci": [0.001, 0.003]}) == \
        "realized > 0 (significant)"
    assert C.miss_reason({**ok, "adverse_ci": [-0.001, 0.003]}) == "adverse-selection interval reaches 0"


def test_unwind_costs_come_from_the_record_and_the_frame(C, fixture_universe):
    """Stage 7: accounting only, from the saved record and the day's frame."""
    from mm_engine import impact as I

    cfg, tmp = fixture_universe
    uw = load("unwind")
    rows = uw.run(cfg)
    assert len(rows) == 1 and rows[0]["symbol"] == "TEST"
    r = rows[0]
    assert r["linear_matches_record"]
    rec = json.loads((tmp / "out" / "TEST.json").read_text(encoding="utf-8"))
    inp = uw.record_inputs(rec)
    df, _ = C.load_frame(cfg, "TEST")
    want = I.sqrt_unwind_cost(inp["q_abs"], float(df["mid"].iloc[-1]), inp["half_spread"], inp["sigma"],
                              I.day_volume(df), Y=1.0)
    m = r["models"]["sqrt_Y1"]
    assert m["cost"] == pytest.approx(want, rel=1e-12)
    assert m["pnl_net"] == pytest.approx(inp["pnl_net"] + inp["linear"] - want, rel=1e-12)
    if inp["q_abs"] > 0:
        assert m["d_net_bps"] == pytest.approx(-1e4 * (want - inp["linear"]) / inp["notional"], rel=1e-12)
    assert set(r["models"]) == {"sqrt_Y0.5", "sqrt_Y1", "sqrt_Y2", "propagator"}
    path = tmp / "robustness" / "unwind" / "summary.md"
    fresh = path.read_bytes()
    path.unlink()
    assert C.write_summary(uw, cfg) == path and path.read_bytes() == fresh


def test_as_exact_vectorized_quotes_match_the_simulators(C):
    """The decision comparison's vectorized quotes, cap and grid equal the
    quoters', ``apply_inventory_cap`` and ``quote_on_grid`` step by step."""
    from mm_engine import glft, simulator
    from mm_engine.avellaneda_stoikov import ASQuoter

    ax = load("as_exact")
    rng = np.random.default_rng(3)
    n, lot, cap, tick = 400, 50.0, 500.0, 0.01
    mid = 100 + np.round(rng.normal(0, 0.05, n), 3)
    bb, ba = np.floor(mid * 100) / 100 - 0.01 * (rng.random(n) < 0.3), np.ceil(mid * 100) / 100
    q = rng.choice(np.arange(-cap, cap + 1, 25.0), n)
    quoters = (ASQuoter(0.02, 150.0, 0.012, horizon=7.0),
               glft.GLFTQuoter(0.02, 150.0, 0.012, A=3.0, lot=lot, max_lots=10))
    for quoter in quoters:
        b, a = ax.decision_quotes(quoter, mid, q)
        b, a = ax.capped(b, a, q, lot, cap)
        b, a = ax.grid_quotes(b, a, bb, ba, tick)
        for i in range(n):
            sb, sa = quoter.quotes(mid[i], q[i], 0.0)
            sb, sa = simulator.apply_inventory_cap(sb, sa, q[i], lot, cap)
            sb, sa = simulator.quote_on_grid(sb, sa, bb[i], ba[i], tick)
            for x, y in ((b[i], sb), (a[i], sa)):
                assert (math.isnan(x) and math.isnan(y)) or x == pytest.approx(y, abs=1e-12)
