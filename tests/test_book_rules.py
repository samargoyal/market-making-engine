"""Imbalance-timed cancels and joining newly formed levels (docs/02, item 4).

Engine: a ``(n, 2)`` mask pulls only its side and the ``(n,)`` form behaves
as before; ``join`` moves a side to the touch only within one tick of OFF's
quote, never into a pulled side, and before the cap; it is refused with
``queue_priority``; with both options absent (or inert), OFF exactly.
Rules: decisions and new levels on a hand-made book (events sharing a
timestamp included); the cancel rule's sides, threshold and placebo lag;
the placebo flags never on a new level, with matching counts; no look-ahead.
PnL reconciles and the cap holds. The runner's quote check and pass rule.
"""
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from mm_engine import book_rules as BR
from mm_engine import simulator, synth
from mm_engine.attribution import attribute, reconciles
from mm_engine.avellaneda_stoikov import ASQuoter
from mm_engine.fill_model import QueueCarryFill
from mm_engine.taker import rows_at

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "robustness"))
import book_rules as R  # noqa: E402

TICK = 0.01
SIM = dict(quote_size=1.0, max_inventory=None, use_signal=False, use_toxicity=False,
           tick_size=TICK, freeze_within_timestamp=True)


def market(n=3000, seed=0):
    df = synth.generate(n=n, seed=seed, sigma=0.01, info_strength=0.3, mo_rate=2.0)
    df["time"] = np.floor(np.arange(n) / 2.0)  # pairs of steps share a timestamp
    return df


class Behind:
    """A book hook quoting k ticks behind the touch, k in {0, 1, 2} at random
    per side and decision (seeded): the same quotes whatever we hold."""

    def __init__(self, seed=0):
        self.rng = np.random.default_rng(seed)
        self.k = []

    def quotes_for_book(self, book, q, seen):
        k = self.rng.integers(0, 3, size=2)
        self.k.append(k)
        return book["best_bid"] - TICK * k[0], book["best_ask"] + TICK * k[1]


def run(df, quoter=None, active=None, join=None, **over):
    quoter = quoter or Behind()
    res = simulator.run(df, quoter, QueueCarryFill(flows_observed=False), {**SIM, **over},
                        active=active, join=join)
    return res, quoter


def decisions(df):
    return np.flatnonzero(BR.decision_rows(df["time"].to_numpy()))


# --- engine: the per-side mask ------------------------------------------------------

def test_a_two_column_mask_pulls_only_its_side():
    df = market()
    rng = np.random.default_rng(1)
    mask = np.ones((len(df), 2), dtype=bool)
    mask[:, 0] = rng.random(len(df)) > 0.3
    off, _ = run(df)
    res, _ = run(df, active=mask)
    d = decisions(df)
    pulled = d[~mask[d, 0]]
    assert len(pulled) and np.isnan(res["bid"].to_numpy()[pulled]).all()
    # the ask is OFF's at every decision (quotes do not depend on q; no cap)
    np.testing.assert_array_equal(res["ask"].to_numpy()[d], off["ask"].to_numpy()[d])
    kept = d[mask[d, 0]]
    np.testing.assert_array_equal(res["bid"].to_numpy()[kept], off["bid"].to_numpy()[kept])


def test_the_one_column_mask_is_unchanged_and_equals_both_sides_pulled():
    df = market()
    rng = np.random.default_rng(2)
    one = rng.random(len(df)) > 0.2
    a, _ = run(df, active=one)
    b, _ = run(df, active=np.column_stack([one, one]))
    pd.testing.assert_frame_equal(a, b)
    off, _ = run(df)
    c, _ = run(df, active=np.ones(len(df), dtype=bool))
    pd.testing.assert_frame_equal(off, c)


@pytest.mark.parametrize("bad", [np.ones((10, 3), dtype=bool), np.ones(10), np.ones((10, 2))])
def test_masks_of_the_wrong_shape_or_type_are_refused(bad):
    df = market(20)
    with pytest.raises(ValueError):
        run(df, active=bad)
    with pytest.raises(ValueError):
        run(df, join=bad)


