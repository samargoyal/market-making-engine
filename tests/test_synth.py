import numpy as np
import pandas as pd
import pytest

from mm_engine import synth
from mm_engine.schema import FLOW_COLUMNS, MARKET_STATE_COLUMNS, validate_market_state

BASE = dict(n=20000, seed=0, sigma=0.01, info_strength=0.5, mo_rate=2.0)


def test_emits_exact_canonical_schema():
    df = synth.generate(**{**BASE, "n": 500})
    assert tuple(df.columns) == MARKET_STATE_COLUMNS
    validate_market_state(df)  # raises on violation


def test_same_seed_same_frame_different_seed_different_frame():
    a = synth.generate(**{**BASE, "n": 2000})
    b = synth.generate(**{**BASE, "n": 2000})
    c = synth.generate(**{**BASE, "n": 2000, "seed": 1})
    pd.testing.assert_frame_equal(a, b)
    assert not a["mid"].equals(c["mid"])


def test_touch_is_on_tick_grid_with_one_tick_spread():
    tick = 0.01
    df = synth.generate(**{**BASE, "n": 2000}, tick_size=tick)
    for col in ("best_bid", "best_ask"):
        ticks = df[col] / tick
        assert np.allclose(ticks, np.round(ticks), atol=1e-6)
    assert np.allclose(df["best_ask"] - df["best_bid"], tick)


def test_realised_mid_vol_tracks_sigma():
    # Tick rounding adds about 1/6 tick^2 of variance when sigma ~ one tick, so
    # realised vol sits a little above sigma, never far from it.
    df = synth.generate(**BASE)
    realised = np.diff(df["mid"]).std(ddof=1)
    assert 0.95 * BASE["sigma"] <= realised <= 1.25 * BASE["sigma"]


def _flow_vs_next_move_corr(df):
    net_flow = (df["mo_buy_vol"] - df["mo_sell_vol"]).to_numpy()[:-1]
    next_move = np.diff(df["mid"].to_numpy())
    return np.corrcoef(net_flow, next_move)[0, 1]


def test_informed_flow_predicts_the_next_mid_move():
    df = synth.generate(**BASE)
    assert _flow_vs_next_move_corr(df) > 0.2


def test_uninformed_flow_does_not_predict_the_next_mid_move():
    df = synth.generate(**{**BASE, "info_strength": 0.0})
    # sd of a null correlation at n=20000 is ~0.007; 0.03 is > 4 sd.
    assert abs(_flow_vs_next_move_corr(df)) < 0.03


@pytest.mark.parametrize("mo_size_mean", [1.0, 3.0])
def test_market_order_volume_has_the_configured_mean(mo_size_mean):
    df = synth.generate(**BASE, mo_size_mean=mo_size_mean)
    total = (df["mo_buy_vol"] + df["mo_sell_vol"]).mean()
    expected = BASE["mo_rate"] * mo_size_mean
    assert total == pytest.approx(expected, rel=0.05)


def test_sizes_positive_and_flows_nonnegative():
    df = synth.generate(**BASE)
    assert (df[["bid_sz", "ask_sz"]] >= 1).all().all()
    assert (df[list(FLOW_COLUMNS)] >= 0).all().all()


def test_queue_columns_are_zero_until_stage_3():
    df = synth.generate(**{**BASE, "n": 500})
    for col in ("bid_add_vol", "bid_cancel_vol", "ask_add_vol", "ask_cancel_vol"):
        assert (df[col] == 0.0).all()


@pytest.mark.parametrize(
    "override",
    [
        {"n": 0},
        {"sigma": -0.01},
        {"info_strength": 1.5},
        {"info_strength": -0.1},
        {"mo_rate": -1.0},
        {"tick_size": 0.0},
        {"depth_mean": 0.5},
        {"mo_size_mean": 0.5},
    ],
)
def test_rejects_invalid_parameters(override):
    with pytest.raises(ValueError):
        synth.generate(**{**BASE, **override})
