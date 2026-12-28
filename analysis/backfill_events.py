#!/usr/bin/env python3
"""Backfill per-gameweek live data so there is more than one week to learn from.

The weekly pipeline only ever stages the gameweek it is publishing, which is right for a
brief and useless for a model: one row per player per week, for one week, is not a dataset.
This fills the warehouse with every finished gameweek of the current season, through the
same two SQL files the pipeline uses, so the analysis layer reads rows that arrived the
same way as the production ones.

    python3 analysis/backfill_events.py            # every finished gameweek
    python3 analysis/backfill_events.py --from 1 --to 6

Each call is one request to /event/{gw}/live/, retried with jitter the same way the
workflow does. A gameweek that is already staged is skipped, so running it twice costs
nothing and changes nothing.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import psycopg2
import psycopg2.extras
import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG = yaml.safe_load((ROOT / "config" / "pipeline.yml").read_text(encoding="utf-8"))


PLACEHOLDER = re.compile(r"\$(\d+)")


def bind(statement: str) -> str:
    """The SQL files use the $1..$n placeholders n8n expects; psycopg2 needs its own."""
    return PLACEHOLDER.sub(lambda m: f"%(p{m.group(1)})s", statement)


def connect():
    return psycopg2.connect(
        host=os.environ.get("PGHOST", "127.0.0.1"),
        port=int(os.environ.get("PGPORT", "5432")),
        user=os.environ.get("PGUSER", "fpl_app"),
        password=os.environ.get("PGPASSWORD", ""),
        dbname=os.environ.get("PGDATABASE", "fpl"),
        connect_timeout=10,
        application_name="fpl-backfill",
    )


def fetch(url: str) -> dict:
    """One request, retried with exponential backoff and full jitter."""
    retry = CONFIG["fpl"]["retry"]
    delay = retry["base_delay_ms"] / 1000
    last: Exception | None = None
    for attempt in range(1, retry["max_attempts"] + 1):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": CONFIG["fpl"]["user_agent"]})
            with urllib.request.urlopen(request, timeout=CONFIG["fpl"]["timeout_ms"] / 1000) as response:
                return json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            last = exc
            if attempt == retry["max_attempts"]:
                break
            time.sleep(delay + random.uniform(0, delay))
            delay *= 2
    raise SystemExit(f"gave up on {url}: {last}")


def finished_gameweeks(payload: dict) -> list[int]:
    return sorted(e["id"] for e in payload.get("events", []) if e.get("finished"))


def already_staged(conn, season: str, gameweek: int) -> bool:
    with conn.cursor() as cur:
        cur.execute("select 1 from stg.player_event where season = %s and gameweek = %s limit 1", (season, gameweek))
        return cur.fetchone() is not None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--from", dest="start", type=int, default=1)
    parser.add_argument("--to", dest="end", type=int, default=None)
    args = parser.parse_args()

    season = CONFIG["season"]
    base = CONFIG["fpl"]["base_url"].rstrip("/")
    bootstrap = fetch(f"{base}/bootstrap-static/")
    weeks = [gw for gw in finished_gameweeks(bootstrap) if gw >= args.start and (args.end is None or gw <= args.end)]
    if not weeks:
        print(json.dumps({"season": season, "staged": [], "reason": "no finished gameweek in range"}))
        return 0

    land_sql = bind((ROOT / "sql" / "10_land_raw.sql").read_text(encoding="utf-8"))
    stage_sql = bind((ROOT / "sql" / "22_stage_live.sql").read_text(encoding="utf-8"))
    staged: list[int] = []
    skipped: list[int] = []

    conn = connect()
    try:
        for gameweek in weeks:
            if already_staged(conn, season, gameweek):
                skipped.append(gameweek)
                continue
            body = fetch(f"{base}/event/{gameweek}/live/")
            raw = json.dumps(body, sort_keys=True)
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(land_sql, {
                    "p1": "event-live", "p2": season, "p3": gameweek, "p4": raw,
                    "p5": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "p6": 200, "p7": 1,
                })
                snapshot_id = cur.fetchone()["snapshot_id"]
                cur.execute(stage_sql, {"p1": snapshot_id, "p2": season, "p3": gameweek})
            conn.commit()
            staged.append(gameweek)
            print(f"staged gameweek {gameweek} from snapshot {snapshot_id} ({len(body.get('elements', []))} players)")
    finally:
        conn.close()

    print(json.dumps({"season": season, "staged": staged, "skipped": skipped,
                      "payload_sha256_of_bootstrap": hashlib.sha256(
                          json.dumps(bootstrap, sort_keys=True).encode()).hexdigest()}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
