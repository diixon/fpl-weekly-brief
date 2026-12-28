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
| n8n workflow execution | **Live**, n8n 1.70.0, execution recorded, status success, 26 nodes |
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
