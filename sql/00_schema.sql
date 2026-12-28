-- Schema for the FPL weekly brief.
-- Layers: raw (payloads exactly as received) -> stg (typed rows for one gameweek)
--         -> marts (views over stg) -> ops (run log, circuit breaker, config).
-- Every table carries the natural key it is unique on, so a re-run of the same
-- gameweek updates rows instead of duplicating them.

-- The payload hash uses sha256(), which is in core PostgreSQL, so the image needs no
-- extension. It is computed in SQL so no client can send a hash that disagrees with the
-- payload it is stored with.

create schema if not exists raw;
create schema if not exists stg;
create schema if not exists marts;
create schema if not exists ops;

create table if not exists ops.config (
    key        text primary key,
    value      jsonb not null,
    updated_at timestamptz not null default now()
);

create table if not exists raw.api_snapshot (
    snapshot_id    bigint generated always as identity primary key,
    endpoint       text        not null,
    season         text        not null,
    gameweek       integer     not null,
    payload        jsonb       not null,
    payload_sha256 text        not null,
    fetched_at     timestamptz not null,
    http_status    integer     not null,
    attempts       integer     not null,
    constraint api_snapshot_identity unique (endpoint, season, gameweek, payload_sha256),
    constraint api_snapshot_sha_len check (char_length(payload_sha256) = 64),
    constraint api_snapshot_is_object check (jsonb_typeof(payload) = 'object'),
    constraint api_snapshot_status_ok check (http_status between 200 and 299)
);

create table if not exists stg.team (
    season     text    not null,
    gameweek   integer not null,
    team_id    integer not null,
    name       text    not null,
    short_name text    not null,
    strength   integer,
    primary key (season, gameweek, team_id)
);

create table if not exists stg.position (
    season          text    not null,
    gameweek        integer not null,
    position_id     integer not null,
    short_name      text    not null,
    singular_name   text    not null,
    primary key (season, gameweek, position_id)
);

create table if not exists stg.event (
    season        text    not null,
    gameweek      integer not null,
    name          text    not null,
    deadline_time timestamptz not null,
    finished      boolean not null,
    average_score integer,
    highest_score integer,
    primary key (season, gameweek)
);

create table if not exists stg.player (
    season                     text    not null,
    gameweek                   integer not null,
    player_id                  integer not null,
    web_name                   text    not null,
    first_name                 text,
    second_name                text,
    team_id                    integer not null,
    position_id                integer not null,
    price                      numeric(5,1) not null,
    price_change_event         numeric(5,1),
    price_change_start         numeric(5,1),
    selected_by_percent        numeric(5,1),
    total_points               integer,
    event_points               integer,
    minutes                    integer,
    goals_scored               integer,
    assists                    integer,
    clean_sheets               integer,
    bonus                      integer,
    bps                        integer,
    status                     text    not null,
    news                       text,
    news_added                 timestamptz,
    chance_of_playing_next     integer,
    form                       numeric(5,2),
    points_per_game            numeric(5,2),
    transfers_in_event         bigint,
    transfers_out_event        bigint,
    expected_goal_involvements numeric(6,2),
    ict_index                  numeric(6,2),
    primary key (season, gameweek, player_id),
    constraint player_price_positive check (price > 0),
    constraint player_ownership_range check (selected_by_percent is null or selected_by_percent between 0 and 100),
    constraint player_minutes_nonneg check (minutes is null or minutes >= 0)
);

-- Per-gameweek stats come from /event/{gw}/live/, not from bootstrap-static: the
-- bootstrap `minutes` and `total_points` fields are season totals, so a weekly brief
-- built from them would report the wrong week.
create table if not exists stg.player_event (
    season       text    not null,
    gameweek     integer not null,
    player_id    integer not null,
    minutes      integer,
    points       integer,
    bonus        integer,
    bps          integer,
    goals_scored integer,
    assists      integer,
    clean_sheets integer,
    goals_conceded integer,
    saves        integer,
    yellow_cards integer,
    red_cards    integer,
    expected_goal_involvements numeric(6,2),
    in_dreamteam boolean,
    primary key (season, gameweek, player_id),
    constraint player_event_minutes_range check (minutes is null or minutes between 0 and 200),
    -- points can be negative: a red card or two own goals can outweigh a clean sheet.
    constraint player_event_points_range check (points is null or points between -20 and 100)
);

create table if not exists marts.weekly_brief (
    season       text        not null,
    gameweek     integer     not null,
    generated_at timestamptz not null default now(),
    body_md      text        not null,
    metrics      jsonb       not null,
    model_mode   text        not null,
    model_name   text,
    snapshot_id  bigint      references raw.api_snapshot (snapshot_id),
    primary key (season, gameweek),
    constraint brief_body_not_empty check (char_length(body_md) > 0),
    constraint brief_mode_known check (model_mode in ('live', 'fallback', 'fallback_after_model_error'))
);

