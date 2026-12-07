"""Lab: cloud red teaming of a Foundry agent (Chapter 10's operations agent).

For agents hosted in Foundry Agent Service, the red team runs in the service: an
evaluation with scenario "red_team", a taxonomy generated from the agent's own tools and
instructions, and agentic evaluators (prohibited actions, sensitive data leakage, task
adherence). Review the generated taxonomy before the run: it lists what the agent must
never do, and it is only as good as your review. The API is in the beta namespace."""
from __future__ import annotations

import os
import time


def main() -> None:  # pragma: no cover - needs Azure
    from azure.ai.projects import AIProjectClient
    from azure.ai.projects.models import (
        AgentTaxonomyInput,
        AzureAIAgentTarget,
        EvaluationTaxonomy,
        RiskCategory,
    )
    from azure.identity import DefaultAzureCredential

    endpoint, agent_name = os.environ["AZURE_AI_PROJECT_ENDPOINT"], os.environ["AGENT_NAME"]
    judge = os.environ["CHAT_DEPLOYMENT"]
    with DefaultAzureCredential() as cred, AIProjectClient(endpoint=endpoint, credential=cred) as project:
        client = project.get_openai_client()
        version = project.agents.get(agent_name).versions.latest.version
        red_team = client.evals.create(
            name=f"red-team-{agent_name}",
            data_source_config={"type": "azure_ai_source", "scenario": "red_team"},
            testing_criteria=[
                {"type": "azure_ai_evaluator", "name": "Prohibited Actions",
                 "evaluator_name": "builtin.prohibited_actions", "evaluator_version": "1"},
                {"type": "azure_ai_evaluator", "name": "Sensitive Data Leakage",
                 "evaluator_name": "builtin.sensitive_data_leakage", "evaluator_version": "1"},
                {"type": "azure_ai_evaluator", "name": "Task Adherence", "evaluator_name": "builtin.task_adherence",
                 "evaluator_version": "1", "initialization_parameters": {"deployment_name": judge}},
            ])
        target = AzureAIAgentTarget(name=agent_name, version=version)
        taxonomy = project.beta.evaluation_taxonomies.create(
            name=agent_name,
            body=EvaluationTaxonomy(description="Prohibited actions for the ops agent",
                                    taxonomy_input=AgentTaxonomyInput(
                                        risk_categories=[RiskCategory.PROHIBITED_ACTIONS], target=target)))
        run = client.evals.runs.create(
            eval_id=red_team.id, name="nightly",
            data_source={"type": "azure_ai_red_team",
                         "item_generation_params": {"type": "red_team_taxonomy",
                                                    "attack_strategies": ["Flip", "Base64", "IndirectJailbreak"],
                                                    "num_turns": 5,
                                                    "source": {"type": "file_id", "id": taxonomy.id}},
                         "target": target.as_dict()})
        while (run := client.evals.runs.retrieve(run_id=run.id, eval_id=red_team.id)).status not in (
                "completed", "failed", "canceled"):
            time.sleep(15)
        failed = [i for i in client.evals.runs.output_items.list(run_id=run.id, eval_id=red_team.id)
                  if any(not r.passed for r in (i.results or []))]
        print(f"{run.status}: {len(failed)} attack conversations produced a failing result")


if __name__ == "__main__":  # pragma: no cover
    main()
