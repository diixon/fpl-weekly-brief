"""The committed workflow has to be what the current sources generate.

The SQL is copied into the workflow JSON when it is built, so a workflow built before an edit
to sql/ ships the old query. That is not hypothetical: a stale copy still compared
numeric(5,1) against a raw numeric and recorded 691 false corrections in a live n8n run.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_committed_workflow_matches_the_sources():
    result = subprocess.run([sys.executable, str(ROOT / "src" / "build_workflow.py"), "--check"],
                            capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr.strip()


def test_the_workflow_carries_the_correction_sql_with_its_cast():
    workflow = json.loads((ROOT / "workflows" / "fpl_weekly_brief.json").read_text(encoding="utf-8"))
    queries = " ".join(node.get("parameters", {}).get("query", "") for node in workflow["nodes"])
    assert "ops.correction" in queries
    # the cast is what stops 11.7 and 11.7000000000000000 being read as different prices
    assert "round((e ->> 'now_cost')::numeric / 10, 1)::numeric(5, 1)" in queries
