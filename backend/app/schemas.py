"""API request/response models (shown in the Swagger docs at /docs)."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field


# ---------------------------------------------------------------- auth
class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int = Field(description="Seconds until the token expires")


class DomainRef(BaseModel):
    code: str
    name: str


class UserOut(BaseModel):
    user_id: UUID
    email: str
    full_name: str
    role: Literal["analyst", "approver", "admin"]
    domains: list[DomainRef]


# ---------------------------------------------------------------- catalog
class DomainOut(BaseModel):
    code: str
    name: str
    description: str
    dataset_count: int


class DatasetSummary(BaseModel):
    code: str
    name: str
    description: str
    domain: str
    domain_name: str
    owner: str
    source_system: str
    refresh_frequency: str
    sensitivity_level: Literal["internal", "confidential", "restricted"]
    default_date_column: str | None
    row_count: int | None
    column_count: int
    stats_refreshed_at: datetime | None


class ColumnOut(BaseModel):
    name: str
    display_name: str
    description: str
    data_type: str
    is_dimension: bool
    is_measure: bool
    is_date: bool
    is_pii: bool
    is_identifier: bool
    format_regex: str | None
    unit: str | None
    synonyms: list[str]
    cardinality: int | None
    null_fraction: float | None
    sample_values: list[Any] | None = Field(default=None, description="Most common values; masked for PII columns")
    has_value_list: bool = Field(description="True if autocomplete / exact verification is available")


class JoinOut(BaseModel):
    join_id: int
    to_dataset: str
    to_dataset_name: str
    from_column: str
    to_column: str
    cardinality: str
    description: str


class DatasetDetail(DatasetSummary):
    columns: list[ColumnOut]
    joins: list[JoinOut]


class ValueOut(BaseModel):
    value: str
    frequency: int
    score: float


class VerifyRequest(BaseModel):
    values: list[str] = Field(min_length=1, max_length=100, examples=[["Kerla", "Tamil nadu"]])


class VerifyResult(BaseModel):
    input: str
    status: Literal["exact", "corrected", "suggestions", "not_found", "valid", "invalid", "unchecked"]
    value: str | None = None
    suggestions: list[str] = []
    message: str | None = None


class VerifyResponse(BaseModel):
    dataset: str
    column: str
    results: list[VerifyResult]
    all_resolved: bool = Field(description="True if every value is exact/corrected/valid")


class SearchHit(BaseModel):
    kind: Literal["dataset", "column"]
    dataset_code: str
    dataset_name: str
    column_name: str | None
    display_name: str
    description: str
    score: float
