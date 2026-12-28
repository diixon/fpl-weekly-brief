-- Circuit breaker. Two functions, one state machine.
--
-- ops.cb_allow  - read only. Closed -> allow. Open -> allow only after the cooldown,
--                 which turns the next attempt into the probe.
-- ops.cb_record - write. Takes a transaction-scoped advisory lock keyed on the
--                 service name before it touches the counter, because the row may not
--                 exist yet on the first call: SELECT ... FOR UPDATE cannot lock a row
--                 that is not there, so two concurrent first runs would both insert.
--                 The lock is released when the statement commits.

create or replace function ops.cb_allow(p_service text)
returns boolean
language sql
stable
as $$
    select coalesce(
        (select case
                    when c.state = 'closed' then true
                    when c.state = 'open'
                         and c.opened_at is not null
                         and now() >= c.opened_at + make_interval(secs => c.cooldown_seconds) then true
                    else false
                end
         from ops.api_circuit c
         where c.service = p_service),
        true);
$$;

create or replace function ops.cb_record(
    p_service          text,
    p_ok               boolean,
    p_threshold        integer,
    p_cooldown_seconds integer
)
returns text
language plpgsql
as $$
declare
    v_state    text;
    v_failures integer;
begin
    perform pg_advisory_xact_lock(hashtext('ops.cb:' || p_service));

    select c.state, c.consecutive_failures
      into v_state, v_failures
      from ops.api_circuit c
     where c.service = p_service;

    if not found then
        v_state := 'closed';
        v_failures := 0;
    end if;

    if p_ok then
        v_state := 'closed';
        v_failures := 0;
    else
        v_failures := v_failures + 1;
        if v_failures >= p_threshold then
            v_state := 'open';
        end if;
    end if;

    insert into ops.api_circuit as c
        (service, state, consecutive_failures, opened_at, last_attempt_at, threshold, cooldown_seconds)
    values
        (p_service,
         v_state,
         v_failures,
         case when v_state = 'open' then now() else null end,
         now(),
         p_threshold,
         p_cooldown_seconds)
    on conflict (service) do update
        set state                = excluded.state,
            consecutive_failures = excluded.consecutive_failures,
            opened_at            = excluded.opened_at,
            last_attempt_at      = excluded.last_attempt_at,
            threshold            = excluded.threshold,
            cooldown_seconds     = excluded.cooldown_seconds;

    return v_state;
end;
$$;

-- One brief per gameweek, written once.
-- Two scheduled runs can overlap (a long retry, a manual run, a restart). The advisory
-- lock serialises them; the primary key on (season, gameweek) makes the second one a
-- no-op. The caller delivers only when this returns true, so the Slack message is not
-- posted twice. The lock is transaction-scoped and this function runs in the statement's
-- implicit transaction, so it is released on commit.
create or replace function marts.persist_brief(
    p_season      text,
    p_gameweek    integer,
    p_body        text,
    p_metrics     jsonb,
    p_model_mode  text,
    p_model_name  text,
    p_snapshot_id bigint
)
returns boolean
language plpgsql
as $$
declare
    v_inserted boolean;
begin
    if p_body is null or btrim(p_body) = '' then
        raise exception 'brief body is empty for season % gameweek %', p_season, p_gameweek
            using hint = 'the compose step produced no text; check the model and fallback branches';
    end if;

    perform pg_advisory_xact_lock(hashtext('fpl.brief:' || p_season || ':' || p_gameweek));

    insert into marts.weekly_brief
        (season, gameweek, body_md, metrics, model_mode, model_name, snapshot_id)
    values
        (p_season, p_gameweek, p_body, p_metrics, p_model_mode, p_model_name, p_snapshot_id)
    on conflict (season, gameweek) do nothing
    returning true into v_inserted;

    return coalesce(v_inserted, false);
end;
$$;
