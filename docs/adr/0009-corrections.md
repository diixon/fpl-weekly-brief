# ADR 0009: record a correction before the upsert overwrites it

**Status:** accepted, in use.

## The problem

FPL revises a gameweek after it is marked finished. Provisional bonus becomes final, a goal
is reassigned, minutes are corrected. The pipeline stages with an upsert, so the second run
of a gameweek quietly replaced the number the first run had published, and the brief already
sent to Slack said something the warehouse no longer held. Nothing anywhere recorded that a
value had changed.

## The decision

Every run compares the payload it has just landed against the rows already staged for that
gameweek and writes the difference to `ops.correction` (season, gameweek, player, source,
field, old value, new value, run id, snapshot id) before staging overwrites anything.

- The player pass (`sql/21_corrections_player.sql`) compares price, status, news,
  chance of playing and ownership from the bootstrap payload.
- The event pass (`sql/23_corrections_event.sql`) compares points, minutes, bonus, bps,
  goals, assists and clean sheets from the live payload.
- Both run *before* their staging step. Afterwards the old value is gone and there is
  nothing left to compare against, which is the whole reason the order matters.
- `ops.correction` has `check (old_value is distinct from new_value)`, so a no-op row cannot
  be stored even if the comparison logic is wrong.
- `sql/40_metrics.sql` reports this run's corrections, and the brief says how many values
  moved and on how many players. When nothing moved it says that too, rather than staying
  silent and leaving the reader unsure whether the check ran.

## Alternatives rejected

**Keep every version of the staging row.** A slowly changing dimension would answer the
same question, but it doubles the table, every downstream query has to pick a version, and
the reader still cannot see *what* changed without diffing two wide rows. A narrow change
log is what an analyst actually reads.

**Compare against the previous raw snapshot instead of staged rows.** The raw snapshots are
append-only and already have a hash. But staging transforms fields (price is stored divided
by ten, ownership is cast), so comparing raw to raw would report a correction for every
player whenever the transform changed, and none of the transform's own bugs. Comparing
staged-to-incoming tests the numbers the warehouse actually serves.

**Rewrite the published brief when a correction lands.** One brief per gameweek is a
deliberate guarantee (ADR 0006): a second Slack message for the same week is worse than a
stale sentence, because it looks like a new result. Corrections are recorded, and the next
run reports the corrected number.

## The build-order hazard this exposed

The SQL is copied into the workflow JSON when `src/build_workflow.py` runs, so a workflow
built before an edit to `sql/` ships the old query. During this work that happened: the
workflow imported at 07:24 embedded the pre-fix comparison, a live n8n execution ran it, and
it recorded 691 false corrections before anyone looked. The fix is not a note in a README:
`python3 src/build_workflow.py --check` compares the committed file against what the current
sources produce and fails when they differ, and `tests/test_workflow_drift.py` runs it as
part of `make test`. The 691 rows were deleted, since they describe a change that never
happened.

## What this cost

The first version compared `numeric(5,1)` against a raw `numeric` as text, so `11.7` and
`11.7000000000000000` looked different and every run invented 691 corrections for an
unchanged payload. The fix is to round and cast the incoming value to the staged type before
comparing. `tests/test_corrections.py` now runs the pass twice on the same payload and
requires zero rows, which is the test that would have caught it.
