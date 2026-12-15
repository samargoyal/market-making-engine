"""mm_engine/ofi.py: the Stage 8a input (docs/02, "Stage 8a"): order-flow
imbalance at the touch (Cont, Kukanov and Stoikov 2014, level 1), its window
and depth, no look-ahead, and beta."""
import numpy as np
import pandas as pd
import pytest

from mm_engine import cross_asset as X
from mm_engine import ofi as O


def e_pair(before, after):
    """e_1 for one pair of books (bid, ask, bid size, ask size)."""
    b, a, qb, qa = (np.array([x0, x1], dtype=float) for x0, x1 in zip(before, after))
    return O.increments(b, a, qb, qa)[1]


@pytest.mark.parametrize("before, after, want", [
    # bid up: the new bid's size enters
    ((10.00, 10.02, 300, 200), (10.01, 10.02, 100, 200), 100),
    # bid unchanged: the size change
    ((10.00, 10.02, 300, 200), (10.00, 10.02, 500, 200), 200),
    # bid down: the old bid's size leaves
    ((10.00, 10.02, 300, 200), (9.99, 10.02, 400, 200), -300),
    # ask down: the new ask's size enters (negative)
    ((10.00, 10.02, 300, 200), (10.00, 10.01, 300, 50), -50),
    # ask unchanged: minus the size change
    ((10.00, 10.02, 300, 200), (10.00, 10.02, 300, 100), 100),
    # ask up: the old ask's size leaves (positive)
    ((10.00, 10.02, 300, 200), (10.00, 10.03, 300, 700), 200),
    # both sides move up at once
    ((10.00, 10.02, 300, 200), (10.01, 10.03, 120, 80), 120 + 200),
])
def test_increments_each_case(before, after, want):
    assert e_pair(before, after) == pytest.approx(want)


@pytest.mark.parametrize("bad", [
    (10.00, 10.02, 0, 200),      # empty bid
    (10.00, 10.02, 300, 0),      # empty ask
    (10.02, 10.02, 300, 200),    # locked
    (10.03, 10.02, 300, 200),    # crossed
    (np.nan, 10.02, 300, 200),   # no price
])
def test_an_invalid_book_on_either_side_gives_zero(bad):
    good = (10.00, 10.02, 300, 200)
    assert e_pair(good, bad) == 0.0 and e_pair(bad, good) == 0.0
    assert O.increments([10.0], [10.02], [1], [1]).tolist() == [0.0]


def frame(time, bid, ask, qb, qa):
    return pd.DataFrame({"time": np.asarray(time, float), "best_bid": np.asarray(bid, float),
                         "best_ask": np.asarray(ask, float), "bid_sz": np.asarray(qb, float),
                         "ask_sz": np.asarray(qa, float)})


def test_the_window_follows_the_timing_convention_with_shared_timestamps():
    """Row t is the book before step t; the state at clock T is the first row
    whose step happens after T, so both steps at 2.0 are in C(2.0)."""
    time = [1.0, 2.0, 2.0, 3.0, 8.0]
    qb = [100, 150, 250, 300, 600]
    df = frame(time, [10.0] * 5, [10.02] * 5, qb, [200] * 5)
    e = O.increments(df.best_bid, df.best_ask, df.bid_sz, df.ask_sz)
    assert e.tolist() == [0, 50, 100, 50, 300]
    f = O.Flow.from_frame(df)
    # C(T) = cum of the row in effect at T: after the step at 3.0 that is row 4
    np.testing.assert_allclose(X.asof(f.time, f.cum, np.array([0.5, 1.0, 2.0, 3.0])), [0, 50, 200, 500])
    # (2.0, 3.0]: step 3 at 3.0 changes row 3 into row 4: e_4 = 300
    assert f.ofi(np.array([3.0]), w=1.0)[0] == pytest.approx(300)
    assert f.ofi(np.array([2.0]), w=1.0)[0] == pytest.approx(100 + 50)   # both steps at 2.0
    assert np.isnan(f.ofi(np.array([8.0]), w=1.0)[0])                # past the last step: unknown


