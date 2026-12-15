"""The informedness map (docs/02, pre-registered 2026-12-15): descriptive only.

Which market orders carry information: signed markouts of every market
order, cut by size, sweep, time of day, VPIN and the prior index move; per
stock-day Kyle's lambda and PIN. Pure functions; ``scripts/informedness.py``
runs them on the universe. Nothing here is a strategy, and no quoting rule
may use it until that rule is pre-registered and tested on held-out data.
"""
from __future__ import annotations

import math

import numpy as np
from scipy.optimize import minimize
from scipy.special import expit, logsumexp

from mm_engine.adverse_selection import ToxicityEstimator
from mm_engine.schema import mid_asof

HORIZONS = (1.0, 5.0, 60.0)
PRIMARY_HORIZON = 60.0
SIZE_EDGES = (2_000.0, 10_000.0, 50_000.0)  # $ notional at the pre-trade mid
OPEN_END, CLOSE_START = 36_000.0, 55_800.0  # 10:00 and 15:30, seconds after midnight
VPIN_EDGES = (0.5, 0.9)
INDEX_SECONDS = 5.0
MIN_ORDERS = 10
ODD_LOT = 100.0

CUTS = {
    "size": ("< $2k", "$2k–10k", "$10k–50k", "≥ $50k"),
    "sweep": ("less than the touch", "the whole touch or more"),
    "time": ("open 9:30–10:00", "midday 10:00–15:30", "close 15:30–16:00"),
    "vpin": ("< 50%", "50–90%", "≥ 90%", "warm-up"),
    "index": ("with the order", "against it", "no move"),
    "odd_lot": ("odd lot (< 100 sh)", "100 sh or more"),
}
REFERENCE = {"size": 0, "sweep": 0, "time": 1, "vpin": 0, "index": 2}  # odd_lot: reported only
NOT_COMPARED = {"vpin": (3,)}  # the warm-up bucket


# --- market orders and their markouts -------------------------------------------------

def market_orders(time, mid, bid_sz, ask_sz, buy_vol, sell_vol, visible) -> dict:
    """Merged market orders from a one-message-per-row frame.

    Consecutive execution rows with the same timestamp and sign are one order
    (``impact.trades_from_frame``). ``visible``: per row, a visible execution
    (else hidden, quote-rule signed). Per order: its first row, time, sign
    (+1 buy), total and visible size, the pre-trade mid and the pre-trade
    displayed depth at the touch on its side (asks for a buy).
    """
    buy, sell = np.asarray(buy_vol, dtype=float), np.asarray(sell_vol, dtype=float)
    rows = np.flatnonzero((buy > 0) | (sell > 0))
    if np.any((buy[rows] > 0) & (sell[rows] > 0)):
        raise ValueError("a row with both buy and sell volume: the frame must be one message per row")
    time = np.asarray(time, dtype=float)
    sign = np.where(buy[rows] > 0, 1.0, -1.0)
    size = buy[rows] + sell[rows]
    vis = np.asarray(visible, dtype=bool)[rows]
    t = time[rows]
    new = np.ones(rows.size, dtype=bool)
    new[1:] = (t[1:] != t[:-1]) | (sign[1:] != sign[:-1]) | (rows[1:] != rows[:-1] + 1)
    start = np.flatnonzero(new)
    if start.size == 0:
        empty = np.empty(0)
        return {k: empty for k in ("row", "time", "sign", "size", "visible_size", "mid0", "depth")}
    first = rows[start]
    s = sign[start]
    depth = np.where(s > 0, np.asarray(ask_sz, dtype=float)[first], np.asarray(bid_sz, dtype=float)[first])
    return {"row": first, "time": t[start], "sign": s, "size": np.add.reduceat(size, start),
            "visible_size": np.add.reduceat(np.where(vis, size, 0.0), start),
            "mid0": np.asarray(mid, dtype=float)[first], "depth": depth}


