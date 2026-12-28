-- Parameters, in order: season, gameweek.
--
-- The header names the parameters without the $n prefix on purpose: the n8n Postgres
-- node hands the query to pg-promise, which substitutes values into every $n it
-- finds, comments included. A multi-line value sitting in a comment line ends the
-- comment early and the rest of the value is parsed as SQL. See docs/adr/0007.
select b.season, b.gameweek, b.generated_at, b.model_mode, b.model_name, b.body_md, b.metrics
  from marts.weekly_brief b
 where b.season = $1::text
   -- an empty gameweek means "the newest one", not "no rows": a null here used to reach the
   -- cast as an empty string and fail with invalid input syntax for integer
   and ($2::int is null or b.gameweek = $2::int)
 order by b.gameweek desc
 limit 1;
