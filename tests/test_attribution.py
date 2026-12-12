import math

import numpy as np
import pandas as pd
import pytest

from mm_engine.attribution import attribute, metrics, reconciles
from mm_engine.schema import RESULT_COLUMNS


def build_results(mid, bid, ask, fill_buy, fill_sell):
    """Results frame whose q/cash/equity follow the simulator's own bookkeeping."""
    mid, bid, ask = (np.asarray(x, dtype=float) for x in (mid, bid, ask))
    fb, fs = np.asarray(fill_buy, dtype=float), np.asarray(fill_sell, dtype=float)
    q = np.cumsum(fb - fs)
    cash = np.cumsum(np.where(fs > 0, fs * ask, 0.0) - np.where(fb > 0, fb * bid, 0.0))
    n = len(mid)
    return pd.DataFrame(
        {
            "time": np.arange(n),
            "mid": mid,
            "q": q,
            "cash": cash,
            "bid": bid,
            "ask": ask,
            "fill_buy": fb,
            "fill_sell": fs,
            "signal": np.zeros(n),
            "toxicity": np.zeros(n),
            "equity": cash + q * mid,
        },
        columns=list(RESULT_COLUMNS),
    )


def random_results(seed, n=2000):
    """Random but internally consistent run: crossing quotes, pulled sides, odd sizes."""
    rng = np.random.default_rng(seed)
    mid = 100.0 + np.cumsum(rng.normal(0.0, 0.01, n))
    center = mid + rng.normal(0.0, 0.01, n)
    half = rng.uniform(0.0, 0.03, n)
    bid = np.where(rng.random(n) < 0.1, np.nan, center - half)
    ask = np.where(rng.random(n) < 0.1, np.nan, center + half)
    fb = np.where(~np.isnan(bid) & (rng.random(n) < 0.3), rng.uniform(0.1, 5.0, n), 0.0)
    fs = np.where(~np.isnan(ask) & (rng.random(n) < 0.3), rng.uniform(0.1, 5.0, n), 0.0)
    return build_results(mid, bid, ask, fb, fs)


# --- the identity ------------------------------------------------------------

@pytest.mark.parametrize("seed", range(10))
def test_identity_reconciles_on_random_consistent_inputs(seed):
    attr = attribute(random_results(seed))
    assert reconciles(attr)
    assert attr["total_pnl_gross"] == pytest.approx(
        attr["spread_capture"] + attr["inventory_holding_pnl"], abs=1e-9
    )


def test_identity_catches_an_accounting_bug():
    # A fill booked one cent away from its quoted price must break reconciliation.
    res = random_results(0)
    k = int(np.flatnonzero(res["fill_buy"].to_numpy() > 0)[0])
    res.loc[k:, "cash"] -= 0.01 * res.loc[k, "fill_buy"]
    assert not reconciles(attribute(res))


def test_hand_computed_round_trip():
    # t0: buy 1 @ 99.99 (mid 100.00); t1: mid 100.02, sell 1 @ 100.03; t2: flat.
    res = build_results(
        mid=[100.00, 100.02, 100.00],
        bid=[99.99, 100.01, 99.99],
        ask=[100.01, 100.03, 100.01],
        fill_buy=[1, 0, 0],
        fill_sell=[0, 1, 0],
    )
    attr = attribute(res)
    assert attr["spread_capture"] == pytest.approx(0.02)          # 0.01 + 0.01
    assert attr["inventory_holding_pnl"] == pytest.approx(0.02)   # 1 * (100.02 - 100.00)
    assert attr["total_pnl_gross"] == pytest.approx(0.04)
    assert attr["terminal_liq_cost"] == 0.0
    assert reconciles(attr)


def test_terminal_liquidation_cost_is_flat_bps_of_final_notional():
    res = build_results(
        mid=[100.0, 100.0], bid=[99.99, 99.99], ask=[np.nan, np.nan],
        fill_buy=[5, 5], fill_sell=[0, 0],
    )
    attr = attribute(res, terminal_impact_bps=1.0)
    assert attr["terminal_liq_cost"] == pytest.approx(10 * 100.0 * 1e-4)
    assert attr["total_pnl_net"] == pytest.approx(attr["total_pnl_gross"] - 0.1)
    short = res.assign(q=-res["q"])
    assert attribute(short, terminal_impact_bps=1.0)["terminal_liq_cost"] == pytest.approx(0.1)


def test_attribute_rejects_empty_and_negative_bps():
    with pytest.raises(ValueError):
        attribute(random_results(0).iloc[:0])
    with pytest.raises(ValueError):
        attribute(random_results(0), terminal_impact_bps=-1.0)


# --- metrics -----------------------------------------------------------------

