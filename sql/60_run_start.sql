-- Parameters, in order: workflow, season, gameweek, model_mode.
--
-- The header names the parameters without the $n prefix on purpose: the n8n Postgres
-- node hands the query to pg-promise, which substitutes values into every $n it
-- finds, comments included. A multi-line value sitting in a comment line ends the
-- comment early and the rest of the value is parsed as SQL. See docs/adr/0007.
insert into ops.run_log (workflow, season, gameweek, status, model_mode)
values ($1::text, $2::text, $3::int, 'started', $4::text)
returning run_id;
