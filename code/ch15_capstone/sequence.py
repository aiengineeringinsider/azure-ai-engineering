"""Section 15.2: the 18-step deployment sequence, from Terraform state to production.

Each step names its layer, the command that performs it, a check that proves it worked,
and the steps it depends on. The runner refuses to start a step whose dependencies have
not passed their checks, records progress in a state file so a failed run resumes where
it stopped, and renders the same data as the runbook in the capstone README."""
from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Step:
    n: int
    layer: str                  # infrastructure | ai | application | operations
    name: str
    run: str                    # the command (shell), from the repository root
    verify: str                 # a command that exits 0 only if the step's outcome is true
    after: tuple[int, ...] = ()
    chapter: int = 0


# The Foundry account comes from the Chapter 14 template, which carries network injection;
# Terraform supplies observability and the app platform (the stack's foundry module is not targeted).
T = "code/ch13_delivery/terraform/stack"
I14, I15 = "code/ch14_security/infra", "code/ch15_capstone/infra"
SUITE = "code/ch12_observability/platform/suites/ops-agent.yml"
STEPS: tuple[Step, ...] = (
    Step(1, "infrastructure", "Bootstrap state storage and federated pipeline identities",
         "./code/ch13_delivery/bootstrap/state.sh && ./code/ch13_delivery/bootstrap/oidc.sh",
         "az storage container show -n tfstate --account-name $STATE_SA --auth-mode login -o none", (), 13),
    Step(2, "infrastructure", "Platform policies and Defender plans",
         f"az deployment sub create -l $LOCATION -f {I14}/policy.bicep -p approvedModelsPolicyId=$MODELS_POLICY"
         " && az security pricing create -n AI --tier Standard",
         "az policy assignment show -n foundry-private-entra -o none", (1,), 14),
    Step(3, "infrastructure", "Observability: Log Analytics and Application Insights",
         f"cd {T} && terraform plan -out=tfplan -target=module.observability && terraform apply tfplan",
         "az monitor log-analytics workspace show -g $RG -n $PREFIX-law -o none", (1,), 12),
    Step(4, "infrastructure", "Network and private Foundry: VNet, agent subnet, DNS, audit storage",
         f"az deployment group create -g $RG -f {I14}/network.bicep -p prefix=$PREFIX logAnalyticsId=$LA_ID",
         "test \"$(az cognitiveservices account show -g $RG -n $PREFIX-foundry"
         " --query properties.publicNetworkAccess -o tsv)\" = Disabled", (2, 3), 14),
    Step(5, "ai", "Foundry project and model deployments: approved models, pinned versions",
         "az cognitiveservices account project create -g $RG -n $PREFIX-foundry -l $LOCATION --project-name capstone"
         " && az cognitiveservices account deployment create -g $RG -n $PREFIX-foundry"
         " --deployment-name $CHAT_DEPLOYMENT --model-name gpt-5-mini --model-version 2025-08-07"
         " --model-format OpenAI --sku-name DataZoneStandard --sku-capacity 50",
         "az cognitiveservices account deployment show -g $RG -n $PREFIX-foundry"
         " --deployment-name $CHAT_DEPLOYMENT -o none", (4,), 7),
    Step(6, "ai", "Data services: AI Search, Cosmos DB, Key Vault behind private endpoints",
         f"az deployment group create -g $RG -f {I15}/data.bicep -p prefix=$PREFIX workerPrincipalId=$WORKER_PRINCIPAL",
         "test \"$(az search service show -g $RG -n $PREFIX-search --query publicNetworkAccess -o tsv)\" = disabled",
         (4,), 9),
    Step(7, "application", "App platform: registry, Container Apps environment, identities, roles",
         f"cd {T} && terraform plan -out=tfplan -target=module.app && terraform apply tfplan",
         "az containerapp env show -g $RG -n $PREFIX-env --query properties.vnetConfiguration.internal -o tsv"
         " | grep -qi true", (4, 5), 13),
    Step(8, "ai", "Content: create the index, ingest runbooks, verify the document count",
         "cd code && ./ch08_ingestion/deploy.sh",
         "python -m ch15_capstone.checks index-docs --min 50", (6,), 8),
    Step(9, "application", "MCP tool server and agent images: build once, scan, sign",
         "gh workflow run release.yml --ref main",
         "notation verify $ACR.azurecr.io/capstone@$DIGEST", (7,), 14),
    Step(10, "application", "Deploy to dev by digest; smoke tests on the readiness endpoint",
         "gh workflow run release.yml --ref main -f environment=dev",
         "curl -fsS https://$DEV_FQDN/readyz", (8, 9), 13),
    Step(11, "operations", "Evaluation baseline: golden set on the dev revision, promoted as baseline",
         f"python -m ch12_observability.platform.job {SUITE} --promote-baseline",
         f"python -m ch12_observability.platform.job {SUITE} --fast", (10,), 12),
    Step(12, "operations", "Security gate: red-team corpus and guardrail configuration",
         "python -m ch14_security.redteam.harness",
         "python -m ch15_capstone.checks audit", (10,), 14),
    Step(13, "application", "Edge: Front Door with WAF, API Management AI gateway",
         f"az deployment group create -g $RG -f {I15}/edge.bicep -p prefix=$PREFIX containerAppsEnvId=$ENV_ID"
         " appFqdn=$APP_FQDN publisherEmail=$OWNER_EMAIL gatewayAppIdUri=$GATEWAY_AUDIENCE",
         "test \"$(curl -s -o /dev/null -w '%{http_code}' -X POST https://$EDGE_HOST/v1/chat)\" = 401",
         (7, 10), 14),
    Step(14, "operations", "Monitoring: alerts, workbook, continuous evaluation, Defender routing",
         "cd code && ./ch12_observability/platform/deploy.sh",
         "test \"$(az monitor scheduled-query list -g $RG --query 'length(@)' -o tsv)\" -ge 5", (11, 13), 12),
    Step(15, "operations", "Production approval: reviewers on the prod environment",
         "echo 'Approve the prod deployment in GitHub: Environments > prod'",
         "gh api repos/$REPO/actions/runs/$RUN_ID --jq .status | grep -qv waiting", (11, 12, 14), 13),
    Step(16, "application", "Production canary: 5, 25, 50, 100 percent with automatic rollback",
         "python -m ch13_delivery.delivery.canary --resource-group $RG --app $PREFIX-app --stable $STABLE"
         " --canary $CANARY --workspace-id $LA_WORKSPACE_ID",
         "test \"$(az containerapp ingress traffic show -g $RG -n $PREFIX-app"
         " --query \"[?revisionName=='$CANARY'].weight | [0]\" -o tsv)\" = 100", (15,), 13),
    Step(17, "operations", "Rollback drill: previous revision back to 100 percent, then forward again",
         "RG=$RG APP=$PREFIX-app ./code/ch13_delivery/delivery/rollback.sh",
         "curl -fsS https://$EDGE_HOST/healthz", (16,), 13),
    Step(18, "operations", "Handover: verify the audit chain, budget alerts, runbook sign-off",
         "python -m ch15_capstone.checks audit && az consumption budget list -g $RG -o table",
         "test -f docs/handover-signed.md", (17,), 14),
)


