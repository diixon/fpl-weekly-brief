#!/usr/bin/env python3
"""A rolling-origin backtest of a simple points model, against a naive baseline.

The question this answers is narrow on purpose: given what a player had done up to the
week before, does a model beat "assume he repeats his average"? If it does not, the honest
answer is that the warehouse is not yet a forecasting product and the brief should not
pretend otherwise.

Leakage rules, which the test in tests/test_backtest.py enforces:
  * every feature for gameweek N is computed from gameweeks strictly before N;
  * the training set for the fold that predicts gameweek N contains only rows with
    gameweek < N;
  * the target (points in gameweek N) is never used as a feature, not even lagged by one
    for the same row.

Known limitation, stated rather than hidden: price, ownership and position come from the
most recent staging run, not from the week being predicted. They are attributes of the
player today, so the model is "current attributes plus form" and the backtest is optimistic
for a player whose price changed a lot during the season.

    python3 analysis/backtest.py             # writes analysis/results.json and analysis/report.md
    python3 analysis/backtest.py --folds 5   # a short window, for a quick run
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import psycopg2
import yaml
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, mean_squared_error
from sklearn.preprocessing import OneHotEncoder

ROOT = Path(__file__).resolve().parent.parent
CONFIG = yaml.safe_load((ROOT / "config" / "pipeline.yml").read_text(encoding="utf-8"))
OUT = ROOT / "analysis"


def connect():
    return psycopg2.connect(
        host=os.environ.get("PGHOST", "127.0.0.1"),
        port=int(os.environ.get("PGPORT", "5432")),
        user=os.environ.get("PGUSER", "fpl_app"),
        password=os.environ.get("PGPASSWORD", ""),
        dbname=os.environ.get("PGDATABASE", "fpl"),
        connect_timeout=10,
        application_name="fpl-backtest",
    )


QUERY = """
with latest_player as (
    select distinct on (player_id) player_id, price, position_id, selected_by_percent, team_id
      from stg.player
     where season = %(season)s
     order by player_id, gameweek desc
),
played as (
    select e.season, e.gameweek, e.player_id, e.points, e.minutes
      from stg.player_event e
     where e.season = %(season)s
)
select p.gameweek, p.player_id, p.points, p.minutes,
       lp.price, lp.position_id, lp.selected_by_percent, lp.team_id
  from played p
  join latest_player lp using (player_id)
 order by p.player_id, p.gameweek
