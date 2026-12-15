# 05 — Spec: real data sources and loaders

The engine must run on **real limit-order-book data**. Three tiers below; each
loader outputs the canonical market-state schema (`02-architecture.md`).

## Tier 1 — Databento (recommended real build)
- New users get **$125 in free API credits**; provides **Nasdaq TotalView-ITCH**
  historical data as **MBO (market-by-order)** — every individual order with its
  own ID. A single symbol-day of MBO is cheap against the credits.
- **Why MBO matters here:** with per-order IDs you reconstruct the **true queue
  position** rather than estimating it — this directly powers `QueueCarryFill`
  (`03-spec-fill-model.md`). This is the highest-fidelity free path.
- Sign up at databento.com, create an API key, pull e.g. AAPL/MSFT MBO for a few
  days. Schema: MBO events with `action` ∈ {Add, Cancel, Modify, Fill/Trade},
  `side`, `price`, `size`, `order_id`, timestamps.

### Loader to build: `mm_engine/databento.py :: load_databento_mbo(path, symbol, ...)`
Turn the MBO event stream into the canonical frame AND (optionally) expose true
queue state:
1. Maintain a live book from Add/Cancel/Modify/Trade events (per-order map).
2. At each event (or time bin), emit best_bid/ask + sizes + mid.
3. Aggregate per-step, per-side: `mo_*_vol` from Trade/Fill events (map aggressor
   side correctly), `*_add_vol` from Adds at the touch, `*_cancel_vol` from
   Cancels/Modifies at the touch.
4. Optional high-fidelity mode: because you have order IDs, `QueueCarryFill` can
   use the ACTUAL size ahead of a hypothetical order placed at the touch at time
   `t`, instead of the proportional-cancel approximation. Provide a hook for this.
   **Built in Stage 3 for LOBSTER-format files** (the route in use):
   `lob.load_lobster_order_flow` → `lob.OrderFlow` → `QueueCarryFill` order
   mode (docs/03). A Databento loader would emit the same `OrderFlow`.
Use the official `databento` Python client; keep the raw download under
`data/raw/` (git-ignored).

## Tier 1.5 — Nasdaq's free sample ITCH days → LOBSTER format (the route in use)
- Nasdaq publishes whole sample days of TotalView-ITCH 5.0 at
  emi.nasdaq.com/ITCH (Nasdaq, BX and PSX; BX days are the smallest).
- The third-party `itch-book` package (MIT; `pip install "itch-book[cli]"`)
  replays a day and writes LOBSTER-format files. Install it in a separate
  tools venv: it converts data, so it is **not** an engine dependency.
  ```
  itch2parquet list
  itch2parquet fetch 20190730.BX_ITCH_50.gz --dir data/raw/itch     # md5-checked
  itch2parquet lobster data/raw/itch/20190730.BX_ITCH_50.gz data/raw/lobster \
      --symbols AAPL,MSFT --levels 10
  # the main Nasdaq book (the Stage 2 acceptance data): 3.66 GB, no checksum
  itch2parquet fetch 07302019.NASDAQ_ITCH50.gz --dir data/raw/itch
  gzip -t data/raw/itch/07302019.NASDAQ_ITCH50.gz
  itch2parquet lobster data/raw/itch/07302019.NASDAQ_ITCH50.gz data/raw/lobster/nasdaq \
      --symbols AAPL,MSFT --levels 10 --date 2019-07-30
  ```
- The main-venue files keep the BX names, so they go in their own folder.
  The main-venue file name is MMDDYYYY, so `--date` is passed explicitly.
- The export's conventions differ from strict LOBSTER in two places, and
  `load_lobster` handles both (docs/02, `lob`):
  1. **Hidden executions:** direction is always +1, because Nasdaq no longer
     sends the side. The loader signs them by the quote rule instead.
  2. **Replace (U):** it becomes a deletion plus a submission, and BOTH rows
     carry the post-replace book. The loader treats the pair as one event.
- **Venue caveat:** a BX file is the BX book only, a small venue. It is not
  Nasdaq's book or the NBBO, so its spreads are wider and its depth thinner
  than the consolidated market's.
- **Checked on 2019-07-30 (AAPL, MSFT):**
  - **Download:** Nasdaq publishes no checksum for this file, so its gzip
    integrity was tested instead.
  - **Format:**
    - no header; 6 message columns and 40 orderbook columns, with equal row
      counts;
    - integer prices ×10000, all book prices whole cents;
    - times inside 09:30–16:00;
    - no cross (6) or halt (7) messages, since BX runs no auctions.
  - **Book replay:** every add, cancel, delete and visible execution changes
    the 10-level book by exactly its size on its direction's side, and never
    the other side.
  - **Book shape:** empty levels are ±9999999999 with size 0, always at the
    bottom. No locked or crossed rows.
  - **Replaces:** both rows of every replace pair are identical.
  - **Off-touch execution prints:** a handful of visible executions are ITCH
    "executed with price" messages. They print one tick through the displayed
    price (price-to-comply orders) while the displayed touch drains. The
    loader signs executions by direction, not price, so these are harmless.
  - **Hidden executions:** all print strictly inside BX's spread, some at
    sub-penny prices. Those are midpoint orders pegged to the NBBO, not to
    BX's mid, so quote-rule signing against BX's mid is noisier than on a
    consolidated book.

