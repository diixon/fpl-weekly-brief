-- Parameters, in order: service, threshold, cooldown_seconds, run_id, gameweek,
-- snapshot_id, attempts.
--
-- The header names the parameters without the $n prefix on purpose: the n8n Postgres
-- node hands the query to pg-promise, which substitutes values into every $n it
-- finds, comments included. A multi-line value sitting in a comment line ends the
-- comment early and the rest of the value is parsed as SQL. See docs/adr/0007.
-- One statement: close the breaker and close the run. A data-modifying CTE keeps the
-- two writes in the same transaction, so a run is never marked succeeded while the
-- breaker still records the failure.
with breaker as (
    select ops.cb_record($1::text, true, $2::int, $3::int) as state
),
finished as (
    update ops.run_log
       set status      = 'succeeded',
           gameweek    = coalesce($5::int, gameweek),
           snapshot_id = $6::bigint,
           attempts    = $7::int,
           finished_at = now()
     where run_id = $4::bigint
    returning run_id
)
select (select state from breaker) as breaker_state,
       (select run_id from finished) as run_id;
