-- Parameters, in order: snapshot_id, season, gameweek.
--
-- The header names the parameters without the $n prefix on purpose: the n8n Postgres
-- node hands the query to pg-promise, which substitutes values into every $n it
-- finds, comments included. A multi-line value sitting in a comment line ends the
-- comment early and the rest of the value is parsed as SQL. See docs/adr/0007.
-- The live endpoint is the only honest source for "this gameweek": minutes, points and
-- bonus per player for that week alone. One statement, so a reader never sees a half
-- loaded week.
--
-- The CTE is not decoration: an n8n Postgres node that returns no rows ends the branch
-- without an error, so a plain INSERT ... ON CONFLICT would stop the workflow dead here
-- and report success. Returning one count row keeps the branch alive.
with staged as (
insert into stg.player_event (
    season, gameweek, player_id, minutes, points, bonus, bps, goals_scored, assists,
    clean_sheets, goals_conceded, saves, yellow_cards, red_cards,
    expected_goal_involvements, in_dreamteam)
select $2::text, $3::int,
       (e ->> 'id')::int,
       nullif(e -> 'stats' ->> 'minutes', '')::int,
       nullif(e -> 'stats' ->> 'total_points', '')::int,
       nullif(e -> 'stats' ->> 'bonus', '')::int,
       nullif(e -> 'stats' ->> 'bps', '')::int,
       nullif(e -> 'stats' ->> 'goals_scored', '')::int,
       nullif(e -> 'stats' ->> 'assists', '')::int,
       nullif(e -> 'stats' ->> 'clean_sheets', '')::int,
       nullif(e -> 'stats' ->> 'goals_conceded', '')::int,
       nullif(e -> 'stats' ->> 'saves', '')::int,
       nullif(e -> 'stats' ->> 'yellow_cards', '')::int,
       nullif(e -> 'stats' ->> 'red_cards', '')::int,
       nullif(e -> 'stats' ->> 'expected_goal_involvements', '')::numeric,
       coalesce((e -> 'stats' ->> 'in_dreamteam')::boolean, false)
  from raw.api_snapshot s,
       jsonb_array_elements(s.payload -> 'elements') e
 where s.snapshot_id = $1::bigint
on conflict (season, gameweek, player_id) do update
   set minutes      = excluded.minutes,
       points       = excluded.points,
       bonus        = excluded.bonus,
       bps          = excluded.bps,
       goals_scored = excluded.goals_scored,
       assists      = excluded.assists,
       clean_sheets = excluded.clean_sheets,
       goals_conceded = excluded.goals_conceded,
       saves        = excluded.saves,
       yellow_cards = excluded.yellow_cards,
       red_cards    = excluded.red_cards,
       expected_goal_involvements = excluded.expected_goal_involvements,
       in_dreamteam = excluded.in_dreamteam
    returning 1
)
select count(*) as players_staged from staged;
