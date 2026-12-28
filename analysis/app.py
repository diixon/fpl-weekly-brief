"""A small read-only dashboard over the warehouse.

Run it with:

    python3 analysis/backfill_events.py       # if the warehouse has only one week
    streamlit run analysis/app.py

Everything here reads from the same tables the pipeline writes, so what the page shows is
what the brief was built from, not a copy that can drift. The connection is opened in a
read-only transaction: a dashboard has no business writing to the warehouse, and this makes
that a property of the connection rather than a promise.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pandas as pd
import psycopg2
import streamlit as st
import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG = yaml.safe_load((ROOT / "config" / "pipeline.yml").read_text(encoding="utf-8"))


@st.cache_resource
def connect():
    conn = psycopg2.connect(
        host=os.environ.get("PGHOST", "127.0.0.1"),
        port=int(os.environ.get("PGPORT", "5432")),
        user=os.environ.get("PGUSER", "fpl_app"),
        password=os.environ.get("PGPASSWORD", ""),
        dbname=os.environ.get("PGDATABASE", "fpl"),
        connect_timeout=10,
        application_name="fpl-dashboard",
        options="-c default_transaction_read_only=on",
    )
    conn.autocommit = True
    return conn


@st.cache_data(ttl=60)
def gameweeks(season: str) -> list[int]:
    return pd.read_sql(
        "select distinct gameweek from stg.player_event where season = %(season)s order by gameweek desc",
        connect(), params={"season": season},
    )["gameweek"].tolist()


@st.cache_data(ttl=60)
def week(season: str, gameweek: int) -> pd.DataFrame:
    return pd.read_sql(
        """
        select e.player_id, p.web_name, p.position_id, p.price, e.minutes, e.points, e.bonus, e.bps
          from stg.player_event e
          join stg.player p
            on p.player_id = e.player_id and p.season = e.season
           and p.gameweek = (select max(gameweek) from stg.player where season = %(season)s)
         where e.season = %(season)s and e.gameweek = %(gameweek)s
        """,
        connect(), params={"season": season, "gameweek": gameweek},
    )


@st.cache_data(ttl=60)
def form(season: str) -> pd.DataFrame:
    return pd.read_sql(
        """
        select e.player_id, max(p.web_name) as web_name, e.gameweek, e.points, e.minutes
          from stg.player_event e
          join stg.player p on p.player_id = e.player_id and p.season = e.season
         where e.season = %(season)s
         group by e.player_id, e.gameweek, e.points, e.minutes
         order by e.gameweek
        """,
        connect(), params={"season": season},
    )


@st.cache_data(ttl=60)
def corrections(season: str) -> pd.DataFrame:
    return pd.read_sql(
        """
        select gameweek, source, field, old_value, new_value, detected_at
          from ops.correction where season = %(season)s
         order by correction_id desc limit 200
        """,
        connect(), params={"season": season},
    )


def main() -> None:
    season = CONFIG["season"]
    st.set_page_config(page_title="FPL warehouse", layout="wide")
    st.title("FPL weekly brief - warehouse view")
    st.caption(f"Season {season}. Read-only connection; the pipeline owns every write.")

    weeks = gameweeks(season)
    if not weeks:
        st.warning("No gameweek is staged yet. Run `python3 scripts/run_local.py run` first.")
        return

    chosen = st.sidebar.selectbox("Gameweek", weeks)
    frame = week(season, chosen)

    left, middle, right = st.columns(3)
    left.metric("Players with a row", f"{len(frame):,}")
    middle.metric("Played", f"{int((frame['minutes'].fillna(0) > 0).sum()):,}")
    right.metric("Points scored", f"{int(frame['points'].fillna(0).sum()):,}")

    st.subheader(f"Gameweek {chosen}: top scorers")
    top = frame.sort_values("points", ascending=False).head(15)
    st.bar_chart(top.set_index("web_name")["points"], height=320)

    st.subheader("Points against minutes")
    st.scatter_chart(frame, x="minutes", y="points", height=320)

    with st.expander("Player form across the season"):
        history = form(season)
        pick = st.selectbox("Player", sorted(history["web_name"].unique()))
        one = history[history["web_name"] == pick]
        st.line_chart(one.set_index("gameweek")["points"], height=260)

    with st.expander("Corrections recorded by the pipeline"):
        fixed = corrections(season)
        if fixed.empty:
            st.write("No correction has been recorded this season. Every snapshot so far agreed with the one before it.")
        else:
            st.dataframe(fixed, use_container_width=True)

    results = ROOT / "analysis" / "results.json"
    with st.expander("Backtest"):
        if results.exists():
            summary = json.loads(results.read_text(encoding="utf-8"))["summary"]
            st.write(
                f"{summary['folds']} folds, gameweeks {summary['first_gameweek']}-{summary['last_gameweek']}. "
                f"Mean absolute error {summary['model_mae']} against a baseline of {summary['baseline_mae']}."
            )
            st.json(summary)
        else:
            st.write("Run `python3 analysis/backtest.py` to produce a backtest.")


main()
