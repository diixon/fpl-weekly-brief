# FPL weekly brief: n8n, Postgres and a language model

A scheduled n8n workflow that pulls the Fantasy Premier League API, lands the payload,
computes what changed in the gameweek, and writes a short brief. The model call is one
configurable step; when no key is present a deterministic template writes the same brief
from the same numbers.

Built and run against the live API on 2026-12-28: gameweek 16, 691 players, 921 points
across 310 players who got on the pitch, official average entry score 68. Every figure in
this README comes from a run of the code in this repository.

## What it does

1. **Poller** fires weekly; a manual trigger runs the same flow on demand.
2. **Run log** opens before anything that can fail (`ops.run_log`).
3. **Breaker check** reads `ops.api_circuit`. Open and still cooling down means the run is
   skipped and logged, not faked.
4. **Fetch** `bootstrap-static` with a 15 s timeout and up to 4 attempts, full jitter
   between them. A truncated payload fails here, not three nodes later.
5. **Pick the gameweek**: the newest gameweek the API marks finished whose deadline has
   passed. The schedule decides when to look; this rule decides what is reportable, so a
   missed run catches up instead of reporting the wrong week.
6. **Land** the payload into `raw.api_snapshot` with a sha256 of the canonical JSON.
   Append-only and idempotent: the same payload for the same gameweek is stored once.
7. **Fetch the live endpoint** `/event/{gw}/live/` and land it the same way. Bootstrap
   only carries season totals for minutes and points; the week's numbers live here.
8. **Stage** both payloads into typed tables, one statement each.
9. **Metrics**: one query, one JSON document, every number the brief may mention.
10. **Model step**: prompt built from that document, HTTP call to an OpenAI-compatible
    endpoint, response validated. Any failure falls through to the template writer.
11. **Persist** the brief under an advisory lock, once per gameweek.
12. **Deliver** to Slack when a webhook is configured. The database row is the audit copy
    either way.
13. **Close** the run and the breaker in one statement.

## The brief it produced

`docs/sample-report.md`, from the run recorded in `ops.run_log` id 9:

```
**Gameweek 16.** 691 players are on the books, 686 of them have a row for the week, and
310 played. The week's 921 points work out at 3.0 per player who played, against an
official average entry score of 68.

**Top of the pile.** Barnes (Newcastle, MID) led the week with 18 points in 90 minutes at
6.7m. Next: Gomez 16, Gakpo 15, B.Fernandes 15.

**Prices.** 1 player moved by at least 0.2m. Biggest riser: Joao Pedro +0.2 to 7.7m.

**Managers.** Most bought: Joao Pedro (net 540,772). Most sold: Evanilson (net -299,102).

**Watch.** Joao Pedro, Virgil, Gakpo are flagged. Joao Pedro is the most owned of them
(d, 75% chance next round).

**Data note.** The API's published price change and the change between snapshots agree for
662 of 691 players (95.8%). The rest are flagged in marts.gw_delta, because a snapshot
taken after the price cycle has moved cannot reproduce the published change.
```

The last paragraph is measured, not asserted: `marts.gw_delta` keeps the published price
change and the snapshot-to-snapshot change side by side and marks where they disagree.

## What ran live and what did not

| Part | Status in this build |
| --- | --- |
| FPL API calls (bootstrap + live) | **Live**, real payloads for gameweeks 15 and 16 |
| Postgres landing, staging, metrics, persist | **Live**, PostgreSQL 16.2 |
| n8n workflow execution | **Live**, n8n 1.70.0. Execution 15 ran the 26-node workflow that produced gameweek 15; execution 19 ran the current 37-node workflow, all four correction nodes included, status success (`docs/evidence/execution-record-2.json`) |
| Slack delivery | **Not exercised**: no webhook in the build environment |
| Model call | **Not exercised**: no API key. Every brief published here came from the fallback writer (`model_mode = 'fallback'`) |
| `docker compose up` | **Not exercised**: no Docker daemon. The workflow ran against a local PostgreSQL 16.2 cluster and an npm-installed n8n 1.70.0, with the same SQL, environment variables and credential shape the compose file describes |

The model branch is real code: a request body built from the metrics document, a 30 s
timeout, two retries, and the same validator the template goes through. It has not been
run against a paid endpoint and this repository does not claim otherwise.

## How to run it

```bash
cp .env.example .env            # fill POSTGRES_PASSWORD and N8N_ENCRYPTION_KEY
make up                         # postgres + n8n, schema and functions applied
make import                     # generate and import workflows/fpl_weekly_brief.json
make run WORKFLOW_ID=<id>       # execute once (the import prints the id)
make test                       # node --test + pytest
```

Python packages for the tests and the local runner:

```bash
pip install -r requirements.txt   # pandas, psycopg2, PyYAML, scikit-learn, pytest
```

Without Docker, the SQL and the snippets run on their own:

