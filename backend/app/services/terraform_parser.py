"""Terraform parser service.

Parses Terraform (HCL2) configuration with python-hcl2 and turns it into a
provider-aware inventory: which cloud each resource belongs to, what category
it is (compute, storage, network, ...), and which resources depend on which.
Nothing is deployed here; this is the "look before you leap" step.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from io import StringIO
from typing import Any

import hcl2

PROVIDER_PREFIXES = {
    "aws": "aws",
    "azurerm": "azure",
    "azuread": "azure",
    "google": "gcp",
    "google-beta": "gcp",
}

# Ordered: the first keyword found in the resource type wins.
CATEGORY_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    ("management", ("resource_group", "project_service", "organization")),
    ("database", ("db_instance", "rds", "sql", "dynamodb", "cosmosdb", "postgresql", "mysql", "redis", "spanner", "firestore")),
    ("security", ("security_group", "firewall", "network_security", "key_vault", "kms", "waf")),
    ("identity", ("iam", "role", "policy", "service_account", "user_assigned_identity")),
    ("compute", ("instance", "virtual_machine", "vm", "lambda", "function", "container", "kubernetes", "eks", "aks", "gke", "app_service", "cloud_run", "autoscaling")),
    ("storage", ("s3", "bucket", "storage", "disk", "ebs", "efs", "blob")),
    ("network", ("vpc", "virtual_network", "subnet", "network", "public_ip", "eip", "nat", "gateway", "route", "lb", "load_balancer", "dns", "address")),
]

_REF = re.compile(r"\b([a-z][a-z0-9_]*)\.([A-Za-z_][A-Za-z0-9_-]*)\b")
_VAR = re.compile(r"\$\{var\.([A-Za-z_][A-Za-z0-9_]*)\}")


class TerraformParseError(ValueError):
    pass


@dataclass
class ParsedResource:
    address: str
    type: str
    name: str
    provider: str
    category: str
    attributes: dict[str, Any]
    depends_on: list[str] = field(default_factory=list)


@dataclass
class ParsedConfig:
    providers: list[str]
    primary_provider: str
    resources: list[ParsedResource]
    variables: dict[str, Any]
    outputs: list[str]
    summary: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# --------------------------------------------------------------------------- helpers
def _unquote(value: Any) -> Any:
    """python-hcl2 >= 7 keeps the quotes of string literals; strip them."""
    if isinstance(value, str) and len(value) >= 2 and value[0] == value[-1] == '"':
        return value[1:-1]
    return value


def _clean(obj: Any) -> Any:
    """Normalise python-hcl2 output: unquote keys/strings, drop parser metadata."""
    if isinstance(obj, dict):
        return {_unquote(k): _clean(v) for k, v in obj.items() if not str(k).startswith("__")}
    if isinstance(obj, list):
        return [_clean(v) for v in obj]
    return _unquote(obj)


def detect_provider(resource_type: str) -> str:
    prefix = resource_type.split("_", 1)[0]
    if resource_type.startswith("google-beta"):
        prefix = "google-beta"
    return PROVIDER_PREFIXES.get(prefix, prefix)


def classify(resource_type: str) -> str:
    _, _, rest = resource_type.partition("_")
    for category, keywords in CATEGORY_KEYWORDS:
        if any(k in rest for k in keywords):
            return category
    return "other"


def _strings(obj: Any):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _strings(v)


def resolve_variables(value: Any, variables: dict[str, Any]) -> Any:
    """Replace ${var.x} with the variable's value where one is known."""
    if isinstance(value, str):
        whole = _VAR.fullmatch(value)
        if whole and whole.group(1) in variables:
            return variables[whole.group(1)]
        return _VAR.sub(lambda m: str(variables.get(m.group(1), m.group(0))), value)
    if isinstance(value, dict):
        return {k: resolve_variables(v, variables) for k, v in value.items()}
    if isinstance(value, list):
        return [resolve_variables(v, variables) for v in value]
    return value


# --------------------------------------------------------------------------- main entry
def parse_terraform(content: str, variable_overrides: dict[str, Any] | None = None) -> ParsedConfig:
    try:
        raw = hcl2.load(StringIO(content))
    except Exception as exc:  # python-hcl2 raises several lark exception types
        raise TerraformParseError(f"Invalid Terraform/HCL2: {exc}") from exc
    data = _clean(raw)

    variables: dict[str, Any] = {}
    for block in data.get("variable", []):
        for name, spec in block.items():
            variables[name] = (spec or {}).get("default")
    variables.update(variable_overrides or {})

    resources: list[ParsedResource] = []
    for block in data.get("resource", []):
        for rtype, named in block.items():
            for rname, attrs in named.items():
                attrs = attrs or {}
                resources.append(
                    ParsedResource(
                        address=f"{rtype}.{rname}",
                        type=rtype,
                        name=rname,
                        provider=detect_provider(rtype),
                        category=classify(rtype),
                        attributes=resolve_variables(attrs, variables),
                    )
                )

    # Dependencies: implicit references (azurerm_subnet.main.id) plus explicit depends_on
    known = {r.address for r in resources}
    for r in resources:
        deps: set[str] = set()
        for text in _strings(r.attributes):
            for rtype, rname in _REF.findall(text):
                addr = f"{rtype}.{rname}"
                if addr in known and addr != r.address:
                    deps.add(addr)
        for dep in r.attributes.get("depends_on", []) or []:
            dep = str(dep).strip("${}")
            if dep in known:
                deps.add(dep)
        r.depends_on = sorted(deps)

    declared = [name for block in data.get("provider", []) for name in block]
    providers = sorted({PROVIDER_PREFIXES.get(p, p) for p in declared} | {r.provider for r in resources})
    if resources:
        counts: dict[str, int] = {}
        for r in resources:
            counts[r.provider] = counts.get(r.provider, 0) + 1
        primary = max(counts, key=counts.get)
    else:
        primary = providers[0] if providers else "unknown"

    by_category: dict[str, int] = {}
    for r in resources:
        by_category[r.category] = by_category.get(r.category, 0) + 1

    outputs = [name for block in data.get("output", []) for name in block]

    return ParsedConfig(
        providers=providers,
        primary_provider=primary,
        resources=resources,
        variables=variables,
        outputs=outputs,
        summary={
            "resource_count": len(resources),
            "by_category": by_category,
            "multi_cloud": len({r.provider for r in resources}) > 1,
        },
    )


def deployment_order(resources: list[ParsedResource]) -> list[str]:
    """Topological order of resource addresses (dependencies first)."""
    deps = {r.address: set(r.depends_on) for r in resources}
    order: list[str] = []
    ready = sorted(a for a, d in deps.items() if not d)
    while ready:
        addr = ready.pop(0)
        order.append(addr)
        for other, d in deps.items():
            if addr in d:
                d.discard(addr)
                if not d and other not in order and other not in ready:
                    ready.append(other)
        ready.sort()
    if len(order) != len(deps):
        raise TerraformParseError("Dependency cycle between resources")
    return order
