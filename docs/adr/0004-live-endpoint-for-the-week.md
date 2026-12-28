# 0004 The week's numbers come from the live endpoint, not bootstrap

**Context.** `bootstrap-static` carries `minutes`, `total_points` and `event_points` per player.
The first two are season totals. The third is the *current* gameweek, which during a live
gameweek is not the gameweek being reported.

**Decision.** The pipeline calls `/event/{gw}/live/` for the gameweek it reports and stages it
into `stg.player_event`. Bootstrap supplies prices, ownership, status and news; the live
endpoint supplies the week.

**Alternatives rejected.** Using `event_points` from bootstrap (wrong week whenever the run
lands after the next deadline, which is most of the time). Deriving weekly minutes by
subtracting the previous snapshot (needs a snapshot for the previous gameweek, which a first
run does not have).

**Consequences.** A second HTTP call and a second raw snapshot per run. The difference is not
cosmetic: the first draft of this brief read season minutes and reported 472 players having
"played"; the live endpoint reports 310.
