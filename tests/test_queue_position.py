"""The Stage 5 queue-position diagnostic (scripts/robustness/queue_position.py):
the recording fill model changes no fill, and records the queue position the
maker last saw before each fill."""
import importlib.util
import math
import sys
from pathlib import Path

import numpy as np
import pytest

from mm_engine.fill_model import QueueCarryFill
from order_book_fixture import ASK, BEST_BID, BID, TICK, random_order_day
from test_fill_queue import SCALE, parse, scripted

ROOT = Path(__file__).resolve().parents[1]


def load(name: str):
    sys.path.insert(0, str(ROOT / "scripts" / "robustness"))
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / "robustness" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def Q():
    return load("queue_position")


def frozen_flags(frame):
    """The simulator's freeze rule: inside one timestamp the maker cannot act."""
    t = frame["time"].to_numpy()
    return np.concatenate(([False], t[1:] == t[:-1]))


def drive(model, frame, quote, size=100.0, freeze=True):
    frozen = frozen_flags(frame) if freeze else np.zeros(len(frame), dtype=bool)
    out = []
    for t, state in enumerate(frame.to_dict("records")):
        bid, ask = quote(t)
        out.append(model.fills(state, None if bid is None else bid / SCALE,
                               None if ask is None else ask / SCALE, size, frozen=bool(frozen[t])))
    return np.asarray(out)


@pytest.mark.parametrize("seed", range(4))
def test_the_trace_changes_no_fill_and_no_queue_state(Q, seed):
    day = random_order_day(seed, n_messages=600)
    frame, flow = parse(day)
    frozen = frozen_flags(frame)
    rng = np.random.default_rng(200 + seed)
    base, traced = QueueCarryFill(order_flow=flow), Q.QueueTrace(order_flow=flow)
    n_fills = 0
    for t, state in enumerate(frame.to_dict("records")):
        bid = state["best_bid"] - 0.01 * int(rng.integers(-1, 3)) if rng.random() < 0.95 else None
        ask = state["best_ask"] + 0.01 * int(rng.integers(-1, 3)) if rng.random() < 0.95 else None
        if t % 5:  # mostly keep the quote, so queues build up and drain
            bid, ask = (base.bid.price / SCALE if base.bid.price is not None else bid,
                        base.ask.price / SCALE if base.ask.price is not None else ask)
        a = base.fills(state, bid, ask, 200.0, frozen=bool(frozen[t]))
        b = traced.fills(state, bid, ask, 200.0, frozen=bool(frozen[t]))
        assert a == b
        for x, y in ((base.bid, traced.bid), (base.ask, traced.ask)):
            assert (x.price, x.ahead, x.remaining, x.placed_seq) == (y.price, y.ahead, y.remaining, y.placed_seq)
        n_fills += (a[0] > 0) + (a[1] > 0)
    assert len(traced.trace) == n_fills > 0
    for step, sign, fill, dec, ahead, level, placed, ahead_placed in traced.trace:
        assert dec <= step and placed <= dec and not frozen[int(dec)]
        assert 0.0 <= ahead <= level and ahead_placed >= 0.0 and fill > 0


def test_a_queue_worked_through_reads_front_at_fill_and_back_at_placement(Q):
    b = scripted()  # 100.00 holds 400; one action per timestamp: a decision every step
    behind = b.add(BID, BEST_BID, 200)   # step 0: we join behind 400; this add is behind us
    b.cancel(1, 100)                     # ahead 300
    b.cancel(b.seed)                     # ahead 200
    b.cancel(behind)                     # behind us: no change
    b.cancel(1)                          # ahead 0
    b.add(BID, BEST_BID, 300)            # behind us
    b.market(BID, 150)                   # step 6: reaches us with nothing ahead
    frame, flow = parse(b.day)
    model = Q.QueueTrace(order_flow=flow)
    fills = drive(model, frame, lambda t: (BEST_BID, None))
    assert fills[:, 0].tolist() == [0, 0, 0, 0, 0, 0, 100]
    assert model.trace == [(6, BID, 100.0, 6, 0.0, 300.0, 0, 400.0)]


