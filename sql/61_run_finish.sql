-- Parameters, in order: run_id, status, gameweek, snapshot_id, attempts, error_text.
--
-- The header names the parameters without the $n prefix on purpose: the n8n Postgres
-- node hands the query to pg-promise, which substitutes values into every $n it
-- finds, comments included. A multi-line value sitting in a comment line ends the
-- comment early and the rest of the value is parsed as SQL. See docs/adr/0007.
update ops.run_log
   set status      = $2::text,
       gameweek    = coalesce($3::int, gameweek),
       snapshot_id = $4::bigint,
       attempts    = $5::int,
       error_text  = $6::text,
       finished_at = now()
 where run_id = $1::bigint
returning run_id, status;
