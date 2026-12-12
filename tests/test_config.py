"""Config wiring for the Stage 3 fill models."""
import pytest

from mm_engine import synth
from mm_engine.config import (
    flows_observed,
    load_order_flow,
    make_fill_model,
    queue_mode,
)
from mm_engine.fill_model import IntensityFill, QueueCarryFill
from order_book_fixture import random_order_day

FILL = dict(fill_model="queue", queue_mode="auto", seed=1, intensity_A=2.8,
            intensity_kappa=250.0, dt=1.0)
SYNTH = {"source": "synth"}
LOBSTER = {"source": "lobster"}


@pytest.mark.parametrize("mode, data, want", [
    ("auto", LOBSTER, "orders"),
    ("auto", SYNTH, "proportional"),
    ("orders", LOBSTER, "orders"),
    ("proportional", LOBSTER, "proportional"),
    ("proportional", SYNTH, "proportional"),
])
def test_queue_mode_takes_order_ids_when_the_source_has_them(mode, data, want):
    assert queue_mode({**FILL, "queue_mode": mode}, data) == want


def test_queue_mode_is_none_for_intensity_and_refuses_impossible_requests():
    assert queue_mode({**FILL, "fill_model": "intensity"}, LOBSTER) is None
    with pytest.raises(ValueError, match="needs order ids"):
        queue_mode({**FILL, "queue_mode": "orders"}, SYNTH)
    with pytest.raises(ValueError, match="unknown fill.queue_mode"):
        queue_mode({**FILL, "queue_mode": "magic"}, LOBSTER)


def test_flows_observed_is_false_only_when_every_add_and_cancel_is_zero():
    df = synth.generate(n=50, seed=0, sigma=0.001, info_strength=0.3, mo_rate=2.0)
    assert not flows_observed(df)
    df.loc[10, "ask_cancel_vol"] = 1.0
    assert flows_observed(df)


def test_make_fill_model_builds_each_model_and_mode():
    assert isinstance(make_fill_model({**FILL, "fill_model": "intensity"}), IntensityFill)
    proportional = make_fill_model(FILL, observed=False)
    assert isinstance(proportional, QueueCarryFill)
    assert proportional.mode == "proportional" and not proportional.flows_observed
    with pytest.raises(ValueError, match="unknown fill_model"):
        make_fill_model({**FILL, "fill_model": "flow"})


def test_load_order_flow_reads_lobster_files_and_nothing_else(tmp_path):
    assert load_order_flow(SYNTH) is None
    day = random_order_day(0, n_messages=200)
    (tmp_path / "m.csv").write_text(
        "".join(f"{t:.9f},{ty},{o},{s},{p},{d}\n" for t, ty, o, s, p, d in day.messages))
    (tmp_path / "o.csv").write_text("".join(",".join(map(str, r)) + "\n" for r in day.rows))
    data = {"source": "lobster", "lobster": {"message_path": "m.csv", "orderbook_path": "o.csv",
                                             "levels": 5, "bin_events": 1}}
    flow = load_order_flow(data, base_dir=tmp_path)
    model = make_fill_model(FILL, order_flow=flow)
    assert model.mode == "orders" and flow.n_steps > 0
