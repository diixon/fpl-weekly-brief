"""Generate workflows/fpl_weekly_brief.json and sql/00_seed.sql from config + sql + workflow/nodes.

The workflow JSON is a build artifact. Hand-editing it would drift from the SQL and
the JavaScript the tests cover, so the repository keeps one source per concern:
  config/pipeline.yml   settings and thresholds
  sql/*.sql             every query the workflow runs
  workflow/nodes/*.js   the logic inside the Code nodes
and this script stitches them together. `make workflow` regenerates, `make import` loads.
"""
from __future__ import annotations

import json
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config" / "pipeline.yml"
CREDENTIAL_ID = "fpl-postgres"
CREDENTIAL_NAME = "fpl postgres"


def load_config() -> dict:
    try:
        import yaml
    except ModuleNotFoundError as exc:  # pragma: no cover - environment guard
        raise SystemExit(
            "PyYAML is required to read config/pipeline.yml. Install it with `pip install pyyaml`."
        ) from exc
    with CONFIG_PATH.open(encoding="utf-8") as handle:
        return yaml.safe_load(handle)


def read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def sql(name: str) -> str:
    """SQL as it will be sent: comments kept, trailing newline dropped."""
    return read(f"sql/{name}").strip()


def snippet(name: str) -> str:
    return read(f"workflow/nodes/{name}").strip()


class Builder:
    def __init__(self) -> None:
        self.nodes: list[dict] = []
        self.connections: dict[str, dict] = {}

    def add(self, name: str, node_type: str, version, parameters: dict, position: list[int], **extra) -> str:
        node = {
            "parameters": parameters,
            "id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"fpl-weekly-brief/{name}")),
            "name": name,
            "type": node_type,
            "typeVersion": version,
            "position": position,
        }
        node.update(extra)
        self.nodes.append(node)
        return name

    def connect(self, source: str, target: str, source_output: int = 0, target_input: int = 0) -> None:
        outputs = self.connections.setdefault(source, {"main": []})
        while len(outputs["main"]) <= source_output:
            outputs["main"].append([])
        outputs["main"][source_output].append({"node": target, "type": "main", "index": target_input})


def postgres(name, query, params_expr, position):
    return {
        "parameters": {
            "resource": "database",
            "operation": "executeQuery",
            "query": query,
            "options": {"queryReplacement": params_expr},
        },
        "type": "n8n-nodes-base.postgres",
        # Pinned to 2.2 on purpose. From 2.3 the node runs each query through
        # pg-promise multi(), which formats the parameter values into the statement
        # text before splitting it on semicolons; a brief containing a semicolon then
        # breaks the statement ("syntax error at or near **"). 2.2 runs one
        # parameterised statement. docs/adr/0006-postgres-node-version.md.
        "typeVersion": 2.2,
        "position": position,
        "credentials": {"postgres": {"id": CREDENTIAL_ID, "name": CREDENTIAL_NAME}},
    }


def code(name, body, position):
    return {
        "parameters": {"jsCode": body},
        "type": "n8n-nodes-base.code",
        "typeVersion": 2,
        "position": position,
    }


def if_node(name, left_expression, position):
    return {
        "parameters": {
            "conditions": {
                "options": {"caseSensitive": True, "leftValue": "", "typeValidation": "loose", "version": 2},
                "conditions": [
                    {
                        "id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"fpl-weekly-brief/cond/{name}")),
                        "leftValue": left_expression,
                        "rightValue": "",
                        "operator": {"type": "boolean", "operation": "true", "singleValue": True},
                    }
                ],
                "combinator": "and",
            },
            "options": {},
        },
        "type": "n8n-nodes-base.if",
        "typeVersion": 2.2,
        "position": position,
    }


