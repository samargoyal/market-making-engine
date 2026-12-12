# Data

The engine runs out of the box on the synthetic generator (no download). For the
resume-grade result, use real order books. Full spec: `../docs/05-spec-data.md`.

Put downloads here (git-ignored):
```
data/raw/lobster/      LOBSTER message + orderbook CSVs
data/raw/databento/    Databento MBO files (.dbn)
data/raw/crypto/       recorded / downloaded crypto L2
data/processed/        anything you cache after cleaning
```

## Getting data

**Route in use: Nasdaq's free sample ITCH days, converted to LOBSTER format.**
Full details are in `docs/05-spec-data.md` (Tier 1.5). Run these in a
separate tools venv (`itch-book` is not an engine dependency):
```
pip install "itch-book[cli]==0.2.1"
itch2parquet fetch 20190730.BX_ITCH_50.gz --dir data/raw/itch
itch2parquet lobster data/raw/itch/20190730.BX_ITCH_50.gz data/raw/lobster --symbols AAPL,MSFT --levels 10
```
- **LOBSTER (samples, start here):** one-day files for AAPL/AMZN/GOOG/INTC/MSFT
  (levels 1/5/10). As of 2026-12-02 the old direct sample links no longer
  serve files; request them through lobsterdata.com (see `docs/05-spec-data.md`).
  Unzip the two CSVs into `data/raw/lobster/`. In `config.yaml`, set
  `data.source: lobster`, both paths and `levels`, then run
  `scripts/stylized_facts.py`.
- **Databento (real build, $125 free credits):** databento.com → sign up → API
  key → pull Nasdaq TotalView-ITCH **MBO** for a few symbol-days. MBO gives true
  queue position for the queue-carry fill model.
- **Crypto (free, unlimited, stress-test):** record Binance/Coinbase L2 over
  websocket (reuse Roostoo plumbing) or use CoinAPI/Kaggle LOB samples.

## Rules
- Never commit large/raw data (`.gitignore` already excludes these folders).
- Never execute code from a data directory; treat downloads as untrusted.
- Re-estimate `sigma` to each file (calibration cheatsheet in `../CLAUDE.md`).