def metrics_frame():
    equity = [1.0, 3.0, 2.0, 0.0, 4.0]
    return pd.DataFrame(
        {
            "time": range(5),
            "mid": [100.0] * 5,
            "q": [1.0, 2.0, 1.0, -1.0, 0.0],
            "cash": [0.0] * 5,
            "bid": [99.0, 99.0, 99.0, 99.0, 99.0],
            "ask": [101.0, np.nan, 101.0, np.nan, 101.0],
            "fill_buy": [1.0, 1.0, 0.0, 0.0, 0.0],
            "fill_sell": [0.0, 0.0, 1.0, 0.0, 0.0],
            "signal": [0.0] * 5,
            "toxicity": [0.0] * 5,
            "equity": equity,
        }
    )


def test_metrics_on_hand_made_path():
    m = metrics(metrics_frame())
    assert m["max_drawdown"] == pytest.approx(3.0)  # peak 3 -> trough 0
    assert m["inventory_mean"] == pytest.approx(0.6)
    assert m["inventory_min"] == -1.0 and m["inventory_max"] == 2.0
    assert m["n_buy_fills"] == 2 and m["n_sell_fills"] == 1
    assert m["fill_rate"] == pytest.approx(3 / 8)  # 5 bid + 3 ask quoted sides


def test_drawdown_counts_losses_from_the_flat_start():
    res = metrics_frame().assign(equity=[-1.0, -2.0, -1.5, -0.5, 0.0])
    assert metrics(res)["max_drawdown"] == pytest.approx(2.0)


def test_no_sharpe_ratio_is_reported():
    # A Sharpe from one day's event steps depends on the bucketing and means
    # nothing annualised; a daily Sharpe needs many days.
    assert not any("sharpe" in key for key in metrics(metrics_frame()))


def test_traded_volume_and_notional_count_partial_fills_at_our_prices():
    res = metrics_frame()
    m = metrics(res)
    fb, fs = res["fill_buy"].to_numpy(), res["fill_sell"].to_numpy()
    assert m["filled_volume"] == pytest.approx(fb.sum() + fs.sum())
    expected = sum(b * px for b, px in zip(fb, res["bid"]) if b > 0) + sum(
        s * px for s, px in zip(fs, res["ask"]) if s > 0)
    assert m["traded_notional"] == pytest.approx(expected)


def test_assumed_fees_sit_outside_the_identity():
    res = metrics_frame()
    plain = attribute(res, terminal_impact_bps=1.0)
    paid = attribute(res, terminal_impact_bps=1.0, maker_rebate_per_share=0.002,
                     taker_fee_per_share=0.003)
    filled = res["fill_buy"].sum() + res["fill_sell"].sum()
    fees = 0.002 * filled - 0.003 * abs(res["q"].iloc[-1])
    assert plain["fees"] == 0.0 and paid["fees"] == pytest.approx(fees)
    assert paid["total_pnl_net"] == pytest.approx(plain["total_pnl_net"] + fees)
    assert paid["residual"] == plain["residual"]  # the identity is on the gross


# --- Stage 2: inventory dynamics on a clock -------------------------------------

def inventory_frame(time, q):
    n = len(q)
    return pd.DataFrame({"time": np.asarray(time, dtype=float), "q": np.asarray(q, dtype=float),
                         "mid": np.full(n, 100.0)})


def test_inventory_on_clock_uses_end_of_step_positions():
    from mm_engine.attribution import inventory_on_clock

    res = inventory_frame([0.5, 1.0, 3.0], [1.0, 2.0, -1.0])  # q after each step
    # grid 0.5, 1.5, 2.5 (up to the last step at 3.0): steps done by then hold 1, 2, 2
    np.testing.assert_array_equal(inventory_on_clock(res, 1.0), [1.0, 2.0, 2.0])


@pytest.mark.parametrize("phi", [0.2, 0.6])
def test_inventory_dynamics_recovers_a_known_reversion_rate(phi):
    from mm_engine.attribution import inventory_dynamics

    rng = np.random.default_rng(0)
    q = np.zeros(5000)
    for k in range(1, len(q)):
        q[k] = phi * q[k - 1] + rng.normal()
    out = inventory_dynamics(inventory_frame(np.arange(len(q)), q), interval=1.0, max_inventory=100,
                             quote_size=1.0)
    assert out["ar1_phi"] == pytest.approx(phi, abs=0.05)
    assert out["half_life"] == pytest.approx(math.log(2) / -math.log(out["ar1_phi"]))
    assert out["share_steps_at_cap"] == 0.0


def test_a_random_walk_pinned_at_the_cap_fails_both_tests():
    from mm_engine.attribution import inventory_dynamics

    rng = np.random.default_rng(1)
    q = np.clip(np.cumsum(rng.choice([-1.0, 1.0], 5000)), -10, 10)
    out = inventory_dynamics(inventory_frame(np.arange(len(q)), q), interval=1.0, max_inventory=10,
                             quote_size=1.0)
    assert out["ar1_phi"] > 0.95 and out["half_life"] > 10
    assert out["share_steps_at_cap"] > 0.05


