# 0007 Parameter names in SQL headers, not `$n` tokens

**Context.** Every SQL file documents its parameters in the header. The first version wrote
them as `-- $1 season, $2 gameweek, ...`. The n8n Postgres node hands the query to pg-promise,
which substitutes values into every `$n` it finds, comments included.

**Symptom.** Briefs under about 200 characters worked. Longer ones failed with
`syntax error at or near "**"`: the brief was substituted into the comment line, its newlines
ended the comment, and the rest was parsed as SQL. The PostgreSQL statement log showed the value
sitting inside the `--` line.

**Decision.** Headers name the parameters in order, without the `$n` prefix, and each file says
why so nobody tidies it back.

**Alternatives rejected.** Stripping comments before sending (hides the documentation from
whoever debugs in the n8n UI). Escaping newlines in values (works, and makes the SQL unreadable).

**Consequences.** A comment can no longer contain a placeholder. Small price for statements that
survive a multi-paragraph value.
