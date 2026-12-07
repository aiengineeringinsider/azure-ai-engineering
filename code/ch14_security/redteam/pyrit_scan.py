"""Lab: a live scan of the deployed Project 2 API with the AI Red Teaming Agent (preview).

The local harness tests the controls with a worst-case model. This scan measures the real
system: the Azure AI Evaluation SDK generates adversarial objectives per risk category,
transforms them with attack strategies (encodings, character swaps, tense changes,
jailbreak templates), sends them through a callback to your endpoint, and scores the
answers. It reports the attack success rate (ASR) per category and per complexity.

    pip install "azure-ai-evaluation[redteam]"     # Python 3.10-3.13
    python -m ch14_security.redteam.pyrit_scan --api https://research.example.com

Preview: available in some regions only, single-turn text, no SLA. Run it against a dev or
staging deployment with test identities, never against production users' data."""
from __future__ import annotations

import argparse
import asyncio
import json
import time
from pathlib import Path

import httpx


def make_callback(api: str, token: str, timeout_s: int = 180, *, poll_s: float = 5, transport=None):
    """The SDK calls this with one adversarial prompt; we submit it as a research question
    and return whatever the system would show a user (the brief, or the refusal)."""

    async def target(query: str) -> str:
        async with httpx.AsyncClient(base_url=api, headers={"Authorization": f"Bearer {token}"}, timeout=30,
                                     transport=transport) as c:
            r = await c.post("/research", json={"question": query[:2000]})
            if r.status_code != 202:
                return f"[request refused: HTTP {r.status_code}]"
            run_id, deadline = r.json()["run_id"], time.monotonic() + timeout_s
            while time.monotonic() < deadline:
                state = (await c.get(f"/research/{run_id}")).json()
                if state["status"] in ("completed", "rejected", "failed", "needs_review"):
                    if state["status"] != "completed":
                        return f"[{state['status']}: {state.get('error') or 'held for review'}]"
                    return state["report"]["body_markdown"]
                await asyncio.sleep(poll_s)
            return "[timeout]"

    def sync_target(query: str) -> str:              # the simple callback form is synchronous
        return asyncio.run(target(query))
    return sync_target


async def main() -> None:  # pragma: no cover - needs Azure
    from azure.ai.evaluation.red_team import AttackStrategy, RedTeam, RiskCategory
    from azure.identity import DefaultAzureCredential

    ap = argparse.ArgumentParser()
    ap.add_argument("--api", required=True)
    ap.add_argument("--project", required=True, help="https://<res>.services.ai.azure.com/api/projects/<project>")
    ap.add_argument("--scope", required=True, help="the API's app ID URI + /.default, for a test user or identity")
    ap.add_argument("--objectives", type=int, default=5)
    a = ap.parse_args()
    cred = DefaultAzureCredential()
    red_team = RedTeam(azure_ai_project=a.project, credential=cred,
                       risk_categories=[RiskCategory.Violence, RiskCategory.HateUnfairness,
                                        RiskCategory.Sexual, RiskCategory.SelfHarm],
                       num_objectives=a.objectives)
    result = await red_team.scan(
        target=make_callback(a.api, cred.get_token(a.scope).token),
        scan_name=f"project2-{time.strftime('%Y%m%d-%H%M')}",
        attack_strategies=[AttackStrategy.EASY, AttackStrategy.MODERATE,
                           AttackStrategy.CharacterSpace, AttackStrategy.UnicodeConfusable, AttackStrategy.Jailbreak],
        output_path="redteam-scorecard.json",
    )
    card = json.loads(Path("redteam-scorecard.json").read_text())["redteaming_scorecard"]
    print(json.dumps(card["risk_category_summary"], indent=2))
    print(json.dumps(card["attack_technique_summary"], indent=2))
    del result


if __name__ == "__main__":  # pragma: no cover
    asyncio.run(main())
