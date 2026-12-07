"""Section 13.2: refuse plans that delete or replace stateful resources.

`terraform plan` happily proposes to destroy a Foundry resource (and with it every
deployment, project, agent, and file) because someone renamed a variable. The guard reads
the JSON plan and fails the pipeline unless the change is explicitly allowed."""
import json
import os
import sys

PROTECTED_TYPES = {
    "azurerm_log_analytics_workspace", "azurerm_application_insights", "azurerm_container_registry",
    "azurerm_storage_account", "azurerm_cosmosdb_account", "azurerm_key_vault", "azurerm_search_service",
}
PROTECTED_AZAPI = ("Microsoft.CognitiveServices/accounts@", "Microsoft.CognitiveServices/accounts/projects@")


def violations(plan: dict, allowed: set[str] = frozenset()) -> list[str]:
    out = []
    for rc in plan.get("resource_changes", []):
        actions = set(rc["change"]["actions"])
        if "delete" not in actions or rc["address"] in allowed:
            continue
        rtype = rc["type"]
        azapi_type = ((rc["change"].get("before") or {}).get("type") or "") if rtype == "azapi_resource" else ""
        if rtype in PROTECTED_TYPES or azapi_type.startswith(PROTECTED_AZAPI):
            verb = "replace" if "create" in actions else "delete"
            out.append(f"{rc['address']}: plan would {verb} a stateful resource")
    return out


if __name__ == "__main__":
    allowed = {a for a in os.environ.get("TF_ALLOW_DESTROY", "").split(",") if a}
    problems = violations(json.load(open(sys.argv[1])), allowed)
    print(*problems, sep="\n")
    sys.exit(1 if problems else 0)