def markouts(time, mid, t, sign, mid0, horizons=HORIZONS) -> np.ndarray:
    """``sign * (m_h - m0) / m0`` in bps, shape (orders, horizons); ``m_h`` is the
    mid after every event up to ``t + h`` (``schema.mid_asof``), NaN past the day."""
    t, sign, mid0 = (np.asarray(x, dtype=float) for x in (t, sign, mid0))
    out = np.empty((t.size, len(horizons)))
    for j, h in enumerate(horizons):
        out[:, j] = 1e4 * sign * (mid_asof(time, mid, t + h) - mid0) / mid0
    return out


def mid_before(time, mid, at) -> np.ndarray:
    """The mid after every event strictly before ``at``: the book of the first
    row at or after ``at``. NaN from the last row's time on, and before the
    first row (no state seen yet)."""
    time, mid = np.asarray(time, dtype=float), np.asarray(mid, dtype=float)
    at = np.asarray(at, dtype=float)
    idx = np.searchsorted(time, at, side="left")
    out = np.full(at.shape, np.nan)
    ok = (idx < len(mid)) & (at > time[0])
    out[ok] = mid[idx[ok]]
    return out


# --- the cuts ---------------------------------------------------------------------------

def size_bucket(notional) -> np.ndarray:
    return np.searchsorted(np.asarray(SIZE_EDGES), np.asarray(notional, dtype=float), side="right")


def sweep_bucket(visible_size, depth) -> np.ndarray:
    """1 when the visible size took the whole displayed touch level (or more)."""
    d = np.asarray(depth, dtype=float)
    return ((np.asarray(visible_size, dtype=float) >= d) & (d > 0)).astype(int)


def time_bucket(t) -> np.ndarray:
    t = np.asarray(t, dtype=float)
    return np.where(t < OPEN_END, 0, np.where(t < CLOSE_START, 1, 2))


def odd_lot_bucket(size) -> np.ndarray:
    return (np.asarray(size, dtype=float) >= ODD_LOT).astype(int)


def vpin_before(buy_vol, sell_vol, order_rows, window: int, min_values: int) -> tuple[np.ndarray, np.ndarray]:
    """The Stage 4 tracker's percentile just before each order's first row,
    and whether it is still in its warm-up (fewer than ``min_values`` values)."""
    buy, sell = np.asarray(buy_vol, dtype=float), np.asarray(sell_vol, dtype=float)
    rows = np.flatnonzero((buy > 0) | (sell > 0))
    order_rows = np.asarray(order_rows)
    pct, warm = np.zeros(order_rows.size), np.ones(order_rows.size, dtype=bool)
    est = ToxicityEstimator(window=window, min_values=min_values)
    k = 0
    for r in rows:
        while k < order_rows.size and order_rows[k] <= r:
            if order_rows[k] == r:
                pct[k], warm[k] = est.percentile, est.n_values < est.min_values
            k += 1
        est.update(buy[r], sell[r])
    return pct, warm


def vpin_bucket(pct, warm) -> np.ndarray:
    b = np.searchsorted(np.asarray(VPIN_EDGES), np.asarray(pct, dtype=float), side="right")
    return np.where(np.asarray(warm, dtype=bool), 3, b)


def index_move(index_frames: list[tuple[np.ndarray, np.ndarray]], t, seconds: float = INDEX_SECONDS) -> np.ndarray:
    """The mean over ``index_frames`` of the log mid change over the ``seconds``
    ending strictly before ``t``: only index events before ``t`` enter."""
    t = np.asarray(t, dtype=float)
    moves = [np.log(mid_before(tm, m, t)) - np.log(mid_before(tm, m, t - seconds)) for tm, m in index_frames]
    return np.mean(moves, axis=0) if moves else np.full(t.shape, np.nan)


def index_bucket(sign, move) -> np.ndarray:
    """0 with the order, 1 against it, 2 no move, -1 unknown."""
    sm = np.asarray(sign, dtype=float) * np.asarray(move, dtype=float)
    return np.where(np.isnan(sm), -1, np.where(sm > 0, 0, np.where(sm < 0, 1, 2)))