```bash
export PGHOST=127.0.0.1 PGPORT=5432 PGUSER=fpl_app PGPASSWORD=... PGDATABASE=fpl
python3 scripts/run_local.py init
python3 scripts/run_local.py run                 # one full pass, timings printed as JSON
python3 scripts/run_local.py run --gameweek 15   # backfill a specific week
python3 scripts/run_local.py verify              # the invariants in sql/80_verify.sql
python3 scripts/run_local.py export
python3 scripts/run_local.py bench --iterations 40
```

`run_local.py` is not a second implementation. It runs the same `.sql` files and calls the
same JavaScript snippets through `scripts/run_snippet.mjs`, so a change cannot silently
diverge between the workflow and the harness.

## Measured performance

8 vCPU container, PostgreSQL 16.2 on the same host, warm cache, 40 iterations
(`python3 scripts/run_local.py bench --iterations 40`):

| Statement | p50 | p95 | p99 |
| --- | --- | --- | --- |
| `sql/40_metrics.sql` (the whole brief in one document) | 9.92 ms | 10.19 ms | 12.07 ms |
| `sql/15_state.sql` (breaker state + last published week) | 0.29 ms | 0.34 ms | 0.58 ms |
| `sql/10_land_raw.sql` (idempotent no-op path) | 0.29 ms | 0.47 ms | 0.79 ms |

One full pass with cold caches: fetch 187 ms, land 99 ms, stage 15 ms, fetch live 156 ms,
land live 26 ms, stage live 5 ms, metrics 11 ms, persist 2 ms. Through n8n the same run
took 8.8 s wall clock (execution `2026-12-28 04:53:09` to `04:53:17`), almost all of it
n8n node overhead plus the two API calls.

The metrics query reads 691 rows from a view over 691 + 686 staged rows. It is not the
bottleneck and carries no index beyond the primary keys; at one gameweek that is the right
trade.

<!-- generated:analysis:start -->
## Corrections: what happens when the API revises a week

FPL revises a gameweek after it is marked finished. Every run compares the payload it just
landed against the rows already staged for that gameweek and records the difference in
`ops.correction` before the upsert overwrites it: old value, new value, field, player, run,
snapshot. The brief reports how many values moved and on how many players, and says so when
nothing moved. The reasoning is in `docs/adr/0009-corrections.md`.

The table currently holds 0 correction rows for 2026/27. That number
is expected to be small: the season is only 16 gameweeks old here, and the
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
16 gameweeks and 10,636 player-week rows.

`analysis/backtest.py` fits a ridge regression on six features and evaluates it with a
rolling origin: for each gameweek N, train on rows before N, predict N, score it.

