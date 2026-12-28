# 0002 Landing is append-only and idempotent on a content hash

**Context.** The poller can fire twice for one gameweek: a retry, a manual replay, a restart
mid-run. The raw layer must not grow duplicates and must not overwrite what an earlier run saw.

**Decision.** `raw.api_snapshot` keeps every distinct payload for `(endpoint, season,
gameweek)` once, keyed by a sha256 of the canonical jsonb text. The hash is computed in SQL so
a client cannot send one that disagrees with the payload. A re-run with the same payload
returns the existing `snapshot_id` and inserts nothing.

**Alternatives rejected.** Upsert on `(endpoint, season, gameweek)` (loses the fact that the
payload changed, which is the interesting signal). Deduplicating in the client (the client is
the untrusted part).

**Consequences.** Staging reads from a `snapshot_id`, so a run is pinned to exactly the payload
it saw.