# --- engine: join ---------------------------------------------------------------------

def test_join_price_rule():
    jp = simulator.join_price
    assert jp("bid", 100.00, 100.00, 100.01, TICK) == pytest.approx(100.00)   # at the touch
    assert jp("bid", 99.99, 100.00, 100.01, TICK) == pytest.approx(100.00)    # one tick behind
    assert jp("bid", 99.98, 100.00, 100.01, TICK) is None                     # two ticks
    assert jp("bid", 100.01, 100.00, 100.03, TICK) is None                    # OFF more aggressive
    assert jp("bid", math.nan, 100.00, 100.01, TICK) is None                  # pulled side
    assert jp("bid", 99.99, 100.00, 100.00, TICK) is None                     # locked: not passive
    assert jp("ask", 100.02, 100.00, 100.01, TICK) == pytest.approx(100.01)
    assert jp("ask", 100.03, 100.00, 100.01, TICK) is None
    assert jp("ask", 100.00, 99.98, 100.01, TICK) is None
    with pytest.raises(ValueError):
        jp("buy", 1.0, 1.0, 1.0, TICK)


def test_join_moves_to_the_touch_only_within_one_tick():
    df = market()
    flags = np.ones((len(df), 2), dtype=bool)
    res, quoter = run(df, join=flags)
    d = decisions(df)
    k = np.array(quoter.k)
    assert len(k) == len(d)
    bb, ba = df["best_bid"].to_numpy()[d], df["best_ask"].to_numpy()[d]
    bid, ask = res["bid"].to_numpy()[d], res["ask"].to_numpy()[d]
    for side, px, touch, sign in ((0, bid, bb, -1), (1, ask, ba, 1)):
        near = k[:, side] <= 1
        np.testing.assert_allclose(px[near], touch[near], atol=1e-9)
        np.testing.assert_allclose(px[~near], touch[~near] + sign * 2 * TICK, atol=1e-9)
    j = res.attrs["join"]
    assert j["flagged_sides"] == 2 * len(d)
    assert j["made"] == int((k <= 1).sum()) and j["moved"] == int((k == 1).sum())


def test_join_never_fills_a_pulled_side():
    df = market()
    mask = np.ones((len(df), 2), dtype=bool)
    mask[::3, 0] = False
    res, _ = run(df, active=mask, join=np.ones((len(df), 2), dtype=bool))
    d = decisions(df)
    pulled = d[~mask[d, 0]]
    assert len(pulled) and np.isnan(res["bid"].to_numpy()[pulled]).all()


def test_join_comes_before_the_cap():
    df = market(4000, 3)
    cap = 3.0
    flags = np.ones((len(df), 2), dtype=bool)
    res, quoter = run(df, join=flags, max_inventory=cap)
    q = res["q"].to_numpy()
    assert np.abs(q).max() <= cap
    d = decisions(df)
    k = np.array(quoter.k)
    assert res.attrs["join"]["made"] == int((k <= 1).sum())  # counted before the cap pulls
    before = np.concatenate(([0.0], q[:-1]))[d]
    at_cap = before + 1.0 > cap
    assert at_cap.any() and np.isnan(res["bid"].to_numpy()[d][at_cap]).all()


def test_join_is_refused_with_queue_priority_and_needs_the_freeze():
    df = market(50)
    flags = np.zeros((len(df), 2), dtype=bool)
    with pytest.raises(ValueError, match="queue_priority"):
        run(df, join=flags, queue_priority=True)
    with pytest.raises(ValueError):
        run(df, join=flags, freeze_within_timestamp=False)
    with pytest.raises(ValueError):
        run(df, join=flags, tick_size=None)
    with pytest.raises(ValueError):
        run(df, join=flags, latency=0.5)


