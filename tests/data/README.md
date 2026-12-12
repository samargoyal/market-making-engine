# Test data

Fictional, hand-made LOBSTER-format rows for round-trip tests. They are not
market data and not the source of any reported result.

`XMPL_hand_<name>_{message,orderbook}_3.csv`: a made-up $50 stock, 3 book
levels. The messages are written by hand in `tests/make_hand_excerpts.py`,
which also computes each orderbook row: the book after its message, starting
from a stated book, with both halves of a replace carrying the post-replace
book (the itch-book export's convention). Regenerate with
`.venv/Scripts/python tests/make_hand_excerpts.py tests/data`.

| Name | What it exercises |
|---|---|
| `open` | the thin book at the open (empty levels on both sides); touch adds and deletes on the ask; buys through hidden liquidity, then a visible execution clearing the ask; an improving ask deleted; a hidden sell below the mid |
| `replace` | sells at the bid; a partial cancel; a hidden execution exactly at the mid (unsigned); a price-improving replace whose halves share one book row |
| `comply` | an execution printed a tick through the displayed bid (price-to-comply), signed by direction |

Used by `tests/test_lob_hand_excerpt.py`. The same edge cases on REAL rows
(Nasdaq BX, AAPL, 2019-07-30) are checked by `tests/test_lob_real_excerpt.py`,
which slices them from the licensed file when it is present locally and
skips otherwise. Real rows are not committed.
