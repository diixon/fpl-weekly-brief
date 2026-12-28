# 0006 One brief per gameweek, guarded by an advisory lock

**Context.** Two runs can overlap: a long retry, a manual replay while the schedule fires, a
restart. Both would compute the same brief and both would deliver it.

**Decision.** `marts.persist_brief` takes `pg_advisory_xact_lock(hashtext('fpl.brief:' ||
season || ':' || gameweek))`, inserts with `ON CONFLICT (season, gameweek) DO NOTHING`, and
returns whether it wrote the row. The workflow delivers only when that boolean is true.

**Alternatives rejected.** `INSERT ... ON CONFLICT` alone (right for the row, wrong for the
message: both runs would still post). A unique constraint plus error handling (works, but
splits the guard between SQL and JavaScript).

**Consequences.** A duplicate run is cheap: it computes, fails to insert, logs `skipped`, posts
nothing. The lock is transaction-scoped, so a crashed run cannot leave it held.
