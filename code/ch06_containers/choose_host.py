"""Section 6.1 / 6.6: a transparent decision helper for choosing a compute host.

It encodes the rules of thumb in the chapter as explicit, testable logic. It is a
conversation starter for design reviews, not a substitute for one.
"""
from dataclasses import dataclass, field


@dataclass
class Workload:
    containerized: bool = True
    event_driven_short_tasks: bool = False      # < 10 min, triggered by queue/blob/timer
    needs_gpu: bool = False
    needs_k8s_api: bool = False                 # CRDs, operators, service mesh, custom schedulers
    platform_team: bool = False                 # people who run Kubernetes as a product
    services: int = 1                           # independently deployed services
    needs_os_control: bool = False              # custom drivers, licensed software, Windows desktop
    scale_to_zero: bool = True
    notes: list[str] = field(default_factory=list)


def choose_host(w: Workload) -> tuple[str, list[str]]:
    """Return (host, reasons). Order matters: the first hard requirement wins."""
    why: list[str] = []
    if w.needs_os_control:
        return "Virtual Machines", ["needs OS-level control that no managed platform gives"]
    if w.needs_k8s_api:
        why.append("needs the Kubernetes API itself (operators, CRDs, mesh)")
        if not w.platform_team:
            why.append("WARNING: no platform team; budget for AKS operations or reconsider")
        return "AKS", why
    if w.needs_gpu and not w.platform_team:
        return "Container Apps (serverless GPU)", [
            "needs GPUs without running a cluster; serverless GPU workload profiles fit bursty inference"]
    if w.needs_gpu:
        return "AKS", ["GPU fleet with a platform team: node pools, taints, scheduling control"]
    if w.event_driven_short_tasks and not w.containerized:
        return "Azure Functions (Flex Consumption)", ["short event-driven code, no container to manage"]
    if w.services > 15 and w.platform_team:
        return "AKS", [f"{w.services} services and a platform team: shared cluster amortizes cost"]
    if not w.containerized:
        return "App Service", ["a single web app from code; no container build needed"]
    why.append("containerized HTTP or event workloads without the need for the Kubernetes API")
    if w.scale_to_zero:
        why.append("scale to zero between bursts")
    return "Container Apps", why


if __name__ == "__main__":
    for name, w in {
        "RAG API": Workload(),
        "PDF ingestion trigger": Workload(containerized=False, event_driven_short_tasks=True),
        "Self-hosted Llama, small team": Workload(needs_gpu=True),
        "40-service AI platform": Workload(services=40, platform_team=True),
    }.items():
        host, why = choose_host(w)
        print(f"{name:32s} -> {host:36s} ({'; '.join(why)})")