def test_inert_options_reproduce_off_exactly():
    df = market()
    quoter = lambda: ASQuoter(gamma=0.5, kappa=400.0, sigma=0.01, mode="infinite")
    off, _ = run(df, quoter=quoter(), max_inventory=6)
    a, _ = run(df, quoter=quoter(), max_inventory=6, active=np.ones((len(df), 2), dtype=bool),
               join=np.zeros((len(df), 2), dtype=bool))
    assert a.attrs["join"] == {"flagged_sides": 0, "made": 0, "moved": 0}
    a.attrs = {}
    pd.testing.assert_frame_equal(off, a)
    assert "join" not in off.attrs


@pytest.mark.parametrize("seed", [0, 1])
def test_pnl_reconciles_and_the_cap_holds(seed):
    df = market(4000, seed)
    q = lambda: ASQuoter(gamma=0.5, kappa=400.0, sigma=0.01, mode="infinite")
    for kw in ({"active": BR.cancel_mask(df, threshold=0.5)}, {"join": BR.join_flags(df, TICK)},
               {"join": BR.placebo_join_flags(df, TICK)}):
        res, _ = run(df, quoter=q(), max_inventory=6, **kw)
        assert reconciles(attribute(res))
        assert np.abs(res["q"].to_numpy()).max() <= 6


# --- the rules -------------------------------------------------------------------------

def hand_book():
    """Decisions at rows 0, 2, 3, 5 (rows 0-1 and 3-4 share a timestamp)."""
    return pd.DataFrame({
        "time": [0.0, 0.0, 1.0, 2.0, 2.0, 3.0, 4.0, 5.0],
        "best_bid": [10.00, 10.02, 10.01, 10.00, 10.02, 10.02, 10.03, 10.04],
        "best_ask": [10.03, 10.03, 10.03, 10.02, 10.04, 10.03, np.nan, 10.05],
        "bid_sz": [5.0, 5, 9, 1, 5, 5, 5, 5],
        "ask_sz": [5.0, 5, 1, 9, 5, 5, 5, 5],
    })


def test_decision_rows_are_the_first_step_of_each_timestamp():
    np.testing.assert_array_equal(BR.decision_rows(hand_book()["time"]),
                                  [1, 0, 1, 1, 0, 1, 1, 1])


def test_new_levels_on_a_hand_made_book():
    new, defined = BR.new_levels(hand_book(), TICK)
    # row 2 vs row 0: bid 10.01 > 10.00 (row 1's 10.02 sat inside the timestamp: not a decision)
    # row 3 vs row 2: bid down, ask 10.02 < 10.03; row 5 vs row 3: bid up, ask up
    # row 6: an empty ask (not defined); row 7 vs row 6: row 6 invalid (not defined)
    np.testing.assert_array_equal(new[:, 0], [0, 0, 1, 0, 0, 1, 0, 0])
    np.testing.assert_array_equal(new[:, 1], [0, 0, 0, 1, 0, 0, 0, 0])
    np.testing.assert_array_equal(defined[:, 0], [0, 0, 1, 1, 0, 1, 0, 0])
    np.testing.assert_array_equal(BR.join_flags(hand_book(), TICK), new)


def test_cancel_rule_sides_and_threshold():
    df = hand_book()
    m = BR.cancel_mask(df)
    # row 2: I = 0.8 -> ask pulled; row 3: I = -0.8 -> bid pulled; row 6: invalid book -> nothing
    np.testing.assert_array_equal(m[:, 0], [1, 1, 1, 0, 1, 1, 1, 1])
    np.testing.assert_array_equal(m[:, 1], [1, 1, 0, 1, 1, 1, 1, 1])
    df.loc[2, ["bid_sz", "ask_sz"]] = [8.9, 1.0]  # I = 0.798: below the threshold
    assert BR.cancel_mask(df)[2].all()
    df.loc[4, ["bid_sz", "ask_sz"]] = [9.0, 1.0]  # not a decision: never pulled
    assert BR.cancel_mask(df)[4].all()
    assert BR.pulled_share(BR.cancel_mask(hand_book()), hand_book()["time"])["any"] == pytest.approx(2 / 6)