- **Main Nasdaq book, checked on 2019-07-30 (AAPL, MSFT):**
  - **Download:** 3,662,140,094 bytes; `gzip -t` passes. The conversion
    takes about a minute.
  - **Size:** AAPL 1,272,483 messages and MSFT 1,242,270, about 7–9× BX.
  - **Format and book shape:** as on BX, with no empty levels in the 10-level
    view and no locked or crossed rows. One opening cross (type 6) per
    symbol. The loader drops every step up to and including the cross's
    instant (and any halt through its resume): the pre-open book and the
    auction's executions are not continuous trading. On most stocks the cross
    is the file's first instant, so nothing is dropped; on 2019-07-30 TSLA
    loses 66 steps and BYND 15. Pre-file orders executed IN the cross print at
    the cross price, away from their displayed level (2019-07-30: AMD 1,
    FB 5, TSLA 1); the export checks locate the level they came off.
  - **Book replay:** every add, cancel, delete and replace changes the book by
    exactly its size on its own side, and never the other side.
  - **Off-touch execution prints:** 627 AAPL and 678 MSFT visible executions,
    1.6% and 3.4% of visible volume. Every one drains the displayed touch
    on its own side and prints exactly one tick through it. The loader's
    flows and the depth audit are right. Only the market's Harris split,
    which books trades at the touch, is affected: +$0.0002 and +$0.0003 on its
    effective half-spread.
  - Those are price-to-comply orders: displayed at `p`, ranked non-displayed
    a tick better. They trade before `p`'s displayed queue, so the queue
    model decides "did the aggressor reach us" from the print price
    (`OrderFlow.print_price`). On AAPL, deciding it from the displayed price
    instead produced 249 false priority anomalies and 86 false fills.
  - **Midpoint execution prints:** PFE 1 on 2019-07-30; AAPL 11, MSFT 2 and
    MU 1 on 2019-08-30.
    - A displayed order at the touch executes at exactly the midpoint of a
      one-tick spread, a half cent: an ITCH "executed with price" message at
      a non-display price.
    - A hidden print of the same size and price follows at the same instant.
    - Rule 612 bars sub-penny quotes, not midpoint trades. So the export
      checks accept a visible execution at exactly the pre-execution midpoint
      and count it (`executions_at_midpoint`); any other off-grid price still
      fails.
    - Nobody hit the touch, so the loader counts the shares as a cancel at
      that side's touch, not as a market order. The rule covers any visible
      execution off the cent grid at $1 or more.
    - The queue model already decides from the print price, so such a print
      never fills us.
    - Until 2026-12-06 these prints failed the export checks, so PFE was
      excluded on 2019-07-30.
  - **Orders released at the open:** in the first seconds after the open,
    adds arrive with order numbers OLDER than adds already in the file.
    - Extent, on both days: AAPL, MSFT and TSLA for about 37 s (16,000–33,000
      adds); PFE and SPY for 1–4 s (30–44 adds); none after 9:30:37.
    - They look like orders entered before the open and released at it.
    - They trade with that older priority. On 2019-08-30 at 9:30:07, nine
      AAPL orders added at $210.45 after our ask executed before a pre-file
      order resting ahead of us.
    - So file position is not time priority in that window. The engine
      therefore rests no quote in the first 40 s after the open
      (`sim.open_hold`, docs/03 point 4).
    - Exposure: 2.5–3.4% of our fills fall in the first 40 s (AAPL, MSFT,
      TSLA, 2019-07-30). The time-of-day test, which drops the first 15 min,
      keeps the conclusion.
  - **Depth audit:** 0 violations on both symbols (2.36M and 2.34M eligible
    steps).

### Raw file manifest (the re-fetch record)
- Each main-venue day is at `https://emi.nasdaq.com/ITCH/Nasdaq%20ITCH/<file>`.
  `scripts/data/download_itch.sh "Nasdaq ITCH/<file>"` re-fetches it:
  resumable, and done only when the byte count matches and `gzip -t` passes.
- The sizes below match the server's Content-Length, checked 2026-12-15.
- The converted pairs are archived as Parquet under each day's
  `universe.lobster_dir` (`D:/mmdata/<date>/`). That archive includes the
  order-level message files.
- A day whose raw file is deleted re-runs from the archive with
  `scripts/run_universe.py --skip-convert`. Without that flag, the run stops
  because the raw file is missing.
- No raw file is deleted without the user's OK, file by file.

