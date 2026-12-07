"""Section 14.5: an audit trail that an investigator, and an auditor, can trust.

Every security-relevant decision (a guardrail block, a tool call allowed or refused, a
human approval, a policy override) becomes one structured event. Events are chained:
each record carries an HMAC over its content and the previous record's MAC, so deleting,
reordering, or editing a record breaks verification from that point on. Records go to
storage with a time-based immutability (WORM) policy; the chain proves completeness,
the storage policy prevents deletion. Raw prompts are not in the audit trail: it keeps
digests and pseudonymous user ids, and the content lives in access-controlled telemetry."""
from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Protocol

GENESIS = "0" * 64


@dataclass(frozen=True)
class AuditEvent:
    action: str                    # e.g. guardrail.block, tool.call, review.approve
    actor: str                     # pseudonymous user id or workload identity
    resource: str                  # run id, agent name, endpoint
    decision: str                  # allow | block | redact | approve | reject
    layer: str = ""                # input | shield | tool | rule | output | human
    reason: str = ""
    request_id: str = ""
    details_sha256: str = ""       # digest of the evidence, never the evidence itself
    ts: str = field(default_factory=lambda: datetime.now(UTC).isoformat())


def digest(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


class Sink(Protocol):
    def write(self, line: str) -> None: ...


class MemorySink:
    def __init__(self) -> None:
        self.lines: list[str] = []

    def write(self, line: str) -> None:
        self.lines.append(line)


class AppendBlobSink:
    """One append blob per day in a container with a time-based retention policy.
    Append blobs accept new blocks while immutable, which is exactly an audit log."""

    def __init__(self, container_client, prefix: str = "audit") -> None:  # pragma: no cover - needs Azure
        self.container, self.prefix, self._blob, self._day = container_client, prefix, None, ""

    def write(self, line: str) -> None:  # pragma: no cover - needs Azure
        day = datetime.now(UTC).strftime("%Y/%m/%d")
        if day != self._day:
            self._blob = self.container.get_blob_client(f"{self.prefix}/{day}.jsonl")
            if not self._blob.exists():
                self._blob.create_append_blob()
            self._day = day
        self._blob.append_block((line + "\n").encode())


class AuditLog:
    def __init__(self, sink: Sink, key: bytes, prev_mac: str = GENESIS) -> None:
        self.sink, self.key, self.prev = sink, key, prev_mac

    def append(self, event: AuditEvent) -> dict:
        body = asdict(event)
        mac = hmac.new(self.key, (self.prev + json.dumps(body, sort_keys=True)).encode(), hashlib.sha256).hexdigest()
        record = {**body, "prev": self.prev, "mac": mac}
        self.sink.write(json.dumps(record, sort_keys=True))
        self.prev = mac
        return record


def verify(lines: list[str], key: bytes, prev: str = GENESIS) -> int | None:
    """Return the index of the first record that fails verification, or None if all pass."""
    for i, line in enumerate(lines):
        rec = json.loads(line)
        mac, claimed_prev = rec.pop("mac"), rec.pop("prev")
        expected = hmac.new(key, (prev + json.dumps(rec, sort_keys=True)).encode(), hashlib.sha256).hexdigest()
        if claimed_prev != prev or not hmac.compare_digest(mac, expected):
            return i
        prev = mac
    return None