def check_order(steps: tuple[Step, ...] = STEPS) -> list[str]:
    """Every dependency exists and comes earlier; numbering is 1..N without gaps."""
    problems = []
    if [s.n for s in steps] != list(range(1, len(steps) + 1)):
        problems.append("steps must be numbered 1..N in order")
    for s in steps:
        problems += [f"step {s.n} depends on later or unknown step {d}" for d in s.after if not 0 < d < s.n]
    return problems


def ready(done: set[int], steps: tuple[Step, ...] = STEPS) -> list[Step]:
    """Steps whose dependencies have all passed and that are not done yet."""
    return [s for s in steps if s.n not in done and set(s.after) <= done]


Shell = Callable[[str], int]


def shell(cmd: str) -> int:  # pragma: no cover - runs real commands
    return subprocess.run(cmd, shell=True, check=False).returncode


def execute(state_file: Path, *, sh: Shell = shell, until: int = len(STEPS), dry_run: bool = False) -> list[int]:
    """Run steps in order up to `until`, resuming from the state file. A step is done only
    when its verify command passes; a failed step stops the run."""
    done = set(json.loads(state_file.read_text())) if state_file.exists() else set()
    for s in STEPS:
        if s.n > until or s.n in done:
            continue
        missing = set(s.after) - done
        if missing:
            raise RuntimeError(f"step {s.n} blocked by {sorted(missing)}")
        if dry_run:
            print(f"[{s.n:>2}] {s.name}\n     run:    {s.run}\n     verify: {s.verify}")
            done.add(s.n)
            continue
        if sh(s.run) != 0 or sh(s.verify) != 0:
            state_file.write_text(json.dumps(sorted(done)))
            raise RuntimeError(f"step {s.n} failed: {s.name}")
        done.add(s.n)
        state_file.write_text(json.dumps(sorted(done)))
    return sorted(done)


def runbook() -> str:
    lines = ["| # | Layer | Step | Depends on | Chapter |", "|---|---|---|---|---|"]
    lines += [f"| {s.n} | {s.layer} | {s.name} | {', '.join(map(str, s.after)) or '-'} | {s.chapter} |" for s in STEPS]
    return "\n".join(lines)