| day | file | bytes | raw file |
|---|---|---:|---|
| 2019-01-30 | `01302019.NASDAQ_ITCH50.gz` | 4,764,426,091 | deleted 2026-12-15 with the user's OK, after checks (a)–(c) below |
| 2019-03-27 | `03272019.NASDAQ_ITCH50.gz` | 5,510,131,732 | kept |
| 2019-07-30 | `07302019.NASDAQ_ITCH50.gz` | 3,662,140,094 | kept |
| 2019-08-30 | `08302019.NASDAQ_ITCH50.gz` | 4,075,649,457 | kept |
| 2019-10-18 | `S101819-v50.txt.gz` | 3,951,201,663 | kept |
| 2019-10-30 | `10302019.NASDAQ_ITCH50.gz` | 3,872,931,242 | kept |
| 2019-12-30 | `12302019.NASDAQ_ITCH50.gz` | 3,524,013,057 | kept |
| 2020-01-30 | `01302020.NASDAQ_ITCH50.gz` | 5,597,158,940 | kept |
| 2025-12-08 | `S120825-v50.txt.gz` | 8,775,891,119 | downloading |

- The BX day `20190730.BX_ITCH_50.gz` (391,242,214 bytes) came from
  `itch2parquet fetch`, which checks its md5. It is kept.
- **2019-01-30, the checks done before deletion:**
  - (a) All 47 listed stocks in the file passed the export checks with 0
    depth-audit violations. Their Parquet pairs were each read back in
    full; the message files carry order ids, and the row counts equal the
    checked counts. VXX, LK and BYND are not in the file's stock directory.
  - (b) No pending run reads the raw file. Every robustness, Stage 6–7, A–S
    and informedness-map script reads the archive.
  - (c) SHA-256
    `8c97b5b13bc451c012c2466fb7e258da134dab29aa47b67fe7b0088c78e870be`, for
    checking a re-fetch byte for byte. The server's Last-Modified is
    2019-01-31.

## Tier 2 — LOBSTER (zero-signup quick start)
- Reconstructed LOB for the entire NASDAQ universe, from Nasdaq TotalView-ITCH.
- **One-day sample** files (historically AAPL, AMZN, GOOG, INTC, MSFT at
  levels 1/5/10, 2012-06-21). Use these to get the pipeline green before
  spending Databento credits.
  - **Access changed (checked 2026-12-02).** lobsterdata.com is now a
    JavaScript app. The old direct links
    (`/info/sample/LOBSTER_SampleFile_<SYM>_2012-06-21_<L>.zip`) return the app
    shell, not a zip.
  - The only sample-download flow visible in the app is a request form (an
    email address plus proof of purchase, approved manually), which sends a
    time-limited link.
  - Get the files through the site yourself; tooling here does not fetch them.
- Format: paired `..._message_N.csv` and `..._orderbook_N.csv`. Prices in
  1e-4 dollars (integer). Message Type: 1 add, 2 partial-cancel, 3 delete,
  4 visible-execution, 5 hidden-execution, 7 halt. Direction (resting order):
  1 = bid side, -1 = ask side. Execution convention: a type-4 with Direction=-1
  (sell LO executed) is a BUYER-initiated trade (buy market order);
  Direction=+1 is a SELL market order.

### Loader to build: `mm_engine/lob.py :: load_lobster(message_path, orderbook_path, levels=5)`
- Read both CSVs, scale prices by 1e-4, take best bid/ask/sizes from level 1.
- `mo_buy_vol` = Σ size of type∈{4,5} with Direction=-1 per step; `mo_sell_vol` =
  type∈{4,5} with Direction=+1.
- `*_add_vol` from type 1, `*_cancel_vol` from types 2/3, filtered to the touch
  price and side. (Message file has OrderID → you can go order-level here too.)
- Optional `bin_events` to aggregate N events per step.
- Also provide `stylized_facts(df)`: spread/depth distributions and the
  order-sign autocorrelation (should decay slowly — long memory).
  Built as `mm_engine/stylized_facts.py`, which works with any loader.
- **Alignment (built):** orderbook row `k` is the state AFTER message `k`. So
  row `t`'s book is the orderbook row BEFORE step `t`'s first message. Each
  message is classified against the row before it, and message 0 only seeds
  the book. Full rules and the exact audit are in docs/02 (`lob`).
- "At the touch" means the pre-message best price on that side. A
  price-improving add opens a new level and is not a touch add.
- Hidden executions (type 5) count toward `mo_*_vol` because they are real
  aggressive volume. They consume no visible queue, which Stage 3's queue
  model must keep in mind.

## Tier 3 — Crypto L2 (free, unlimited, for stress-testing)
- Record live L2 from Binance/Coinbase over websocket (you have the Roostoo
  plumbing), or use downloadable samples (CoinAPI flat-file LOB samples; some
  Kaggle LOB datasets). Deribit/Bitstamp expose order-level data for true queues.
- Build `mm_engine/crypto.py` emitting the canonical schema. Crypto trades 24/7
  with deep books → ideal for hammering the engine on volume/vol the free equity
  samples can't provide.

## Recommended path
1. Pipeline green on a free **LOBSTER** sample (no signup).
2. Real build on **Databento MBO** (true queue position for `QueueCarryFill`).
3. **Crypto** as the stress-test and for walk-forward across many days.

## Rules
- Raw downloads → `data/raw/<source>/` (git-ignored). Processed → `data/processed/`.
- Never commit large data. Never execute code from a data directory.
- Always re-estimate `sigma` to the loaded file (calibration cheatsheet in CLAUDE.md).
