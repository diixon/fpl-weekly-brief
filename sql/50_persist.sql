-- Parameters, in order: season, gameweek, body_md, metrics (jsonb), model_mode,
-- model_name, snapshot_id.
--
-- The header names the parameters without the $n prefix on purpose: the n8n Postgres
-- node hands the query to pg-promise, which substitutes values into every $n it
-- finds, comments included. A multi-line value sitting in a comment line ends the
-- comment early and the rest of the value is parsed as SQL. See docs/adr/0007.
-- Returns true only for the run that actually wrote the row. The delivery step is
-- gated on that boolean, so an overlapping run cannot post a second message.
select marts.persist_brief($1::text, $2::int, $3::text, $4::jsonb, $5::text, $6::text, $7::bigint) as inserted;
