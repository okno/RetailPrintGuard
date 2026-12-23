"""Public API schemas kept independent from persistence models."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, Generic, Literal, TypeVar
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator

from retailprintguard.render.eligibility import (
    DOCUMENT_PDF_POLICY_VERSION,
    classify_pdf_document,
)
from retailprintguard.render.naming import document_pdf_filename
from retailprintguard.render.text import receipt_preview_text

T = TypeVar("T")


class RoleName(StrEnum):
    ADMIN = "ADMIN"
    AUDITOR = "AUDITOR"
    OPERATOR = "OPERATOR"
    READ_ONLY = "READ_ONLY"


class UserPrincipal(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: UUID
    username: str
    roles: tuple[RoleName, ...]
    active: bool = True


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserPrincipal


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=8, max_length=1024)


class Page(BaseModel, Generic[T]):
    items: list[T]
    total: int
    limit: int
    offset: int


class BeeperPattern(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    count: int = Field(ge=1, le=63)
    on_ms: int = Field(ge=0, le=25_500, multiple_of=100)
    off_ms: int = Field(ge=0, le=25_500, multiple_of=100)


class BeeperUpdate(BeeperPattern):
    enabled: bool
    revision: int = Field(ge=0, le=2_147_483_646)


class BeeperView(BeeperUpdate):
    device_id: str


class DeviceView(BaseModel):
    id: str
    name: str
    type: str
    mac_address: str | None = None
    department: str | None = None
    role: str | None = None
    enabled: bool
    online: bool
    listen_endpoint: str
    target_endpoint: str
    additional_ports: list[int] = Field(default_factory=list)
    last_connection_at: datetime | None = None
    last_print_at: datetime | None = None
    last_response_at: datetime | None = None
    spool_bytes: int = 0
    pending_jobs: int = 0
    service_version: str | None = None
    last_error: str | None = None
    reachability_checked_at: datetime | None = None
    reachability_error: str | None = None


class DashboardView(BaseModel):
    documents: int = 0
    observed_receipts_total: Decimal = Decimal("0")
    observed_receipts_count: int = 0
    shift_reports_total: Decimal = Decimal("0")
    shift_reports_count: int = 0
    shift_reports_excluded: int = 0
    shift_room_charges_total: Decimal | None = None
    room_charge_count: int = 0
    room_charge_total: Decimal = Decimal("0.00")
    room_charge_excluded: int = 0
    cash_total: Decimal | None = None
    card_total: Decimal | None = None
    payments_unclassified_total: Decimal = Decimal("0.00")
    payment_basis: str = ""
    observed_covers: int = 0
    covers_counted_episodes: int = 0
    covers_ambiguous_episodes: int = 0
    covers_source_disagreements: int = 0
    covers_unlinked_documents: int = 0
    covers_unlinked_observations: int = 0
    orders: int = 0
    pre_bills: int = 0
    management_documents: int = 0
    commercial_documents: int = 0
    shift_end_reports: int = 0
    invoices: int = 0
    open_alerts: int = 0
    critical_alerts: int = 0
    economic_difference: Decimal = Decimal("0")
    devices_online: int = 0
    devices_offline: int = 0
    spool_bytes: int = 0
    parse_errors: int = 0
    alert_trend: list[dict[str, Any]] = Field(default_factory=list)
    anomaly_concentration: list[dict[str, Any]] = Field(default_factory=list)
    operational_alerts: int = 0
    economic_reduction_episodes: int = 0
    operational_economic_difference: Decimal = Decimal("0")
    incomplete_jobs: int = 0
    false_positive_alerts: int = 0
    justified_alerts: int = 0
    sold_product_quantity_bar: Decimal = Decimal("0")
    sold_product_quantity_bar_dine_in: Decimal = Decimal("0")
    sold_product_quantity_bar_takeaway: Decimal = Decimal("0")
    sold_product_quantity_bar_undetermined: Decimal = Decimal("0")
    sold_product_quantity_kitchen: Decimal = Decimal("0")
    sold_product_quantity_kitchen_dine_in: Decimal = Decimal("0")
    sold_product_quantity_kitchen_takeaway: Decimal = Decimal("0")
    sold_product_quantity_kitchen_undetermined: Decimal = Decimal("0")
    sold_product_quantity_pizzeria: Decimal = Decimal("0")
    sold_product_quantity_pizzeria_dine_in: Decimal = Decimal("0")
    sold_product_quantity_pizzeria_takeaway: Decimal = Decimal("0")
    sold_product_quantity_pizzeria_undetermined: Decimal = Decimal("0")
    employee_discount_total: Decimal = Decimal("0")
    observed_employee_discount_total: Decimal = Decimal("0")
    observed_employee_discount_count: int = 0
    observed_generic_30_discount_total: Decimal = Decimal("0")
    observed_generic_30_discount_count: int = 0
    arithmetic_reconciled_employee_discount_total: Decimal = Decimal("0")
    arithmetic_reconciled_employee_discount_count: int = 0
    complete_documents: int = 0
    partial_documents: int = 0
    excluded_evidence: int = 0
    total_evidence: int = 0
    complete_document_type_counts: dict[str, int] = Field(default_factory=dict)
    first_document_captured_at: datetime | None = None
    last_document_captured_at: datetime | None = None
    available_data_from: datetime | None = None
    available_data_to: datetime | None = None


class DashboardTakeawayCounts(BaseModel):
    bar: int = 0
    kitchen: int = 0
    pizzeria: int = 0


class DashboardTrafficBucket(BaseModel):
    start: datetime
    covers: int = 0
    takeaways: DashboardTakeawayCounts = Field(default_factory=DashboardTakeawayCounts)


class DashboardTrafficTrend(BaseModel):
    granularity: Literal["hour", "day"] = "day"
    timezone: str = "Europe/Rome"
    buckets: list[DashboardTrafficBucket] = Field(default_factory=list)
    covers_total: int = 0
    takeaways_total: DashboardTakeawayCounts = Field(default_factory=DashboardTakeawayCounts)
    zero_filled: bool = True


class SessionView(BaseModel):
    id: UUID
    device_id: str
    source_endpoint: str
    target_endpoint: str
    opened_at: datetime
    closed_at: datetime | None = None
    close_reason: str | None = None
    request_bytes: int = 0
    response_bytes: int = 0
    complete: bool = False


class JobView(BaseModel):
    id: UUID
    device_id: str
    session_id: UUID | None = None
    external_job_id: str
    captured_at: datetime
    status: str
    request_bytes: int
    response_bytes: int
    manifest_sha256: str
    spool_path: str
    imported_at: datetime | None = None
    parser_status: str | None = None
    warnings: list[str] = Field(default_factory=list)
    review_state: str = "PENDING"
    analysis_excluded: bool = False
    reviewed_at: datetime | None = None
    reviewed_by: UUID | None = None
    review_reason: str | None = None


class JobReviewRequest(BaseModel):
    action: str
    reason: str = Field(min_length=10, max_length=2000)
    confirmation_password: str = Field(min_length=14, max_length=1024)

    @field_validator("action")
    @classmethod
    def valid_action(cls, value: str) -> str:
        allowed = {"VERIFY_USABLE", "EXCLUDE_FROM_ANALYSIS", "REOPEN_REVIEW"}
        if value not in allowed:
            raise ValueError(f"action must be one of: {', '.join(sorted(allowed))}")
        return value

    @field_validator("reason")
    @classmethod
    def normalize_reason(cls, value: str) -> str:
        normalized = value.strip()
        if len(normalized) < 10:
            raise ValueError("reason must contain at least 10 non-whitespace characters")
        return normalized


class SystemEventView(BaseModel):
    id: UUID
    service: str
    severity: str
    event_type: str
    message: str
    device_id: UUID | None = None
    session_id: UUID | None = None
    job_id: UUID | None = None
    correlation_id: str | None = None
    occurred_at: datetime
    error: str | None = None


class DiagnosticsView(BaseModel):
    generated_at: datetime
    database: str = "ok"
    spool: str = "unknown"
    parser_errors: int = 0
    incomplete_jobs: int = 0
    recent_events: list[SystemEventView] = Field(default_factory=list)


class LinePriceAttributionView(BaseModel):
    id: UUID
    correlation_id: UUID
    source_document_id: UUID
    source_document_version_id: UUID
    source_line_id: UUID
    source_kind: str
    observed_unit_price: Decimal | None = None
    observed_line_total: Decimal | None = None
    confidence: Decimal
    status: str
    match_basis: str
    algorithm_version: str
    criteria: dict[str, Any] = Field(default_factory=dict)
    source_observed_at: datetime


class DocumentLineView(BaseModel):
    id: UUID | None = None
    sequence: int
    course_code: str | None = None
    item_code: str | None = None
    description: str | None = None
    quantity: Decimal | None = None
    unit_price: Decimal | None = None
    original_unit_price: Decimal | None = None
    modified_unit_price: Decimal | None = None
    discount: Decimal | None = None
    tax_rate: Decimal | None = None
    line_total: Decimal | None = None
    state: str | None = None
    removed: bool = False
    cancelled: bool = False
    raw_text: str | None = None
    derived_unit_price: Decimal | None = None
    derived_price_source: str | None = None
    price_attributions: list[LinePriceAttributionView] = Field(default_factory=list)


class ReceiptHeaderView(BaseModel):
    schema_version: Literal[1] = 1
    merchant_name: str | None = None
    legal_name: str | None = None
    address_lines: list[str] = Field(default_factory=list)
    phone: str | None = None
    tax_code: str | None = None
    vat_number: str | None = None
    evidence: Literal[
        "RCH_PRINTED_HEADER",
        "RCH_DGFE_EXPORT",
        "DEVICE_METADATA_CONFIGURED",
    ]


class DocumentView(BaseModel):
    # Snapshots may contain read-only computed projections; derive them from base fields.
    model_config = ConfigDict(extra="ignore")

    id: UUID
    device_id: str
    job_id: UUID
    type: str
    subtype: str
    external_document_code: str | None = None
    external_document_code_suffix: str | None = None
    resolved_external_document_code: str | None = None
    resolved_external_document_code_provenance: str | None = None
    commercial_reference_code: str | None = None
    progressive_observation_status: str = "NOT_AVAILABLE"
    # Backward-compatible name retained for existing API clients.
    external_code: str | None = None
    order_code: str | None = None
    table_code: str | None = None
    associated_table_code: str | None = None
    room_number: str | None = None
    settlement: str | None = None
    cash_amount: Decimal | None = None
    card_amount: Decimal | None = None
    association_source: str | None = None
    service_mode: Literal["DINE_IN", "TAKEAWAY", "UNDETERMINED"] | None = None
    service_mode_evidence: str | None = None
    operator_code: str | None = None
    terminal_code: str | None = None
    receipt_header: ReceiptHeaderView | None = None
    covers: int | None = None
    application_timestamp: datetime | None = None
    application_timestamp_precision: str | None = None
    application_timestamp_evidence: str | None = None
    rch_footer_timestamp: datetime | None = None
    rch_footer_timestamp_precision: str | None = None
    rch_footer_timestamp_evidence: str | None = None
    rch_serial_number: str | None = None
    rch_serial_number_evidence: str | None = None
    rch_clock_offset_seconds: int | None = None
    document_timestamp: datetime | None = None
    document_timestamp_precision: str | None = None
    document_timestamp_evidence: str | None = None
    captured_at: datetime
    gross_total: Decimal | None = None
    net_total: Decimal | None = None
    discount_total: Decimal | None = None
    tax_total: Decimal | None = None
    status: str
    normalized_text: str
    receipt_text: str | None = None
    parser_name: str
    parser_version: str
    confidence: int
    sha256: str
    complete: bool
    warnings: list[str] = Field(default_factory=list)
    lines: list[DocumentLineView] = Field(default_factory=list)
    payments: list[dict[str, Any]] = Field(default_factory=list)
    correlations: list[dict[str, Any]] = Field(default_factory=list)

    @computed_field
    @property
    def receipt_preview(self) -> str:
        return receipt_preview_text(self)

    @computed_field
    @property
    def pdf_filename(self) -> str:
        filename = document_pdf_filename(self)
        return filename[:-4] + "_parziale.pdf" if self.pdf_category == "partial" else filename

    @computed_field
    @property
    def pdf_category(self) -> Literal["complete", "partial", "excluded"]:
        return classify_pdf_document(self).category

    @computed_field
    @property
    def pdf_reason_code(self) -> str:
        return classify_pdf_document(self).reason_code

    @computed_field
    @property
    def pdf_policy_version(self) -> str:
        return DOCUMENT_PDF_POLICY_VERSION


class OrderView(BaseModel):
    id: UUID
    external_code: str | None = None
    table_code: str | None = None
    operator_code: str | None = None
    opened_at: datetime
    closed_at: datetime | None = None
    status: str
    current_total: Decimal | None = None
    version: int


class TransactionView(BaseModel):
    id: UUID
    order_id: UUID | None = None
    occurred_at: datetime
    table_code: str | None = None
    order_code: str | None = None
    operator_code: str | None = None
    initial_total: Decimal | None = None
    pre_bill_total: Decimal | None = None
    fiscal_total: Decimal | None = None
    difference: Decimal | None = None
    status: str
    document_count: int
    alert_count: int
    correlation_confidence: int
    timeline: list[dict[str, Any]] = Field(default_factory=list)
    diff: dict[str, Any] = Field(default_factory=dict)


class AlertView(BaseModel):
    id: UUID
    rule_code: str
    severity: str
    score: int
    status: str
    opened_at: datetime
    occurred_at: datetime | None = None
    transaction_id: UUID | None = None
    device_ids: list[str] = Field(default_factory=list)
    document_ids: list[UUID] = Field(default_factory=list)
    description: str
    explanation: str
    economic_difference: Decimal | None = None
    confidence: int
    assigned_to: UUID | None = None
    acknowledged_at: datetime | None = None
    closed_at: datetime | None = None
    resolution_reason: str | None = None
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    history: list[dict[str, Any]] = Field(default_factory=list)


class AlertUpdate(BaseModel):
    status: str | None = None
    assigned_to_me: bool = False
    note: str | None = Field(default=None, max_length=4000)
    resolution_reason: str | None = Field(default=None, max_length=4000)

    @field_validator("status")
    @classmethod
    def valid_status(cls, value: str | None) -> str | None:
        allowed = {
            "OPEN",
            "UNDER_REVIEW",
            "CONFIRMED",
            "FALSE_POSITIVE",
            "JUSTIFIED",
            "CLOSED",
        }
        if value is not None and value not in allowed:
            raise ValueError(f"status must be one of: {', '.join(sorted(allowed))}")
        return value


class RuleView(BaseModel):
    code: str
    name: str
    enabled: bool
    version: int
    severity: str
    weight: int
    threshold: Decimal | None = None
    configuration: dict[str, Any] = Field(default_factory=dict)


class ImportBatchView(BaseModel):
    id: UUID
    source_type: str
    source_root: str
    started_at: datetime
    completed_at: datetime | None = None
    status: str
    discovered: int = 0
    imported: int = 0
    duplicates: int = 0
    failed: int = 0
    report: dict[str, Any] = Field(default_factory=dict)


class SearchHit(BaseModel):
    entity_type: str
    entity_id: UUID
    occurred_at: datetime
    title: str
    subtitle: str | None = None
    highlights: list[str] = Field(default_factory=list)
    document_type: str | None = None
    table_code: str | None = None
    room_number: str | None = None
    document_code: str | None = None
    settlement: str | None = None
    gross_total: Decimal | None = None
    cash_amount: Decimal | None = None
    card_amount: Decimal | None = None
    issued_at: datetime | None = None
    captured_at: datetime | None = None
    transaction_id: UUID | None = None
    match_kind: Literal["direct", "related"] = "direct"
    association_source: str | None = None


class HealthView(BaseModel):
    status: str
    version: str
    database: str
    spool: str
    timestamp: datetime


class AuditEntry(BaseModel):
    actor_id: UUID | None
    action: str
    entity_type: str
    entity_id: str | None = None
    correlation_id: str
    occurred_at: datetime
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("metadata")
    @classmethod
    def no_secrets(cls, value: dict[str, Any]) -> dict[str, Any]:
        forbidden = {"password", "token", "secret", "authorization"}
        if forbidden.intersection(key.lower() for key in value):
            raise ValueError("audit metadata cannot contain secrets")
        return value
