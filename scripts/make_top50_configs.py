"""Write one universe config per Phase 3 day: the FIXED top-50 list.

The list is fixed once, from the 2019-07-30 ITCH scan
(``outputs/nasdaq_symbols_2019-07-30_rows.csv``): the 50 symbols with the most
regular-session trades. It is not re-ranked per day, so a stock missing from a
later day's file is an excluded stock-day (with its reason), not a substitute.
BYND (the day-1 most traded name, a two-month-old IPO) is the stress case and is
reported separately, as in the 13-stock runs.

Each config copies the headline config (``configs/nasdaq_2019-07-30.yaml``):
same sizing, calibration and robustness settings. It changes only the universe
day, the symbols and where converted files and outputs go. Converted files are
archived as Parquet under ``D:/mmdata/<date>`` (outside the repo).

    .venv/Scripts/python scripts/make_top50_configs.py
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = REPO_ROOT / "configs" / "nasdaq_2019-07-30.yaml"
TABLE = REPO_ROOT / "outputs" / "nasdaq_symbols_2019-07-30_rows.csv"
OUT = REPO_ROOT / "configs" / "top50"
ARCHIVE = "D:/mmdata"
TOP_N = 50
STRESS = ["BYND"]

# date -> (ITCH file, reference conversions compared byte for byte or None)
# The 2019-20 main-venue block (Nasdaq's sample ITCH days), in download order.
DAYS = {
    "2019-07-30": ("data/raw/itch/07302019.NASDAQ_ITCH50.gz", "data/raw/lobster/nasdaq_universe"),
    "2019-08-30": ("data/raw/itch/08302019/08302019.NASDAQ_ITCH50.gz",
                   "data/raw/lobster/nasdaq_universe_2019-08-30"),
    "2019-12-30": ("data/raw/itch/12302019/12302019.NASDAQ_ITCH50.gz", None),
    "2019-10-30": ("data/raw/itch/10302019/10302019.NASDAQ_ITCH50.gz", None),
    "2019-10-18": ("data/raw/itch/S101819-v50/S101819-v50.txt.gz", None),
    "2019-01-30": ("data/raw/itch/01302019/01302019.NASDAQ_ITCH50.gz", None),
    "2019-03-27": ("data/raw/itch/03272019/03272019.NASDAQ_ITCH50.gz", None),
    "2020-01-30": ("data/raw/itch/01302020/01302020.NASDAQ_ITCH50.gz", None),
}


# The recent-era spot check (December 2025), run only if the 2019-20 block is
# done in time. RENAMES maps a fixed-list name to the ticker it trades under on
# those days; a name that merged, was acquired or delisted is NOT mapped (a
# successor company is not the same stock) and is excluded with its reason.
RECENT_DAYS = {  # the 8 days approved for the block (docs/02); 2025-11-28, a half-day, skipped
    f"2025-12-{d}": f"data/raw/itch/S12{d}25-v50/S12{d}25-v50.txt.gz"
    for d in ("08", "09", "10", "11", "12", "16", "17", "18")
}
RENAMES = {"FB": "META"}  # Meta Platforms, ticker change of 2022-06-09
# Not mapped, pending the day's own stock directory: FISV (Fiserv traded as FI
# from 2023; run as FISV only if that ticker is Fiserv's on the day).
# Names gone by December 2025, dropped by name, not looked up by ticker (a
# reused ticker would be another company). Reasons from public corporate
# actions; check them before relying on this list.
RETIRED = {
    "MYL": "merged with Upjohn into Viatris (VTRS), 2020-11",
    "TVIX": "ETN delisted, 2020-07",
    "GRUB": "acquired by Just Eat Takeaway, 2021-06",
    "LK": "delisted from Nasdaq, 2020-06",
    "MDR": "delisted after Chapter 11, 2020",
    "WP": "acquired by FIS, 2019-07",
    "DISH": "merged into EchoStar, 2023-12",
    "BERY": "acquired by Amcor, 2025-04",
}
OWN_DAYS = ("2019-03-27",)  # days run again with their own top 50 (selection check)

# 2019-20 days on which a fixed-list name traded under another ticker. Renames
# of the SAME security only (docs/02): the Series B VXX note, the list's VXX
# (picked by 2019-07-30 trades), traded as VXXB until it took the VXX ticker
# on 2019-05-02. The original VXX note matured on 2019-01-30 and is not in
# that day's stock directory. User decision 2026-12-15.
DAY_RENAMES = {"2019-03-27": {"VXX": "VXXB"}}
# Why a listed name is excluded on a day, where the run's own reason (e.g.
# "not in the stock directory") does not say enough. Keyed by fixed-list name.
EXCLUSION_NOTES = {
    "2019-01-30": {
        "VXX": "VXXB (the same note) not checked: the raw file was deleted before the mapping "
               "decision and no stock-directory scan of this day exists; not re-downloaded",
    },
}


def universe_keys(text: str, ticker_map: dict[str, str], retired: dict[str, str] | None = None,
                  notes: dict[str, str] | None = None) -> str:
    """Insert ``ticker_map`` {day ticker: fixed-list name}, ``retired`` and
    ``exclusion_notes`` into the universe section (before archive_parquet);
    each only when non-empty."""
    for v in list((retired or {}).values()) + list((notes or {}).values()):
        if '"' in v or "\\" in v:
            raise ValueError(f"a reason must not contain quotes or backslashes: {v!r}")
    keys = ""
    if ticker_map:
        keys += ("  ticker_map: {" + ", ".join(f'"{k}": "{v}"' for k, v in ticker_map.items())
                 + "}   # day ticker: fixed-list name (renames only)\n")
    if retired:
        keys += ("  retired:                 # fixed-list names gone by this day: excluded, not replaced\n"
                 + "".join(f'    "{k}": "{v}"\n' for k, v in retired.items()))
    if notes:
        keys += ("  exclusion_notes:         # why a listed name is excluded on this day (fixed-list name)\n"
                 + "".join(f'    "{k}": "{v}"\n' for k, v in notes.items()))
    return text.replace("  archive_parquet: true", keys + "  archive_parquet: true", 1) if keys else text



def _rel(path: Path) -> Path:
    """The path relative to the repo, for the log (as is when outside it)."""
    try:
        return path.relative_to(REPO_ROOT)
    except ValueError:
        return path


def write_if_changed(path: Path, text: str) -> None:
    """Write a config only when its text changes: a run in progress re-reads its
    config in each per-symbol worker, so rewriting it, even with the same text,
    can hand a worker a half-written file."""
    if path.exists() and path.read_text(encoding="utf-8") == text:
        return
    path.write_text(text, encoding="utf-8")

def top_symbols(table: Path = TABLE, n: int = TOP_N) -> list[str]:
    """The n symbols with the most regular-session trades (ties: by symbol)."""
    t = pd.read_csv(table).sort_values(["rth_trades", "symbol"], ascending=[False, True])
    return list(t["symbol"].head(n))


def _set(text: str, section: str, key: str, value: str) -> str:
    """Replace the value of ``  key:`` inside the top-level ``section:``,
    keeping the line's comment."""
    start = re.search(rf"^{section}:.*$", text, re.M)
    if start is None:
        raise ValueError(f"no '{section}:' section in the template")
    nxt = re.search(r"^\S", text[start.end() + 1:], re.M)
    end = start.end() + 1 + nxt.start() if nxt else len(text)
    block = text[start.end():end]
    pattern = re.compile(rf"^(  {key}:[ ]*)([^#\n]*?)([ ]*#.*)?$", re.M)
    if len(pattern.findall(block)) != 1:
        raise ValueError(f"expected one '  {key}:' line in '{section}:'")
    block = pattern.sub(lambda m: f"{m.group(1)}{value}{m.group(3) or ''}", block)
    return text[:start.end()] + block + text[end:]