def bucket_stats(marks: np.ndarray, weights: np.ndarray, bucket: np.ndarray, n_buckets: int) -> dict:
    """Per bucket and horizon: order count, mean markout (orders equal) and
    volume-weighted mean, over orders whose markout is known."""
    n = np.zeros((n_buckets, marks.shape[1]), dtype=int)
    mean = np.full((n_buckets, marks.shape[1]), np.nan)
    vw = np.full((n_buckets, marks.shape[1]), np.nan)
    for b in range(n_buckets):
        sel = bucket == b
        for j in range(marks.shape[1]):
            x = marks[sel, j]
            w = weights[sel]
            ok = np.isfinite(x)
            n[b, j] = int(ok.sum())
            if n[b, j]:
                mean[b, j] = float(x[ok].mean())
                vw[b, j] = float(w[ok] @ x[ok] / w[ok].sum())
    return {"n": n.tolist(), "mean": mean.tolist(), "vw_mean": vw.tolist()}


# --- per stock-day measures -------------------------------------------------------------

def kyle_lambda(time, mid, t, signed_dollars, start: float, end: float, interval: float = 5.0) -> dict:
    """OLS slope, with an intercept, of the interval's log mid change (bps) on its
    signed market-order dollar volume (in $100,000), over non-overlapping
    intervals ``(e_k, e_k+1]`` from ``start``. Units: bps per $100,000."""
    edges = np.arange(start, end + 1e-9, interval)
    m = mid_asof(time, mid, edges)
    ret = 1e4 * np.diff(np.log(m))
    k = np.searchsorted(edges, np.asarray(t, dtype=float), side="left") - 1
    ok = (k >= 0) & (k < len(edges) - 1)
    flow = np.bincount(k[ok], weights=np.asarray(signed_dollars, dtype=float)[ok] / 1e5, minlength=len(edges) - 1)
    keep = np.isfinite(ret)
    x, y = flow[keep], ret[keep]
    if x.size < 3 or np.var(x) == 0:
        return {"slope": math.nan, "se": math.nan, "n": int(x.size), "r2": math.nan}
    xc, yc = x - x.mean(), y - y.mean()
    slope = float(xc @ yc / (xc @ xc))
    resid = yc - slope * xc
    se = float(math.sqrt(resid @ resid / (x.size - 2) / (xc @ xc)))
    r2 = float(1 - resid @ resid / (yc @ yc)) if yc @ yc > 0 else math.nan
    return {"slope": slope, "se": se, "n": int(x.size), "r2": r2}


def period_counts(t, sign, start: float, end: float, period: float = 900.0) -> tuple[np.ndarray, np.ndarray]:
    """Buyer- and seller-initiated order counts per period ``[start + k p, start + (k+1) p)``."""
    n = int(round((end - start) / period))
    k = np.floor((np.asarray(t, dtype=float) - start) / period).astype(int)
    k = np.where(np.asarray(t, dtype=float) == end, n - 1, k)
    ok = (k >= 0) & (k < n)
    s = np.asarray(sign, dtype=float)
    return (np.bincount(k[ok & (s > 0)], minlength=n).astype(float),
            np.bincount(k[ok & (s < 0)], minlength=n).astype(float))


def pin_loglik(alpha: float, delta: float, mu: float, eb: float, es: float, B, S) -> float:
    """EKOP log likelihood in Lin & Ke's (2011) factorized form, without the
    ``ln B! + ln S!`` constants; the bracket by log-sum-exp."""
    B, S = np.asarray(B, dtype=float), np.asarray(S, dtype=float)
    M = np.minimum(B, S) + np.maximum(B, S) / 2.0
    lxb, lxs = math.log(eb / (mu + eb)), math.log(es / (mu + es))
    with np.errstate(divide="ignore"):
        a = np.stack([np.log(alpha * (1 - delta)) - mu + (S - M) * lxs - M * lxb,
                      np.log(alpha * delta) - mu + (B - M) * lxb - M * lxs,
                      np.log(1 - alpha) + (S - M) * lxs + (B - M) * lxb])
    per = -eb - es + M * (lxb + lxs) + B * math.log(mu + eb) + S * math.log(mu + es) + logsumexp(a, axis=0)
    return float(per.sum())


