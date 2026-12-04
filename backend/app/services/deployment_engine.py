r"""Deployment engine: orchestrates a deployment through its state machine.

    pending -> initializing -> validating -> planning -> awaiting_approval
            -> applying -> succeeded            (after POST /approve)
                         \-> rejected           (after POST /reject)
    any step -> failed
    succeeded -> destroying -> destroyed        (after POST /destroy)

Nothing is applied before an explicit approval unless the deployment was
created with ``auto_approve=true``. Every log line is saved to the database
and pushed to WebSocket subscribers as it happens.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from pathlib import Path

from ..config import get_settings
from ..core.terraform_cli import TerraformError, get_runner
from ..db import Deployment, DeploymentStatus as S, SessionLocal, Workspace
from .cost_estimator import estimate_costs
from .terraform_parser import TerraformParseError, parse_terraform

# Allowed transitions; anything else is rejected with a 409.
TRANSITIONS: dict[S, set[S]] = {
    S.PENDING: {S.INITIALIZING, S.FAILED},
    S.INITIALIZING: {S.VALIDATING, S.FAILED},
    S.VALIDATING: {S.PLANNING, S.FAILED},
    S.PLANNING: {S.AWAITING_APPROVAL, S.APPLYING, S.FAILED},
    S.AWAITING_APPROVAL: {S.APPLYING, S.REJECTED},
    S.APPLYING: {S.SUCCEEDED, S.FAILED},
    S.SUCCEEDED: {S.DESTROYING},
    S.DESTROYING: {S.DESTROYED, S.FAILED},
    S.FAILED: set(),
    S.REJECTED: set(),
    S.DESTROYED: set(),
}
TERMINAL = {S.SUCCEEDED, S.FAILED, S.REJECTED, S.DESTROYED, S.AWAITING_APPROVAL}


class InvalidTransition(Exception):
    pass


class LogBroker:
    """In-memory pub/sub of log lines per deployment, for WebSocket clients."""

    def __init__(self) -> None:
        self._subs: dict[str, set[asyncio.Queue]] = defaultdict(set)

    def subscribe(self, deployment_id: str) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue()
        self._subs[deployment_id].add(q)
        return q

    def unsubscribe(self, deployment_id: str, q: asyncio.Queue) -> None:
        self._subs[deployment_id].discard(q)

    async def publish(self, deployment_id: str, message: dict) -> None:
        for q in list(self._subs.get(deployment_id, ())):
            await q.put(message)


broker = LogBroker()
_tasks: set[asyncio.Task] = set()


def workspace_dir(workspace_id: str) -> Path:
    path = get_settings().workspaces_dir / workspace_id
    path.mkdir(parents=True, exist_ok=True)
    return path


def read_config(workspace_id: str) -> str:
    files = sorted(workspace_dir(workspace_id).glob("*.tf"))
    if not files:
        raise TerraformParseError("Workspace has no .tf files")
    return "\n\n".join(f.read_text() for f in files)


# --------------------------------------------------------------------------- state helpers
async def _set_status(dep_id: str, new: S, **fields) -> None:
    with SessionLocal() as db:
        dep = db.get(Deployment, dep_id)
        if new not in TRANSITIONS[dep.status]:
            raise InvalidTransition(f"Cannot go from '{dep.status.value}' to '{new.value}'")
        dep.status = new
        for k, v in fields.items():
            setattr(dep, k, v)
        db.commit()
    await broker.publish(dep_id, {"type": "status", "status": new.value})


async def _log(dep_id: str, line: str) -> None:
    with SessionLocal() as db:
        dep = db.get(Deployment, dep_id)
        dep.logs = (dep.logs + line + "\n") if dep.logs else line + "\n"
        db.commit()
    await broker.publish(dep_id, {"type": "log", "line": line})


def _load(dep_id: str) -> tuple[Deployment, Workspace]:
    with SessionLocal() as db:
        dep = db.get(Deployment, dep_id)
        ws = db.get(Workspace, dep.workspace_id)
        return dep, ws


def _spawn(coro) -> asyncio.Task:
    task = asyncio.create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return task


async def _fail(dep_id: str, exc: Exception) -> None:
    await _log(dep_id, f"ERROR: {exc}")
    with SessionLocal() as db:
        dep = db.get(Deployment, dep_id)
        dep.status = S.FAILED
        dep.error = str(exc)
        db.commit()
    await broker.publish(dep_id, {"type": "status", "status": S.FAILED.value, "error": str(exc)})


# --------------------------------------------------------------------------- workflow
async def run_plan_phase(dep_id: str) -> None:
    """init -> validate -> plan -> cost estimate -> wait for approval (or apply)."""
    dep, ws = _load(dep_id)
    log = lambda line: _log(dep_id, line)  # noqa: E731
    try:
        config = parse_terraform(read_config(ws.id), ws.variables)
        runner = get_runner(config)
        workdir = workspace_dir(ws.id)

        await _set_status(dep_id, S.INITIALIZING)
        await runner.init(workdir, log)
        await _set_status(dep_id, S.VALIDATING)
        await runner.validate(workdir, log)
        await _set_status(dep_id, S.PLANNING)
        summary = await runner.plan(workdir, log)
        costs = estimate_costs(config)
        await _log(dep_id, f"Estimated cost: {costs['monthly_total']:.2f} {costs['currency']}/month")

        if dep.auto_approve:
            await _set_status(dep_id, S.APPLYING, plan_summary=summary.to_dict(), cost_estimate=costs)
            await _apply(dep_id, runner, workdir)
        else:
            await _set_status(dep_id, S.AWAITING_APPROVAL, plan_summary=summary.to_dict(), cost_estimate=costs)
            await _log(dep_id, "Waiting for approval: POST /api/v1/deployments/{id}/approve")
    except (TerraformError, TerraformParseError, InvalidTransition) as exc:
        await _fail(dep_id, exc)
    except Exception as exc:  # never leave a deployment stuck mid-way
        await _fail(dep_id, exc)


async def _apply(dep_id: str, runner, workdir: Path) -> None:
    try:
        outputs = await runner.apply(workdir, lambda line: _log(dep_id, line))
        await _set_status(dep_id, S.SUCCEEDED, outputs=outputs)
    except Exception as exc:
        await _fail(dep_id, exc)


async def run_apply_phase(dep_id: str) -> None:
    _, ws = _load(dep_id)
    config = parse_terraform(read_config(ws.id), ws.variables)
    await _apply(dep_id, get_runner(config), workspace_dir(ws.id))


async def run_destroy(dep_id: str) -> None:
    _, ws = _load(dep_id)
    try:
        config = parse_terraform(read_config(ws.id), ws.variables)
        await get_runner(config).destroy(workspace_dir(ws.id), lambda line: _log(dep_id, line))
        await _set_status(dep_id, S.DESTROYED)
    except Exception as exc:
        await _fail(dep_id, exc)


# --------------------------------------------------------------------------- public API
def start(dep_id: str) -> asyncio.Task:
    return _spawn(run_plan_phase(dep_id))


async def approve(dep_id: str) -> asyncio.Task:
    await _set_status(dep_id, S.APPLYING)
    await _log(dep_id, "Deployment approved")
    return _spawn(run_apply_phase(dep_id))


async def reject(dep_id: str) -> None:
    await _set_status(dep_id, S.REJECTED)
    await _log(dep_id, "Deployment rejected; nothing was applied")


async def destroy(dep_id: str) -> asyncio.Task:
    await _set_status(dep_id, S.DESTROYING)
    return _spawn(run_destroy(dep_id))
