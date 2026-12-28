-- Parameters, in order: season, gameweek, bootstrap snapshot_id, live snapshot_id.
--
-- The header names the parameters without the $n prefix on purpose: the n8n Postgres
-- node hands the query to pg-promise, which substitutes values into every $n it
-- finds, comments included. A multi-line value sitting in a comment line ends the
-- comment early and the rest of the value is parsed as SQL. See docs/adr/0007.
-- Invariants the pipeline is expected to hold after a run. Each row is one check;
-- a false `ok` is a bug, not a warning.
with staged_players as (
    select count(*) as n from stg.player where season = $1::text and gameweek = $2::int
),
staged_events as (
    select count(*) as n from stg.player_event where season = $1::text and gameweek = $2::int
),
bootstrap_payload as (
    select jsonb_array_length(s.payload -> 'elements') as n
      from raw.api_snapshot s where s.snapshot_id = $3::bigint
),
live_payload as (
    select jsonb_array_length(s.payload -> 'elements') as n
      from raw.api_snapshot s where s.snapshot_id = $4::bigint
),
orphan_events as (
    select count(*) as n
      from stg.player_event e
     where e.season = $1::text and e.gameweek = $2::int
       and not exists (select 1 from stg.player p
                        where p.season = e.season and p.gameweek = e.gameweek
                          and p.player_id = e.player_id)
),
briefs as (
    select count(*) as n from marts.weekly_brief where season = $1::text and gameweek = $2::int
)
select 'stg.player matches the bootstrap payload' as check_name,
       (select n from staged_players) = (select n from bootstrap_payload) as ok,
       (select n from staged_players) - (select n from bootstrap_payload) as difference
union all
select 'stg.player_event matches the live payload',
       (select n from staged_events) = (select n from live_payload),
       (select n from staged_events) - (select n from live_payload)
union all
select 'every player_event row has a player',
       (select n from orphan_events) = 0,
       (select n from orphan_events)
union all
select 'exactly one brief exists for the gameweek',
       (select n from briefs) = 1,
       (select n from briefs);