def yaml_list(symbols: list[str]) -> str:
    """A flow list of QUOTED tickers. Bare, YAML 1.1 reads ON, NO, Y, OFF ...
    as booleans: ON Semiconductor's ``ON`` became True, and str(True).upper()
    is TRUE, TrueCar's ticker, which then ran in its place."""
    return "[" + ", ".join(f'"{s}"' for s in symbols) + "]"

def config_text(template: str, date: str, itch: str, reference: str | None,
                symbols: list[str], notes: bool, stress: list[str] = STRESS,
                kind: str = "top50", table: str | None = None) -> str:
    """``kind`` "top50": the fixed list; "top50_own": that day's own top 50
    (the selection check), written to configs/top50_own and outputs/top50_own."""
    text = template
    what = (f"the FIXED top-{TOP_N} list by 2019-07-30 trades" if kind == "top50"
            else f"that day's OWN top-{TOP_N} list by its own trades (selection check)")
    head = (f"# Phase 3 universe day {date}: {what}\n"
            f"# (written by scripts/make_top50_configs.py from {TEMPLATE.name}; edit that, not this).\n"
            f"#   .venv/Scripts/python scripts/run_universe.py --config configs/{kind}/{date}.yaml "
            f"--itch-python PATH\n")
    text = head + re.sub(r"\A(#.*\n)+", "", text)
    u = "universe"
    text = _set(text, u, "itch_path", itch)
    text = _set(text, u, "date", f'"{date}"')
    text = _set(text, u, "symbols", yaml_list(symbols))
    text = _set(text, u, "stress_symbols", yaml_list(stress))
    if not notes:  # the AAPL earnings note belongs to 2019-07-30 only
        text = re.sub(r"^  notes:.*\n(    - .*\n)*", "  notes: []\n", text, flags=re.M)
    text = _set(text, u, "lobster_dir", f"{ARCHIVE}/{date}")
    text = _set(text, u, "reference_lobster_dir", reference or f"{ARCHIVE}/{date}/_no_reference")
    text = _set(text, u, "out_dir", f"outputs/{kind}/{date}")
    if table:
        text = _set(text, u, "symbol_table", table)
    text = text.replace(
        "  lobster_dir:", "  archive_parquet: true   # pack each converted pair as Parquet after its run\n"
        "  lobster_dir:", 1)
    text = _set(text, "robustness", "out_dir", f"outputs/{kind}/{date}/robustness")
    nxt = {"2019-07-30": "configs/top50/2019-08-30.yaml"}.get(date, "null") if kind == "top50" \
        else "null"
    text = _set(text, "robustness", "oos_config", nxt)
    # the Stage 4 sensitivity grid runs on the 13-stock basket only (docs/02)
    text = re.sub(r"^  toxicity_sensitivity:.*\n(    .*\n)*", "", text, flags=re.M)
    # so does the Stage 5 coefficient grid (docs/02)
    text = re.sub(r"^  signal_sensitivity:.*\n", "", text, flags=re.M)
    return text