def _starts(B, S) -> list[tuple[float, ...]]:
    """Yan & Zhang (2012) starting values: a fixed grid, so the fit is deterministic."""
    eB, eS = float(np.mean(B)), float(np.mean(S))
    out = []
    grid = (0.1, 0.3, 0.5, 0.7, 0.9)
    for a in grid:
        for d in grid:
            for g in grid:
                eb = g * eB
                mu = (eB - eb) / (a * (1 - d))
                es = eS - a * d * mu
                if es > 0 and mu > 0 and eb > 0:
                    out.append((a, d, mu, eb, es))
    return out


PIN_INVALID = 1e300  # the objective outside the parameter space


def _pin_unpack(z):
    return expit(z[0]), expit(z[1]), math.exp(z[2]), math.exp(z[3]), math.exp(z[4])


def pin_nll(z, B, S) -> float:
    """The negative EKOP log likelihood at unconstrained ``z`` (logit alpha,
    logit delta, log mu, log eps_b, log eps_s). A line search can step to
    rates that overflow (exp > 1e308) or underflow to 0; those points, like
    alpha or delta at exactly 0 or 1, are outside the parameter space and get
    PIN_INVALID instead of raising."""
    try:
        a, d, mu, eb, es = _pin_unpack(z)
        if not (0 < a < 1 and 0 < d < 1):
            return PIN_INVALID
        return -pin_loglik(a, d, mu, eb, es, B, S)
    except (OverflowError, ValueError, ZeroDivisionError):
        return PIN_INVALID


def fit_pin(B, S, boundary: float = 1e-3) -> dict:
    """EKOP maximum likelihood from the Yan-Zhang grid of starts (unconstrained:
    logit alpha, logit delta, log mu, log eps_b, log eps_s; BFGS). PIN =
    alpha mu / (alpha mu + eps_b + eps_s). ``boundary``: alpha within it of 0 or 1."""
    B, S = np.asarray(B, dtype=float), np.asarray(S, dtype=float)
    if B.sum() <= 0 or S.sum() <= 0:
        return {"pin": math.nan, "converged": False, "n_periods": int(B.size)}

    best = None
    for a, d, mu, eb, es in _starts(B, S):
        z0 = np.array([math.log(a / (1 - a)), math.log(d / (1 - d)), math.log(mu), math.log(eb), math.log(es)])
        r = minimize(pin_nll, z0, args=(B, S), method="BFGS")
        if np.isfinite(r.fun) and (best is None or r.fun < best.fun):
            best = r
    if best is None:
        return {"pin": math.nan, "converged": False, "n_periods": int(B.size)}
    a, d, mu, eb, es = _pin_unpack(best.x)
    return {"alpha": a, "delta": d, "mu": mu, "eps_b": eb, "eps_s": es,
            "pin": a * mu / (a * mu + eb + es), "loglik": -float(best.fun), "converged": bool(best.success),
            "boundary": bool(a < boundary or a > 1 - boundary), "n_periods": int(B.size)}


def pin_refit_check(B, S, fit: dict) -> dict:
    """Post-hoc check of a ``fit_pin`` result (added after the first run, which
    flagged most fits as not converged): restart Nelder-Mead from the fitted
    point and report how much the log likelihood and PIN move. BFGS stops
    with 'precision loss' when the likelihood's scale (thousands of trades a
    period) leaves its gradient test unmet at the optimum; a small move here
    says the fit is at a (local) optimum all the same."""
    B, S = np.asarray(B, dtype=float), np.asarray(S, dtype=float)
    if not math.isfinite(fit.get("pin", math.nan)):
        return {"d_loglik": math.nan, "d_pin": math.nan}
    z = np.array([math.log(fit["alpha"] / (1 - fit["alpha"])), math.log(fit["delta"] / (1 - fit["delta"])),
                  math.log(fit["mu"]), math.log(fit["eps_b"]), math.log(fit["eps_s"])])
    r = minimize(pin_nll, z, args=(B, S), method="Nelder-Mead",
                 options={"xatol": 1e-10, "fatol": 1e-10, "maxiter": 20000, "maxfev": 40000})
    a, d, mu, eb, es = _pin_unpack(r.x)
    return {"d_loglik": float(-r.fun - fit["loglik"]), "d_pin": float(a * mu / (a * mu + eb + es) - fit["pin"])}


