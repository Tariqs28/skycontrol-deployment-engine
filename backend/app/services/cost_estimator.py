"""Cost estimator service.

Estimates the monthly cost of a parsed Terraform configuration *before* it is
deployed, using static sample price tables in ``data/pricing/*.json``.

The prices are illustrative, not live. In the full SKY CONTROL platform this
service is the integration point for the cost-analysis modules (Req 3, 4, 6);
``PricingSource`` is the interface a live pricing API would implement.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Protocol

from ..config import get_settings
from .terraform_parser import ParsedConfig, ParsedResource

HOURS_PER_MONTH = 730


@dataclass
class ResourceCostEstimate:
    address: str
    type: str
    provider: str
    monthly_cost: float
    basis: str      # what the price was looked up by
    priced: bool    # False if the type is not in the price table


class PricingSource(Protocol):
    def monthly_price(self, resource: ParsedResource) -> tuple[float, str, bool]: ...


class StaticPricing:
    """Price lookup from the JSON tables shipped with the project."""

    def __init__(self, pricing_dir: Path):
        self.tables: dict[str, dict[str, Any]] = {}
        for path in sorted(Path(pricing_dir).glob("*.json")):
            table = json.loads(path.read_text())
            self.tables[table["provider"]] = table

    @property
    def note(self) -> str:
        return next(iter(self.tables.values()), {}).get("note", "")

    def monthly_price(self, resource: ParsedResource) -> tuple[float, str, bool]:
        table = self.tables.get(resource.provider)
        if table is None:
            return 0.0, f"no price table for provider '{resource.provider}'", False

        sized = table.get("sized", {}).get(resource.type)
        if sized:
            key = resource.attributes.get(sized["attribute"])
            price = sized["prices"].get(key) if isinstance(key, str) else None
            if price is None:
                price, basis = sized["default"], f"{sized['attribute']}={key!r} (default price)"
            else:
                basis = f"{sized['attribute']}={key}"
            # Azure VMs: add the managed OS disk
            per_gb = table.get("os_disk_per_gb")
            os_disk = resource.attributes.get("os_disk")
            if per_gb and isinstance(os_disk, list) and os_disk:
                size_gb = os_disk[0].get("disk_size_gb")
                if isinstance(size_gb, (int, float)):
                    price += per_gb * size_gb
                    basis += f" + {size_gb} GB OS disk"
            return round(float(price), 2), basis, True

        flat = table.get("flat", {})
        if resource.type in flat:
            return float(flat[resource.type]), "flat rate", True
        return 0.0, "type not in price table", False


@lru_cache
def default_pricing() -> StaticPricing:
    return StaticPricing(get_settings().pricing_dir)


def estimate_costs(config: ParsedConfig, pricing: PricingSource | None = None) -> dict[str, Any]:
    pricing = pricing or default_pricing()
    items: list[ResourceCostEstimate] = []
    for r in config.resources:
        monthly, basis, priced = pricing.monthly_price(r)
        items.append(ResourceCostEstimate(r.address, r.type, r.provider, monthly, basis, priced))

    total = round(sum(i.monthly_cost for i in items), 2)
    by_provider: dict[str, float] = {}
    by_category: dict[str, float] = {}
    for r, i in zip(config.resources, items):
        by_provider[i.provider] = round(by_provider.get(i.provider, 0.0) + i.monthly_cost, 2)
        by_category[r.category] = round(by_category.get(r.category, 0.0) + i.monthly_cost, 2)

    return {
        "currency": "USD",
        "monthly_total": total,
        "hourly_total": round(total / HOURS_PER_MONTH, 4),
        "by_provider": by_provider,
        "by_category": by_category,
        "resources": [asdict(i) for i in items],
        "unpriced_resources": [i.address for i in items if not i.priced],
        "disclaimer": getattr(pricing, "note", "") or "Estimate from static sample prices.",
    }
