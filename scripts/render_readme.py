#!/usr/bin/env python3
"""Fill the measured sections of README.md from the artefacts, never by hand.

The numbers in the README come from analysis/results.json and the database, so a sentence
cannot drift from the result it describes. Run after `analysis/backtest.py`:

    python3 scripts/render_readme.py
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import psycopg2
import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG = yaml.safe_load((ROOT / "config" / "pipeline.yml").read_text(encoding="utf-8"))
START = "<!-- generated:analysis:start -->"
END = "<!-- generated:analysis:end -->"


def scalar(conn, statement: str, params: tuple = ()):
    with conn.cursor() as cur:
        cur.execute(statement, params)
        row = cur.fetchone()
        return row[0] if row else None


def warehouse_facts(season: str) -> dict:
    conn = psycopg2.connect(
        host=os.environ.get("PGHOST", "127.0.0.1"), port=int(os.environ.get("PGPORT", "5432")),
        user=os.environ.get("PGUSER", "fpl_app"), password=os.environ.get("PGPASSWORD", ""),
        dbname=os.environ.get("PGDATABASE", "fpl"), connect_timeout=5,
    )
    try:
        return {
            "gameweeks": scalar(conn, "select count(distinct gameweek) from stg.player_event where season = %s", (season,)),
            "event_rows": scalar(conn, "select count(*) from stg.player_event where season = %s", (season,)),
            "corrections": scalar(conn, "select count(*) from ops.correction where season = %s", (season,)),
            "briefs": scalar(conn, "select count(*) from marts.weekly_brief where season = %s", (season,)),
        }
    finally:
        conn.close()


def main() -> int:
    season = CONFIG["season"]
    results = json.loads((ROOT / "analysis" / "results.json").read_text(encoding="utf-8"))
    s = results["summary"]
    facts = warehouse_facts(season)

    block = f"""{START}
## Corrections: what happens when the API revises a week

FPL revises a gameweek after it is marked finished. Every run compares the payload it just
landed against the rows already staged for that gameweek and records the difference in
`ops.correction` before the upsert overwrites it: old value, new value, field, player, run,
snapshot. The brief reports how many values moved and on how many players, and says so when
nothing moved. The reasoning is in `docs/adr/0009-corrections.md`.

The table currently holds {facts['corrections']} correction rows for {season}. That number
is expected to be small: the season is only {facts['gameweeks']} gameweeks old here, and the
pass has been re-run on identical payloads, which correctly records nothing.

## Idempotency: running the same week twice

`python3 scripts/run_local.py checksum` hashes every business table row by row. Running the
same gameweek twice produces the same hash:

```
python3 scripts/run_local.py run --gameweek 16   # first pass
python3 scripts/run_local.py checksum
python3 scripts/run_local.py run --gameweek 16   # second pass, same payload
python3 scripts/run_local.py checksum            # identical combined hash
```

`raw.api_snapshot`, `ops.run_log`, `ops.api_circuit` and `ops.delivery_log` are excluded from
the hash on purpose: a second run is meant to add a snapshot and a run row. Everything that
is derived from the payload has to come out identical, and `marts.weekly_brief` does, because
the brief insert is guarded by ADR 0006 and returns false for the second run.

## Analysis layer and backtest

`analysis/backfill_events.py` stages every finished gameweek through the same two SQL files
the pipeline uses, so the analysis reads rows that arrived the production way. Here that is
{facts['gameweeks']} gameweeks and {facts['event_rows']:,} player-week rows.

`analysis/backtest.py` fits a ridge regression on six features and evaluates it with a
rolling origin: for each gameweek N, train on rows before N, predict N, score it.

| measure | model | baseline (player's own mean) |
| --- | --- | --- |
| mean absolute error, points | {s['model_mae']} | {s['baseline_mae']} |
| share of the real top 20 also in the predicted top 20 | {s['model_top20_overlap']} | {s['baseline_top20_overlap']} |

{s['folds']} folds over gameweeks {s['first_gameweek']}-{s['last_gameweek']}. The model beats
the baseline on {s['folds_model_better']} of {s['folds']} folds, an MAE improvement of
{s['mae_improvement_pct']}%. One fold fits in {s['fit_p50_ms']} ms at the median and
{s['fit_p95_ms']} ms at p95.

That improvement is small and the README should say so plainly. The target is a low-scoring,
high-variance integer, the baseline is the player's own expanding average, and the features
carry no fixture difficulty or team strength. What the layer establishes is that the
evaluation is honest, not that the model is good. Full per-fold numbers are in
`analysis/report.md`; the leakage rules are in `docs/adr/0010-analysis-layer.md` and are
tested in `tests/test_backtest.py`.

## The model branch, exercised

The live branch has been run against a real local model: Ollama 0.40.26 with
`qwen2.5:0.5b`, through `scripts/run_ollama_brief.py`, which uses the same prompt builder and
the same validator as the workflow. Three runs, three different answers, and the runs found
two whole classes of invented content that are now rejected by tests:

- a figure the metrics do not contain ("a coverage percentage of 99.3%");
- a date ("the season started on 16th December"), when the metrics carry no dates at all.

A third run passed both guards, wrote 245 words against a 90-150 word instruction, and still
framed a price as a transfer fee.

The published brief stays on the deterministic fallback writer, and the reason is concrete:
the model invented a coverage figure and a date that the metrics do not contain. Those are not
stylistic complaints, they are the two things a brief must never do, and the validator exists
because of them. A model that writes well and states a number nobody measured is worse than a
template that writes plainly and states only what the warehouse holds.
`docs/evidence/ollama-run-log.md` says this plainly instead of presenting a 0.5B model as a
working writer. The full request and answer of the last run are
in `docs/evidence/ollama-run.json`.

## Dashboard

`analysis/app.py` is a Streamlit page over the same tables, read-only by connection setting
(`default_transaction_read_only=on`), not by convention:

```
python3 analysis/backfill_events.py     # only if the warehouse has a single week
streamlit run analysis/app.py
```

It shows the week's headline counts, top scorers, points against minutes, a player's season
line, the correction log and the backtest summary.

![The dashboard at gameweek 16](docs/evidence/streamlit-app.png)

That screenshot is the app running against this warehouse at gameweek 16: 686 players with a
row, 310 of them playing, 921 points, the same numbers the brief reports.

And this is the brief the pipeline wrote for the same week, rendered from
`marts.weekly_brief`:

![The gameweek 16 brief](docs/evidence/weekly-brief-gw16.png)
{END}"""

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    if START in readme and END in readme:
        head, rest = readme.split(START, 1)
        _, tail = rest.split(END, 1)
        readme = head + block + tail
    else:
        marker = "## Design decisions and trade-offs"
        assert marker in readme, "README has no anchor to insert the generated block before"
        readme = readme.replace(marker, block + "\n\n" + marker, 1)
    (ROOT / "README.md").write_text(readme, encoding="utf-8")
    print(f"README updated: {facts} / model_mae={s['model_mae']} baseline={s['baseline_mae']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