-- FPL revises points and bonus after a gameweek is "finished", so a row can change after it
-- has landed. Every run compares what it just received against what is already staged and
-- records the difference here before the upsert overwrites it. Without this the warehouse
-- would quietly show the latest value with no trace that it ever said something else.
create table if not exists ops.correction (
    correction_id bigint generated always as identity primary key,
    season        text not null,
    gameweek      integer not null,
    player_id     integer not null,
    source        text not null,
    field         text not null,
    old_value     text,
    new_value     text,
    run_id        bigint,
    snapshot_id   bigint references raw.api_snapshot (snapshot_id),
    detected_at   timestamptz not null default now(),
    constraint correction_source_known check (source in ('bootstrap', 'live')),
    constraint correction_changed check (old_value is distinct from new_value)
);

create index if not exists idx_correction_gw on ops.correction (season, gameweek, detected_at);

create table if not exists ops.run_log (
    run_id      bigint generated always as identity primary key,
    workflow    text not null,
    season      text,
    gameweek    integer,
    started_at  timestamptz not null default now(),
    finished_at timestamptz,
    status      text not null,
    model_mode  text,
    snapshot_id bigint,
    attempts    integer,
    error_text  text,
    constraint run_status_known check (status in ('started', 'succeeded', 'skipped', 'failed'))
);

-- ops.correction is created above ops.run_log, so its run_id foreign key is added here
-- rather than inline, where the referenced table does not exist yet.
alter table ops.correction drop constraint if exists correction_run_fk;
alter table ops.correction add constraint correction_run_fk
    foreign key (run_id) references ops.run_log (run_id);

create table if not exists ops.api_circuit (
    service               text primary key,
    state                 text not null,
    consecutive_failures  integer not null default 0,
    opened_at             timestamptz,
    last_attempt_at       timestamptz,
    threshold             integer not null,
    cooldown_seconds      integer not null,
    constraint circuit_state_known check (state in ('closed', 'open')),
    constraint circuit_failures_nonneg check (consecutive_failures >= 0)
);

create table if not exists ops.delivery_log (
    delivery_id bigint generated always as identity primary key,
    season      text not null,
    gameweek    integer not null,
    channel     text not null,
    status      text not null,
    detail      text,
    created_at  timestamptz not null default now(),
    constraint delivery_channel_known check (channel in ('slack', 'none')),
    constraint delivery_status_known check (status in ('sent', 'skipped', 'failed'))
);

-- marts.gw_player is a view, not a copy. At one gameweek the whole squad is ~700
-- rows; a materialised copy would need its own reconciliation against stg and
-- would drift between runs. docs/adr/0004-marts-as-views.md holds the trade-off.
create or replace view marts.gw_player as
select p.season,
       p.gameweek,
       p.player_id,
       p.web_name,
       t.name                as team,
       pos.short_name        as position,
       p.price,
       p.price_change_event,
       p.selected_by_percent,
       p.event_points,
       p.minutes,
       p.goals_scored,
       p.assists,
       p.bonus,
       p.bps,
       p.total_points,
       p.status,
       p.news,
       p.chance_of_playing_next,
       p.transfers_in_event,
       p.transfers_out_event,
       p.expected_goal_involvements,
       p.ict_index,
       e.minutes              as week_minutes,
       e.points               as week_points,
       e.bonus                as week_bonus,
       e.bps                  as week_bps,
       e.goals_scored         as week_goals,
       e.assists              as week_assists,
       e.clean_sheets         as week_clean_sheets,
       e.in_dreamteam         as week_in_dreamteam
from stg.player p
join stg.team t
  on t.season = p.season and t.gameweek = p.gameweek and t.team_id = p.team_id
join stg.position pos
  on pos.season = p.season and pos.gameweek = p.gameweek and pos.position_id = p.position_id
left join stg.player_event e
  on e.season = p.season and e.gameweek = p.gameweek and e.player_id = p.player_id;

-- Two ways to measure "the week's change" in price, kept side by side.
-- price_delta_reported is what the API publishes for the gameweek; price_delta_observed
-- is the difference between this run's snapshot and the previous gameweek's snapshot.
-- They agree only when both snapshots were taken at the same point in the price cycle,
-- so the disagreement rate is published as a data-quality number instead of assumed zero.
create or replace view marts.gw_delta as
select c.season,
       c.gameweek,
       c.player_id,
       c.web_name,
       c.price                                                                       as price_now,
       prev.price                                                                as price_prev,
       round(c.price - prev.price, 1)                                            as price_delta_observed,
       c.price_change_event                                                      as price_delta_reported,
       coalesce(abs((c.price - prev.price) - c.price_change_event) < 0.001, false) as price_delta_agrees,
       c.selected_by_percent                                                     as ownership_now,
       prev.selected_by_percent                                                  as ownership_prev,
       round(c.selected_by_percent - prev.selected_by_percent, 1)                as ownership_delta,
       c.transfers_in_event,
       c.transfers_out_event
from marts.gw_player c
left join marts.gw_player prev
       on prev.season = c.season and prev.gameweek = c.gameweek - 1 and prev.player_id = c.player_id;
