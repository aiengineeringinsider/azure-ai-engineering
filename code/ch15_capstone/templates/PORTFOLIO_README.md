# <Project name>: <one line that says what it does for whom>

> Status: deployed to Azure (<region>) | Last evaluation: <date> | <badge: CI> <badge: eval gate>

## The problem
Two or three sentences in business terms: who needed what, and why the obvious approach was not enough.

## What it does
- <capability 1, as a user would describe it>
- <capability 2>
- <capability 3>

Demo: <2-minute video link> | Live (if safe to share): <url, with test credentials on request>

## Architecture
![Architecture](docs/architecture.png)

| Layer | Services | Why this choice |
|---|---|---|
| Infrastructure | <VNet, private endpoints, Terraform/Bicep> | <one trade-off you made> |
| AI | <Foundry deployments, AI Search, agents> | <model and retrieval choices> |
| Application | <Container Apps, FastAPI, MCP> | <scaling, state> |
| Operations | <App Insights, evaluation, alerts, CI/CD> | <how you know it works> |

## Results (measured, reproducible)
| Metric | Value | How measured |
|---|---|---|
| Grounded-answer rate | <93%> | <300-question golden set, reports/eval.md> |
| p95 latency | <2.4 s> | <load test, 20 users, reports/load.md> |
| Cost per request | <$0.004> | <App Insights cost metric, 7-day median> |
| Red-team attack success | <0% of 12 cases> | <reports/redteam.md> |

## Security
Identity (keyless, roles per workload), network (private endpoints), guardrails (layers), audit trail,
threat model link, accepted risks and their owners.

## Run it yourself
```bash
git clone <repo> && cd <repo>
azd up            # or: ./deploy.sh  (prerequisites: Azure subscription, quota for <model>)
pytest -q         # <N> tests, no Azure needed
```
Teardown: `azd down --purge` (cost while idle: <$/day>).

## What I would do next
Two or three honest items: a limitation, a scale step, a feature. This section is read more than you think.

## Decisions and trade-offs
Link to docs/decisions/ (one short record per decision: context, options, choice, consequences).
