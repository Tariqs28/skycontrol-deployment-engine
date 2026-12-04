"""End-to-end API tests: the full workflow runs against the mock Terraform runner."""

from conftest import wait_for_status

API = "/api/v1"


def make_workspace(client, content, name="test"):
    r = client.post(f"{API}/workspaces", json={"name": name, "content": content})
    assert r.status_code == 201, r.text
    return r.json()


def test_health(client):
    assert client.get("/health").json() == {"status": "ok", "terraform_mode": "mock"}


def test_credentials_status_never_returns_values(client):
    body = client.get(f"{API}/credentials/status").json()
    assert set(body) == {"aws", "azure", "gcp"}
    for provider in body.values():
        assert isinstance(provider["configured"], bool)


def test_parse_config(client, azure_tf):
    body = client.post(f"{API}/parse/config", json={"content": azure_tf}).json()
    assert body["primary_provider"] == "azure"
    assert body["deployment_order"][0] == "azurerm_resource_group.main"


def test_parse_upload(client, aws_tf):
    r = client.post(f"{API}/parse/upload", files={"file": ("main.tf", aws_tf, "text/plain")})
    assert r.status_code == 200
    assert r.json()["providers"] == ["aws"]


def test_parse_rejects_invalid_hcl(client):
    r = client.post(f"{API}/parse/config", json={"content": "resource {"})
    assert r.status_code == 422


def test_cost_estimate_from_content_and_workspace(client, gcp_tf):
    by_content = client.post(f"{API}/costs/estimate", json={"content": gcp_tf}).json()
    ws = make_workspace(client, gcp_tf)
    by_ws = client.post(f"{API}/costs/estimate", json={"workspace_id": ws["id"]}).json()
    assert by_content["monthly_total"] == by_ws["monthly_total"] > 0


def test_workspace_crud(client, aws_tf, gcp_tf):
    ws = make_workspace(client, aws_tf, "crud")
    assert ws["provider"] == "aws"
    assert any(w["id"] == ws["id"] for w in client.get(f"{API}/workspaces").json())
    r = client.patch(f"{API}/workspaces/{ws['id']}", json={"content": gcp_tf})
    assert r.json()["provider"] == "gcp"
    assert "google_compute_instance" in client.get(f"{API}/workspaces/{ws['id']}/config").json()["content"]
    assert client.delete(f"{API}/workspaces/{ws['id']}").status_code == 204
    assert client.get(f"{API}/workspaces/{ws['id']}").status_code == 404


def test_workspace_rejects_invalid_config(client):
    r = client.post(f"{API}/workspaces", json={"name": "bad", "content": "resource {"})
    assert r.status_code == 422


def test_deployment_waits_for_approval_then_applies(client, azure_tf):
    ws = make_workspace(client, azure_tf)
    dep = client.post(f"{API}/deployments", json={"workspace_id": ws["id"]}).json()

    planned = wait_for_status(client, dep["id"], {"awaiting_approval", "failed"})
    assert planned["status"] == "awaiting_approval"
    assert planned["plan_summary"]["to_add"] == 9
    assert planned["cost_estimate"]["monthly_total"] > 0
    assert planned["outputs"] == {}  # nothing applied yet

    client.post(f"{API}/deployments/{dep['id']}/approve")
    done = wait_for_status(client, dep["id"], {"succeeded", "failed"})
    assert done["status"] == "succeeded"
    assert set(done["outputs"]) == {"resource_group_name", "vm_public_ip", "storage_account_name"}

    logs = client.get(f"{API}/deployments/{dep['id']}/logs").text
    assert "Plan: 9 to add" in logs and "Apply complete!" in logs
    # resource group must be created before the VM that lives in it
    assert logs.index("azurerm_resource_group.main: Creating") < logs.index("azurerm_linux_virtual_machine.main: Creating")


def test_rejected_deployment_applies_nothing(client, aws_tf):
    ws = make_workspace(client, aws_tf)
    dep = client.post(f"{API}/deployments", json={"workspace_id": ws["id"]}).json()
    wait_for_status(client, dep["id"], {"awaiting_approval"})
    assert client.post(f"{API}/deployments/{dep['id']}/reject").json()["status"] == "rejected"
    assert "Apply complete" not in client.get(f"{API}/deployments/{dep['id']}/logs").text


def test_auto_approve_skips_the_gate(client, gcp_tf):
    ws = make_workspace(client, gcp_tf)
    dep = client.post(f"{API}/deployments", json={"workspace_id": ws["id"], "auto_approve": True}).json()
    assert wait_for_status(client, dep["id"], {"succeeded", "failed"})["status"] == "succeeded"


def test_invalid_transitions_return_409(client, aws_tf):
    ws = make_workspace(client, aws_tf)
    dep = client.post(f"{API}/deployments", json={"workspace_id": ws["id"]}).json()
    wait_for_status(client, dep["id"], {"awaiting_approval"})
    assert client.post(f"{API}/deployments/{dep['id']}/destroy").status_code == 409  # not applied yet
    client.post(f"{API}/deployments/{dep['id']}/reject")
    assert client.post(f"{API}/deployments/{dep['id']}/approve").status_code == 409  # already rejected


def test_destroy_after_success(client, gcp_tf):
    ws = make_workspace(client, gcp_tf)
    dep = client.post(f"{API}/deployments", json={"workspace_id": ws["id"], "auto_approve": True}).json()
    wait_for_status(client, dep["id"], {"succeeded"})
    client.post(f"{API}/deployments/{dep['id']}/destroy")
    assert wait_for_status(client, dep["id"], {"destroyed", "failed"})["status"] == "destroyed"


def test_unknown_ids_return_404(client):
    assert client.get(f"{API}/deployments/nope").status_code == 404
    assert client.post(f"{API}/deployments", json={"workspace_id": "nope"}).status_code == 404


def test_websocket_streams_logs_and_status(client, azure_tf):
    ws = make_workspace(client, azure_tf)
    dep = client.post(f"{API}/deployments", json={"workspace_id": ws["id"]}).json()
    wait_for_status(client, dep["id"], {"awaiting_approval"})
    with client.websocket_connect(f"{API}/ws/deployments/{dep['id']}") as sock:
        messages = []
        while True:
            msg = sock.receive_json()
            messages.append(msg)
            if msg["type"] == "status":
                break
    lines = [m["line"] for m in messages if m["type"] == "log"]
    assert any("Plan: 9 to add" in line for line in lines)
    assert messages[-1] == {"type": "status", "status": "awaiting_approval"}
