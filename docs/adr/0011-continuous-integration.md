# 0011 Continuous integration on GitHub Actions

**Context.** Three checks existed and only ever ran on the machine that built the pipeline:
`node --test` over the JavaScript snippets, `build_workflow.py --check` for drift between the
workflow JSON and its sources, and pytest over the SQL guards against a real PostgreSQL. A
change could break any of them and nothing would say so.

**Decision.** `.github/workflows/ci.yml` runs on every push to main and every pull request.
`lint` runs ruff with only E9 and F: syntax errors, undefined names, unused names. `snippets`
runs the node tests and the drift check. `sql` starts a postgres:16 service container, creates
the `fpl_app` role, applies `00_schema.sql`, `05_functions.sql` and `00_seed.sql` through
`scripts/run_local.py init`, then runs pytest against it.

**Alternatives rejected.** A pre-commit hook, which runs only for whoever installed it and never
for a reviewer. SQLite for the SQL tests, which would prove nothing about the advisory locks and
the unique partial index those tests exist to check. Building the docker compose stack in CI,
which spends minutes per run on a schema that a service container holds in seconds.

**Consequences.** A change to the SQL now fails in CI instead of on the next local run. The SQL
job is the slow one, about a minute. It tests the schema the job creates, not the Docker image,
so `docker compose` stays documented rather than exercised.
