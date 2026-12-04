import pytest

from app.services.cost_estimator import estimate_costs
from app.services.terraform_parser import parse_terraform


def test_azure_vm_is_priced_by_size_plus_os_disk(azure_tf):
    est = estimate_costs(parse_terraform(azure_tf))
    vm = next(r for r in est["resources"] if r["type"] == "azurerm_linux_virtual_machine")
    assert vm["monthly_cost"] == pytest.approx(6.9 + 30 * 0.05)
    assert "Standard_B2ats_v2" in vm["basis"]


def test_bigger_vm_costs_more(azure_tf):
    small = estimate_costs(parse_terraform(azure_tf))["monthly_total"]
    big = estimate_costs(parse_terraform(azure_tf, {"vm_size": "Standard_D2s_v5"}))["monthly_total"]
    assert big > small


def test_unknown_size_falls_back_to_default_price(azure_tf):
    est = estimate_costs(parse_terraform(azure_tf, {"vm_size": "Standard_Unknown"}))
    vm = next(r for r in est["resources"] if r["type"] == "azurerm_linux_virtual_machine")
    assert "default price" in vm["basis"]


def test_totals_add_up(aws_tf, gcp_tf):
    est = estimate_costs(parse_terraform(aws_tf + "\n" + gcp_tf))
    assert est["monthly_total"] == pytest.approx(sum(r["monthly_cost"] for r in est["resources"]))
    assert set(est["by_provider"]) == {"aws", "gcp"}
    assert est["hourly_total"] == pytest.approx(est["monthly_total"] / 730, abs=1e-4)


def test_unpriced_types_are_reported():
    tf = 'resource "aws_unknown_thing" "x" {\n  name = "a"\n}\n'
    est = estimate_costs(parse_terraform(tf))
    assert est["unpriced_resources"] == ["aws_unknown_thing.x"]


def test_disclaimer_is_always_present(aws_tf):
    assert "not live" in estimate_costs(parse_terraform(aws_tf))["disclaimer"].lower()
