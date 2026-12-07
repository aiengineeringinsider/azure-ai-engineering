"""Chapter 13 tests: image versioning, change impact rules, the Terraform plan guard,
the canary controller, and structural checks on the pipelines and Terraform code."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from ch13_delivery.delivery import impact, plan_guard
from ch13_delivery.delivery.canary import Health, Step, Thresholds, decide, rollout
from ch13_delivery.delivery.version import bump, by_digest, image_tag, revision_suffix

HERE = Path(__file__).resolve().parents[1]
D = HERE / "ch13_delivery"


# ---------------------------------------------------------------- versions
def test_image_tags_and_digests():
    assert image_tag("1.4.0", "abc1234def") == "1.4.0-abc1234"
    assert revision_suffix("1.4.0-abc1234") == "1-4-0-abc1234"
    assert bump("1.4.2", "minor") == "1.5.0"
    with pytest.raises(ValueError):
        image_tag("v1.4", "abc1234")
    with pytest.raises(ValueError):
        by_digest("acr.azurecr.io", "ragchat", "latest")
    assert by_digest("acr.azurecr.io", "ragchat", "sha256:" + "a" * 64).endswith("@sha256:" + "a" * 64)


# ---------------------------------------------------------------- change impact
@pytest.mark.parametrize("paths,expected,absent", [
    (["code/ch12_observability/prompts/support-answer.prompt.md"], {"prompt-lock", "eval-full"}, {"iac-plan"}),
    (["README.md"], set(), {"unit", "eval-fast"}),
    (["code/ch09_rag/retrieval.py"], {"unit", "eval-fast", "image"}, {"eval-full"}),
    (["code/ch13_delivery/terraform/envs/prod.tfvars"], {"iac-plan", "eval-full", "canary-long"}, {"image"}),
    (["code/ch13_delivery/terraform/modules/foundry/main.tf"], {"iac-plan"}, {"eval-full"}),
    (["somewhere/unknown.bin"], impact.ALL, set()),
])
def test_change_impact(paths, expected, absent):
    gates = impact.gates_for(paths)
    assert expected <= gates and not (absent & gates)


# ---------------------------------------------------------------- plan guard
def change(address, rtype, actions, azapi_type=None):
    before = {"type": azapi_type} if azapi_type else {}
    return {"address": address, "type": rtype, "change": {"actions": actions, "before": before}}


def test_plan_guard_blocks_stateful_deletes():
    plan = {"resource_changes": [
        change("module.foundry.azapi_resource.account", "azapi_resource", ["delete", "create"],
               "Microsoft.CognitiveServices/accounts@2025-06-01"),
        change("module.foundry.azapi_resource.deployment[\"chat-2026-05\"]", "azapi_resource", ["delete"],
               "Microsoft.CognitiveServices/accounts/deployments@2025-06-01"),
        change("module.observability.azurerm_log_analytics_workspace.this", "azurerm_log_analytics_workspace", ["delete"]),
        change("module.app.azurerm_container_app.app", "azurerm_container_app", ["update"]),
    ]}
    problems = plan_guard.violations(plan)
    assert len(problems) == 2 and "replace" in problems[0] and "delete" in problems[1]
    # retiring an old model deployment is allowed; an explicit allow-list unblocks a planned delete
    assert plan_guard.violations(plan, {"module.foundry.azapi_resource.account",
                                        "module.observability.azurerm_log_analytics_workspace.this"}) == []


# ---------------------------------------------------------------- canary decisions
STABLE = Health(requests=5000, error_rate=0.004, p95_ms=2100, citation_rate=0.93, cost_per_request=0.0021)
T = Thresholds()


def test_decide():
    assert decide(Health(800, 0.005, 2200, 0.92, 0.0022), STABLE, T).action == "promote"
    assert decide(Health(50, 0.0, 2000, 0.95, 0.002), STABLE, T).action == "wait"
    assert decide(Health(10, 0.4, 2000), STABLE, T).action == "rollback"           # obvious failure, little traffic
    slow = decide(Health(800, 0.004, 3200, 0.93, 0.0021), STABLE, T)
    assert slow.action == "rollback" and "p95" in slow.reasons[0]
    ungrounded = decide(Health(800, 0.004, 2100, 0.80, 0.0021), STABLE, T)
    assert ungrounded.action == "rollback" and "citation rate" in ungrounded.reasons[0]
    pricey = decide(Health(800, 0.004, 2100, 0.93, 0.0035), STABLE, T)
    assert pricey.action == "rollback" and "cost/request" in pricey.reasons[0]


class FakeTraffic:
    def __init__(self):
        self.history = []

    def set_weights(self, weights):
        self.history.append(dict(weights))


class FakeHealth:
    def __init__(self, canary_series):
        self.series, self.calls = list(canary_series), 0

    def health(self, revision, minutes):
        if revision == "app--stable":
            return STABLE
        self.calls += 1
        return self.series.pop(0) if len(self.series) > 1 else self.series[0]


STEPS = [Step(5, 10, 30), Step(50, 10, 30), Step(100, 0, 0)]


def test_rollout_promotes_on_evidence():
    traffic = FakeTraffic()
    good = Health(900, 0.004, 2150, 0.93, 0.0021)
    out = rollout(traffic, FakeHealth([good]), "app--stable", "app--new", steps=STEPS, sleep=lambda s: None,
                  log=lambda m: None)
    assert out == "promoted"
    assert [h["app--new"] for h in traffic.history] == [5, 50, 100]


def test_rollout_rolls_back_on_regression_and_on_missing_evidence():
    traffic = FakeTraffic()
    series = [Health(900, 0.004, 2150, 0.93, 0.0021)] * 2 + [Health(900, 0.05, 2150, 0.93, 0.0021)]
    out = rollout(traffic, FakeHealth(series), "app--stable", "app--new", steps=STEPS, sleep=lambda s: None,
                  log=lambda m: None)
    assert out == "rolled_back" and traffic.history[-1] == {"app--stable": 100, "app--new": 0}

    traffic = FakeTraffic()
    out = rollout(traffic, FakeHealth([Health(20, 0.0, 2000)]), "app--stable", "app--new", steps=STEPS,
                  sleep=lambda s: None, log=lambda m: None)
    assert out == "rolled_back" and len(traffic.history) == 2      # never got past 5%


# ---------------------------------------------------------------- pipelines
def load(p):
    return yaml.safe_load((D / p).read_text())


def test_github_workflows_are_keyless_and_gated():
    ci, rel, infra = load("github/workflows/ci.yml"), load("github/workflows/release.yml"), load("github/workflows/infra.yml")
    for wf in (ci, rel, infra):
        assert wf["permissions"]["id-token"] == "write"
        text = json.dumps(wf)
        assert "client-secret" not in text and "ARM_CLIENT_SECRET" not in text
    assert ci["jobs"]["eval-gate"]["environment"] == "dev-preview"
    assert rel["jobs"]["prod"]["environment"] == "prod" and rel["jobs"]["prod"]["needs"] == ["build", "dev"]
    assert infra["jobs"]["apply-prod"]["environment"] == "prod"
    assert infra["concurrency"]["cancel-in-progress"] is False
    # prod applies the saved, reviewed plan, never a fresh one
    assert any("terraform apply -input=false tfplan" in s.get("run", "") for s in infra["jobs"]["apply-prod"]["steps"])


def test_release_pins_traffic_before_creating_the_canary():
    steps = {s.get("name"): s.get("run", "") for s in load("github/workflows/release.yml")["jobs"]["prod"]["steps"]}
    script = steps["Create the canary revision with no traffic"]
    assert script.index('--revision-weight "$STABLE=100"') < script.index("az containerapp update")
    assert "@${{ needs.build.outputs.digest }}" in script                       # deploy by digest


def test_azure_devops_pipelines_parse_and_use_federation():
    for p in ("azure-pipelines/infra.yml", "azure-pipelines/release.yml"):
        text = (D / p).read_text()
        yaml.safe_load(text)
        assert "ARM_CLIENT_SECRET" not in text
    assert "ARM_OIDC_AZURE_SERVICE_CONNECTION_ID" in (D / "azure-pipelines/infra.yml").read_text()


# ---------------------------------------------------------------- terraform
def test_terraform_conventions():
    tf = D / "terraform"
    app = (tf / "modules/app_platform/main.tf").read_text()
    assert "ignore_changes" in app and "traffic_weight" in app        # releases own image and traffic
    assert 'revision_mode                = "Multiple"' in app
    foundry = (tf / "modules/foundry/main.tf").read_text()
    assert "disableLocalAuth       = true" in foundry and '"NoAutoUpgrade"' in foundry
    for env in ("dev", "prod"):
        tfvars = (tf / f"envs/{env}.tfvars").read_text()
        active = re.search(r'active_chat_deployment\s*=\s*"([^"]+)"', tfvars).group(1)
        assert f'"{active}"' in tfvars.split("deployments", 1)[1]
        assert "use_azuread_auth     = true" in (tf / f"envs/{env}.backend.hcl").read_text()


@pytest.mark.skipif(not (shutil.which("terraform") or Path("/home/user/bin/terraform").exists()),
                    reason="terraform CLI not installed")
def test_terraform_fmt():
    exe = shutil.which("terraform") or "/home/user/bin/terraform"
    r = subprocess.run([exe, "fmt", "-check", "-recursive", str(D / "terraform")], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout
