"""Credential manager.

Cloud credentials are NEVER stored in the database or in workspace files. They
are read from the server's environment and passed to the Terraform process
only, using the variable names each Terraform provider already understands.

Azure supports three login paths. The client-certificate and Azure CLI paths
exist because Azure for Students subscriptions often cannot create a service
principal with a client secret (missing RBAC permissions).
"""

from __future__ import annotations

import os

AWS_VARS = ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_DEFAULT_REGION", "AWS_PROFILE")
AZURE_VARS = (
    "ARM_CLIENT_ID", "ARM_CLIENT_SECRET", "ARM_TENANT_ID", "ARM_SUBSCRIPTION_ID",
    "ARM_CLIENT_CERTIFICATE_PATH", "ARM_CLIENT_CERTIFICATE_PASSWORD", "ARM_USE_CLI",
)
GCP_VARS = ("GOOGLE_APPLICATION_CREDENTIALS", "GOOGLE_PROJECT", "GOOGLE_REGION")


def _has(*names: str) -> bool:
    return all(os.environ.get(n) for n in names)


def azure_auth_method() -> str | None:
    if _has("ARM_CLIENT_ID", "ARM_TENANT_ID", "ARM_SUBSCRIPTION_ID", "ARM_CLIENT_SECRET"):
        return "service_principal_secret"
    if _has("ARM_CLIENT_ID", "ARM_TENANT_ID", "ARM_SUBSCRIPTION_ID", "ARM_CLIENT_CERTIFICATE_PATH"):
        return "service_principal_certificate"
    if os.environ.get("ARM_USE_CLI", "").lower() == "true" and _has("ARM_SUBSCRIPTION_ID"):
        return "azure_cli"
    return None


def credential_status() -> dict[str, dict[str, object]]:
    """Which providers are configured. Reports booleans only, never values."""
    return {
        "aws": {"configured": _has("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY") or _has("AWS_PROFILE")},
        "azure": {"configured": azure_auth_method() is not None, "method": azure_auth_method()},
        "gcp": {"configured": _has("GOOGLE_APPLICATION_CREDENTIALS")},
    }


def terraform_env(providers: list[str]) -> dict[str, str]:
    """Environment for a Terraform subprocess: PATH/HOME plus the needed provider variables."""
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "TMPDIR", "TF_LOG", "TF_PLUGIN_CACHE_DIR")}
    wanted: tuple[str, ...] = ()
    if "aws" in providers:
        wanted += AWS_VARS
    if "azure" in providers:
        wanted += AZURE_VARS
    if "gcp" in providers:
        wanted += GCP_VARS
    env.update({k: os.environ[k] for k in wanted if os.environ.get(k)})
    env["TF_IN_AUTOMATION"] = "1"
    env["TF_INPUT"] = "0"
    return env
