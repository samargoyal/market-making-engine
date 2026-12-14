"""Load ``config.yaml`` and build the engine's objects from it.

All tunable numbers live in the config (CLAUDE.md: no magic numbers in code);
these factories only map config sections onto constructors.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from mm_engine import lob, synth
from mm_engine.avellaneda_stoikov import ASQuoter
from mm_engine.fill_model import IntensityFill, QueueCarryFill
from mm_engine.glft import GLFTQuoter

REQUIRED_SECTIONS = ("data", "quoter", "calibration", "fill", "sim", "eval")
FILL_MODELS = ("intensity", "queue")
QUEUE_MODES = ("auto", "orders", "proportional")
FLOW_COLUMNS = ("bid_add_vol", "bid_cancel_vol", "ask_add_vol", "ask_cancel_vol")
CONFIG_NAME = "config.yaml"
FALLBACK_CONFIG_NAME = "config.yaml.example"


def resolve_config_path(arg: str | None, repo_root: Path) -> Path:
    """``--config`` if given, else config.yaml, else the committed example."""
    if arg:
        return Path(arg)
    if (repo_root / CONFIG_NAME).exists():
        return repo_root / CONFIG_NAME
    print(f"note: {CONFIG_NAME} not found, using {FALLBACK_CONFIG_NAME}")
    return repo_root / FALLBACK_CONFIG_NAME


def load_config(path: str | Path) -> dict:
    """Parse a YAML config and check that every top-level section is present."""
    with open(path, encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh)
    if not isinstance(cfg, dict):
        raise ValueError(f"{path}: config must be a YAML mapping")
    missing = [s for s in REQUIRED_SECTIONS if s not in cfg]
    if missing:
        raise KeyError(f"{path}: missing config sections {missing}")
    return cfg


def _resolve(path: str, base_dir: Path | None) -> Path:
    p = Path(path)
    return p if p.is_absolute() or base_dir is None else base_dir / p


def load_market_data(data_cfg: dict, base_dir: Path | None = None) -> pd.DataFrame:
    """Return the canonical market-state frame for ``data_cfg['source']``.

    Relative data paths resolve against ``base_dir`` (scripts pass the repo
    root) so results do not depend on the working directory.
    """
    source = data_cfg["source"]
    if source == "synth":
        return synth.generate(**data_cfg["synth"])
    if source == "lobster":
        c = data_cfg["lobster"]
        paths = {k: _resolve(c[k], base_dir) for k in ("message_path", "orderbook_path")}
        for key, path in paths.items():
            if not path.is_file():
                raise FileNotFoundError(
                    f"data.lobster.{key} not found: {path}. Put the LOBSTER message "
                    "and orderbook CSVs in data/raw/lobster/ and set both paths."
                )
        return lob.load_lobster(
            paths["message_path"],
            paths["orderbook_path"],
            levels=c["levels"],
            bin_events=c["bin_events"],
            tick_size=c["tick_size"],
        )
    if source in ("databento", "crypto"):
        raise NotImplementedError(f"data source {source!r} is not built yet")
    raise ValueError(f"unknown data source {source!r}")


def data_tick_size(data_cfg: dict) -> float:
    """Tick size of the configured data source."""
    return float(data_cfg[data_cfg["source"]]["tick_size"])


def describe_data(data_cfg: dict, n_rows: int) -> str:
    """One-line provenance label; synthetic data is always called synthetic."""
    source = data_cfg["source"]
    if source == "synth":
        s = data_cfg["synth"]
        return (
            f"SYNTHETIC (mm_engine.synth; seed={s['seed']}, "
            f"info_strength={s['info_strength']}): not market data; {n_rows} steps"
        )
    if source == "lobster":
        c = data_cfg["lobster"]
        return (
            f"LOBSTER {Path(c['message_path']).name} "
            f"(levels={c['levels']}, bin_events={c['bin_events']}); {n_rows} steps"
        )
    return f"{source}; {n_rows} steps"


def time_unit(data_cfg: dict) -> str:
    """Unit of the frame's ``time`` column, which sigma, tau and markouts use."""
    return "step" if data_cfg["source"] == "synth" else "s"


def sim_config(cfg: dict) -> dict:
    """The ``sim`` section as ``simulator.run`` takes it, with the data's tick
    size when ``sim.round_to_tick`` is on (None: continuous quotes)."""
    tick = data_tick_size(cfg["data"]) if cfg["sim"]["round_to_tick"] else None
    return {**cfg["sim"], "tick_size": tick}