def long_frame(seed=0, start=9.5 * 3600, end=16 * 3600, dt=0.25):
    rng = np.random.default_rng(seed)
    t = np.arange(start, end, dt)
    n = len(t)
    return frame(t, np.full(n, 10.00), np.full(n, 10.01), rng.integers(100, 1000, n), rng.integers(100, 1000, n))


def test_depth_is_the_five_minute_median_and_x_divides_by_it():
    df = long_frame()
    df["bid_sz"], df["ask_sz"] = 300.0, 100.0          # depth (300 + 100) / 2 = 200 throughout
    df.loc[df.index % 7 == 0, "bid_sz"] = 500.0         # some flow
    f = O.Flow.from_frame(df)
    T = np.array([df.time[0] + 100.0, df.time[0] + 400.0, 12 * 3600 + 0.3])
    d = O.depth_at(T, f.cond)
    assert np.isnan(d[0])                               # window not full yet
    assert d[1] == pytest.approx(200.0) and d[2] == pytest.approx(200.0)
    x = f.x(T)
    assert np.isnan(x[0])
    np.testing.assert_allclose(x[1:], f.ofi(T[1:]) / 200.0)


def test_zero_depth_gives_nan_x():
    df = long_frame()
    df["bid_sz"] = 0.0                                  # the bid side is empty all day
    f = O.Flow.from_frame(df)
    assert np.isnan(f.x(np.array([12 * 3600.0]))).all()


def test_no_look_ahead_in_x_or_depth():
    df = long_frame(1)
    T = np.array([11 * 3600 + 0.1, 13 * 3600 + 7.6])
    base = O.Flow.from_frame(df)
    x0, d0 = base.x(T), O.depth_at(T, base.cond)
    for t_cut in T:
        idx = np.searchsorted(df.time.to_numpy(), t_cut, side="right")   # the row in effect at t_cut
        later = df.copy()
        later.loc[idx + 1:, ["bid_sz", "ask_sz"]] = 99999.0              # every later state changes
        later.loc[idx + 1:, "best_bid"] = 9.50
        f = O.Flow.from_frame(later)
        k = T <= t_cut
        np.testing.assert_allclose(f.x(T[k]), x0[k])
        np.testing.assert_allclose(O.depth_at(T[k], f.cond), d0[k])


def stock_following(flow: O.Flow, beta, seed=0, noise=1e-6):
    """A stock whose log mid moves over the next 5 s by beta * x (plus noise),
    on a 1-s clock: row k sits at k + 0.5 s, so the state at whole second s is M(s)."""
    rng = np.random.default_rng(seed)
    s = np.arange(int(9.5 * 3600), int(16 * 3600))
    x = np.nan_to_num(flow.x(s.astype(float)), nan=0.0)
    L = np.zeros(len(s))
    for i in range(len(s) - 5):
        L[i + 5] = L[i] + beta * x[i] + rng.normal(0, noise)
    return s + 0.5, 50.0 * np.exp(L), x


def test_beta_recovers_the_slope_and_the_joint_betas():
    f = O.Flow.from_frame(long_frame(2))
    t, mid, x = stock_following(f, beta=3e-4)
    fit = O.fit_beta(f, (t, mid))
    assert fit["beta"] == pytest.approx(3e-4, rel=0.02) and fit["n"] > 20000
    # the etf+ofi variant: an ETF input with no effect gets a ~0 joint beta
    rng = np.random.default_rng(3)
    x_etf = rng.normal(0, 1e-4, len(X.beta_clock()))
    both = O.fit_beta(f, (t, mid), x_etf=x_etf)
    assert both["joint_beta_ofi"] == pytest.approx(3e-4, rel=0.02)
    assert abs(both["joint_beta_etf"]) < 0.05


def test_beta_two_solves_the_normal_equations_and_flags_a_singular_design():
    rng = np.random.default_rng(4)
    x, z = rng.normal(size=500), rng.normal(size=500)
    y = 2.0 * x - 0.5 * z + rng.normal(0, 1e-3, 500)
    bx, bz = O.beta_two(x, z, y)
    assert bx == pytest.approx(2.0, abs=1e-3) and bz == pytest.approx(-0.5, abs=1e-3)
    assert all(np.isnan(O.beta_two(x, 2 * x, y)))    # collinear
