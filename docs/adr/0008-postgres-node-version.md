# 0008 The Postgres node is pinned to 2.2

**Context.** n8n ships several versions of the Postgres node. From 2.3 the node routes each
query through pg-promise's `multi()`, which formats values into the statement text before
splitting on semicolons, because the simple protocol cannot bind parameters. 2.2 uses `any()`:
one parameterised statement.

**Decision.** `typeVersion: 2.2` for every Postgres node, set in the generator so it cannot drift.

**Alternatives rejected.** Taking the default and forbidding semicolons in generated prose (a
constraint on the writer that nothing enforces). Passing every value base64-encoded (safe under
any formatting, unreadable in the SQL editor).

**Consequences.** Pinned to a node version n8n will retire eventually. When it does, this record
is the thing to re-read, and the failure to look for is a brief containing a semicolon.
