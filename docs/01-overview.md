# 01 — Overview: what you're building, and why

## The premise
A market maker continuously posts a **bid** (buy price) and an **ask** (sell
price) and earns the **spread** between them. Quoting is profitable but exposes
you to two specific dangers, and this whole project is a machine for handling
both honestly:

- **Inventory risk** — your buys and sells don't net out instantly, so you end up
  holding a position you didn't choose. Long 40 shares into a price drop loses
  money regardless of the spread you earned.
- **Adverse selection** — whoever trades against your quote often knows more than
  you. When informed traders buy, *your ask is what they lift* — right before the
  price rises. You "won" the trade and lost money.

A mid-frequency MM firm is paid to manage exactly these. Demonstrating that you
understand them — on real data, with honest accounting — is the point.

## The pipeline (six stages as designed)

Stages 0–3 (steps 1–3 below and the two-part PnL attribution) were frozen
from 2026-12-05 to 12-13 for robustness work. From 2026-12-13 the toxicity
response (4), the signal (5), walk-forward validation (6) and a nonlinear
inventory unwind (7) are built in order, each a config option OFF by default.

1. **Reconstruct the order book** from the raw message feed and verify it behaves
   like a real market (the *stylized facts*: spread/depth distributions, and the
   long-memory persistence of order flow). Proof you understand the data before
   trading on it. (Bouchaud)

2. **Decide where to quote** with Avellaneda–Stoikov: a *reservation price* (fair
   value tilted by your inventory — long ⇒ quote lower to shed, short ⇒ quote
   higher) and an *optimal spread width*. (Cartea, stochastic control)

3. **Model fills realistically** — the part most projects fake. You don't trade at
   the midpoint for free; you join a **queue** at a price and fill only when
   enough volume arrives to clear the orders ahead of you. (Bouchaud, queue
   mechanics) See `03-spec-fill-model.md`.

4. **Detect toxic flow and decompose the spread** — when trade flow turns
   one-sided (likely informed), widen or pull quotes; then measure how much
   adverse selection ate your edge via Harris's effective vs. realized spread.
   (Harris)

5. **Add a signal** — a short-horizon predictor of the next move (microprice /
   order-book imbalance) that nudges fair value so you lean the right way. This is
   where systematic-signal skill becomes "signal-driven quoting" — the
   differentiator.

6. **Attribute the PnL** — conceptually, profit is *spread captured −
   adverse-selection cost − inventory cost*. The accounting identity is
   two-part: `total = spread_capture + inventory_holding_pnl`, and it reconciles
   to zero. Adverse selection lives inside the inventory term and is measured
   separately with Harris's effective vs. realized spread. That reconciliation is
   the proof the accounting is internally consistent (it checks bookkeeping,
   not whether a fill price was achievable; see `06-testing.md`).

Two upgrades turn this from a demo into something a desk would trust:
- **Multi-step queue position** (`03-spec-fill-model.md`) — true queue-reactive fills.
- **Walk-forward validation** (`04-spec-walkforward.md`) — out-of-sample honesty.
