"""The correction pass: it must record a change once, and nothing when nothing changed.

The first version of this pass compared a numeric(5,1) column with a raw numeric as text,
so 11.7 and 11.7000000000000000 looked different and every run invented 691 "corrections"
for an unchanged payload. These tests exist so that cannot come back: the same payload run
twice has to write zero rows.

They run against a real PostgreSQL and use gameweek 98, which the pipeline never touches,
so nothing here disturbs the published weeks.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

import psycopg2
import pytest

ROOT = Path(__file__).resolve().parent.parent
# The .sql files use the $1..$n placeholders the n8n node expects; psycopg2 wants its own.
SQL = re.sub(r"\$(\d+)",
             lambda m: f"%(p{m.group(1)})s",
             (ROOT / "sql" / "21_corrections_player.sql").read_text(encoding="utf-8"))

SEASON = "2026/27"
GW = 98

DSN = dict(
    host=os.environ.get("PGHOST", "127.0.0.1"),
    port=int(os.environ.get("PGPORT", "5432")),
    user=os.environ.get("PGUSER", "fpl_app"),
    password=os.environ.get("PGPASSWORD", ""),
    dbname=os.environ.get("PGDATABASE", "fpl"),
)


def connect():
    return psycopg2.connect(**DSN, connect_timeout=5)


def element(player_id: int, price_pence: int, ownership: str = "5.0") -> dict:
    return {
        "id": player_id,
        "now_cost": price_pence,
        "status": "a",
        "news": "",
        "chance_of_playing_next_round": 100,
        "selected_by_percent": ownership,
    }


def land(conn, body: dict) -> int:
    """Store a payload the way sql/10_land_raw.sql does, and return its snapshot id."""
    raw = json.dumps(body, sort_keys=True)
    with conn.cursor() as cur:
        cur.execute(
            "insert into raw.api_snapshot (endpoint, season, gameweek, payload, payload_sha256,"
            " fetched_at, http_status, attempts) values ('bootstrap-static', %s, %s, %s, %s, now(), 200, 1)"
            " returning snapshot_id",
            (SEASON, GW, raw, hashlib.sha256(raw.encode()).hexdigest()),
        )
        return cur.fetchone()[0]


def stage(conn, player_id: int, price: str) -> None:
    """Stage one player row for gameweek 98, cloned from a real row so the foreign keys hold."""
    with conn.cursor() as cur:
        cur.execute("delete from stg.player where season = %s and gameweek = %s", (SEASON, GW))
        cur.execute(
            "insert into stg.player (season, gameweek, player_id, web_name, team_id, position_id,"
            " price, selected_by_percent, status, chance_of_playing_next)"
            " select season, %s, %s, web_name, team_id, position_id, %s, '5.0',"
            " 'a', 100"
            " from stg.player where season = %s and gameweek = 16 and player_id = %s",
            (GW, player_id, price, SEASON, player_id),
        )
        assert cur.rowcount == 1, "no source player row to clone; run the pipeline first"


def detect(conn, snapshot_id: int) -> list[tuple]:
    with conn.cursor() as cur:
        cur.execute(SQL, {"p1": snapshot_id, "p2": SEASON, "p3": GW, "p4": None})
        cur.execute(
            "select player_id, field, old_value, new_value from ops.correction"
            " where season = %s and gameweek = %s order by correction_id",
            (SEASON, GW),
        )
        return cur.fetchall()


@pytest.fixture()
def db():
    conn = connect()
    conn.autocommit = False
    with conn.cursor() as cur:
        cur.execute("delete from ops.correction where season = %s and gameweek = %s", (SEASON, GW))
        cur.execute("delete from stg.player where season = %s and gameweek = %s", (SEASON, GW))
        cur.execute("select player_id from stg.player where season = %s and gameweek = 16 limit 1", (SEASON,))
        row = cur.fetchone()
    if row is None:
        pytest.skip("the warehouse has no staged gameweek to clone a player row from")
    conn.commit()
    yield conn, row[0]
    conn.rollback()
    with conn.cursor() as cur:
        cur.execute("delete from ops.correction where season = %s and gameweek = %s", (SEASON, GW))
        cur.execute("delete from stg.player where season = %s and gameweek = %s", (SEASON, GW))
        cur.execute("delete from raw.api_snapshot where season = %s and gameweek = %s", (SEASON, GW))
    conn.commit()
    conn.close()


def test_an_unchanged_payload_writes_nothing(db):
    """The bug this test guards: 11.7 read as text next to 11.7000000000000000."""
    conn, player_id = db
    stage(conn, player_id, "11.7")
    snapshot = land(conn, {"elements": [element(player_id, 117)]})
    assert detect(conn, snapshot) == []
    conn.commit()


def test_a_changed_value_is_recorded_once_with_both_values(db):
    conn, player_id = db
    stage(conn, player_id, "9.5")
    snapshot = land(conn, {"elements": [element(player_id, 117)]})
    rows = detect(conn, snapshot)
    assert rows == [(player_id, "price", "9.5", "11.7")], rows
    conn.commit()


def test_running_the_pass_again_records_nothing_new(db):
    conn, player_id = db
    stage(conn, player_id, "9.5")
    first = land(conn, {"elements": [element(player_id, 117)]})
    recorded = detect(conn, first)
    assert len(recorded) == 1, recorded
    conn.commit()
    stage(conn, player_id, "11.7")  # what the staging upsert would have written
    # The same payload lands as the same snapshot (the identity key is the hash), so this is
    # the second run re-reading it, which is exactly the case that used to duplicate rows.
    assert detect(conn, first) == recorded, "the second run recorded the same change again"
    conn.commit()


def test_a_correction_must_actually_change_something(db):
    """The table refuses a row whose old and new values match, so a no-op cannot hide in it."""
    conn, player_id = db
    with pytest.raises(psycopg2.errors.CheckViolation):
        with conn.cursor() as cur:
            cur.execute(
                "insert into ops.correction (season, gameweek, player_id, source, field,"
                " old_value, new_value) values (%s, %s, %s, 'bootstrap', 'price', '5.0', '5.0')",
                (SEASON, GW, player_id),
            )
    conn.rollback()
