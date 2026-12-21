import subprocess
from pathlib import Path

import yaml

PUBLISH_WORKFLOW = Path(__file__).parents[1] / ".github" / "workflows" / "publish.yml"
ADK_BASE = (
    "ghcr.io/tesserix/base-python-adk-3.14:20261221"
    "@sha256:e568af865b7213021532c1ed03f9ffc49a83ff5668e9d38a6f5f851cd96d6f6f"
)


def test_manager_image_security_gates_container_publication() -> None:
    jobs = yaml.safe_load(PUBLISH_WORKFLOW.read_text())["jobs"]

    assert set(jobs["image"]["needs"]) == {"verify", "manager-image-security"}
    security = jobs["manager-image-security"]
    assert security["permissions"] == {"contents": "read", "packages": "read"}
    build = next(step for step in security["steps"] if "build-push-action" in step.get("uses", ""))
    assert build["with"]["target"] == "roamie-manager-runtime"
    assert build["with"]["load"] is True
    scripts = "\n".join(step.get("run", "") for step in security["steps"])
    assert "smoke_roamie_manager_image.py" in scripts
    assert "--exit-code 1" in scripts
    assert "--severity MEDIUM,HIGH,CRITICAL" in scripts
    assert "--ignorefile /dev/null" in scripts
    assert "--ignore-unfixed" not in scripts


def test_registry_deploy_key_uses_mesh_safe_header() -> None:
    workflow = PUBLISH_WORKFLOW.read_text()

    assert '-H "X-Agentic-Registry-Deploy-Key: ${deploy_key}"' in workflow
    assert '-H "Authorization: Bearer ${REGISTRY_DEPLOY_KEY}"' not in workflow


def test_registry_publish_validates_secret_without_printing_it() -> None:
    workflow = PUBLISH_WORKFLOW.read_text()

    assert 'valid_deploy_key "${REGISTRY_DEPLOY_KEY}"' in workflow
    assert 'valid_deploy_key "${REGISTRY_SRE_DEPLOY_KEY}"' in workflow
    assert "*[!0-9A-Fa-f]*" in workflow
    assert "*[!A-Za-z0-9_-]*" in workflow
    assert "deploy key must be 64-character hex or 72-character URL-safe" in workflow


