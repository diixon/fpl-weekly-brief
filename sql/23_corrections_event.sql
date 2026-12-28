-- Parameters, in order: snapshot_id, season, gameweek, run_id.
--
-- The live endpoint is where revisions actually show up: provisional bonus becomes final,
-- a goal is reassigned, minutes are corrected. This compares the payload against the staged
-- week before the upsert and records what moved.
with incoming as (
    select (e ->> 'id')::int                                            as player_id,
           nullif(e -> 'stats' ->> 'minutes', '')::int                   as minutes,
           nullif(e -> 'stats' ->> 'total_points', '')::int              as points,
           nullif(e -> 'stats' ->> 'bonus', '')::int                     as bonus,
           nullif(e -> 'stats' ->> 'bps', '')::int                       as bps,
           nullif(e -> 'stats' ->> 'goals_scored', '')::int              as goals,
           nullif(e -> 'stats' ->> 'assists', '')::int                   as assists,
           nullif(e -> 'stats' ->> 'clean_sheets', '')::int              as clean_sheets
      from raw.api_snapshot s,
           jsonb_array_elements(s.payload -> 'elements') e
     where s.snapshot_id = $1::bigint
),
existing as (
    select p.player_id, p.minutes, p.points, p.bonus, p.bps, p.goals_scored as goals,
           p.assists, p.clean_sheets
      from stg.player_event p
     where p.season = $2::text and p.gameweek = $3::int
),
pairs as (
    select i.player_id, 'points' as field, e.points::text as old_value, i.points::text as new_value
      from incoming i join existing e using (player_id)
    union all
    select i.player_id, 'minutes', e.minutes::text, i.minutes::text from incoming i join existing e using (player_id)
    union all
    select i.player_id, 'bonus', e.bonus::text, i.bonus::text from incoming i join existing e using (player_id)
    union all
    select i.player_id, 'bps', e.bps::text, i.bps::text from incoming i join existing e using (player_id)
    union all
    select i.player_id, 'goals_scored', e.goals::text, i.goals::text from incoming i join existing e using (player_id)
    union all
    select i.player_id, 'assists', e.assists::text, i.assists::text from incoming i join existing e using (player_id)
    union all
    select i.player_id, 'clean_sheets', e.clean_sheets::text, i.clean_sheets::text
      from incoming i join existing e using (player_id)
)
insert into ops.correction (season, gameweek, player_id, source, field, old_value, new_value, run_id, snapshot_id)
select $2::text, $3::int, player_id, 'live', field, old_value, new_value, $4::bigint, $1::bigint
  from pairs
 where old_value is distinct from new_value;