"""


def add_lag_features(frame: pd.DataFrame) -> pd.DataFrame:
    """Pure feature step, so the leakage rules can be tested without a database."""
    frame = frame.copy()
    frame["points"] = frame["points"].fillna(0).astype(float)
    frame["minutes"] = frame["minutes"].fillna(0).astype(float)
    frame = frame.sort_values(["player_id", "gameweek"]).reset_index(drop=True)

    grouped = frame.groupby("player_id", sort=False)
    # shift(1) is what keeps the target out of its own features: for the row of gameweek N
    # these cover gameweeks 1..N-1 and nothing else.
    frame["prior_weeks"] = grouped.cumcount()
    frame["lag_mean_points"] = grouped["points"].apply(lambda s: s.shift(1).expanding().mean()).reset_index(level=0, drop=True)
    frame["lag_mean_minutes"] = grouped["minutes"].apply(lambda s: s.shift(1).expanding().mean()).reset_index(level=0, drop=True)
    frame["lag_last3_points"] = grouped["points"].apply(lambda s: s.shift(1).rolling(3, min_periods=1).mean()).reset_index(level=0, drop=True)
    frame["lag_played_rate"] = grouped["minutes"].apply(lambda s: (s.shift(1) > 0).expanding().mean()).reset_index(level=0, drop=True)
    return frame.dropna(subset=["lag_mean_points", "lag_mean_minutes", "lag_played_rate"])


def load(conn, season: str) -> pd.DataFrame:
    return add_lag_features(pd.read_sql(QUERY, conn, params={"season": season}))


FEATURES = ["lag_mean_points", "lag_mean_minutes", "lag_last3_points", "lag_played_rate",
            "price", "selected_by_percent"]


def fold(frame: pd.DataFrame, target: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    train = frame[frame["gameweek"] < target]
    test = frame[frame["gameweek"] == target]
    return train, test


def fit_predict(train: pd.DataFrame, test: pd.DataFrame, alpha: float):
    encoder = OneHotEncoder(handle_unknown="ignore", sparse_output=False)
    encoder.fit(train[["position_id"]])
    x_train = np.hstack([train[FEATURES].to_numpy(dtype=float), encoder.transform(train[["position_id"]])])
    x_test = np.hstack([test[FEATURES].to_numpy(dtype=float), encoder.transform(test[["position_id"]])])
    model = Ridge(alpha=alpha)
    model.fit(x_train, train["points"].to_numpy(dtype=float))
    return model.predict(x_test), model


def top_overlap(actual: np.ndarray, predicted: np.ndarray, k: int = 20) -> float:
    """Share of the real top k that the model also put in its top k."""
    if len(actual) < k:
        return float("nan")
    truth = set(np.argsort(-actual)[:k])
    guess = set(np.argsort(-predicted)[:k])
    return len(truth & guess) / k


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--folds", type=int, default=None, help="only the last N gameweeks")
    parser.add_argument("--alpha", type=float, default=None, help="ridge penalty; default from config")
    args = parser.parse_args()

    season = CONFIG["season"]
    alpha = args.alpha if args.alpha is not None else CONFIG["analysis"]["ridge_alpha"]
    conn = connect()
    try:
        frame = load(conn, season)
    finally:
        conn.close()

    gameweeks = sorted(frame["gameweek"].unique())
    if len(gameweeks) < 2:
        print(json.dumps({"error": "not enough gameweeks staged; run analysis/backfill_events.py first"}))
        return 1
    targets = [gw for gw in gameweeks if (frame["gameweek"] < gw).any()]
    if args.folds:
        targets = targets[-args.folds:]

    rows = []
    latencies = []
    for target in targets:
        train, test = fold(frame, target)
        if train.empty or test.empty:
            continue
        started = time.perf_counter()
        predicted, _ = fit_predict(train, test, alpha)
        latencies.append((time.perf_counter() - started) * 1000)
        actual = test["points"].to_numpy(dtype=float)
        baseline = test["lag_mean_points"].to_numpy(dtype=float)
        rows.append({
            "gameweek": int(target),
            "train_rows": int(len(train)),
            "test_rows": int(len(test)),
            "model_mae": round(float(mean_absolute_error(actual, predicted)), 4),
            "baseline_mae": round(float(mean_absolute_error(actual, baseline)), 4),
            "model_rmse": round(float(np.sqrt(mean_squared_error(actual, predicted))), 4),
            "baseline_rmse": round(float(np.sqrt(mean_squared_error(actual, baseline))), 4),
            "model_top20_overlap": round(float(top_overlap(actual, predicted)), 4),
            "baseline_top20_overlap": round(float(top_overlap(actual, baseline)), 4),
        })

    if not rows:
        print(json.dumps({"error": "no fold had both training rows and a test week"}))
        return 1

    model_mae = statistics.fmean(r["model_mae"] for r in rows)
    baseline_mae = statistics.fmean(r["baseline_mae"] for r in rows)
    model_top = statistics.fmean(r["model_top20_overlap"] for r in rows)
    baseline_top = statistics.fmean(r["baseline_top20_overlap"] for r in rows)
    wins = sum(1 for r in rows if r["model_mae"] < r["baseline_mae"])

    result = {
        "season": season,
        "generated_by": "analysis/backtest.py",
        "alpha": alpha,
        "folds": rows,
        "summary": {
            "folds": len(rows),
            "first_gameweek": rows[0]["gameweek"],
            "last_gameweek": rows[-1]["gameweek"],
            "model_mae": round(model_mae, 4),
            "baseline_mae": round(baseline_mae, 4),
            "mae_improvement_pct": round(100 * (baseline_mae - model_mae) / baseline_mae, 2),
            "folds_model_better": wins,
            "model_top20_overlap": round(model_top, 4),
            "baseline_top20_overlap": round(baseline_top, 4),
            "fit_p50_ms": round(statistics.median(latencies), 1),
            "fit_p95_ms": round(sorted(latencies)[max(0, int(0.95 * len(latencies)) - 1)], 1),
            "fit_max_ms": round(max(latencies), 1),
        },
        "limitations": [
            "price, ownership and position are the player's attributes today, not in the week being predicted",
            "the baseline is the player's own expanding mean points, which is a strong baseline for a "
            "low-scoring, high-variance target",
            "a short window: " + f"{len(rows)} folds over gameweeks {rows[0]['gameweek']}-{rows[-1]['gameweek']}",
            "no team-strength or fixture-difficulty features, which is where most of the signal is",
        ],
    }
    OUT.mkdir(exist_ok=True)
    (OUT / "results.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    (OUT / "report.md").write_text(render(result), encoding="utf-8")
    print(json.dumps(result["summary"], indent=2))
    return 0


def render(result: dict) -> str:
    """The markdown is generated from results.json, never typed, so it cannot drift."""
    s = result["summary"]
    lines = [
        "# Backtest report",
        "",
        "Generated by `analysis/backtest.py` from `analysis/results.json`. Do not edit by hand.",
        "",
        f"Season {result['season']}, {s['folds']} rolling folds over gameweeks "
        f"{s['first_gameweek']}-{s['last_gameweek']}, ridge alpha {result['alpha']}.",
        "",
        "| measure | model | baseline (player's own mean) |",
        "| --- | --- | --- |",
        f"| mean absolute error, points | {s['model_mae']} | {s['baseline_mae']} |",
        f"| share of the real top 20 also in the predicted top 20 | {s['model_top20_overlap']} | {s['baseline_top20_overlap']} |",
        "",
        f"The model beats the baseline on {s['folds_model_better']} of {s['folds']} folds, "
        f"an MAE improvement of {s['mae_improvement_pct']}% overall. "
        f"One fold fits in {s['fit_p50_ms']} ms at the median and {s['fit_p95_ms']} ms at p95.",
        "",
        "| gameweek | train rows | test rows | model MAE | baseline MAE | model top-20 overlap | baseline top-20 overlap |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in result["folds"]:
        lines.append(
            f"| {row['gameweek']} | {row['train_rows']} | {row['test_rows']} | {row['model_mae']} | "
            f"{row['baseline_mae']} | {row['model_top20_overlap']} | {row['baseline_top20_overlap']} |"
        )
    lines += ["", "## What this does not do", ""]
    lines += [f"- {item}" for item in result["limitations"]]
    lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    sys.exit(main())