def test_registry_publish_script_is_valid_posix_shell() -> None:
    job = yaml.safe_load(PUBLISH_WORKFLOW.read_text())["jobs"]["registry"]
    publish = next(
        step for step in job["steps"] if step.get("name") == "Publish reviewed Agent manifests"
    )

    script = publish["run"]
    assert "pipefail" not in script
    assert "[[" not in script
    assert "<<<" not in script

    result = subprocess.run(
        ["/bin/sh", "-n"],
        input=script,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr


def test_registry_publish_uses_the_runtime_python_for_json() -> None:
    job = yaml.safe_load(PUBLISH_WORKFLOW.read_text())["jobs"]["registry"]
    publish = next(
        step for step in job["steps"] if step.get("name") == "Publish reviewed Agent manifests"
    )

    assert "jq" not in publish["run"]
    assert "python -c" in publish["run"]


def test_registry_publish_preserves_http_response_for_diagnostics() -> None:
    workflow = PUBLISH_WORKFLOW.read_text()

    assert "curl --fail" not in workflow
    assert 'cat "${response_file}" >&2' in workflow


def test_registry_publish_identifies_machine_client_to_cloudflare() -> None:
    workflow = PUBLISH_WORKFLOW.read_text()

    assert "User-Agent: Tesserix-Agent-Publisher/1.0" in workflow
    assert '-H "Accept: application/json"' in workflow


def test_registry_publish_rejects_partial_multistatus_failures() -> None:
    workflow = PUBLISH_WORKFLOW.read_text()

    assert "200) ;;" in workflow
    assert "207)" in workflow
    assert 'for entry in document.get("applied") or []' in workflow
    assert 'if entry.get("error")' in workflow
    assert "raise SystemExit(1)" in workflow


def test_registry_publish_uses_repository_bound_oidc_route():
    workflow = yaml.safe_load(
        (Path(__file__).resolve().parents[1] / ".github/workflows/publish.yml").read_text()
    )
    job = workflow["jobs"]["registry"]

    assert job["permissions"] == {"contents": "read", "id-token": "write", "packages": "read"}
    publish = next(
        step for step in job["steps"] if step.get("name") == "Publish reviewed Agent manifests"
    )
    assert publish["env"]["REGISTRY_PUBLISH_URL"] == (
        "https://publish-aregistry.tesserix.app:8443/v0/apply"
    )

    script = publish["run"]
    assert "ACTIONS_ID_TOKEN_REQUEST_URL" in script
    assert "ACTIONS_ID_TOKEN_REQUEST_TOKEN" in script
    assert "audience=agentregistry-publisher.tesserix.app" in script
    assert "Authorization: Bearer ${github_oidc_token}" in script
    assert "X-Publisher-Event: ${GITHUB_EVENT_NAME}" in script
    assert "X-GitHub-OIDC-Token" not in script
    assert "--connect-timeout 5" in script
    assert '"${REGISTRY_PUBLISH_URL}"' in script
    assert "https://aregistry.tesserix.app/v0/apply" not in script


def test_no_manifest_is_published_before_the_evaluation_suite_passes() -> None:
    job = yaml.safe_load(PUBLISH_WORKFLOW.read_text())["jobs"]["registry"]
    names = [step.get("name") for step in job["steps"]]

    gate = next(
        step
        for step in job["steps"]
        if step.get("name") == "Gate the publish on the evaluation suite"
    )
    assert "python -m sre_agent.evaluation evals/sre-investigator.yaml" in gate["run"]
    assert names.index("Gate the publish on the evaluation suite") < names.index(
        "Publish reviewed Agent manifests"
    )


def test_the_gate_runs_inside_the_adk_base_image_production_uses() -> None:
    job = yaml.safe_load(PUBLISH_WORKFLOW.read_text())["jobs"]["registry"]

    assert job["container"]["image"] == ADK_BASE
    assert job["env"]["UV_PROJECT_ENVIRONMENT"] == "/opt/adk-venv"


def test_kora_and_sre_publish_as_distinct_runtime_images() -> None:
    job = yaml.safe_load(PUBLISH_WORKFLOW.read_text())["jobs"]["image"]

    assert job["strategy"]["matrix"]["include"] == [
        {"target": "roamie-manager-runtime", "image": "ghcr.io/tesserix/ai-agents-roamie-manager"},
        {"target": "roamie-runtime", "image": "ghcr.io/tesserix/ai-agents-roamie"},
        {"target": "kora-runtime", "image": "ghcr.io/tesserix/ai-agents"},
        {"target": "sre-runtime", "image": "ghcr.io/tesserix/ai-agents-sre"},
        {"target": "orchestrator-runtime", "image": "ghcr.io/tesserix/ai-agents-orchestrator"},
    ]
    metadata = next(step for step in job["steps"] if step.get("id") == "meta")
    build = next(
        step for step in job["steps"] if "docker/build-push-action" in step.get("uses", "")
    )
    assert metadata["with"]["images"] == "${{ matrix.image }}"
    assert build["with"]["target"] == "${{ matrix.target }}"


def test_sre_publication_uses_a_separate_tenant_scoped_deploy_key() -> None:
    job = yaml.safe_load(PUBLISH_WORKFLOW.read_text())["jobs"]["registry"]
    publish = next(
        step for step in job["steps"] if step.get("name") == "Publish reviewed Agent manifests"
    )

    assert publish["env"]["REGISTRY_DEPLOY_KEY"] == "${{ secrets.MUMBAI_REGISTRY_KORA_DEPLOY_KEY }}"
    assert publish["env"]["REGISTRY_SRE_DEPLOY_KEY"] == (
        "${{ secrets.MUMBAI_REGISTRY_SRE_DEPLOY_KEY }}"
    )
    script = publish["run"]
    assert (
        "registry/sre-investigator.yaml|registry/supervisor.yaml|registry/orchestrator.yaml)"
        ' deploy_key="${REGISTRY_SRE_DEPLOY_KEY}"' in script
    )
    assert "X-Agentic-Registry-Deploy-Key: ${deploy_key}" in script


def test_roamie_publication_has_a_separate_tenant_key():
    workflow = PUBLISH_WORKFLOW.read_text()
    assert "MUMBAI_REGISTRY_ROAMIE_DEPLOY_KEY" in workflow
    assert "registry/roamie/skills/*.yaml" in workflow
    assert "inputs.publish_roamie" in workflow


def test_roamie_mcp_publication_uses_a_pinned_release_and_scoped_identity() -> None:
    job = yaml.safe_load(PUBLISH_WORKFLOW.read_text())["jobs"]["registry"]
    checkout = next(
        step for step in job["steps"] if step.get("name") == "Read released Roamie MCP manifest"
    )
    assert checkout["if"] == "needs.roamie-release.outputs.release == 'true'"
    assert checkout["with"]["repository"] == "tesserix/roamie"
    assert checkout["with"]["ref"] == "4d80d899e9a4c77ff05732d51f37a19eed2a7f80"
    assert checkout["with"]["persist-credentials"] is False
    publish = next(
        step for step in job["steps"] if step.get("name") == "Publish reviewed Agent manifests"
    )
    assert ".roamie-release/services/travel-mcp/mcpserver.json" in publish["run"]
    assert (
        'registry/roamie/*|.roamie-release/*) deploy_key="${REGISTRY_ROAMIE_DEPLOY_KEY}"'
        in publish["run"]
    )


def test_roamie_publication_runs_on_main_push_after_verification() -> None:
    job = yaml.safe_load(PUBLISH_WORKFLOW.read_text())["jobs"]["registry"]
    assert job["if"] == (
        "github.ref == 'refs/heads/main' && "
        "(github.event_name == 'push' || github.event_name == 'workflow_dispatch')"
    )
    assert set(job["needs"]) == {"verify", "image", "roamie-release"}
    assert "github.ref == 'refs/heads/main'" in job["if"]
    publish = next(
        step for step in job["steps"] if step.get("name") == "Publish reviewed Agent manifests"
    )
    assert publish["env"]["PUBLISH_ROAMIE"] == "${{ needs.roamie-release.outputs.release }}"


def test_roamie_dependencies_publish_before_agents():
    job = yaml.safe_load(PUBLISH_WORKFLOW.read_text())["jobs"]["registry"]
    publish = next(s for s in job["steps"] if s.get("name") == "Publish reviewed Agent manifests")
    assert (
        ".roamie-release/services/travel-mcp/tool.json "
        ".roamie-release/services/travel-mcp/mcpserver.json "
        "registry/roamie/skills/*.yaml registry/roamie/*.yaml"
    ) in publish["run"]


_FAKE_GIT = """#!/bin/sh
# Answers only the diff the step makes: exit 1 when the pushed change touched registry/roamie.
[ "$*" = "diff --quiet HEAD^ HEAD -- registry/roamie" ] || exit 2
case "$CHANGED" in registry/roamie/*) exit 1 ;; *) exit 0 ;; esac
"""


def _run_roamie_detection(
    tmp_path: Path, event: str, requested: str, git: str | None, changed: str = ""
) -> tuple[int, str]:
    job = yaml.safe_load(PUBLISH_WORKFLOW.read_text())["jobs"]["roamie-release"]
    detect = next(step for step in job["steps"] if step.get("id") == "roamie")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    if git is not None:
        fake = bin_dir / "git"
        fake.write_text(git)
        fake.chmod(0o755)
    output = tmp_path / "output"
    output.touch()
    env = {
        "CHANGED": changed,
        "EVENT": event,
        "REQUESTED": requested,
        "GITHUB_OUTPUT": str(output),
        "PATH": str(bin_dir),
    }
    result = subprocess.run(
        ["/bin/sh", "-e"],
        input=detect["run"],
        text=True,
        cwd=tmp_path,
        env=env,
        check=False,
        capture_output=True,
    )
    return result.returncode, output.read_text().strip()


def _detect_roamie_release(tmp_path: Path, event: str, requested: str, changed: str) -> str:
    code, output = _run_roamie_detection(tmp_path, event, requested, _FAKE_GIT, changed)
    assert code == 0
    return output


def test_a_push_that_leaves_roamie_alone_does_not_republish_its_tags(tmp_path) -> None:
    release = _detect_roamie_release(tmp_path, "push", "", "registry/meal-planner.yaml")
    assert release == "release=false"


def test_a_push_that_bumps_roamie_publishes_it(tmp_path) -> None:
    release = _detect_roamie_release(tmp_path, "push", "", "registry/roamie/a.yaml")
    assert release == "release=true"


def test_a_dispatch_can_force_a_roamie_publish(tmp_path) -> None:
    release = _detect_roamie_release(tmp_path, "workflow_dispatch", "true", "README.md")
    assert release == "release=true"


def test_a_push_fails_rather_than_republishing_when_git_is_missing(tmp_path) -> None:
    code, output = _run_roamie_detection(tmp_path, "push", "", git=None)
    assert code != 0
    assert output == ""


def test_a_push_fails_rather_than_republishing_when_git_errors(tmp_path) -> None:
    code, output = _run_roamie_detection(tmp_path, "push", "", git="#!/bin/sh\nexit 128\n")
    assert code != 0
    assert output == ""


def test_roamie_release_is_detected_on_a_runner_that_has_git() -> None:
    job = yaml.safe_load(PUBLISH_WORKFLOW.read_text())["jobs"]["roamie-release"]
    assert "container" not in job, "the ADK base image has no git"
    checkout = next(step for step in job["steps"] if "actions/checkout" in step.get("uses", ""))
    assert checkout["with"]["fetch-depth"] == 2
    assert job["outputs"]["release"] == "${{ steps.roamie.outputs.release }}"
