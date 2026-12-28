-- Parameters, in order: endpoint, season, gameweek, payload (jsonb), fetched_at,
-- http_status, attempts.
--
-- The header names the parameters without the $n prefix on purpose: the n8n Postgres
-- node hands the query to pg-promise, which substitutes values into every $n it
-- finds, comments included. A multi-line value sitting in a comment line ends the
-- comment early and the rest of the value is parsed as SQL. See docs/adr/0007.
-- Landing is append-only and idempotent. The hash is computed here, over the canonical
-- jsonb text, so key order and whitespace from the API cannot fake a new snapshot.
with doc as (
    select $4::jsonb as payload,
           encode(sha256(convert_to(($4::jsonb)::text, 'UTF8')), 'hex') as sha
),
inserted as (
    insert into raw.api_snapshot
        (endpoint, season, gameweek, payload, payload_sha256, fetched_at, http_status, attempts)
    select $1::text, $2::text, $3::int, d.payload, d.sha, $5::timestamptz, $6::int, $7::int
      from doc d
    on conflict on constraint api_snapshot_identity do nothing
    returning snapshot_id
)
select coalesce(
           (select snapshot_id from inserted),
           (select s.snapshot_id
              from raw.api_snapshot s, doc d
             where s.endpoint = $1::text
               and s.season = $2::text
               and s.gameweek = $3::int
               and s.payload_sha256 = d.sha)
       ) as snapshot_id,
       exists (select 1 from inserted) as inserted;
