-- Parameters, in order: season, gameweek, run_id.
--
-- The header names the parameters without the $n prefix on purpose: the n8n Postgres
-- node hands the query to pg-promise, which substitutes values into every $n it
-- finds, comments included. A multi-line value sitting in a comment line ends the
-- comment early and the rest of the value is parsed as SQL. See docs/adr/0007.
-- One row, one JSON document: everything the brief is allowed to mention. The model
-- never sees the database, only this document, so every number in the text is
-- traceable to this query.
with cfg as (
    select max(case when key = 'notable_price_move'     then (value #>> '{}')::numeric end) as price_move,
           max(case when key = 'notable_ownership_move' then (value #>> '{}')::numeric end) as ownership_move,
           max(case when key = 'dq_mismatch_alert_pct'  then (value #>> '{}')::numeric end) as dq_alert_pct
      from ops.config
),
ev as (
    select e.name, e.deadline_time, e.finished, e.average_score, e.highest_score
      from stg.event e
     where e.season = $1::text and e.gameweek = $2::int
),
pl as (
    select p.player_id, p.web_name, p.team, p.position, p.price, p.price_change_event,
           p.selected_by_percent, p.week_minutes, p.week_points, p.week_bonus, p.week_bps,
           p.status, p.news, p.chance_of_playing_next, p.transfers_in_event, p.transfers_out_event
      from marts.gw_player p
     where p.season = $1::text and p.gameweek = $2::int
),
dq as (
    select count(*) filter (where d.price_prev is not null)                             as comparable,
           count(*) filter (where d.price_prev is not null and not d.price_delta_agrees) as mismatched,
           count(*) filter (where abs(coalesce(d.ownership_delta, 0)) >= (select ownership_move from cfg)) as notable_ownership
      from marts.gw_delta d
     where d.season = $1::text and d.gameweek = $2::int
),
totals as (
    select count(*)                                                        as squad_size,
           count(week_points)                                              as with_event_row,
           count(*) filter (where coalesce(week_minutes, 0) > 0)           as played,
           count(*) filter (where coalesce(week_minutes, 0) = 0)           as blanked,
           coalesce(sum(week_points), 0)                                   as points_total,
           round(coalesce(avg(week_points) filter (where coalesce(week_minutes, 0) > 0), 0), 1) as points_avg,
           coalesce(max(week_points), 0)                                   as points_best
      from pl
)
select jsonb_build_object(
           'season', $1::text,
           'gameweek', $2::int,
           'gameweek_name', (select name from ev),
           'deadline', (select deadline_time from ev),
           'finished', (select finished from ev),
           'official_average_score', (select average_score from ev),
           'official_highest_score', (select highest_score from ev),
           'squad_size', (select squad_size from totals),
           'players_with_event_row', (select with_event_row from totals),
           'players_with_minutes', (select played from totals),
           'players_blanked', (select blanked from totals),
           'points_total', (select points_total from totals),
           'points_average', (select points_avg from totals),
           'points_best', (select points_best from totals),
           'top_scorers', coalesce((select jsonb_agg(x) from (
                select jsonb_build_object('name', web_name, 'team', team, 'position', position,
                                          'points', week_points, 'price', price, 'minutes', week_minutes) as x
                  from pl
                 where week_points is not null
                 order by week_points desc, week_bps desc
                 limit 5) s), '[]'::jsonb),
           'price_risers', coalesce((select jsonb_agg(x) from (
                select jsonb_build_object('name', web_name, 'team', team, 'price', price,
                                          'change', price_change_event) as x
                  from pl
                 where coalesce(price_change_event, 0) > 0
                 order by price_change_event desc, web_name
                 limit 5) s), '[]'::jsonb),
           'price_fallers', coalesce((select jsonb_agg(x) from (
                select jsonb_build_object('name', web_name, 'team', team, 'price', price,
                                          'change', price_change_event) as x
                  from pl
                 where coalesce(price_change_event, 0) < 0
                 order by price_change_event asc, web_name
                 limit 5) s), '[]'::jsonb),
           'most_transferred_in', coalesce((select jsonb_agg(x) from (
                select jsonb_build_object('name', web_name, 'team', team, 'net_managers',
                                          coalesce(transfers_in_event, 0) - coalesce(transfers_out_event, 0)) as x
                  from pl
                 order by coalesce(transfers_in_event, 0) - coalesce(transfers_out_event, 0) desc
                 limit 3) s), '[]'::jsonb),
           'most_transferred_out', coalesce((select jsonb_agg(x) from (
                select jsonb_build_object('name', web_name, 'team', team, 'net_managers',
                                          coalesce(transfers_in_event, 0) - coalesce(transfers_out_event, 0)) as x
                  from pl
                 order by coalesce(transfers_in_event, 0) - coalesce(transfers_out_event, 0) asc
                 limit 3) s), '[]'::jsonb),
           'flagged_players', coalesce((select jsonb_agg(x) from (
                select jsonb_build_object('name', web_name, 'team', team, 'status', status,
                                          'chance_next', chance_of_playing_next, 'news', news,
                                          'ownership', selected_by_percent) as x
                  from pl
                 where status <> 'a'
                 order by selected_by_percent desc nulls last
                 limit 4) s), '[]'::jsonb),
           'notable_price_moves', (select count(*) from pl
                                    where abs(coalesce(price_change_event, 0)) >= (select price_move from cfg)),
           'notable_ownership_moves', (select notable_ownership from dq),
           'thresholds', (select jsonb_build_object('notable_price_move', price_move,
                                                    'notable_ownership_move', ownership_move,
                                                    'dq_mismatch_alert_pct', dq_alert_pct) from cfg),
           'corrections', jsonb_build_object(
                'total', (select count(*) from ops.correction c
                           where c.season = $1::text and c.gameweek = $2::int and c.run_id = $3::bigint),
                'by_field', coalesce((select jsonb_object_agg(field, n) from (
                     select c.field, count(*) as n from ops.correction c
                      where c.season = $1::text and c.gameweek = $2::int and c.run_id = $3::bigint
                      group by c.field order by n desc) s), '{}'::jsonb),
                'players', (select count(distinct c.player_id) from ops.correction c
                             where c.season = $1::text and c.gameweek = $2::int and c.run_id = $3::bigint)),
           'data_quality', jsonb_build_object(
                'price_delta_comparable', (select comparable from dq),
                'price_delta_mismatched', (select mismatched from dq),
                'price_delta_mismatch_pct', (select case when comparable > 0
                                                         then round(100.0 * mismatched / comparable, 1)
                                                         else 0 end from dq),
                'alert', (select case when comparable > 0
                                      then (100.0 * mismatched / comparable) > (select dq_alert_pct from cfg)
                                      else false end from dq),
                'squad_size', (select squad_size from totals),
                'players_with_event_row', (select with_event_row from totals),
                'coverage_pct', (select case when squad_size > 0
                                             then round(100.0 * with_event_row / squad_size, 1)
                                             else 0 end from totals))
       ) as metrics;
