SHELL := /bin/bash
DC := docker compose

.PHONY: help up down workflow import run test psql reports clean checksum backfill backtest app readme
help:
	@grep -E '^[a-z-]+:.*?## ' $(MAKEFILE_LIST) | sed 's/:.*## /\t/'

up: ## start postgres + n8n and apply the schema
	$(DC) up -d --wait
	$(DC) exec -T postgres psql -U $${POSTGRES_USER:-fpl_app} -d $${POSTGRES_DB:-fpl} -v ON_ERROR_STOP=1 < sql/00_schema.sql
	$(DC) exec -T postgres psql -U $${POSTGRES_USER:-fpl_app} -d $${POSTGRES_DB:-fpl} -v ON_ERROR_STOP=1 < sql/05_functions.sql

down: ## stop everything, keep volumes
	$(DC) down

workflow: ## regenerate workflows/fpl_weekly_brief.json from config + sql + workflow/nodes
	python3 src/build_workflow.py

import: workflow ## import (or re-import) the workflow into the running n8n
	$(DC) exec -T n8n n8n import:workflow --input=/workflows/fpl_weekly_brief.json

run: ## execute the workflow once inside the container
	$(DC) exec -T n8n n8n execute --id $${WORKFLOW_ID:?set WORKFLOW_ID from the import output}

test: ## run the unit tests (node snippets + python sql harness + workflow drift)
	python3 src/build_workflow.py --check
	node --test tests/*.test.mjs
	python3 -m pytest tests -q

psql: ## open a shell on the analytics database
	$(DC) exec postgres psql -U $${POSTGRES_USER:-fpl_app} -d $${POSTGRES_DB:-fpl}

reports: ## list generated briefs
	ls -la reports/

checksum: ## hash every business table, to compare two runs of the same week
	python3 scripts/run_local.py checksum

backfill: ## stage every finished gameweek, so the analysis has more than one week
	python3 analysis/backfill_events.py

backtest: ## fit and score the model, then render the measured README sections
	python3 analysis/backtest.py
	python3 scripts/render_readme.py

app: ## the read-only dashboard over the warehouse
	streamlit run analysis/app.py

model: ## exercise the live branch against a local Ollama model
	python3 scripts/run_ollama_brief.py

clean: ## remove generated workflow and local reports
	rm -f workflows/fpl_weekly_brief.json