def build(config: dict) -> dict:
    b = Builder()
    season = config["season"]
    fpl = config["fpl"]
    breaker = config["circuit_breaker"]
    brief = config["brief"]
    model = config["model"]
    delivery = config["delivery"]

    def add_spec(spec: dict) -> str:
        name = spec.pop("name", None)
        node_type = spec.pop("type")
        version = spec.pop("typeVersion")
        parameters = spec.pop("parameters")
        position = spec.pop("position")
        return b.add(name, node_type, version, parameters, position, **spec)

    def pg(name, query, params, pos):
        spec = postgres(name, query, params, pos)
        spec["name"] = name
        return add_spec(spec)

    def coder(name, body, pos):
        spec = code(name, body, pos)
        spec["name"] = name
        return add_spec(spec)

    def iff(name, expr, pos):
        spec = if_node(name, expr, pos)
        spec["name"] = name
        return add_spec(spec)

    b.add(
        "poller",
        "n8n-nodes-base.scheduleTrigger",
        1.2,
        {"rule": {"interval": [{"field": "weeks", "weeksInterval": 1, "triggerAtDay": ["1"], "triggerAtHour": 6, "triggerAtMinute": 0}]}},
        [0, 0],
    )

    # A second entry point: the same pipeline, started by hand. Useful for a replay
    # after a fix, and the only entry point the n8n CLI accepts.
    b.add("run now", "n8n-nodes-base.manualTrigger", 1, {}, [0, 200])

    # 0 - open the run log before anything that can fail.
    pg(
        "0 run start",
        sql("60_run_start.sql"),
        "={{ [ 'fpl-weekly-brief', __SEASON__, null, $env.AI_MODE || __MODE__ ] }}",
        [220, 0],
    )

    # 1 - breaker state and the last published gameweek, read in one round trip.
    pg(
        "1 state",
        sql("15_state.sql"),
        "={{ [ '__SERVICE__', __SEASON__ ] }}",
        [440, 0],
    )

    iff("2 api usable?", "={{ $json.state.breaker_allowed }}", [660, 0])

    fetch_body = "\n\n".join([
        snippet("fetch_fpl.js"),
        "const settings = " + json.dumps(
            {
                "url": fpl["base_url"].rstrip("/") + "/bootstrap-static/",
                "timeoutMs": fpl["timeout_ms"],
                "retry": fpl["retry"],
            },
            indent=2,
        ) + ";",
        "return [{ json: await fetchFpl.call(this, settings) }];",
    ])
    coder("3 fetch", fetch_body, [880, -120])
    b.nodes[-1].update({"retryOnFail": False, "onError": "continueErrorOutput"})

    pick_body = "\n\n".join([
        snippet("pick_gameweek.js"),
        "const SEASON = __SEASON__;",
        "const state = $('1 state').first().json.state;",
        "const picked = pickGameweek({ payload: $json.payload, now: new Date().toISOString() });",
        "const gate = shouldPublish({ gameweek: picked.gameweek, lastPublishedGameweek: state.last_published_gameweek });",
        "return [{ json: {",
        "  payload: $json.payload,",
        "  attempts: $json.attempts,",
        "  http_status: $json.http_status,",
        "  fetched_at: $json.fetched_at,",
        "  season: SEASON,",
        "  endpoint: 'bootstrap-static',",
        "  gameweek: picked.gameweek,",
        "  gameweek_name: picked.name,",
        "  publish: gate.publish,",
        "  reason: gate.reason,",
        "  params: [ 'bootstrap-static', SEASON, picked.gameweek, JSON.stringify($json.payload), $json.fetched_at, $json.http_status, $json.attempts ],",
        "} }];",
    ])
    coder("4 pick gameweek", pick_body, [1100, -120])

    iff("5 publish?", "={{ $json.publish && $json.gameweek !== null }}", [1320, -120])

    pg("6 land raw", sql("10_land_raw.sql"), "={{ $json.params }}", [1540, -240])

    live_body = "\n\n".join([
        snippet("fetch_fpl.js"),
        "const picked = $('4 pick gameweek').first().json;",
        "const settings = " + json.dumps(
            {
                "urlTemplate": fpl["base_url"].rstrip("/") + "/event/{gameweek}/live/",
                "timeoutMs": fpl["timeout_ms"],
                "retry": fpl["retry"],
                "required": ["elements"],
            },
            indent=2,
        ) + ";",
        "const url = settings.urlTemplate.replace('{gameweek}', String(picked.gameweek));",
        "const live = await fetchFpl.call(this, { url, timeoutMs: settings.timeoutMs, retry: settings.retry, required: settings.required });",
        "return [{ json: { payload: live.payload, attempts: live.attempts, http_status: live.http_status, fetched_at: live.fetched_at,",
        "  params: [ 'event-live', picked.season, picked.gameweek, JSON.stringify(live.payload), live.fetched_at, live.http_status, live.attempts ] } }];",
    ])
    coder("6b live fetch", live_body, [1650, -240])
    b.nodes[-1].update({"retryOnFail": False, "onError": "continueErrorOutput"})
    pg("6c land live", sql("10_land_raw.sql"), "={{ $json.params }}", [1760, -240])

    stage_body = "\n\n".join([
        "const picked = $('4 pick gameweek').first().json;",
        "return [{ json: { params: [ $('6 land raw').first().json.snapshot_id, picked.season, picked.gameweek ] } }];",
    ])
    coder("7 stage params", stage_body, [1980, -240])
    pg("8 stage", sql("20_stage.sql"), "={{ $json.params }}", [2035, -240])

    # The correction passes run before their staging step: afterwards the old value has
    # been overwritten and there is nothing left to compare against.
    corrections_body = "\n\n".join([
        "const picked = $('4 pick gameweek').first().json;",
        "const runId = $('0 run start').first().json.run_id;",
        "return [{ json: { params: [ $('6 land raw').first().json.snapshot_id, picked.season, picked.gameweek, runId ] } }];",
    ])
    coder("8a corrections params", corrections_body, [1870, -240])
    pg("8a detect corrections", sql("21_corrections_player.sql"), "={{ $json.params }}", [1925, -240])

    live_stage_body = "\n\n".join([
        "const picked = $('4 pick gameweek').first().json;",
        "return [{ json: { params: [ $('6c land live').first().json.snapshot_id, picked.season, picked.gameweek ] } }];",
    ])
    coder("8b live stage params", live_stage_body, [2310, -240])
    live_corrections_body = "\n\n".join([
        "const picked = $('4 pick gameweek').first().json;",
        "const runId = $('0 run start').first().json.run_id;",
        "return [{ json: { params: [ $('6c land live').first().json.snapshot_id, picked.season, picked.gameweek, runId ] } }];",
    ])
    coder("8d live corrections params", live_corrections_body, [2035, -240])
    pg("8d detect live corrections", sql("23_corrections_event.sql"), "={{ $json.params }}", [2090, -240])
    pg("8c stage live", sql("22_stage_live.sql"), "={{ $json.params }}", [2420, -240])

    metrics_body = "\n\n".join([
        "const picked = $('4 pick gameweek').first().json;",
        "const runId = $('0 run start').first().json.run_id;",
        "return [{ json: { params: [ picked.season, picked.gameweek, runId ] } }];",
    ])
    coder("9 metrics params", metrics_body, [2310, -240])
    pg("10 metrics", sql("40_metrics.sql"), "={{ $json.params }}", [2420, -240])

    prompt_body = "\n\n".join([
        snippet("build_prompt.js"),
        "const metrics = typeof $json.metrics === 'string' ? JSON.parse($json.metrics) : $json.metrics;",
        "const setting = $env.AI_MODE || __MODE__;",
        "const mode = (setting === 'live') || (setting === 'auto' && !!$env.AI_API_KEY) ? 'live' : 'fallback';",
        "return [{ json: { metrics, mode, request_body: buildPrompt({ metrics, model: __MODEL__, maxWords: "
        + str(brief["max_words"]) + " }) } }];",
    ])
    coder("11 build prompt", prompt_body, [2640, -240])

    iff("12 model configured?", "={{ $json.mode === 'live' }}", [2860, -240])

    llm = {
        "parameters": {
            "method": "POST",
            "url": "={{ '__BASEURL__' }}",
            "authentication": "none",
            "sendHeaders": True,
            "headerParameters": {
                "parameters": [
                    {"name": "Authorization", "value": "=Bearer {{ $env.AI_API_KEY }}"},
                    {"name": "Content-Type", "value": "application/json"},
                ]
            },
            "sendBody": True,
            "specifyBody": "json",
            "jsonBody": "={{ JSON.stringify($json.request_body) }}",
            "options": {
                "timeout": model["timeout_ms"],
                "response": {"response": {"responseFormat": "json"}},
            },
        },
        "type": "n8n-nodes-base.httpRequest",
        "typeVersion": 4.2,
        "position": [3080, -360],
        "retryOnFail": True,
        "maxTries": model["max_attempts"],
        "waitBetweenTries": 2000,
        "onError": "continueRegularOutput",
    }
    llm["name"] = "13 llm call"
    add_spec(llm)

    b.add("14 no model", "n8n-nodes-base.noOp", 1, {}, [3080, -120])

    compose_body = "\n\n".join([
        snippet("compose.js"),
        snippet("slack_payload.js"),
        "const picked = $('4 pick gameweek').first().json;",
        "const metrics = typeof $('10 metrics').first().json.metrics === 'string'",
        "  ? JSON.parse($('10 metrics').first().json.metrics)",
        "  : $('10 metrics').first().json.metrics;",
        "const prompt = $('11 build prompt').first().json;",
        "const item = $json && $json.choices ? $json : ($json && $json.error ? $json : null);",
        "const composed = compose({ metrics, mode: prompt.mode, modelName: __MODEL__, item, maxWords: "
        + str(brief["max_words"]) + " });",
        "const slack = slackPayload({ bodyMd: composed.body_md, header: 'FPL weekly brief ' + picked.gameweek_name,",
        "  source: 'fpl-weekly-brief', modelMode: composed.model_mode, gameweek: picked.gameweek });",
        "return [{ json: {",
        "  body_md: composed.body_md,",
        "  model_mode: composed.model_mode,",
        "  model_name: composed.model_name,",
        "  word_count: composed.word_count,",
        "  fallback_reason: composed.fallback_reason,",
        "  metrics,",
        "  slack_body: slack,",
        "  params: [ picked.season, picked.gameweek, composed.body_md, JSON.stringify(metrics), composed.model_mode, composed.model_name || null, $('6 land raw').first().json.snapshot_id ],",
        "} }];",
    ])
    coder("16 compose brief", compose_body, [3520, -240])

    pg("17 persist brief", sql("50_persist.sql"), "={{ $json.params }}", [3740, -240])

    iff("18 first writer?", "={{ $json.inserted === true }}", [3960, -240])

    iff("19 slack configured?", "={{ ($env.DELIVERY_CHANNEL || '__CHANNEL__') === 'slack' && !!$env.SLACK_WEBHOOK_URL }}", [4180, -300])

    slack_node = {
        "parameters": {
            "method": "POST",
            "url": "={{ $env.SLACK_WEBHOOK_URL }}",
            "authentication": "none",
            "sendHeaders": True,
            "headerParameters": {"parameters": [{"name": "Content-Type", "value": "application/json"}]},
            "sendBody": True,
            "specifyBody": "json",
            "jsonBody": "={{ JSON.stringify($('16 compose brief').first().json.slack_body) }}",
            "options": {"timeout": 15000},
        },
        "type": "n8n-nodes-base.httpRequest",
        "typeVersion": 4.2,
        "position": [4400, -360],
        "retryOnFail": True,
        "maxTries": 3,
        "waitBetweenTries": 3000,
        "onError": "continueRegularOutput",
    }
    slack_node["name"] = "20 post to slack"
    add_spec(slack_node)

    b.add("21 no delivery", "n8n-nodes-base.noOp", 1, {}, [4400, -180])

    # Success path: close the breaker and the run in one statement.
    success_body = "\n\n".join([
        "const picked = $('4 pick gameweek').first().json;",
        "const runId = $('0 run start').first().json.run_id;",
        "const delivered = $('20 post to slack').isExecuted ? 'slack' : 'none';",
        "return [{ json: { params: [ __CB__, runId, picked.gameweek, $('6 land raw').first().json.snapshot_id, picked.attempts ], delivered } }];",
    ])
    coder("22 success params", success_body, [4620, -240])
    pg("23 record success", sql("62_success.sql"), "={{ $json.params }}", [4840, -240])

    # Skips and failures land here.
    skip_body = "\n\n".join([
        "const runId = $('0 run start').first().json.run_id;",
        "return [{ json: { params: [ runId, 'skipped', null, null, null, $json.reason || 'no reason recorded' ] } }];",
    ])
    coder("24 skip params", skip_body, [1540, 60])
    pg("25 record skip", sql("61_run_finish.sql"), "={{ $json.params }}", [1760, 60])

    failure_body = "\n\n".join([
        "const runId = $('0 run start').first().json.run_id;",
        "const error = $json.error || {};",
        "const message = [error.message || 'the FPL API call failed', 'node: 3 fetch', 'next: the breaker counts this attempt; the next scheduled run retries after the cooldown'].join(' | ');",
        "return [{ json: { message, params: [ __CB__, runId, message, error.attempts || null ] } }];",
    ])
    coder("26 failure params", failure_body, [1100, 160])
    pg("27 record failure", sql("63_failure.sql"), "={{ $json.params }}", [1320, 160])

    # Wiring
    b.connect("poller", "0 run start")
    b.connect("run now", "0 run start")
    b.connect("0 run start", "1 state")
    b.connect("1 state", "2 api usable?")
    b.connect("2 api usable?", "3 fetch", 0)
    b.connect("2 api usable?", "24 skip params", 1)
    b.connect("3 fetch", "4 pick gameweek", 0)
    b.connect("3 fetch", "26 failure params", 1)
    b.connect("4 pick gameweek", "5 publish?")
    b.connect("5 publish?", "6 land raw", 0)
    b.connect("5 publish?", "24 skip params", 1)
    b.connect("6 land raw", "6b live fetch")
    b.connect("6b live fetch", "6c land live", 0)
    b.connect("6b live fetch", "26 failure params", 1)
    # The live half of the graph has two ordering constraints and they point the same way:
    # the correction pass must read the staged row before the upsert replaces it, and the
    # stage node takes its parameters from the node immediately before it. So corrections,
    # then their detection, then the parameter builder, then the upsert.
    b.connect("6c land live", "8a corrections params")
    b.connect("8a corrections params", "8a detect corrections")
    b.connect("8a detect corrections", "7 stage params")
    b.connect("7 stage params", "8 stage")
    b.connect("8 stage", "8d live corrections params")
    b.connect("8d live corrections params", "8d detect live corrections")
    b.connect("8d detect live corrections", "8b live stage params")
    b.connect("8b live stage params", "8c stage live")
    b.connect("8c stage live", "9 metrics params")
    b.connect("9 metrics params", "10 metrics")
    b.connect("10 metrics", "11 build prompt")
    b.connect("11 build prompt", "12 model configured?")
    b.connect("12 model configured?", "13 llm call", 0)
    b.connect("12 model configured?", "14 no model", 1)
    # Both model branches feed the same compose node. Only one of them produces an item,
    # so compose runs once; a Merge node here would wait for an input that never arrives.
    b.connect("13 llm call", "16 compose brief")
    b.connect("14 no model", "16 compose brief")
    b.connect("16 compose brief", "17 persist brief")
    b.connect("17 persist brief", "18 first writer?")
    b.connect("18 first writer?", "19 slack configured?", 0)
    b.connect("18 first writer?", "24 skip params", 1)
    b.connect("19 slack configured?", "20 post to slack", 0)
    b.connect("19 slack configured?", "21 no delivery", 1)
    b.connect("20 post to slack", "22 success params")
    b.connect("21 no delivery", "22 success params")
    b.connect("22 success params", "23 record success")

    # Settings from config are injected as JavaScript literals: the workflow JSON stays
    # readable, and a value cannot drift between the file and the SQL that uses it.
    substitutions = {
        "__SEASON__": "'" + season + "'",
        "__SERVICE__": breaker["service"],
        "__MODE__": "'" + model["mode"] + "'",
        "__MODEL__": "'" + model["name"] + "'",
        "__BASEURL__": model["base_url"],
        "__CHANNEL__": delivery["channel"],
        "__CB__": "'%s', %d, %d" % (
            breaker["service"],
            breaker["failure_threshold"],
            breaker["cooldown_seconds"],
        ),
    }
    for spec in b.nodes:
        blob = json.dumps(spec)
        for token, value in substitutions.items():
            blob = blob.replace(token, value)
        spec.clear()
        spec.update(json.loads(blob))

    workflow = {
        "name": "FPL weekly brief",
        "nodes": b.nodes,
        "connections": b.connections,
        "active": False,
        "settings": {"executionOrder": "v1", "saveExecutionProgress": True, "saveManualExecutions": True},
        "staticData": None,
        "pinData": {},
        "meta": {
            "generatedBy": "src/build_workflow.py",
            "season": season,
            "thresholds": config["thresholds"],
            "delivery": delivery["channel"],
        },
        "tags": [],
    }
    return workflow