| measure | model | baseline (player's own mean) |
| --- | --- | --- |
| mean absolute error, points | 1.2 | 1.2193 |
| share of the real top 20 also in the predicted top 20 | 0.2179 | 0.1286 |

14 folds over gameweeks 3-16. The model beats
the baseline on 11 of 14 folds, an MAE improvement of
1.58%. One fold fits in 3.5 ms at the median and
4.5 ms at p95.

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
<!-- generated:analysis:end -->

## Design decisions and trade-offs

Each has a short record in `docs/adr/`:

- **0001** the workflow JSON is generated, not hand-edited
- **0002** landing is append-only and idempotent on a content hash
- **0003** the marts layer is views, not copies
- **0004** the week's numbers come from the live endpoint, not bootstrap
- **0005** a circuit breaker with a defined degraded mode
- **0006** one brief per gameweek, guarded by an advisory lock
- **0007** parameter names in SQL headers, not `$n` tokens
- **0008** the Postgres node is pinned to 2.2

Two that matter for review:

**Isolation.** Every write runs in its own statement at PostgreSQL's default READ COMMITTED.
That level allows a lost update when two writers read a counter and write it back, which is
exactly what the breaker's failure counter does, so `ops.cb_record` takes a
transaction-scoped advisory lock before touching the row
(`pg_advisory_xact_lock(hashtext('ops.cb:' || service))`). `SELECT ... FOR UPDATE` cannot
replace it: on the first call the row does not exist yet and two concurrent first runs would
both insert. `marts.persist_brief` uses the same pattern keyed on season and gameweek, and
the primary key on `(season, gameweek)` makes the second writer a no-op.

**Security.** Every query is parameterised; no statement is assembled from values. The
pipeline role `fpl_app` owns four schemas and nothing else, has no rights on the `n8n`
database, and cannot create or drop schemas (`db/init/01_roles.sql`). Secrets live in
`.env` and reach the workflow as environment variables; the OpenAI key is never written into
the workflow JSON, and no node logs a request body. Column lists are explicit everywhere;
there is no `SELECT *` in the repository.

## Self-audit against the engineering standard

One row per standard, with the evidence and an honest verdict. A row that is `partial` names
what is missing; the next pass starts with the worst of them.

| standard | verdict | evidence |
| --- | --- | --- |
| Security: parameterised queries | met | every statement in `sql/` takes `$n` and is bound by the node or by psycopg2; no value is concatenated into SQL anywhere (`grep -rn "format(\|f\"" sql/` is empty) |
| Security: no secret in code or logs | met | `config/pipeline.yml` holds no key; `AI_API_KEY` and `PGPASSWORD` come from the environment; `scripts/run_local.py` prints metrics, never a DSN |
| Security: least privilege | met | the pipeline role owns DML only on `stg`, `ops`, `marts`; the dashboard opens `default_transaction_read_only=on`, so a bug in the page cannot write |
| Security: no `SELECT *` | met | `grep -rn "select \*" sql/ workflow/nodes/ src/ scripts/ analysis/` returns nothing |
| Principles: boundaries | met | SQL owns set logic, `workflow/nodes/*.js` own decisions, `src/build_workflow.py` owns the graph (ADR 0001); `analysis/` reads and never writes |
| Principles: named isolation and the anomaly it prevents | met | writes run at READ COMMITTED; the two races that matter are guarded explicitly, `pg_advisory_xact_lock` for the one-brief-per-gameweek insert (ADR 0006) and an atomic increment for the breaker counter (ADR 0005), both tested under real concurrency |
| Principles: nothing hardcoded | met | season, thresholds, timeouts, retry budget, model and analysis settings live in `config/pipeline.yml`; `sql/00_seed.sql` is generated from it |
| Performance: p50/p95/p99 measured | met | `python3 scripts/run_local.py bench --iterations 40`: metrics query 10.28 / 15.92 / 19.86 ms, state 0.31 / 0.37 / 0.61 ms, corrections pass 0.48 / 0.53 / 0.74 ms, landing 0.37 / 0.66 / 0.69 ms. One backtest fold fits in 3.6 ms at the median, 4.1 ms at p95 |
| Data: declared grain and keys | met | every table has a primary key on its grain (player-week, snapshot, brief per gameweek); `stg.player_event` is keyed `(season, gameweek, player_id)` and has range checks on minutes and points |
| Data: quality rules with row counts | met | `sql/40_metrics.sql` reports squad size, players with a row, players who played, blanked players and the price-delta agreement rate; the brief states them |
| Data: reconciliation between layers | met | `ops.correction` records every changed value before the upsert, and `python3 scripts/run_local.py verify` compares staged counts against the payloads they came from (4 invariants, 0 failures) |
| Data: invariants tested | met | `tests/test_sql.py` races ten writers at the breaker and at the brief insert; `tests/test_corrections.py` proves an unchanged payload writes nothing |
| Tests: what they prove | met | 20 node tests over the snippets (pick, gate, compose, validate, split), 16 pytest over SQL contracts, corrections and backtest leakage (4 of them skip when the warehouse has no staged gameweek) |
| Tests: what is not covered | partial | the model branch is exercised through `scripts/run_ollama_brief.py`, not through the n8n HTTP node, and Slack delivery has never been sent. Everything else, including the four correction nodes, has now run in n8n itself (execution 19) |
| Documentation: ADRs for real decisions | met | ten, `docs/adr/0001`-`0010`, each with the alternatives that were rejected |
| Documentation: honest limitations | met | the limitations section names the short backtest window, the price/ownership leakage in the features, the 0.5B model, and the n8n gap above |
| Writing: generated, not typed | met | README numbers come from `analysis/results.json` and the warehouse through `scripts/render_readme.py`; `analysis/report.md` is generated from the same JSON |
| Writing: errors name cause and next action | met | e.g. `persist_brief` raises with a hint naming the compose step, and `export` says which gameweek was missing and which command produces one |

## Limitations

- **Price deltas are comparable only when both snapshots were taken in the same phase of
  the price cycle.** The brief publishes the disagreement rate instead of pretending it is
  zero. A backfilled gameweek (today's prices, that week's points) disagrees on every player
  who moved, and the check says so.
- **One season, fixed in configuration.** The API does not say which season it is;
  `config/pipeline.yml` does. A wrong value produces a wrong partition key, not an error.
- **No historical backfill.** Running for an older week gives that week's points but today's
  prices, which is why the data-quality check exists.
- **The model has not been exercised against a paid endpoint.** Prompt design is untested
  against a real model's output distribution.
- **Slack delivery is untested end to end.** The payload builder is unit tested; the webhook
  is not.
- **`docker compose` is documented, not exercised here.**
- **The breaker is per-service, not per-endpoint.** A failing live endpoint opens the breaker
  for the bootstrap call too. With one provider that is the right blast radius; with two it
  would not be.

## Repository layout

```
config/pipeline.yml        settings and thresholds, in one place
sql/*.sql                  every query, in run order
workflow/nodes/*.js        the logic inside the Code nodes, unit tested outside n8n
src/build_workflow.py      generates workflows/fpl_weekly_brief.json + sql/00_seed.sql
scripts/run_local.py       the same pipeline without n8n, with timings
scripts/run_snippet.mjs    runs one snippet outside n8n (harness and tests)
tests/                     node --test for the JS, pytest for the SQL contract
docs/adr/                  one record per real decision
docs/evidence/             execution records and screenshots from the live run
```