# --- inference ---------------------------------------------------------------------------

def cluster_bootstrap(symbols: list[str], values, reps: int = 2000, seed: int = 0, level: float = 0.95) -> dict:
    """Mean over stock-days, with a percentile interval from resampling stocks
    (each with all its days), as ``universe_report.cluster_bootstrap``, plus the
    two-sided bootstrap p-value of the mean against 0 (docs/02)."""
    v = np.asarray(values, dtype=float)
    ok = np.isfinite(v)
    sym = [s for s, k in zip(symbols, ok) if k]
    v = v[ok]
    nan = {"mean": math.nan, "ci": [math.nan, math.nan], "p": math.nan, "n": int(v.size),
           "n_stocks": len(set(sym))}
    if v.size == 0:
        return nan
    stocks = sorted(set(sym))
    sums = np.array([v[[s == k for s in sym]].sum() for k in stocks])
    counts = np.array([sum(1 for s in sym if s == k) for k in stocks], dtype=float)
    mean = float(sums.sum() / counts.sum())
    if len(stocks) < 2:
        return {**nan, "mean": mean}
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(stocks), size=(reps, len(stocks)))
    boot = sums[idx].sum(axis=1) / counts[idx].sum(axis=1)
    lo, hi = np.quantile(boot, [(1 - level) / 2, (1 + level) / 2])
    return {"mean": mean, "ci": [float(lo), float(hi)], "p": bootstrap_p(boot), "n": int(v.size),
            "n_stocks": len(stocks)}


def bootstrap_p(reps) -> float:
    """``min(1, 2 min((#{d* <= 0} + 1)/(B + 1), (#{d* >= 0} + 1)/(B + 1)))``."""
    reps = np.asarray(reps, dtype=float)
    B = reps.size
    lo = (np.sum(reps <= 0) + 1) / (B + 1)
    hi = (np.sum(reps >= 0) + 1) / (B + 1)
    return float(min(1.0, 2 * min(lo, hi)))


def benjamini_hochberg(p, q: float = 0.05) -> np.ndarray:
    """Which hypotheses the BH step-up rule rejects at FDR ``q`` (NaN p: not tested)."""
    p = np.asarray(p, dtype=float)
    out = np.zeros(p.size, dtype=bool)
    ok = np.flatnonzero(np.isfinite(p))
    if ok.size == 0:
        return out
    order = ok[np.argsort(p[ok], kind="stable")]
    m = ok.size
    passed = p[order] <= q * np.arange(1, m + 1) / m
    if passed.any():
        out[order[: np.flatnonzero(passed)[-1] + 1]] = True
    return out


def spearman(x, y) -> float:
    from scipy.stats import spearmanr

    x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    ok = np.isfinite(x) & np.isfinite(y)
    if ok.sum() < 3 or np.ptp(x[ok]) == 0 or np.ptp(y[ok]) == 0:
        return math.nan  # undefined for a constant input
    return float(spearmanr(x[ok], y[ok]).statistic)


def spearman_cluster(symbols: list[str], x, y, reps: int = 2000, seed: int = 0, level: float = 0.95) -> dict:
    """Spearman over stock-days, with an interval from resampling stocks with all their days."""
    x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    ok = np.isfinite(x) & np.isfinite(y)
    sym = np.asarray(symbols)[ok]
    x, y = x[ok], y[ok]
    stocks = sorted(set(sym.tolist()))
    rho = spearman(x, y)
    if len(stocks) < 3:
        return {"rho": rho, "ci": [math.nan, math.nan], "n": int(x.size), "n_stocks": len(stocks)}
    members = [np.flatnonzero(sym == s) for s in stocks]
    rng = np.random.default_rng(seed)
    boot = np.empty(reps)
    for r in range(reps):
        pick = np.concatenate([members[i] for i in rng.integers(0, len(stocks), size=len(stocks))])
        boot[r] = spearman(x[pick], y[pick])
    lo, hi = np.nanquantile(boot, [(1 - level) / 2, (1 + level) / 2])
    return {"rho": rho, "ci": [float(lo), float(hi)], "n": int(x.size), "n_stocks": len(stocks)}
