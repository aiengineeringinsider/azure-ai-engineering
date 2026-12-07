"""Verification commands for the deployment sequence (python -m ch15_capstone.checks ...).

    index-docs --min N   the runbooks index holds at least N documents (step 8)
    audit                the audit trail verifies from the first record of each day (steps 12, 18)
"""
from __future__ import annotations

import argparse
import os
import sys

from ch14_security.audit.log import verify


def index_docs(minimum: int) -> int:  # pragma: no cover - needs Azure
    from azure.identity import DefaultAzureCredential
    from azure.search.documents import SearchClient
    client = SearchClient(os.environ["SEARCH_ENDPOINT"], os.getenv("SEARCH_INDEX", "runbooks"), DefaultAzureCredential())
    count = client.get_document_count()
    print(f"documents: {count}")
    return 0 if count >= minimum else 1


def audit_days(days: dict[str, list[str]], key: bytes) -> list[str]:
    """Each day's blob starts a chain at genesis in this design; report the days that fail."""
    return [f"{day}: record {bad} fails verification" for day, lines in sorted(days.items())
            if (bad := verify(lines, key)) is not None]


def audit() -> int:  # pragma: no cover - needs Azure
    from azure.identity import DefaultAzureCredential
    from azure.storage.blob import ContainerClient
    c = ContainerClient(os.environ["AUDIT_ACCOUNT_URL"], "audit", credential=DefaultAzureCredential())
    days = {b.name: c.download_blob(b.name).readall().decode().splitlines() for b in c.list_blobs(name_starts_with="audit/")}
    problems = audit_days(days, os.environ["AUDIT_HMAC_KEY"].encode())
    print("\n".join(problems) or f"audit trail verified: {len(days)} day(s)")
    return 1 if problems else 0


def main(argv: list[str] | None = None) -> int:  # pragma: no cover - CLI
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("index-docs").add_argument("--min", type=int, default=1)
    sub.add_parser("audit")
    a = ap.parse_args(argv)
    return index_docs(a.min) if a.cmd == "index-docs" else audit()


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
