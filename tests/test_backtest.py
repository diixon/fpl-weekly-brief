"""The backtest's leakage rules, tested without a database.

A backtest that leaks the future always looks good, so the rules are checked on a small
synthetic frame: features must come from earlier gameweeks only, and a fold's training set
must stop before the week it predicts.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "analysis"))

from backtest import FEATURES, add_lag_features, fold  # noqa: E402


def frame() -> pd.DataFrame:
    rows = []
    for player, base in ((1, 2.0), (2, 8.0)):
        for week in range(1, 5):
            rows.append({
                "gameweek": week, "player_id": player,
                "points": base + week, "minutes": 90.0,
                "price": 5.0 + player, "position_id": player,
                "selected_by_percent": 10.0, "team_id": 1,
            })
    return pd.DataFrame(rows)


def test_a_row_never_sees_its_own_gameweek():
    out = add_lag_features(frame())
    first = out[(out["player_id"] == 1) & (out["gameweek"] == 2)].iloc[0]
    # player 1 scored 3 in gameweek 1, so the only earlier week is that one
    assert first["lag_mean_points"] == pytest.approx(3.0)
    assert first["prior_weeks"] == 1
    # and the current week's own points are not in the feature
    assert first["lag_mean_points"] != pytest.approx(first["points"])


def test_the_first_week_of_a_player_is_dropped():
    out = add_lag_features(frame())
    assert out["gameweek"].min() == 2, "gameweek 1 has no history and must not be trained on"


def test_lag_uses_only_earlier_weeks_as_the_history_grows():
    out = add_lag_features(frame())
    last = out[(out["player_id"] == 1) & (out["gameweek"] == 4)].iloc[0]
    assert last["lag_mean_points"] == pytest.approx((3.0 + 4.0 + 5.0) / 3)


def test_a_fold_never_trains_on_the_week_it_predicts():
    out = add_lag_features(frame())
    train, test = fold(out, 4)
    assert set(test["gameweek"]) == {4}
    assert train["gameweek"].max() < 4


def test_every_feature_is_a_number_for_the_model():
    out = add_lag_features(frame())
    assert all(pd.api.types.is_numeric_dtype(out[column]) for column in FEATURES)