def main(argv=None) -> int:
    """``--own-only``: write only configs/top50_own (leave the fixed-list
    configs alone, e.g. while a pipeline run is reading one)."""
    own_only = "--own-only" in (sys.argv[1:] if argv is None else argv)
    template = TEMPLATE.read_text(encoding="utf-8")
    ranked = top_symbols()
    symbols = [s for s in ranked if s not in STRESS]
    OUT.mkdir(parents=True, exist_ok=True)
    for date, (itch, reference) in ({} if own_only else DAYS).items():
        path = OUT / f"{date}.yaml"
        ren = DAY_RENAMES.get(date, {})
        text = config_text(template, date, itch, reference, [ren.get(s, s) for s in symbols],
                           date == "2019-07-30", stress=[ren.get(s, s) for s in STRESS])
        text = universe_keys(text, {new: old for old, new in ren.items()}, notes=EXCLUSION_NOTES.get(date))
        write_if_changed(path, text)
        print(f"{_rel(path)}: {len(symbols)} symbols + stress {STRESS}"
              + (f", renames {ren}" if ren else ""))
    for date, itch in ({} if own_only else RECENT_DAYS).items():
        day = [RENAMES.get(s, s) for s in symbols if s not in RETIRED]
        stress = [RENAMES.get(s, s) for s in STRESS]
        text = config_text(template, date, itch, None, day, False, stress=stress)
        text = universe_keys(text, {new: old for old, new in RENAMES.items()}, retired=RETIRED,
                             notes=EXCLUSION_NOTES.get(date))
        # Stage 6 within the December block: trained on December days only (docs/02)
        block = "[" + ", ".join(f'"configs/top50/{d}.yaml"' for d in RECENT_DAYS) + "]"
        text = re.sub(r"^(  oos_config:.*\n)", lambda m: m.group(1) + f"  walk_forward_configs: {block}"
                      "   # Stage 6 within the December block: no 2019-20 day trains a December day\n",
                      text, count=1, flags=re.M)
        path = OUT / f"{date}.yaml"
        write_if_changed(path, text)
        print(f"{_rel(path)}: recent-era spot check, renames {RENAMES}")
    # The selection check: a day before 2019-07-30 run with its OWN top 50
    # (from that day's itchscan table, when present). No stress case: every
    # name is ranked by that day's own trades.
    for date in OWN_DAYS:
        table = REPO_ROOT / "outputs" / f"nasdaq_symbols_{date}_rows.csv"
        if not table.is_file():
            print(f"configs/top50_own/{date}.yaml: not written, no {table.name} yet")
            continue
        own = top_symbols(table)
        itch, _ = DAYS[date]
        path = OUT.parent / "top50_own" / f"{date}.yaml"
        path.parent.mkdir(parents=True, exist_ok=True)
        write_if_changed(path, config_text(template, date, itch, None, own, False, stress=[],
                                           kind="top50_own", table=f"outputs/{table.name}"))
        print(f"{_rel(path)}: that day's own top {len(own)}; "
              f"{len(set(own) - set(ranked))} not in the fixed list")
    return 0


if __name__ == "__main__":
    sys.exit(main())
