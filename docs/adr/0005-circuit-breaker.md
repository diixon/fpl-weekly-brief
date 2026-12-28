# 0005 A circuit breaker with a defined degraded mode

**Context.** The FPL API is free, undocumented and occasionally unavailable. A retry loop per
run hammers it, and a brief built from stale data is worse than no brief.

**Decision.** `ops.api_circuit` holds one row per service: state, consecutive failures,
`opened_at`, threshold, cooldown. `ops.cb_allow` reads, `ops.cb_record` writes under an advisory
lock. Three consecutive failures open it for 900 s. While open, a run is skipped and logged with
status `skipped` and the reason; the previous brief stays published. A probe after the cooldown
that fails re-opens it and restarts the clock.

**Alternatives rejected.** No breaker (a failing API becomes a slow, noisy run). Failing the
workflow loudly (the run log cannot then distinguish "API down" from "our code is broken").
Re-serving the last brief with a stale flag (looks like fresh news in Slack).

**Consequences.** The pipeline has a degraded *run*, never a degraded *output*. For a weekly
report that is the honest option.
