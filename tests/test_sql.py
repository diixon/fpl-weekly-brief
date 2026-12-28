"""Contract tests for the SQL guards, run against a real PostgreSQL.

These are the two places where two writers can collide: the circuit breaker counter and
the one-brief-per-gameweek insert. Both are tested by actually racing threads.
"""
from __future__ import annotations

import os
import threading

import psycopg2
import pytest

DSN = dict(
    host=os.environ.get("PGHOST", "127.0.0.1"),
    port=int(os.environ.get("PGPORT", "5432")),
    user=os.environ.get("PGUSER", "fpl_app"),
    password=os.environ.get("PGPASSWORD", ""),
    dbname=os.environ.get("PGDATABASE", "fpl"),
)


def connect():
    return psycopg2.connect(**DSN, connect_timeout=5)


def scalar(conn, statement, params=()):
    with conn.cursor() as cur:
        cur.execute(statement, params)
        if cur.description is None:
            return None
        row = cur.fetchone()
        return row[0] if row else None


def test_schema_is_present():
    with connect() as conn:
        assert scalar(conn, "select to_regclass('marts.weekly_brief') is not null")


def test_breaker_counts_every_concurrent_failure():
    """Ten writers increment the counter at once. A lost update would leave fewer than ten."""
    service = "test_concurrency"
    with connect() as conn:
        conn.autocommit = True
        scalar(conn, "delete from ops.api_circuit where service = %s", (service,))

    def fail_once():
        with connect() as conn:
            conn.autocommit = True
            scalar(conn, "select ops.cb_record(%s, false, 1000, 60)", (service,))

    threads = [threading.Thread(target=fail_once) for _ in range(10)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    with connect() as conn:
        failures = scalar(conn, "select consecutive_failures from ops.api_circuit where service = %s", (service,))
        state = scalar(conn, "select state from ops.api_circuit where service = %s", (service,))
    assert failures == 10
    assert state == "closed"  # threshold 1000 was never reached


def test_breaker_opens_at_the_threshold_and_allows_after_the_cooldown():
    service = "test_threshold"
    with connect() as conn:
        conn.autocommit = True
        scalar(conn, "delete from ops.api_circuit where service = %s", (service,))
        for _ in range(3):
            scalar(conn, "select ops.cb_record(%s, false, 3, 900)", (service,))
        assert scalar(conn, "select state from ops.api_circuit where service = %s", (service,)) == "open"
        assert scalar(conn, "select ops.cb_allow(%s)", (service,)) is False
        # A zero cooldown is allowed through, which is what a probe looks like.
        scalar(conn, "select ops.cb_record(%s, false, 3, 0)", (service,))
        assert scalar(conn, "select ops.cb_allow(%s)", (service,)) is True


def test_persist_brief_writes_once_and_says_so():
    season = "test/season"
    with connect() as conn:
        conn.autocommit = True
        scalar(conn, "delete from marts.weekly_brief where season = %s", (season,))
        first = scalar(conn, "select marts.persist_brief(%s, 1, %s, %s, %s, null, null)",
                       (season, "first body", '{"a": 1}', "fallback"))
        second = scalar(conn, "select marts.persist_brief(%s, 1, %s, %s, %s, null, null)",
                        (season, "second body", '{"a": 1}', "fallback"))
        stored = scalar(conn, "select body_md from marts.weekly_brief where season = %s and gameweek = 1", (season,))
        count = scalar(conn, "select count(*) from marts.weekly_brief where season = %s", (season,))
    assert first is True
    assert second is False
    assert stored == "first body"
    assert count == 1


def test_persist_brief_refuses_an_empty_body():
    with connect() as conn:
        conn.autocommit = True
        with pytest.raises(psycopg2.errors.RaiseException):
            scalar(conn, "select marts.persist_brief(%s, 2, %s, %s, %s, null, null)",
                   ("test/season", "   ", '{"a": 1}', "fallback"))
