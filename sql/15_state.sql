-- Parameters, in order: service, season.
--
-- The header names the parameters without the $n prefix on purpose: the n8n Postgres
-- node hands the query to pg-promise, which substitutes values into every $n it
-- finds, comments included. A multi-line value sitting in a comment line ends the
-- comment early and the rest of the value is parsed as SQL. See docs/adr/0007.
-- Read-only state for the run decision: is the API usable, and which gameweek was
-- last published. No threshold and no service name is written here; both arrive as
-- parameters, the breaker row keeps the values it was opened with.
select jsonb_build_object(
           'breaker_allowed', ops.cb_allow($1::text),
           'breaker_state', coalesce((select c.state from ops.api_circuit c where c.service = $1::text), 'closed'),
           'breaker_failures', coalesce((select c.consecutive_failures from ops.api_circuit c where c.service = $1::text), 0),
           'breaker_retry_after', (select case when c.state = 'open' and c.opened_at is not null
                                               then c.opened_at + make_interval(secs => c.cooldown_seconds)
                                               else null end
                                     from ops.api_circuit c where c.service = $1::text),
           'last_published_gameweek', (select max(b.gameweek) from marts.weekly_brief b where b.season = $2::text)
       ) as state;