def test_cancel_placebo_reads_the_imbalance_ten_minutes_earlier():
    df = market(4000)
    df["time"] = np.floor(np.arange(len(df)) / 2.0) * 0.5  # 1,000 s of clock
    rng = np.random.default_rng(4)
    df["bid_sz"] = rng.integers(1, 20, len(df)).astype(float)
    df["ask_sz"] = rng.integers(1, 20, len(df)).astype(float)
    m = BR.cancel_mask(df, lag=600.0)
    time = df["time"].to_numpy()
    qb, qa = df["bid_sz"].to_numpy(), df["ask_sz"].to_numpy()
    I = (qb - qa) / (qb + qa)
    early = 0
    for t in decisions(df)[1:]:
        if time[t - 1] - 600.0 < time[0]:  # no book 10 minutes earlier: nothing pulled
            assert m[t].all()
            early += 1
            continue
        r = rows_at(time, [time[t - 1] - 600.0])[0]
        assert r < t
        assert m[t, 1] == (not I[r] >= 0.8) and m[t, 0] == (not I[r] <= -0.8)
    assert early and (~m).any()  # the placebo pulls on this data


@pytest.mark.parametrize("seed", [0, 1, 2])
def test_placebo_flags_never_on_a_new_level_and_their_count_matches(seed):
    df = market(4000, seed)
    new, defined = BR.new_levels(df, TICK)
    flags = BR.placebo_join_flags(df, TICK)
    assert not (flags & new).any()
    assert (flags <= defined).all()
    np.testing.assert_array_equal(flags.sum(axis=0), new.sum(axis=0))
    assert new.sum() > 0
    np.testing.assert_array_equal(flags, BR.placebo_join_flags(df, TICK))  # seeded


def test_no_look_ahead():
    df = market(3000, 5)
    rng = np.random.default_rng(6)
    df["bid_sz"] = rng.integers(1, 20, len(df)).astype(float)
    k = 1700
    bad = df.copy()
    bad.loc[k + 1:, ["best_bid", "best_ask", "bid_sz", "ask_sz"]] = \
        bad.loc[k + 1:, ["best_bid", "best_ask", "bid_sz", "ask_sz"]].to_numpy()[::-1]
    for lag in (0.0, 600.0):
        np.testing.assert_array_equal(BR.cancel_mask(df, lag=lag)[:k + 1], BR.cancel_mask(bad, lag=lag)[:k + 1])
    np.testing.assert_array_equal(BR.join_flags(df, TICK)[:k + 1], BR.join_flags(bad, TICK)[:k + 1])


# --- the runner -----------------------------------------------------------------------

class Rec(R.Recorder):
    pass


def test_runner_quote_check_finds_no_violation_and_catches_one():
    df = market(3000, 7)
    q = lambda: ASQuoter(gamma=0.5, kappa=400.0, sigma=0.01, mode="infinite")
    n = len(decisions(df))
    for kw in ({}, {"imbalance_cancel": True}, {"join_new_levels": True},
               {"join_new_levels": True, "join_new_levels_placebo": True}):
        active, join = R.arrays(kw, df, TICK)
        if kw.get("imbalance_cancel"):
            active = BR.cancel_mask(df, threshold=0.4)
        rec = Rec(q(), n)
        res = simulator.run(df, rec, QueueCarryFill(flows_observed=False), {**SIM, "max_inventory": 6},
                            active=active, join=join)
        c = R.check_quotes(df, res, rec, TICK, active, join)
        assert (c["pulled_with_order"], c["join_beyond_tick"], c["other_changed"]) == (0, 0, 0)
    d = decisions(df)
    t = d[np.isfinite(res["bid"].to_numpy()[d])][5]
    res.loc[t, "bid"] -= 2 * TICK
    c = R.check_quotes(df, res, rec, TICK, active, join)
    assert c["join_beyond_tick"] + c["other_changed"] == 1


