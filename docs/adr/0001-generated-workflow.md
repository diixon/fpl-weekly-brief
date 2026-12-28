# 0001 The workflow JSON is generated, not hand-edited

**Context.** The workflow embeds eleven SQL statements and five JavaScript blocks. Editing the
JSON by hand means the tests cover a copy of the logic the workflow no longer has.

**Decision.** `src/build_workflow.py` reads `config/pipeline.yml`, `sql/*.sql` and
`workflow/nodes/*.js` and writes `workflows/fpl_weekly_brief.json`. The JSON is a build
artifact, committed so a reader can import it without running Python.

**Alternatives rejected.** Hand-edited JSON with the SQL duplicated in `sql/` (two sources,
guaranteed drift). Reading SQL at runtime from a mounted volume with an Execute Command node
(puts a shell in the container and adds a failure mode).

**Consequences.** One place to change a query. A reviewer reading the JSON sees the real
statement, because the generator injects it verbatim.
