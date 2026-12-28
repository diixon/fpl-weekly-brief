-- Parameters, in order: snapshot_id, season, gameweek.
--
-- The header names the parameters without the $n prefix on purpose: the n8n Postgres
-- node hands the query to pg-promise, which substitutes values into every $n it
-- finds, comments included. A multi-line value sitting in a comment line ends the
-- comment early and the rest of the value is parsed as SQL. See docs/adr/0007.
-- One statement, four tables: a data-modifying CTE keeps the staging load atomic, so a
-- reader never sees players without their teams. Re-running the same snapshot and
-- gameweek updates the rows in place.
with src as (
    select s.payload
      from raw.api_snapshot s
     where s.snapshot_id = $1::bigint
),
teams as (
    insert into stg.team (season, gameweek, team_id, name, short_name, strength)
    select $2::text, $3::int,
           (t ->> 'id')::int,
           t ->> 'name',
           t ->> 'short_name',
           (t ->> 'strength')::int
      from src, jsonb_array_elements(src.payload -> 'teams') t
    on conflict (season, gameweek, team_id) do update
        set name       = excluded.name,
            short_name = excluded.short_name,
            strength   = excluded.strength
    returning 1
),
positions as (
    insert into stg.position (season, gameweek, position_id, short_name, singular_name)
    select $2::text, $3::int,
           (p ->> 'id')::int,
           p ->> 'singular_name_short',
           p ->> 'singular_name'
      from src, jsonb_array_elements(src.payload -> 'element_types') p
    on conflict (season, gameweek, position_id) do update
        set short_name    = excluded.short_name,
            singular_name = excluded.singular_name
    returning 1
),
events as (
    insert into stg.event (season, gameweek, name, deadline_time, finished, average_score, highest_score)
    select $2::text, $3::int,
           e ->> 'name',
           (e ->> 'deadline_time')::timestamptz,
           coalesce((e ->> 'finished')::boolean, false),
           nullif(coalesce(e ->> 'average_entry_score', e ->> 'average_score'), '')::int,
           nullif(e ->> 'highest_score', '')::int
      from src, jsonb_array_elements(src.payload -> 'events') e
     where (e ->> 'id')::int = $3::int
    on conflict (season, gameweek) do update
        set name          = excluded.name,
            deadline_time = excluded.deadline_time,
            finished      = excluded.finished,
            average_score = excluded.average_score,
            highest_score = excluded.highest_score
    returning 1
),
players as (
    insert into stg.player (
        season, gameweek, player_id, web_name, first_name, second_name, team_id, position_id,
        price, price_change_event, price_change_start, selected_by_percent, total_points,
        event_points, minutes, goals_scored, assists, clean_sheets, bonus, bps, status, news,
        news_added, chance_of_playing_next, form, points_per_game, transfers_in_event,
        transfers_out_event, expected_goal_involvements, ict_index)
    select $2::text, $3::int,
           (p ->> 'id')::int,
           p ->> 'web_name',
           p ->> 'first_name',
           p ->> 'second_name',
           (p ->> 'team')::int,
           (p ->> 'element_type')::int,
           (p ->> 'now_cost')::numeric / 10,
           nullif(p ->> 'cost_change_event', '')::numeric / 10,
           nullif(p ->> 'cost_change_start', '')::numeric / 10,
           nullif(p ->> 'selected_by_percent', '')::numeric,
           nullif(p ->> 'total_points', '')::int,
           nullif(p ->> 'event_points', '')::int,
           nullif(p ->> 'minutes', '')::int,
           nullif(p ->> 'goals_scored', '')::int,
           nullif(p ->> 'assists', '')::int,
           nullif(p ->> 'clean_sheets', '')::int,
           nullif(p ->> 'bonus', '')::int,
           nullif(p ->> 'bps', '')::int,
           p ->> 'status',
           nullif(p ->> 'news', ''),
           nullif(p ->> 'news_added', '')::timestamptz,
           nullif(p ->> 'chance_of_playing_next_round', '')::int,
           nullif(p ->> 'form', '')::numeric,
           nullif(p ->> 'points_per_game', '')::numeric,
           nullif(p ->> 'transfers_in_event', '')::bigint,
           nullif(p ->> 'transfers_out_event', '')::bigint,
           nullif(p ->> 'expected_goal_involvements', '')::numeric,
           nullif(p ->> 'ict_index', '')::numeric
      from src, jsonb_array_elements(src.payload -> 'elements') p
    on conflict (season, gameweek, player_id) do update
        set web_name                   = excluded.web_name,
            team_id                    = excluded.team_id,
            position_id                = excluded.position_id,
            price                      = excluded.price,
            price_change_event         = excluded.price_change_event,
            price_change_start         = excluded.price_change_start,
            selected_by_percent        = excluded.selected_by_percent,
            total_points               = excluded.total_points,
            event_points               = excluded.event_points,
            minutes                    = excluded.minutes,
            goals_scored               = excluded.goals_scored,
            assists                    = excluded.assists,
            clean_sheets               = excluded.clean_sheets,
            bonus                      = excluded.bonus,
            bps                        = excluded.bps,
            status                     = excluded.status,
            news                       = excluded.news,
            news_added                 = excluded.news_added,
            chance_of_playing_next     = excluded.chance_of_playing_next,
            form                       = excluded.form,
            points_per_game            = excluded.points_per_game,
            transfers_in_event         = excluded.transfers_in_event,
            transfers_out_event        = excluded.transfers_out_event,
            expected_goal_involvements = excluded.expected_goal_involvements,
            ict_index                  = excluded.ict_index
    returning 1
)
select (select count(*) from players) as players,
       (select count(*) from teams)   as teams,
       (select count(*) from positions) as positions,
       (select count(*) from events)  as events;
