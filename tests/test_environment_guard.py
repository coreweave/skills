"""Run the trusted workflow's first step with a stub gh and real jq."""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

WORKFLOW = Path(__file__).resolve().parents[1] / ".github/workflows/trigger-evals-main.yml"
CONFIG = yaml.load(WORKFLOW.read_text(), Loader=yaml.BaseLoader)
JOB = CONFIG["jobs"]["trigger-evals"]
GUARD = JOB["steps"][0]
POLICY = {
    "name": "evals-main",
    "protection_rules": [{"type": "branch_policy"}],
    "deployment_branch_policy": {"protected_branches": False, "custom_branch_policies": True},
}


def test_environment_guard_token_permissions():
    permissions = JOB.get("permissions", CONFIG["permissions"])
    assert permissions == {"contents": "read", "actions": "read"}


def test_only_main_can_reach_the_model_step():
    assert set(CONFIG["on"]) == {"push", "schedule"}
    assert CONFIG["on"]["push"]["branches"] == ["main"]
    assert JOB["environment"] == "evals-main"
    assert JOB["if"] == (
        "github.ref == 'refs/heads/main' && "
        "(github.event_name == 'push' || github.event_name == 'schedule')"
    )
    assert GUARD["env"] == {"GH_TOKEN": "${{ github.token }}"}
    assert "uses" not in GUARD
    secret_steps = [step for step in JOB["steps"] if "secrets." in str(step)]
    assert len(secret_steps) == 1
    step = secret_steps[0]
    assert step["env"]["ANTHROPIC_API_KEY"] == "${{ secrets.ANTHROPIC_API_KEY }}"
    assert "run_router_evals.py" in step["run"]
    assert "--dry-run" not in step["run"]
    assert "github.event_name == 'schedule' && '3' || '1'" in step["env"]["VOTES"]


@pytest.fixture
def run_guard(tmp_path):
    if not shutil.which("jq"):
        pytest.skip("The guard requires jq")
    gh = tmp_path / "gh"
    gh.write_text("""#!/bin/bash
[[ "$*" == "api repos/owner/repo/environments/evals-main" ]] || exit 2
echo "$RESPONSE"
exit "$API_EXIT"
""")
    gh.chmod(0o755)

    def run(event="push", ref="refs/heads/main", response=POLICY, api_exit=0):
        env = {
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
            "GITHUB_EVENT_NAME": event,
            "GITHUB_REF": ref,
            "GITHUB_REPOSITORY": "owner/repo",
            "RESPONSE": response if isinstance(response, str) else json.dumps(response),
            "API_EXIT": str(api_exit),
        }
        return subprocess.run(["bash", "-c", GUARD["run"]], env=env, check=False,
                              capture_output=True, text=True, timeout=10)

    return run


@pytest.mark.parametrize("event", ["push", "schedule"])
def test_main_with_selected_branches_passes(run_guard, event):
    result = run_guard(event)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("event,ref", [
    ("pull_request", "refs/pull/1/merge"),
    ("pull_request", "refs/heads/main"),
    ("workflow_dispatch", "refs/heads/main"),
    ("push", "refs/heads/feature"),
    ("push", "refs/tags/main"),
    ("schedule", "refs/heads/other"),
])
def test_untrusted_events_or_refs_fail(run_guard, event, ref):
    assert run_guard(event, ref).returncode != 0


@pytest.mark.parametrize("response", [
    "", "<html>", "{", {}, None,
    {**POLICY, "name": "other"},
    {**POLICY, "protection_rules": []},
    {**POLICY, "protection_rules": [{"type": "required_reviewers"}]},
    {**POLICY, "deployment_branch_policy": None},
    {**POLICY, "deployment_branch_policy": {"protected_branches": True,
                                          "custom_branch_policies": False}},
])
def test_unknown_or_unprotected_environment_fails(run_guard, response):
    assert run_guard(response=response).returncode != 0


def test_failed_request_with_parseable_body_still_fails(run_guard):
    assert run_guard(api_exit=1).returncode != 0
