import pytest

from app.services.terraform_parser import (
    TerraformParseError, classify, deployment_order, detect_provider, parse_terraform,
)


def test_detects_provider_from_resource_type():
    assert detect_provider("aws_instance") == "aws"
    assert detect_provider("azurerm_linux_virtual_machine") == "azure"
    assert detect_provider("google_compute_instance") == "gcp"


@pytest.mark.parametrize("rtype,category", [
    ("aws_instance", "compute"),
    ("azurerm_linux_virtual_machine", "compute"),
    ("google_compute_instance", "compute"),
    ("aws_s3_bucket", "storage"),
    ("azurerm_storage_account", "storage"),
    ("aws_vpc", "network"),
    ("azurerm_subnet", "network"),
    ("aws_security_group", "security"),
    ("azurerm_network_security_group", "security"),
    ("aws_db_instance", "database"),
    ("aws_iam_role", "identity"),
    ("azurerm_resource_group", "management"),
])
def test_classifies_resources(rtype, category):
    assert classify(rtype) == category


def test_parses_azure_sample(azure_tf):
    cfg = parse_terraform(azure_tf)
    assert cfg.providers == ["azure"]
    assert cfg.summary["resource_count"] == 9
    assert set(cfg.outputs) == {"resource_group_name", "vm_public_ip", "storage_account_name"}


def test_resolves_variable_defaults(azure_tf):
    cfg = parse_terraform(azure_tf)
    vm = next(r for r in cfg.resources if r.type == "azurerm_linux_virtual_machine")
    assert vm.attributes["size"] == "Standard_B2ats_v2"
    rg = next(r for r in cfg.resources if r.type == "azurerm_resource_group")
    assert rg.attributes["name"] == "skycontrol-development-rg"


def test_variable_overrides_win(azure_tf):
    cfg = parse_terraform(azure_tf, {"vm_size": "Standard_D2s_v5", "environment": "prod"})
    vm = next(r for r in cfg.resources if r.type == "azurerm_linux_virtual_machine")
    assert vm.attributes["size"] == "Standard_D2s_v5"


def test_finds_implicit_dependencies(azure_tf):
    cfg = parse_terraform(azure_tf)
    nic = next(r for r in cfg.resources if r.address == "azurerm_network_interface.main")
    assert nic.depends_on == ["azurerm_public_ip.main", "azurerm_resource_group.main", "azurerm_subnet.main"]


def test_deployment_order_puts_dependencies_first(azure_tf):
    order = deployment_order(parse_terraform(azure_tf).resources)
    assert order[0] == "azurerm_resource_group.main"
    assert order.index("azurerm_subnet.main") < order.index("azurerm_network_interface.main")
    assert order.index("azurerm_network_interface.main") < order.index("azurerm_linux_virtual_machine.main")


def test_multi_cloud_config_is_flagged(aws_tf, gcp_tf):
    cfg = parse_terraform(aws_tf + "\n" + gcp_tf)
    assert cfg.providers == ["aws", "gcp"]
    assert cfg.summary["multi_cloud"] is True


def test_invalid_hcl_raises():
    with pytest.raises(TerraformParseError):
        parse_terraform('resource "aws_instance" "x" {')
