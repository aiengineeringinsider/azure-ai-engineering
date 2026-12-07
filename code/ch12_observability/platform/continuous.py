"""Project 5: continuous evaluation of a Foundry agent in production.

A rule samples completed agent responses and runs evaluators on them in the service,
with no test dataset: it answers 'how good are the answers users actually get?'.
The project's managed identity needs the Foundry User role (formerly Azure AI User)
on the project for the rule to run evaluations.

    python -m ch12_observability.platform.continuous opspilot-agent
"""
import os
import sys

from azure.ai.projects import AIProjectClient
from azure.ai.projects.models import (AzureAIDataSourceConfig, ContinuousEvaluationRuleAction, EvaluationRule,
                                      EvaluationRuleEventType, EvaluationRuleFilter,
                                      TestingCriterionAzureAIEvaluator)
from azure.identity import DefaultAzureCredential


def criteria(judge_deployment: str) -> list[TestingCriterionAzureAIEvaluator]:
    def ev(name: str, builtin: str, needs_model: bool) -> TestingCriterionAzureAIEvaluator:
        return TestingCriterionAzureAIEvaluator(
            type="azure_ai_evaluator", name=name, evaluator_name=builtin,
            initialization_parameters={"deployment_name": judge_deployment} if needs_model else None)

    return [ev("task_adherence", "builtin.task_adherence", True),
            ev("coherence", "builtin.coherence", True),
            ev("violence", "builtin.violence", False),
            ev("indirect_attack", "builtin.indirect_attack", False)]


def enable(agent_name: str, *, sampling_rate: float = 10.0, max_hourly_runs: int = 100) -> str:
    with (AIProjectClient(endpoint=os.environ["PROJECT_ENDPOINT"], credential=DefaultAzureCredential()) as project,
          project.get_openai_client() as openai):
        evaluation = openai.evals.create(
            name=f"continuous-{agent_name}",
            data_source_config=AzureAIDataSourceConfig(type="azure_ai_source", scenario="responses"),
            testing_criteria=criteria(os.environ.get("JUDGE_DEPLOYMENT", "gpt-5")))
        rule = project.evaluation_rules.create_or_update(
            id=f"continuous-{agent_name}",
            evaluation_rule=EvaluationRule(
                display_name=f"Continuous evaluation for {agent_name}",
                description="Samples completed responses; results feed the Project 5 dashboard and alerts.",
                action=ContinuousEvaluationRuleAction(eval_id=evaluation.id, sampling_rate=sampling_rate,
                                                      max_hourly_runs=max_hourly_runs),
                event_type=EvaluationRuleEventType.RESPONSE_COMPLETED,
                filter=EvaluationRuleFilter(agent_name=agent_name),
                enabled=True))
        return rule.id


if __name__ == "__main__":
    print(enable(sys.argv[1]))
