"""Pydantic request/response schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ParseRequest(BaseModel):
    content: str = Field(..., description="Terraform (HCL2) configuration text")
    variables: dict[str, Any] = Field(default_factory=dict, description="Optional variable overrides")


class ParsedResourceOut(BaseModel):
    address: str
    type: str
    name: str
    provider: str
    category: str
    attributes: dict[str, Any]
    depends_on: list[str]


class ParseResponse(BaseModel):
    providers: list[str]
    primary_provider: str
    resources: list[ParsedResourceOut]
    variables: dict[str, Any]
    outputs: list[str]
    summary: dict[str, Any]
    deployment_order: list[str]


class CostRequest(BaseModel):
    content: str | None = Field(None, description="Terraform configuration text")
    workspace_id: str | None = Field(None, description="...or an existing workspace")
    variables: dict[str, Any] = Field(default_factory=dict)


class WorkspaceCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    description: str = ""
    content: str = Field(..., description="Terraform configuration (saved as main.tf)")
    variables: dict[str, Any] = Field(default_factory=dict)


class WorkspaceUpdate(BaseModel):
    description: str | None = None
    content: str | None = None
    variables: dict[str, Any] | None = None


class WorkspaceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    description: str
    provider: str
    variables: dict[str, Any]
    created_at: datetime


class DeploymentCreate(BaseModel):
    workspace_id: str
    auto_approve: bool = Field(False, description="Skip the approval gate (not recommended)")


class DeploymentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    workspace_id: str
    status: str
    auto_approve: bool
    plan_summary: dict[str, Any]
    cost_estimate: dict[str, Any]
    outputs: dict[str, Any]
    error: str
    created_at: datetime
    updated_at: datetime
