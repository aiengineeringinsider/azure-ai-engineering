"""Project 5: where reports and baselines live.

Reports are immutable blobs (reports/<suite>/<date>/<run>.json and .md). The baseline is
one blob per suite, replaced only by an explicit promotion after a release, so a slow
decline cannot quietly become the new normal."""
import json
from pathlib import Path
from typing import Protocol


class ReportStore(Protocol):
    def save_report(self, suite: str, run_id: str, day: str, body_json: str, body_md: str) -> str: ...
    def baseline(self, suite: str) -> dict | None: ...
    def promote(self, suite: str, summary: dict, run_id: str) -> None: ...


class LocalReportStore:
    def __init__(self, root: Path):
        self.root = Path(root)

    def save_report(self, suite, run_id, day, body_json, body_md) -> str:
        d = self.root / "reports" / suite / day
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{run_id}.json").write_text(body_json)
        (d / f"{run_id}.md").write_text(body_md)
        return str(d / f"{run_id}.json")

    def baseline(self, suite):
        p = self.root / "baselines" / f"{suite}.json"
        return json.loads(p.read_text())["summary"] if p.exists() else None

    def promote(self, suite, summary, run_id) -> None:
        p = self.root / "baselines" / f"{suite}.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"run_id": run_id, "summary": summary}, indent=2))


class BlobReportStore:
    """Storage account with shared keys disabled; the job's managed identity has
    Storage Blob Data Contributor on the 'evaluations' container only."""

    def __init__(self, account_url: str, credential, container: str = "evaluations"):
        from azure.storage.blob import ContainerClient

        self.c = ContainerClient(account_url, container, credential=credential)

    def save_report(self, suite, run_id, day, body_json, body_md) -> str:
        from azure.storage.blob import ContentSettings

        name = f"reports/{suite}/{day}/{run_id}"
        self.c.upload_blob(f"{name}.json", body_json, content_settings=ContentSettings(content_type="application/json"))
        self.c.upload_blob(f"{name}.md", body_md, content_settings=ContentSettings(content_type="text/markdown"))
        return f"{self.c.url}/{name}.json"

    def baseline(self, suite):
        from azure.core.exceptions import ResourceNotFoundError

        try:
            return json.loads(self.c.download_blob(f"baselines/{suite}.json").readall())["summary"]
        except ResourceNotFoundError:
            return None

    def promote(self, suite, summary, run_id) -> None:
        self.c.upload_blob(f"baselines/{suite}.json", json.dumps({"run_id": run_id, "summary": summary}),
                           overwrite=True)
