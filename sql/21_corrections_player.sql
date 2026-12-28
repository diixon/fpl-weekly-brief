-- Parameters, in order: snapshot_id, season, gameweek, run_id.
--
-- Compares the bootstrap payload against the player rows already staged for this gameweek
-- and records every field that changed. Runs before the staging upsert, because afterwards
-- the old value is gone. On a first run for a gameweek the join finds nothing and this
-- writes no rows.
with incoming as (
    select (e ->> 'id')::int                                        as player_id,
           -- rounded and cast to the staged type: comparing 11.7 with the
           -- numeric(5,1) value as text would report 11.7000000000000000 as a change
           round((e ->> 'now_cost')::numeric / 10, 1)::numeric(5, 1)   as price,
           e ->> 'status'                                            as status,
           nullif(e ->> 'news', '')                                  as news,
           nullif(e ->> 'chance_of_playing_next_round', '')::int     as chance,
           nullif(e ->> 'selected_by_percent', '')::numeric(5, 1)     as ownership
      from raw.api_snapshot s,
           jsonb_array_elements(s.payload -> 'elements') e
     where s.snapshot_id = $1::bigint
),
existing as (
    select p.player_id, p.price, p.status, p.news, p.chance_of_playing_next as chance,
           p.selected_by_percent as ownership
      from stg.player p
     where p.season = $2::text and p.gameweek = $3::int
),
pairs as (
    select i.player_id, 'price' as field, e.price::text as old_value, i.price::text as new_value
      from incoming i join existing e using (player_id)
    union all
    select i.player_id, 'status', e.status, i.status from incoming i join existing e using (player_id)
    union all
    select i.player_id, 'news', e.news, i.news from incoming i join existing e using (player_id)
    union all
    select i.player_id, 'chance_of_playing_next', e.chance::text, i.chance::text
      from incoming i join existing e using (player_id)
    union all
    select i.player_id, 'selected_by_percent', e.ownership::text, i.ownership::text
      from incoming i join existing e using (player_id)
)
insert into ops.correction (season, gameweek, player_id, source, field, old_value, new_value, run_id, snapshot_id)
select $2::text, $3::int, player_id, 'bootstrap', field, old_value, new_value, $4::bigint, $1::bigint
  from pairs
 where old_value is distinct from new_value;
