# Azure AI Foundry Engineer: Companion Code

Companion code for the book **Azure AI Foundry Engineer: The Complete Engineering Roadmap** (First Edition, December 2026) by AI Engineering Insider.

Every listing in the book whose caption starts with `code/` is printed from this repository, so the book and the code stay in sync.

## Layout

```
code/
  requirements.txt        pinned Python dependencies for every lab
  common/                 settings, credentials, OpenAI and Search client factories
  ch02_postings/          job-posting parser and skills-gap scoring
  ch03_roadmap/           twenty-week roadmap planner
  ch04_foundations/       provisioning and teardown scripts (Azure CLI, azd)
  ch05_identity/          keyless FastAPI app, private networking (Bicep)
  ch06_containers/        Dockerfile, Container Apps and AKS deployment
  ch07_foundry/           streaming, structured output, keyless API
  ch08_ingestion/         Event Grid + Functions ingestion pipeline, chunkers, cache
  ch09_rag/               Project 1: enterprise RAG API and evaluation suite
  ch10_agents/            single agent, MCP server, persistent state
  ch11_multiagent/        Project 2 (research system), Project 3 (claims automation)
  ch12_observability/     Project 5: tracing, evaluation and observability platform
  ch13_delivery/          Project 4: Terraform, Bicep, GitHub Actions, Azure DevOps
  ch14_security/          guardrails pipeline and red-team harness
  ch15_capstone/          capstone API, deployment sequence, portfolio and readiness tools
  tests/                  pytest suite for the logic that runs without Azure
```

## Quick start

Python 3.12 or later is recommended.

```bash
cd code
python -m venv .venv
. .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
pytest -q                        # runs offline, no Azure subscription needed
```

The tests cover everything that can run without Azure: chunking, rank fusion, retrieval metrics, prompt assembly and citation checks, retries and idempotency, guardrails, routing, token budgets, and the red-team harness (with model doubles).

## Running against Azure

Code that calls Azure reads its endpoints from environment variables and authenticates with `DefaultAzureCredential`. After `az login` it runs on your laptop, and under a managed identity it runs in Azure, with no keys in code. Each chapter of the book lists the variables and the deployment commands for its lab.

- **Bicep:** `az deployment group create -g <rg> -f <chapter>/infra/main.bicep`.
- **Terraform:** files are in `code/ch13_delivery/terraform`. Run `terraform init && terraform validate` before your first plan.
- **CI/CD:** the GitHub Actions workflows in `code/ch13_delivery/github/workflows` must be copied to `.github/workflows` in your own repository to run.

> **Cost and safety:** the labs create billable Azure resources. Use a sandbox subscription, set a budget alert, and run each chapter's teardown step when you finish.

## Versions

Package and API versions were checked in December 2026. Several Foundry features used in Chapters 10 to 14 (cloud red teaming, agent network injection, Defender for AI agents) were still in preview at that time and may change.

## License

The code is released under the MIT License (see `LICENSE`). The book text is not part of this repository and is not covered by this license.
# azure-ai-engineering