def attribution_kwargs(cfg: dict) -> dict:
    """``attribution.attribute``'s cost arguments: the terminal exit cost and the
    ASSUMED exchange fees (``fees`` section; absent or 0 = off)."""
    fees = cfg.get("fees") or {}
    return {
        "terminal_impact_bps": float(cfg["sim"]["terminal_impact_bps"]),
        "maker_rebate_per_share": float(fees.get("maker_rebate_per_share", 0.0)),
        "taker_fee_per_share": float(fees.get("taker_fee_per_share", 0.0)),
    }


QUOTER_MODELS = ("as_approx", "glft_exact")


def make_quoter(quoter_cfg: dict):
    """The quoter. ``quoter.model``: ``as_approx`` (default, the closed form)
    or ``glft_exact`` (AS-2, docs/02). The exact model needs
    ``quoter.glft = {A, lot, max_lots}``: ``A`` per time unit
    (``glft.intensity_per_time_unit``), ``lot`` = the quote size,
    ``max_lots`` = the cap in lots; nothing fills them in by default."""
    model = quoter_cfg.get("model", "as_approx")
    if model not in QUOTER_MODELS:
        raise ValueError(f"unknown quoter.model {model!r}; expected one of {QUOTER_MODELS}")
    if model == "glft_exact":
        g = quoter_cfg.get("glft") or {}
        missing = [k for k in ("A", "lot", "max_lots") if g.get(k) is None]
        if missing:
            raise ValueError(f"quoter.model glft_exact needs quoter.glft {missing} (docs/02, AS-2)")
        return GLFTQuoter(gamma=quoter_cfg["gamma"], kappa=quoter_cfg["kappa"], sigma=quoter_cfg["sigma"],
                          A=g["A"], lot=g["lot"], max_lots=g["max_lots"], horizon=quoter_cfg["horizon"],
                          mode=quoter_cfg["mode"], signal_coef=quoter_cfg["signal_coef"])
    return ASQuoter(
        gamma=quoter_cfg["gamma"],
        kappa=quoter_cfg["kappa"],
        sigma=quoter_cfg["sigma"],
        horizon=quoter_cfg["horizon"],
        mode=quoter_cfg["mode"],
        signal_coef=quoter_cfg["signal_coef"],
        min_half_spread=quoter_cfg["min_half_spread"],
    )


def load_order_flow(data_cfg: dict, base_dir: Path | None = None) -> lob.OrderFlow | None:
    """The order-level flow behind the data, or None when the source has no order ids."""
    if data_cfg["source"] != "lobster":
        return None
    c = data_cfg["lobster"]
    return lob.load_lobster_order_flow(
        _resolve(c["message_path"], base_dir),
        _resolve(c["orderbook_path"], base_dir),
        levels=c["levels"],
        bin_events=c["bin_events"],
    )


def queue_mode(fill_cfg: dict, data_cfg: dict) -> str | None:
    """``orders`` or ``proportional`` for the queue model; None for other models.

    ``auto`` takes order ids when the source has them (LOBSTER).
    """
    if fill_cfg["fill_model"] != "queue":
        return None
    mode = fill_cfg["queue_mode"]
    if mode not in QUEUE_MODES:
        raise ValueError(f"unknown fill.queue_mode {mode!r}; expected one of {QUEUE_MODES}")
    has_ids = data_cfg["source"] == "lobster"
    if mode == "orders" and not has_ids:
        raise ValueError(f"fill.queue_mode orders needs order ids; source {data_cfg['source']!r} has none")
    if mode == "auto":
        return "orders" if has_ids else "proportional"
    return mode


def flows_observed(df: pd.DataFrame) -> bool:
    """True if the frame carries touch add/cancel volumes (some are nonzero)."""
    return bool(df[list(FLOW_COLUMNS)].to_numpy().any())


def make_fill_model(fill_cfg: dict, order_flow: lob.OrderFlow | None = None,
                    observed: bool = True):
    """Build the configured fill model.

    ``intensity``: ``IntensityFill`` with its own seeded RNG. ``queue``:
    ``QueueCarryFill``, in order mode when ``order_flow`` is given, else
    proportional; ``observed`` says whether the frame has add/cancel volumes
    (``flows_observed``).
    """
    name = fill_cfg["fill_model"]
    if name not in FILL_MODELS:
        raise ValueError(f"unknown fill_model {name!r}; expected one of {FILL_MODELS}")
    if name == "queue":
        return QueueCarryFill(
            order_flow=order_flow,
            flows_observed=observed,
            post_only_share=float(fill_cfg.get("post_only_share", 1.0)),
            hidden_fills=bool(fill_cfg.get("hidden_fills", False)),
        )
    return IntensityFill(
        A=fill_cfg["intensity_A"],
        kappa=fill_cfg["intensity_kappa"],
        dt=fill_cfg["dt"],
        rng=np.random.default_rng(fill_cfg["seed"]),
        probability=fill_cfg.get("intensity_probability", "poisson"),
    )
