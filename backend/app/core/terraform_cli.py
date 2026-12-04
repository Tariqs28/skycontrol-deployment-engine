"""Terraform CLI wrapper.

Two interchangeable runners with the same async interface:

* ``RealTerraform`` runs the terraform binary as an async subprocess and streams
  every output line to a callback (which the deployment engine forwards to
  WebSocket clients).
* ``MockTerraform`` simulates init/validate/plan/apply/destroy from the parsed
  configuration. It lets the whole workflow (approval gate, live logs, state
  machine) be demonstrated and tested without a cloud account or the binary.
"""

from __future__ import annotations

import asyncio
import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable, Protocol

from ..config import get_settings
from ..services.credentials import terraform_env
from ..services.terraform_parser import ParsedConfig, deployment_order

LineCallback = Callable[[str], Awaitable[None]]


class TerraformError(RuntimeError):
    pass


@dataclass
class PlanSummary:
    to_add: int
    to_change: int
    to_destroy: int
    resources: list[str]

    def to_dict(self) -> dict:
        return {"to_add": self.to_add, "to_change": self.to_change, "to_destroy": self.to_destroy, "resources": self.resources}


class TerraformRunner(Protocol):
    async def init(self, workdir: Path, on_line: LineCallback) -> None: ...
    async def validate(self, workdir: Path, on_line: LineCallback) -> None: ...
    async def plan(self, workdir: Path, on_line: LineCallback) -> PlanSummary: ...
    async def apply(self, workdir: Path, on_line: LineCallback) -> dict: ...
    async def destroy(self, workdir: Path, on_line: LineCallback) -> None: ...


# --------------------------------------------------------------------------- real CLI
class RealTerraform:
    def __init__(self, config: ParsedConfig):
        s = get_settings()
        self.binary = s.terraform_binary
        self.timeout = s.terraform_timeout
        self.env = terraform_env(config.providers)
        if shutil.which(self.binary) is None:
            raise TerraformError(f"Terraform binary '{self.binary}' not found. Install Terraform or set TERRAFORM_MODE=mock.")

    async def _run(self, workdir: Path, args: list[str], on_line: LineCallback, capture: bool = False) -> str:
        proc = await asyncio.create_subprocess_exec(
            self.binary, *args, cwd=str(workdir), env=self.env,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        )
        captured: list[str] = []

        async def pump() -> None:
            assert proc.stdout is not None
            async for raw in proc.stdout:
                line = raw.decode(errors="replace").rstrip()
                if capture:
                    captured.append(line)
                else:
                    await on_line(line)

        try:
            await asyncio.wait_for(asyncio.gather(pump(), proc.wait()), timeout=self.timeout)
        except asyncio.TimeoutError:
            proc.kill()
            raise TerraformError(f"terraform {args[0]} timed out after {self.timeout}s")
        if proc.returncode != 0:
            raise TerraformError(f"terraform {args[0]} failed (exit code {proc.returncode})")
        return "\n".join(captured)

    async def init(self, workdir, on_line):
        await self._run(workdir, ["init", "-no-color", "-input=false"], on_line)

    async def validate(self, workdir, on_line):
        await self._run(workdir, ["validate", "-no-color"], on_line)

    async def plan(self, workdir, on_line):
        await self._run(workdir, ["plan", "-no-color", "-input=false", "-out=tfplan"], on_line)
        plan = json.loads(await self._run(workdir, ["show", "-json", "tfplan"], on_line, capture=True))
        add = change = destroy = 0
        names = []
        for rc in plan.get("resource_changes", []):
            actions = rc["change"]["actions"]
            if actions == ["no-op"]:
                continue
            names.append(rc["address"])
            add += "create" in actions
            change += "update" in actions
            destroy += "delete" in actions
        return PlanSummary(add, change, destroy, names)

    async def apply(self, workdir, on_line):
        await self._run(workdir, ["apply", "-no-color", "-input=false", "tfplan"], on_line)
        out = json.loads(await self._run(workdir, ["output", "-json"], on_line, capture=True) or "{}")
        return {k: v.get("value") for k, v in out.items()}

    async def destroy(self, workdir, on_line):
        await self._run(workdir, ["destroy", "-no-color", "-input=false", "-auto-approve"], on_line)


# --------------------------------------------------------------------------- simulation
class MockTerraform:
    """Simulated Terraform: realistic log lines, no cloud calls."""

    def __init__(self, config: ParsedConfig):
        self.config = config
        self.delay = get_settings().mock_step_delay

    async def _say(self, on_line: LineCallback, line: str) -> None:
        await on_line(line)
        if self.delay:
            await asyncio.sleep(self.delay)

    async def init(self, workdir, on_line):
        await self._say(on_line, "[mock] Initializing the backend...")
        for p in self.config.providers:
            source = {"aws": "hashicorp/aws", "azure": "hashicorp/azurerm", "gcp": "hashicorp/google"}.get(p, p)
            await self._say(on_line, f"[mock] - Installing {source}...")
        await self._say(on_line, "[mock] Terraform has been successfully initialized!")

    async def validate(self, workdir, on_line):
        if not self.config.resources:
            raise TerraformError("No resources defined in configuration")
        await self._say(on_line, "[mock] Success! The configuration is valid.")

    async def plan(self, workdir, on_line):
        order = deployment_order(self.config.resources)
        for addr in order:
            await self._say(on_line, f"[mock]   # {addr} will be created")
        await self._say(on_line, f"[mock] Plan: {len(order)} to add, 0 to change, 0 to destroy.")
        return PlanSummary(len(order), 0, 0, order)

    async def apply(self, workdir, on_line):
        for i, addr in enumerate(deployment_order(self.config.resources)):
            await self._say(on_line, f"[mock] {addr}: Creating...")
            await self._say(on_line, f"[mock] {addr}: Creation complete after {2 + i}s [id=mock-{i:04d}]")
        n = len(self.config.resources)
        await self._say(on_line, f"[mock] Apply complete! Resources: {n} added, 0 changed, 0 destroyed.")
        return {name: f"<mock output: {name}>" for name in self.config.outputs}

    async def destroy(self, workdir, on_line):
        for addr in reversed(deployment_order(self.config.resources)):
            await self._say(on_line, f"[mock] {addr}: Destroying...")
        await self._say(on_line, f"[mock] Destroy complete! Resources: {len(self.config.resources)} destroyed.")


def get_runner(config: ParsedConfig) -> TerraformRunner:
    return RealTerraform(config) if get_settings().terraform_mode == "real" else MockTerraform(config)