def test_cap_binding_counts_pulled_sides_below_the_cap():
    # Regression (audit S3): with 100-share quotes and a 1,000-share cap the
    # simulator pulls the bid once q > 900. A position stuck at 930 never
    # touches |q| = 1,000, but the cap binds on every step after the first.
    from mm_engine.attribution import inventory_dynamics
    from mm_engine.simulator import apply_inventory_cap

    q = np.full(200, 930.0)
    out = inventory_dynamics(inventory_frame(np.arange(len(q)), q), interval=1.0,
                             max_inventory=1000, quote_size=100.0)
    assert out["share_steps_at_cap"] == pytest.approx(199 / 200)  # step 0 enters flat
    bid, ask = apply_inventory_cap(100.0, 100.02, 930.0, 100.0, 1000)
    assert math.isnan(bid) and ask == 100.02  # the simulator's own rule agrees
    # One share of room per side: binds on neither side.
    out = inventory_dynamics(inventory_frame(np.arange(3), [0.0, 0.0, 0.0]), interval=1.0,
                             max_inventory=1000, quote_size=100.0)
    assert out["share_steps_at_cap"] == 0.0


def test_reversion_is_measured_toward_zero_not_toward_a_stuck_level():
    from mm_engine.attribution import inventory_dynamics

    # Wiggles fast around +50: mean-reverting around its own level, but the
    # position never comes back to flat. That must NOT count as reverting.
    rng = np.random.default_rng(2)
    q = np.zeros(5000)
    for k in range(1, len(q)):
        q[k] = 0.2 * q[k - 1] + rng.normal()
    out = inventory_dynamics(inventory_frame(np.arange(len(q)), q + 50.0), 1.0, max_inventory=100,
                             quote_size=1.0)
    assert out["ar1_phi"] > 0.95 and out["half_life"] > 10


# --- holding times (FIFO lots) ------------------------------------------------------

def fills_frame(time, fill_buy, fill_sell):
    return pd.DataFrame({"time": np.asarray(time, dtype=float),
                         "fill_buy": np.asarray(fill_buy, dtype=float),
                         "fill_sell": np.asarray(fill_sell, dtype=float)})


def test_holding_times_match_fifo_lots_by_hand():
    from mm_engine.attribution import holding_times

    # buy 100 @0, buy 100 @1, sell 150 @3, sell 50 @7. FIFO closes the @0 lot
    # first: 100 held 3, 50 held 2 (from @1), then 50 held 6 (rest of @1).
    out = holding_times(fills_frame([0, 1, 3, 7], [100, 100, 0, 0], [0, 0, 150, 50]))
    assert out["mean_holding_time"] == pytest.approx((100 * 3 + 50 * 2 + 50 * 6) / 200)
    assert out["median_holding_time"] == 3.0   # LIFO would give 2
    assert out["round_trip_quantity"] == 200.0
    assert out["open_quantity_at_end"] == 0.0


def test_holding_times_cover_short_lots_and_same_step_round_trips():
    from mm_engine.attribution import holding_times

    out = holding_times(fills_frame([2, 5], [0, 100], [100, 0]))   # short @2, cover @5
    assert out["mean_holding_time"] == 3.0
    out = holding_times(fills_frame([4], [100], [100]))            # both in one step
    assert out["mean_holding_time"] == 0.0 and out["round_trip_quantity"] == 100.0


def test_lots_still_open_at_the_end_are_reported_not_timed():
    from mm_engine.attribution import holding_times

    out = holding_times(fills_frame([0, 4], [100, 0], [0, 40]))
    assert out["mean_holding_time"] == 4.0
    assert out["round_trip_quantity"] == 40.0 and out["open_quantity_at_end"] == 60.0
    empty = holding_times(fills_frame([0, 1], [100, 0], [0, 0]))
    assert math.isnan(empty["mean_holding_time"]) and empty["round_trip_quantity"] == 0.0


@pytest.mark.parametrize("seed", range(5))
def test_mean_holding_time_times_quantity_is_the_area_under_abs_inventory(seed):
    from mm_engine.attribution import holding_times

    # For a path that ends flat, every unit's holding time adds up to the
    # time integral of |q| (FIFO lots are all one sign at any moment).
    rng = np.random.default_rng(seed)
    n = 400
    buy = rng.choice([0.0, 100.0], n, p=[0.8, 0.2])
    sell = rng.choice([0.0, 100.0], n, p=[0.8, 0.2])
    q = np.cumsum(buy - sell)
    buy[-1] += max(-q[-1], 0.0)
    sell[-1] += max(q[-1], 0.0)
    q = np.cumsum(buy - sell)
    assert q[-1] == 0.0
    time = np.cumsum(rng.exponential(1.0, n))
    out = holding_times(fills_frame(time, buy, sell))
    area = float(np.sum(np.abs(q[:-1]) * np.diff(time)))
    assert out["mean_holding_time"] * out["round_trip_quantity"] == pytest.approx(area)
