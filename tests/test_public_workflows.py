"""Public CI requirements apply to every workflow, including disabled files."""
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = {
    path.name: yaml.load(path.read_text(), Loader=yaml.BaseLoader)
    for path in sorted((ROOT / ".github/workflows").glob("*.y*ml"))
}


@pytest.mark.parametrize("name", WORKFLOWS)
def test_public_workflow(name):
    workflow = WORKFLOWS[name]
    triggers = workflow["on"]
    events = {triggers} if isinstance(triggers, str) else set(triggers)
    assert "pull_request_target" not in events
    permissions = workflow["permissions"]
    assert permissions == "read-all" or set(permissions.values()) <= {"read"}
    if events & {"pull_request", "issue_comment", "pull_request_review",
                 "pull_request_review_comment"}:
        assert not re.search(r"\bsecrets\b", str(workflow), re.IGNORECASE)
        assert all("environment" not in job for job in workflow["jobs"].values())
    for job in workflow["jobs"].values():
        assert job["runs-on"] in {"cw-static-pub-x64-4c", "cw-static-pub-arm-4c"}
        for step in job["steps"]:
            if "uses" not in step:
                continue
            action, _, pin = step["uses"].partition("@")
            assert re.fullmatch(r"[0-9a-f]{40}", pin), step["uses"]
            if action == "actions/checkout":
                assert step["with"]["persist-credentials"] == "false"


def test_comment_scanner_reads_only_trusted_code():
    workflow = WORKFLOWS["pr-text-hygiene.yml"]
    assert "issue_comment" in workflow["on"]
    job = workflow["jobs"]["scan-pr-text"]
    assert "permissions" not in job
    assert all("github.event.comment" not in step.get("run", "") for step in job["steps"])
    checkout = job["steps"][0]
    assert checkout["with"]["ref"] == "${{ github.event.pull_request.base.sha || github.sha }}"
    assert "github.event.comment.body" not in str(job)


def test_renovate_rebuild_is_bound_to_the_bot_push():
    workflow = WORKFLOWS["renovate-build.yml"]
    assert workflow["on"] == {"push": {"branches": ["renovate/**"]}}
    job = workflow["jobs"]["rebuild"]
    assert job["if"].split(" && ") == [
        "github.event.sender.id == 29139614",
        "github.event.sender.type == 'Bot'",
        "startsWith(github.ref, 'refs/heads/renovate/')",
        "github.event.deleted == false",
    ]
    steps = job["steps"]
    assert steps[0]["with"]["ref"] == "${{ github.sha }}"
    assert steps[-3]["id"] == "commit"
    token, push = steps[-2:]
    assert token["if"] == push["if"] == "steps.commit.outputs.changed == 'true'"
    assert token["with"]["permission-contents"] == "write"
    assert "permission-pull-requests" not in token["with"]
    assert "push origin" in push["run"]
    assert "--force" not in push["run"]


def test_release_app_is_scoped_to_the_repository():
    workflow = WORKFLOWS["release.yml"]
    assert workflow["on"] == {"push": {"branches": ["main"]}}
    job = workflow["jobs"]["release-please"]
    assert "permissions" not in job
    token = next(step for step in job["steps"] if step.get("id") == "app-token")
    inputs = token["with"]
    assert inputs["repositories"] == "${{ github.event.repository.name }}"
    assert {k: v for k, v in inputs.items() if k.startswith("permission-")} == {
        "permission-contents": "write", "permission-pull-requests": "write",
    }
