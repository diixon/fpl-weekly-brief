#!/usr/bin/env python3
"""Run the pipeline without n8n, and time each step.

The workflow is the production path. This harness exists for two jobs:
  * develop and time the SQL on a laptop without Docker,
  * prove the SQL and the snippets agree with what the workflow does.
It calls the same .sql files and the same workflow/nodes/*.js snippets, so a change in
one place cannot silently diverge from the other.

    python3 scripts/run_local.py init      # schema, functions, seed
    python3 scripts/run_local.py run       # one full pass, timings printed as JSON
    python3 scripts/run_local.py verify    # the invariants in sql/80_verify.sql
    python3 scripts/run_local.py export    # write reports/<season>-gw<gw>.md
    python3 scripts/run_local.py bench     # percentile latency of the KPI queries
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import psycopg2
import psycopg2.extras
import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG = yaml.safe_load((ROOT / "config" / "pipeline.yml").read_text(encoding="utf-8"))


def connect():
    return psycopg2.connect(
        host=os.environ.get("PGHOST", "127.0.0.1"),
        port=int(os.environ.get("PGPORT", "5432")),
        user=os.environ.get("PGUSER", "fpl_app"),
        password=os.environ.get("PGPASSWORD", ""),
        dbname=os.environ.get("PGDATABASE", "fpl"),
        connect_timeout=10,
        application_name="fpl-weekly-brief-local",
    )


def sql(name: str) -> str:
    return (ROOT / "sql" / name).read_text(encoding="utf-8")


PLACEHOLDER = re.compile(r"\$(\d+)")


def bind(statement: str, params: tuple | None) -> tuple[str, dict]:
    """Translate the $1..$n placeholders the workflow uses into psycopg2 named ones.

    Named, not positional: sql/10_land_raw.sql refers to $1 twice, and a positional
    substitution would silently bind the second reference to the wrong value.
    """
    if not params:
        return statement, {}
    code = statement
    bound = {f"p{index}": value for index, value in enumerate(params, start=1)}
    return PLACEHOLDER.sub(lambda m: f"%(p{m.group(1)})s", code), bound


def query(conn, statement: str, params: tuple | None = None) -> list[dict]:
    text, bound = bind(statement, params)
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(text, bound)
        if cur.description is None:
            return []
        return [dict(row) for row in cur.fetchall()]


def run_script(conn, name: str) -> None:
    with conn.cursor() as cur:
        cur.execute(sql(name))
    conn.commit()


def snippet(steps: list[dict[str, Any]]) -> list[Any]:
    """Run workflow snippets through node, so there is one implementation of the logic."""
    completed = subprocess.run(
        ["node", str(ROOT / "scripts" / "run_snippet.mjs")],
        input=json.dumps({"steps": steps}),
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        raise SystemExit(f"snippet failed: {completed.stderr.strip()}")
    return json.loads(completed.stdout)["results"]


def timed(conn, label: str, statement: str, params: tuple, timings: dict) -> list[dict]:
    started = time.perf_counter()
    rows = query(conn, statement, params)
    elapsed_ms = (time.perf_counter() - started) * 1000
    timings[label] = round(elapsed_ms, 2)
    conn.commit()
    return rows


def model_mode() -> str:
    setting = os.environ.get("AI_MODE") or CONFIG["model"]["mode"]
    if setting == "live" or (setting == "auto" and os.environ.get("AI_API_KEY")):
        return "live"
    return "fallback"


def cmd_init(conn) -> None:
    for name in ("00_schema.sql", "05_functions.sql", "00_seed.sql"):
        run_script(conn, name)
        print(f"applied sql/{name}")


def cmd_run(conn, force_gameweek: int | None = None) -> None:
    season = CONFIG["season"]
    fpl = CONFIG["fpl"]
    breaker = CONFIG["circuit_breaker"]
    timings: dict[str, float] = {}
    summary: dict[str, Any] = {"season": season, "steps": {}}

    run_row = timed(conn, "run_start", sql("60_run_start.sql"),
                    ("fpl-weekly-brief", season, None, model_mode()), timings)[0]
    run_id = run_row["run_id"]

    state = timed(conn, "state", sql("15_state.sql"), (breaker["service"], season), timings)[0]["state"]
    summary["state"] = state

    if not state["breaker_allowed"]:
        query(conn, sql("61_run_finish.sql"),
              (run_id, "skipped", None, None, None, f"circuit open until {state['breaker_retry_after']}"))
        conn.commit()
        summary["status"] = "skipped"
        summary["reason"] = "circuit open"
        print(json.dumps(summary, indent=2, default=str))
        return

    started = time.perf_counter()
    try:
        fetched = snippet([{
            "fn": "fetchFpl",
            "args": {
                "url": fpl["base_url"].rstrip("/") + "/bootstrap-static/",
                "timeoutMs": fpl["timeout_ms"],
                "retry": fpl["retry"],
            },
        }])[0]
    except SystemExit as exc:
        query(conn, sql("63_failure.sql"),
              (breaker["service"], breaker["failure_threshold"], breaker["cooldown_seconds"],
               run_id, str(exc), None))
        conn.commit()
        summary["status"] = "failed"
        summary["reason"] = str(exc)
        print(json.dumps(summary, indent=2, default=str))
        raise
    timings["fetch"] = round((time.perf_counter() - started) * 1000, 2)

    if force_gameweek is not None:
        # Backfill: stage a gameweek the poller would not pick, for example to give the
        # snapshot-to-snapshot price check an earlier week to compare against. It uses the
        # live endpoint for that week, so the points are real; the prices are today's,
        # which is exactly what the data-quality check then reports.
        picked = {"gameweek": force_gameweek, "name": f"Gameweek {force_gameweek}", "deadline": None}
        gate = {"publish": True, "reason": f"backfill override for gameweek {force_gameweek}"}
        summary["backfill"] = True
    else:
        picked = snippet([{"fn": "pickGameweek", "args": {"payload": fetched["payload"]}}])[0]
        gate = snippet([{
            "fn": "shouldPublish",
            "args": {"gameweek": picked["gameweek"], "lastPublishedGameweek": state["last_published_gameweek"]},
        }])[0]
    summary["gameweek"] = picked
    summary["gate"] = gate

    if not gate["publish"]:
        query(conn, sql("61_run_finish.sql"), (run_id, "skipped", picked["gameweek"], None, fetched["attempts"], gate["reason"]))
        conn.commit()
        summary["status"] = "skipped"
        summary["steps"] = timings
        print(json.dumps(summary, indent=2, default=str))
        return

    gameweek = picked["gameweek"]
    landed = timed(conn, "land_raw", sql("10_land_raw.sql"),
                   ("bootstrap-static", season, gameweek, json.dumps(fetched["payload"]),
                    fetched["fetched_at"], fetched["http_status"], fetched["attempts"]), timings)[0]
    # Corrections are detected before staging overwrites the row: the pass compares this
    # snapshot with what was staged for the gameweek last time. A first run has nothing to
    # compare, so it writes nothing and ops.correction stays empty until a value moves.
    timed(conn, "corrections_player", sql("21_corrections_player.sql"),
          (landed["snapshot_id"], season, gameweek, run_id), timings)
    timed(conn, "stage", sql("20_stage.sql"), (landed["snapshot_id"], season, gameweek), timings)

    # The week's minutes and points come from the live endpoint: bootstrap-static only
    # carries season totals for those fields.
    started = time.perf_counter()
    live = snippet([{
        "fn": "fetchFpl",
        "args": {
            "url": f"{fpl['base_url'].rstrip('/')}/event/{gameweek}/live/",
            "timeoutMs": fpl["timeout_ms"],
            "retry": fpl["retry"],
            "required": ["elements"],
        },
    }])[0]
    timings["fetch_live"] = round((time.perf_counter() - started) * 1000, 2)
    live_landed = timed(conn, "land_raw_live", sql("10_land_raw.sql"),
                        ("event-live", season, gameweek, json.dumps(live["payload"]),
                         live["fetched_at"], live["http_status"], live["attempts"]), timings)[0]
    timed(conn, "corrections_event", sql("23_corrections_event.sql"),
          (live_landed["snapshot_id"], season, gameweek, run_id), timings)
    timed(conn, "stage_live", sql("22_stage_live.sql"), (live_landed["snapshot_id"], season, gameweek), timings)
    metrics_row = timed(conn, "metrics", sql("40_metrics.sql"), (season, gameweek, run_id), timings)[0]
    metrics = metrics_row["metrics"]

    mode = model_mode()
    prompt = snippet([{"fn": "buildPrompt", "args": {
        "metrics": metrics, "model": CONFIG["model"]["name"], "maxWords": CONFIG["brief"]["max_words"]}}])[0]

    item = None
    if mode == "live":
        # The live branch needs a key. Without one the run stops here rather than
        # pretending the model wrote the brief.
        raise SystemExit("AI_MODE resolves to live but AI_API_KEY is not set in this environment")

    composed = snippet([{"fn": "compose", "args": {
        "metrics": metrics, "mode": mode, "modelName": CONFIG["model"]["name"], "item": item,
        "maxWords": CONFIG["brief"]["max_words"]}}])[0]

    inserted = timed(conn, "persist", sql("50_persist.sql"),
                     (season, gameweek, composed["body_md"], json.dumps(metrics), composed["model_mode"],
                      composed["model_name"], landed["snapshot_id"]), timings)[0]["inserted"]

    timed(conn, "success", sql("62_success.sql"),
          (breaker["service"], breaker["failure_threshold"], breaker["cooldown_seconds"],
           run_id, gameweek, landed["snapshot_id"], fetched["attempts"]), timings)

    summary.update({
        "status": "succeeded" if inserted else "skipped-duplicate",
        "snapshot_id": landed["snapshot_id"],
        "inserted": inserted,
        "model_mode": composed["model_mode"],
        "word_count": composed["word_count"],
        "attempts": fetched["attempts"],
        "live_snapshot_id": live_landed["snapshot_id"],
        "retry_delays_ms": fetched["delays_ms"],
        "steps": timings,
    })
    (ROOT / "reports").mkdir(exist_ok=True)
    if inserted:
        (ROOT / "reports" / f"{season.replace('/', '-')}-gw{gameweek}.md").write_text(
            composed["body_md"] + "\n", encoding="utf-8")
        summary["report_path"] = f"reports/{season.replace('/', '-')}-gw{gameweek}.md"
    print(json.dumps(summary, indent=2, default=str))


def cmd_verify(conn) -> None:
    season = CONFIG["season"]
    latest = query(conn, "select max(gameweek) as gw from stg.event where season = $1", (season,))[0]["gw"]
    # Scoped to the gameweek being verified: a backfill of earlier weeks adds newer
    # snapshot rows for those weeks, and the newest row overall would then belong to the
    # wrong week and report a mismatch that is not there.
    snapshots = query(conn,
                      "select endpoint, max(snapshot_id) as id from raw.api_snapshot"
                      " where season = $1 and gameweek = $2 group by endpoint",
                      (season, latest))
    by_endpoint = {row["endpoint"]: row["id"] for row in snapshots}
    rows = query(conn, sql("80_verify.sql"),
                 (season, latest, by_endpoint.get("bootstrap-static"), by_endpoint.get("event-live")))
    failures = [row for row in rows if not row["ok"]]
    print(json.dumps({"checks": rows, "failures": failures}, indent=2, default=str))
    if failures:
        raise SystemExit(1)


# raw.api_snapshot, ops.run_log, ops.api_circuit and ops.delivery_log are left out on
# purpose: a second run is meant to add a snapshot, a run row and a delivery attempt.
# Everything listed here is derived from the payload and must come out identical.
CHECKSUM_TABLES = (
    "stg.team", "stg.position", "stg.event", "stg.player", "stg.player_event",
    "marts.weekly_brief", "ops.correction",
)


def cmd_checksum(conn) -> None:
    """Hash every row of the business tables, so two runs can be compared exactly.

    This is what the idempotency test uses: run the same gameweek twice, hash the
    warehouse after each, and require the hashes to match. A row count alone would miss
    a value that was updated in place, so each table's rows are ordered and hashed whole.
    """
    digests: dict[str, str] = {}
    for table in CHECKSUM_TABLES:
        rows = query(conn,
                     f"select md5(coalesce(string_agg(to_jsonb(t)::text, '|' order by to_jsonb(t)::text), '')) as h "
                     f"from {table} t")
        digests[table] = rows[0]["h"]
        conn.commit()
    combined = hashlib.sha256(json.dumps(digests, sort_keys=True).encode()).hexdigest()
    print(json.dumps({"tables": digests, "combined": combined}, indent=2, sort_keys=True))


def cmd_export(conn) -> None:
    season = CONFIG["season"]
    requested = os.environ.get("GW") or None
    rows = query(conn, sql("70_export.sql"), (season, int(requested) if requested else None))
    if not rows:
        raise SystemExit(f"no brief found for season {season}"
                         + (f" and gameweek {requested}" if requested else "")
                         + "; run `python3 scripts/run_local.py run` first, then export")
    row = rows[0]
    out = ROOT / "reports" / f"{season.replace('/', '-')}-gw{row['gameweek']}.md"
    out.parent.mkdir(exist_ok=True)
    out.write_text(row["body_md"] + "\n", encoding="utf-8")
    print(f"wrote {out.relative_to(ROOT)} ({row['model_mode']})")


def cmd_bench(conn, iterations: int) -> None:
    season = CONFIG["season"]
    latest = query(conn, "select max(gameweek) as gw from stg.event where season = $1", (season,))[0]["gw"]
    statements = {
        "metrics": (sql("40_metrics.sql"), (season, latest, None)),
        "state": (sql("15_state.sql"), (CONFIG["circuit_breaker"]["service"], season)),
        "corrections_player": (sql("21_corrections_player.sql"),
                               (None, season, latest, None)),
        "land_raw": (sql("10_land_raw.sql"), ("bootstrap-static", season, latest,
                                              json.dumps({"probe": True}), "2026-01-01T00:00:00Z", 200, 1)),
    }
    results: dict[str, Any] = {}
    for label, (statement, params) in statements.items():
        samples = []
        for _ in range(iterations):
            started = time.perf_counter()
            query(conn, statement, params)
            # Rolled back, not committed: the land_raw probe used to commit a {"probe": true}
            # snapshot into raw.api_snapshot, and verification then compared the warehouse
            # against that row. A benchmark measures the statement; it must not keep its work.
            conn.rollback()
            samples.append((time.perf_counter() - started) * 1000)
        samples.sort()
        results[label] = {
            "n": len(samples),
            "p50_ms": round(percentile(samples, 50), 2),
            "p95_ms": round(percentile(samples, 95), 2),
            "p99_ms": round(percentile(samples, 99), 2),
            "mean_ms": round(statistics.fmean(samples), 2),
        }
    print(json.dumps(results, indent=2))


def percentile(sorted_samples: list[float], pct: float) -> float:
    if not sorted_samples:
        return 0.0
    if len(sorted_samples) == 1:
        return sorted_samples[0]
    rank = (len(sorted_samples) - 1) * (pct / 100.0)
    lower = int(rank)
    upper = min(lower + 1, len(sorted_samples) - 1)
    weight = rank - lower
    return sorted_samples[lower] * (1 - weight) + sorted_samples[upper] * weight


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["init", "run", "verify", "export", "bench", "checksum"])
    parser.add_argument("--iterations", type=int, default=30)
    parser.add_argument("--gameweek", type=int, default=None,
                        help="backfill a specific gameweek instead of the newest unpublished one")
    args = parser.parse_args()

    conn = connect()
    try:
        if args.command == "init":
            cmd_init(conn)
        elif args.command == "run":
            cmd_run(conn, force_gameweek=args.gameweek)
        elif args.command == "verify":
            cmd_verify(conn)
        elif args.command == "export":
            cmd_export(conn)
        elif args.command == "bench":
            cmd_bench(conn, args.iterations)
        elif args.command == "checksum":
            cmd_checksum(conn)
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
