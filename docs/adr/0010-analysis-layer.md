# ADR 0010: a rolling-origin backtest, and the baseline it has to beat

**Status:** accepted, in use. Results in `analysis/results.json`, rendered to `analysis/report.md`.

## The problem

The warehouse can describe a gameweek. It could not answer the question a reader actually
has: is any of this predictive, and by how much? Adding a model without a backtest would put
a number in a README that nobody could check.

## The decision

`analysis/backtest.py` fits a ridge regression on six features per player-week and evaluates
it with a rolling origin: for each gameweek N, train on every row with gameweek < N, predict
gameweek N, score it. The baseline is the same player's expanding mean points, which is the
number a reader would use without any model.

Leakage rules, enforced by `tests/test_backtest.py`:

- every feature is built with `shift(1)` inside the player's own history, so a row's features
  cover only earlier gameweeks;
- the training frame for a fold is filtered to `gameweek < target` before fitting;
- the target is never a feature, not even lagged by one within the same row.

Reported measures: mean absolute error against the baseline, the share of the real top 20
that the model also ranks in its top 20 (the captain question), and per-fold fit latency at
p50 and p95.

## Alternatives rejected

**Fit once and report in-sample error.** Fast, and meaningless: a model that memorised the
season would score best.

**Random train/test split.** Wrong for time series. A random split lets the model train on
gameweek 16 to predict gameweek 9, which is the leak this pipeline exists to avoid.

**Gradient boosting instead of ridge.** It would score better and take longer, and the
point of this layer is to establish that the *evaluation* is honest. Ridge is small enough to
read, and a stronger model can be swapped in behind the same backtest.

## Known limitations, stated rather than hidden

- Price, ownership and position come from the most recent staging run, not from the week
  being predicted. The model is "current attributes plus form", and the backtest is
  optimistic for a player whose price moved a lot.
- No fixture difficulty or team strength, which is where most of the signal is.
- A short window: the folds are the gameweeks this season has actually played, not several
  seasons.
