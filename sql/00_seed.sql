-- Generated from config/pipeline.yml by src/build_workflow.py. Do not edit.
-- Thresholds live in the database so a query reads one value instead of
-- carrying a literal that a reader has to go and find.
insert into ops.config (key, value) values
    ('notable_price_move', '0.2'::jsonb),
    ('notable_ownership_move', '1.5'::jsonb),
    ('dq_mismatch_alert_pct', '5.0'::jsonb)
on conflict (key) do update set value = excluded.value, updated_at = now();