def test_a_sweep_inside_one_matching_event_reads_back_at_fill(Q):
    """A market order eats the whole level ahead of us in one timestamp. The
    maker last saw 400 ahead of 400: back. Acting per message it would have
    seen an empty level just before the fill: front."""
    b = scripted()
    b.market(BID, 600)  # 300 + 100 at 100.00, then 200 at 99.99 (reaches us)
    frame, flow = parse(b.day)
    model = Q.QueueTrace(order_flow=flow)
    fills = drive(model, frame, lambda t: (BEST_BID, None))
    assert fills[:, 0].tolist() == [0, 0, 100]
    assert model.trace == [(2, BID, 100.0, 0, 400.0, 400.0, 0, 400.0)]
    per_message = Q.QueueTrace(order_flow=flow)
    drive(per_message, frame, lambda t: (BEST_BID, None), freeze=False)
    (rec,) = per_message.trace
    assert rec[3] == 2 and rec[4] == 0.0


def test_an_order_on_a_new_level_is_front_at_placement(Q):
    b = scripted([(1, BID, BEST_BID, 300), (2, ASK, BEST_BID + 3 * TICK, 300)])
    b.add(ASK, BEST_BID + 4 * TICK, 100)
    b.market(BID, 150)  # prints at 100.00, below our improving 100.01: it reached us first
    frame, flow = parse(b.day)
    model = Q.QueueTrace(order_flow=flow)
    drive(model, frame, lambda t: (BEST_BID + TICK, None), size=50.0)
    (rec,) = model.trace
    assert rec[4] == 0.0 and rec[5] == 0.0 and rec[7] == 0.0  # alone: front at placement and at fill


def test_buckets(Q):
    got = Q.bucket_of([0.0, 0.33, 1 / 3, 0.5, 2 / 3, 1.0, math.nan])
    assert got.tolist() == [0, 0, 1, 1, 2, 2, -1]


def test_the_trace_needs_order_mode(Q):
    with pytest.raises(ValueError, match="order mode"):
        Q.QueueTrace()


CFG = {"robustness": {"block_seconds": 10, "bootstrap_reps": 200, "bootstrap_seed": 0, "ci_level": 0.95},
       "eval": {"markout_horizon": 5}}


def handmade(n=60):
    """Fills at front (adverse 1 bps), middle (2) and back (5), one per second."""
    rng = np.random.default_rng(0)
    frac = np.tile([0.0, 0.5, 1.0], n // 3)
    adverse = np.select([frac < 1 / 3, frac < 2 / 3], [1.0, 2.0], 5.0) + rng.normal(0, 0.01, n)
    return {"time": np.arange(n, dtype=float), "volume": np.full(n, 100.0), "at_fill": frac,
            "effective_bps": np.full(n, 3.0), "realized_bps": 3.0 - adverse, "adverse_bps": adverse,
            "imbalance_against": np.tile([0.5, -0.5], n // 2)}


def test_bucket_stats_split_the_fills_and_pair_back_minus_front(Q):
    pos = handmade()
    s = Q.bucket_stats(pos, "at_fill", 0.0, 59.0, CFG)
    assert [s[b]["n"] for b in Q.BUCKETS] == [20, 20, 20]
    assert s["front"]["share_n"] == pytest.approx(1 / 3)
    assert s["front"]["adverse_bps"] == pytest.approx(1.0, abs=0.01)
    assert s["back"]["adverse_bps"] == pytest.approx(5.0, abs=0.01)
    bmf = s["back_minus_front"]
    assert bmf["d"] == pytest.approx(4.0, abs=0.02) and bmf["ci"][0] > 3.9 and bmf["ci"][1] < 4.1
    for b in Q.BUCKETS:
        assert s[b]["effective_bps"] - s[b]["realized_bps"] == pytest.approx(s[b]["adverse_bps"])
    table = Q.imbalance_table(pos)
    assert sum(v["n"] for v in table.values()) == 60


def test_mix_only_weights_off_by_the_signal_runs_shares(Q):
    off = {b: {"adverse_bps": a, "share_volume": 1 / 3} for b, a in zip(Q.BUCKETS, (1.0, 2.0, 5.0))}
    sig = {"front": {"share_volume": 0.0}, "middle": {"share_volume": 0.5}, "back": {"share_volume": 0.5}}
    assert Q.mix_only(off, sig) == pytest.approx(3.5)
    off["middle"]["adverse_bps"] = math.nan  # the signal fills a bucket OFF never does
    assert math.isnan(Q.mix_only(off, sig))
