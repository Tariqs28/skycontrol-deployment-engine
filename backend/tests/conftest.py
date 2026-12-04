import os
import sys
import tempfile
import time
from pathlib import Path

import pytest

# Isolated database and workspace folder, instant mock Terraform: set BEFORE the app is imported.
_tmp = tempfile.mkdtemp(prefix="skycontrol-test-")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["WORKSPACES_DIR"] = f"{_tmp}/workspaces"
os.environ["TERRAFORM_MODE"] = "mock"
os.environ["MOCK_STEP_DELAY"] = "0"

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

TEMPLATES = Path(__file__).resolve().parents[2] / "terraform-templates"


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def azure_tf() -> str:
    return (TEMPLATES / "azure-vm-basic.tf").read_text()


@pytest.fixture
def aws_tf() -> str:
    return (TEMPLATES / "aws-web-basic.tf").read_text()


@pytest.fixture
def gcp_tf() -> str:
    return (TEMPLATES / "gcp-vm-basic.tf").read_text()


def wait_for_status(client, dep_id: str, wanted: set[str], timeout: float = 10.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        body = client.get(f"/api/v1/deployments/{dep_id}").json()
        if body["status"] in wanted:
            return body
        time.sleep(0.05)
    raise AssertionError(f"deployment {dep_id} stuck in '{body['status']}', wanted {wanted}")
