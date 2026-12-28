# 0003 The marts layer is views, not copies

**Context.** A materialised marts table needs its own reconciliation against staging: two
places that can disagree about the same gameweek.

**Decision.** `marts.gw_player` and `marts.gw_delta` are views over `stg`. `marts.weekly_brief`
is a table, because it is a published artifact with a timestamp and a delivery.

**Alternatives rejected.** Materialised views with `REFRESH` (a second consistency problem and
a window where the brief reads stale rows). Copying into a wide table at build time (same, plus
storage).

**Consequences.** The metrics query pays the join every time: p50 9.92 ms over 691 rows. At one
gameweek that is cheaper than the reconciliation a copy would need. At a full season this
decision flips, and this record is where that is written down.