def seed_sql(config: dict) -> str:
    rows = []
    for key, value in config["thresholds"].items():
        rows.append(f"    ('{key}', '{value}'::jsonb)")
    joined = ",\n".join(rows)
    return (
        "-- Generated from config/pipeline.yml by src/build_workflow.py. Do not edit.\n"
        "-- Thresholds live in the database so a query reads one value instead of\n"
        "-- carrying a literal that a reader has to go and find.\n"
        "insert into ops.config (key, value) values\n"
        f"{joined}\n"
        "on conflict (key) do update set value = excluded.value, updated_at = now();\n"
    )


def main() -> int:
    config = load_config()
    workflow = build(config)
    out = ROOT / "workflows" / "fpl_weekly_brief.json"

    if "--check" in sys.argv:
        # The SQL is embedded in the workflow at generation time, so a workflow file built
        # before an edit to sql/ ships the old query. That happened once: a stale copy still
        # compared numeric(5,1) against a raw numeric and invented 691 corrections in a live
        # execution. This check fails the build when the file on disk is not what the current
        # sources produce.
        expected = json.dumps(workflow, indent=2) + "\n"
        actual = out.read_text(encoding="utf-8") if out.exists() else ""
        if actual != expected:
            print(f"{out.relative_to(ROOT)} is stale: it does not match the current sql/, "
                  "workflow/nodes/ and config/. Run `python3 src/build_workflow.py`, then "
                  "re-import the workflow into n8n.", file=sys.stderr)
            return 1
        print(f"{out.relative_to(ROOT)} matches the sources ({len(workflow['nodes'])} nodes)")
        return 0

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(workflow, indent=2) + "\n", encoding="utf-8")
    (ROOT / "sql" / "00_seed.sql").write_text(seed_sql(config), encoding="utf-8")
    print(f"wrote {out.relative_to(ROOT)} with {len(workflow['nodes'])} nodes")
    print("wrote sql/00_seed.sql")
    return 0


if __name__ == "__main__":
    sys.exit(main())
