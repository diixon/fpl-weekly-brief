#!/usr/bin/env python3
"""Produce one brief with a real local model, through the same prompt and validator.

This is the live branch of the pipeline, exercised against Ollama instead of a hosted API.
It uses workflow/nodes/build_prompt.js to build the request and workflow/nodes/compose.js to
validate the answer, so the model output is judged by exactly the code that judges it in
production. The result is written to docs/evidence/ollama-run.json; nothing here touches
marts.weekly_brief, because a model run on a laptop is not a published week.

    python3 scripts/run_ollama_brief.py --model qwen2.5:0.5b
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import psycopg2
import psycopg2.extras
import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG = yaml.safe_load((ROOT / "config" / "pipeline.yml").read_text(encoding="utf-8"))
EVIDENCE = ROOT / "docs" / "evidence"
PLACEHOLDER = re.compile(r"\$(\d+)")


def bind(statement: str) -> str:
    return PLACEHOLDER.sub(lambda m: f"%(p{m.group(1)})s", statement)


def metrics_for(season: str, gameweek: int) -> dict:
    conn = psycopg2.connect(
        host=os.environ.get("PGHOST", "127.0.0.1"), port=int(os.environ.get("PGPORT", "5432")),
        user=os.environ.get("PGUSER", "fpl_app"), password=os.environ.get("PGPASSWORD", ""),
        dbname=os.environ.get("PGDATABASE", "fpl"), connect_timeout=5,
    )
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(bind((ROOT / "sql" / "40_metrics.sql").read_text(encoding="utf-8")),
                        {"p1": season, "p2": gameweek, "p3": None})
            return cur.fetchone()["metrics"]
    finally:
        conn.close()


def snippet(steps: list[dict]) -> list:
    done = subprocess.run(["node", str(ROOT / "scripts" / "run_snippet.mjs")],
                          input=json.dumps({"steps": steps}), capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise SystemExit(f"snippet failed: {done.stderr.strip()}")
    return json.loads(done.stdout)["results"]


def call_model(url: str, payload: dict, timeout_s: float) -> dict:
    request = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"})
    started = time.perf_counter()
    with urllib.request.urlopen(request, timeout=timeout_s) as response:
        body = json.loads(response.read().decode("utf-8"))
    body["_elapsed_ms"] = round((time.perf_counter() - started) * 1000, 1)
    return body


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", default=CONFIG["model"]["ollama"]["model"])
    parser.add_argument("--gameweek", type=int, default=None)
    parser.add_argument("--url", default=CONFIG["model"]["ollama"]["base_url"])
    args = parser.parse_args()

    season = CONFIG["season"]
    conn = psycopg2.connect(
        host=os.environ.get("PGHOST", "127.0.0.1"), port=int(os.environ.get("PGPORT", "5432")),
        user=os.environ.get("PGUSER", "fpl_app"), password=os.environ.get("PGPASSWORD", ""),
        dbname=os.environ.get("PGDATABASE", "fpl"), connect_timeout=5,
    )
    with conn.cursor() as cur:
        cur.execute("select max(gameweek) from stg.player_event where season = %s", (season,))
        latest = cur.fetchone()[0]
    conn.close()
    gameweek = args.gameweek or latest
    metrics = metrics_for(season, gameweek)

    payload = snippet([{"fn": "buildPrompt", "args": {
        "metrics": metrics, "model": args.model, "maxWords": CONFIG["brief"]["max_words"]}}])[0]
    payload["model"] = args.model

    try:
        response = call_model(args.url.rstrip("/") + "/chat/completions", payload,
                              CONFIG["model"]["ollama"]["timeout_s"])
    except Exception as exc:  # noqa: BLE001 - the failure is the evidence
        print(json.dumps({"error": str(exc), "url": args.url}, indent=2))
        return 1

    composed = snippet([{"fn": "compose", "args": {
        "metrics": metrics, "mode": "live", "modelName": args.model, "item": response,
        "maxWords": CONFIG["brief"]["max_words"]}}])[0]

    record = {
        "season": season, "gameweek": gameweek, "model": args.model,
        "endpoint": args.url, "elapsed_ms": response.get("_elapsed_ms"),
        "prompt_messages": payload["messages"],
        "raw_answer": (response.get("choices") or [{}])[0].get("message", {}).get("content", ""),
        "usage": response.get("usage"),
        "validator": {"model_mode": composed["model_mode"], "word_count": composed["word_count"],
                      "fallback_reason": composed.get("fallback_reason")},
        "brief_md": composed["body_md"],
    }
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    (EVIDENCE / "ollama-run.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    (EVIDENCE / "ollama-brief.md").write_text(composed["body_md"] + "\n", encoding="utf-8")
    print(json.dumps({k: record[k] for k in ("model", "gameweek", "elapsed_ms", "usage", "validator")}, indent=2))
    print(composed["body_md"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