def fake_rows(d_aseff, d_pnl, n_stocks=6, days=2):
    rows = []
    for s in range(n_stocks):
        for day in range(days):
            r = {"symbol": f"S{s}", "date": f"2025-12-0{8 + day}", "stress": False, "tick_type": "large-tick"}
            base = {"n_fills": 100, "realized_bps": -1.0, "adverse_over_half_spread": 1.8,
                    "pnl_bps_of_notional": -1.5, "front_share": 0.3, "alone_share": 0.1}
            for name in R.RUNS:
                r[name] = dict(base)
            for x, plc in R.TESTS.values():
                r[x]["adverse_over_half_spread"] = 1.8 + d_aseff + 0.01 * s
                r[x]["pnl_bps_of_notional"] = -1.5 + d_pnl + 0.01 * day
            rows.append(r)
    return rows


def test_pass_rule_outcomes_and_p():
    main = [R.flat(r) for r in fake_rows(-0.2, 0.3)]
    pr = R.pass_rule(main, "cancel", 500, 0, 0.95)
    assert pr["a"]["passes"] and pr["b"]["passes"] and pr["outcome"] == "PASSES"
    assert pr["a"]["p_one_sided"] < 0.01 and pr["b"]["p_one_sided"] < 0.01
    main = [R.flat(r) for r in fake_rows(+0.2, -0.3)]
    pr = R.pass_rule(main, "join", 500, 0, 0.95)
    assert not pr["a"]["passes"] and not pr["b"]["passes"] and pr["outcome"] == "no evidence"
    assert pr["a"]["p_one_sided"] > 0.99
    assert R.outcome("join", True, False) == "the new levels help, but the strategy does not"


def test_runner_per_stock_on_an_order_level_day():
    """The five runs end to end with order-mode queue fills (QueueTrace): every
    mechanics check passes and the report and mechanics line render."""
    from order_book_fixture import random_order_day

    import common as C
    from mm_engine import lob
    from mm_engine.config import load_config

    day = random_order_day(3, n_messages=1500)
    messages = pd.DataFrame(day.messages, columns=list(lob.MESSAGE_COLUMNS)).astype(
        {c: "int64" for c in lob.MESSAGE_COLUMNS[1:]})
    book = np.asarray(day.rows, dtype=np.int64)
    frame = lob.market_state_from_lobster(messages, pd.DataFrame(book[:, :4], columns=list(lob.BOOK_L1_COLUMNS)))
    flow = lob.order_flow_from_lobster(messages, book)
    cfg = load_config(Path(__file__).resolve().parents[1] / "config.yaml.example")
    cfg["eval"]["markout_horizon"] = 5.0
    cfg["robustness"].update({"block_seconds": 10, "bootstrap_reps": 50, "bootstrap_seed": 0, "ci_level": 0.95})
    cfg["quoter"].update({"gamma": 0.001, "kappa": 250.0, "sigma": 0.01})
    sim = {**SIM, "quote_size": 100.0, "max_inventory": 600.0}
    mid0 = float(frame["mid"].iloc[0])
    st = C.Stock("XMPL", "2019-07-30", frame, flow, TICK, {"quote_size": 100.0, "max_inventory": 600.0,
                                                           "open_mid": mid0}, 9.0, {}, cfg, sim)
    r = {"symbol": "XMPL", "stress": False, "date": "2019-07-30", "tick_type": "large-tick",
         **R.per_stock(st, cfg)}
    for name in R.RUNS:
        e = r[name]
        assert e["reconciled"] and e["cap_holds"]
        assert (e["checks"]["pulled_with_order"], e["checks"]["join_beyond_tick"],
                e["checks"]["other_changed"]) == (0, 0, 0)
        assert e["front_share"] is not None  # recorded: order mode
    assert r["join_placebo"]["join"]["flags_on_new_level"] == 0
    assert r["join"]["join"]["flags_bid"] == r["new_levels"]["bid"] > 0
    m = R.mechanics([r])
    assert m["reconciled"] == m["cap_holds"] == m["runs"] == len(R.RUNS)
    assert m["placebo_count_matches"] == 1
    assert any("Mechanics checks" in line for line in R.report([r], cfg))
