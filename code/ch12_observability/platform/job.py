"""Project 5 entry point: run one or more suites and publish the results.

    python -m ch12_observability.platform.job suites/support-rag.yml [--promote-baseline]

Exit code 1 when any suite fails a threshold or regresses, so the same command is a
CI gate (Chapter 13) and a scheduled Container Apps job whose failures raise an alert."""
import argparse
import asyncio
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from ch12_observability.llmops.pricing import PriceTable
from ch12_observability.llmops.telemetry import setup_telemetry
from ch12_observability.platform.runner import (foundry_judges, report_json, run_suite, to_markdown,
                                                version_info)
from ch12_observability.platform.store import BlobReportStore, LocalReportStore
from ch12_observability.platform.suite import Suite
from ch12_observability.platform.targets import build_target


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("suites", nargs="+", type=Path)
    ap.add_argument("--promote-baseline", action="store_true")
    ap.add_argument("--fast", action="store_true", help="skip LLM judges")
    args = ap.parse_args(argv)

    from azure.identity import DefaultAzureCredential

    cred = DefaultAzureCredential(managed_identity_client_id=os.environ.get("AZURE_CLIENT_ID"))
    if os.environ.get("APPLICATIONINSIGHTS_CONNECTION_STRING"):
        setup_telemetry("eval-platform", os.environ.get("APP_BUILD", "local"))
    store = (BlobReportStore(os.environ["EVAL_STORAGE_URL"], cred) if os.environ.get("EVAL_STORAGE_URL")
             else LocalReportStore(Path("eval-out")))
    prices = PriceTable.load()
    judges = None if args.fast else foundry_judges({
        "azure_endpoint": os.environ["AZURE_OPENAI_ENDPOINT"],
        "azure_deployment": os.environ.get("JUDGE_DEPLOYMENT", "gpt-5")})
    openai_client = None
    if os.environ.get("PROJECT_ENDPOINT"):
        from azure.ai.projects import AIProjectClient

        openai_client = AIProjectClient(os.environ["PROJECT_ENDPOINT"], cred).get_openai_client()

    ok = True
    for path in args.suites:
        suite = Suite.load(path)
        target = build_target(suite.target, credential=cred, openai_client=openai_client)
        report = asyncio.run(run_suite(suite, target, prices=prices, judges=judges,
                                       baseline=store.baseline(suite.name), version=version_info()))
        where = store.save_report(suite.name, report.run_id, datetime.now(UTC).strftime("%Y-%m-%d"),
                                  report_json(report), to_markdown(report))
        print(to_markdown(report), f"\nreport: {where}\n")
        if os.environ.get("GITHUB_STEP_SUMMARY"):            # CI: show the table on the run page
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as fh:
                fh.write(to_markdown(report) + "\n")
        if report.passed and args.promote_baseline:
            store.promote(suite.name, report.summary, report.run_id)
        ok &= report.passed
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
