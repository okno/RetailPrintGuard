from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, select

from retailprintguard.api.auth import PasswordService
from retailprintguard.api.schemas import (
    AlertUpdate,
    AuditEntry,
    JobReviewRequest,
    RoleName,
)
from retailprintguard.common.domain import DocumentType
from retailprintguard.db import Base, create_db_engine, session_factory
from retailprintguard.db.models import (
    ActiveParserVersion,
    AuditLog,
    Device,
    DeviceStatus,
    Document,
    DocumentCorrelation,
    DocumentCorrelationMember,
    DocumentLine,
    DocumentVersion,
    FraudAlert,
    FraudAlertEvidence,
    FraudAlertHistory,
    FraudRule,
    FraudRuleVersion,
    ImportBatch,
    ImportItem,
    Order,
    OrderEvent,
    ParserVersion,
    Payment,
    PrintJob,
    ProxySession,
    RawPayload,
    Role,
    SystemEvent,
    User,
    UserRole,
)
from retailprintguard.db.models import StreamChunk as StoredChunk
from retailprintguard.db.repository import (
    SqlAlchemyApiRepository,
    SqlAlchemyIngestionRepository,
    _dashboard_traffic_buckets,
    _employee_discount_30_label,
    _validated_management_employee_discount_total,
)
from retailprintguard.ingestion.dto import (
    ArtifactRole,
    ArtifactSnapshot,
    Endpoint,
    NormalizedDocument,
    NormalizedEnvelope,
    SourceKind,
    StreamChunk,
    StreamDirection,
)
from retailprintguard.ingestion.repository import ImportDisposition

NOW = datetime(2042, 5, 6, 18, 0, tzinfo=UTC)


def test_employee_discount_recognizes_parenthesized_percent_on_epson_sale() -> None:
    assert _employee_discount_30_label("Sconto dipendenti 30% (-30%)")
    assert _employee_discount_30_label(
        "Sconto dipendenti 30% (-30%)", "Sconto dipendenti 30% (-30%) -1,50"
    )
    assert not _employee_discount_30_label("Sconto dipendenti 99% (-99%)")


def _sha(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _factory():
    engine = create_db_engine("sqlite://")
    Base.metadata.create_all(engine)
    return engine, session_factory(engine)


def _seed_api(factory):
    ids = {name: uuid4() for name in ("device", "session", "job", "raw", "document")}
    ids.update({name: uuid4() for name in ("parser", "user", "rule", "rule_version")})
    ids.update(
        {name: uuid4() for name in ("correlation", "transaction", "alert", "duplicate_alert")}
    )
    with factory.begin() as session:
        session.add(
            Device(
                id=ids["device"],
                external_id="pos_1",
                name="POS uno",
                device_type="pos",
                parser_kind="escpos",
                mac_address="02:00:00:00:01:01",
                department="Bar",
                role="comande_bar",
                listen_ip="192.0.2.10",
                listen_port=9100,
                target_ip="192.0.2.20",
                target_port=9100,
            )
        )
        session.add(
            User(
                id=ids["user"],
                username="auditor",
                display_name="Auditor",
                password_hash=PasswordService().hash("correct-password"),
            )
        )
        role = Role(code="AUDITOR", name="Auditor")
        session.add(role)
        session.flush()
        session.add(UserRole(user_id=ids["user"], role_id=role.id))
        session.flush()
        session.add(
            ProxySession(
                id=ids["session"],
                device_id=ids["device"],
                source_system="test",
                source_instance="one",
                source_scope="192.0.2.20:9100",
                source_session_id="session-one",
                listen_ip="192.0.2.10",
                listen_port=9100,
                target_ip="192.0.2.20",
                target_port=9100,
                started_at=NOW,
                status="CLOSED",
            )
        )
        session.flush()
        session.add(
            PrintJob(
                id=ids["job"],
                device_id=ids["device"],
                session_id=ids["session"],
                source_key="test:one:job-one",
                source_system="test",
                source_instance="one",
                source_scope="192.0.2.20:9100",
                source_job_id="job-one",
                source_schema="test.v1",
                manifest_sha256="a" * 64,
                manifest_path="/spool/job-one/manifest.json",
                started_at=NOW,
                captured_at=NOW,
                status="IMPORTED",
                capture_complete=True,
                timeline_complete=True,
            )
        )
        session.add(
            ParserVersion(
                id=ids["parser"],
                name="synthetic",
                version="1",
                build_sha256="b" * 64,
                protocol="test",
            )
        )
        session.flush()
        session.add(
            RawPayload(
                id=ids["raw"],
                job_id=ids["job"],
                device_id=ids["device"],
                session_id=ids["session"],
                artifact_role="REQUEST_RAW",
                direction="CLIENT_TO_DEVICE",
                payload=b"PRECONTO 100,00",
                byte_count=15,
                sha256="c" * 64,
                source_path="/spool/job-one/client.raw",
                source_path_sha256=_sha(b"/spool/job-one/client.raw"),
                complete=True,
                chain_scope=f"raw:{ids['job']}",
                chain_sequence=1,
                previous_record_hash="0" * 64,
                record_hash="d" * 64,
            )
        )
        session.add(
            Document(
                id=ids["document"],
                device_id=ids["device"],
                session_id=ids["session"],
                job_id=ids["job"],
                source_document_key="doc-one",
                document_type="PRE_BILL",
                subtype="PRECONTO",
                external_document_code="PB-0001",
                order_code="ORD-80",
                table_code="LAB-25",
                captured_at=NOW,
            )
        )
        session.flush()
        version = DocumentVersion(
            document_id=ids["document"],
            parser_version_id=ids["parser"],
            raw_payload_id=ids["raw"],
            version_sequence=1,
            gross_total=Decimal("100.00"),
            status="COMPLETE",
            normalized_text="PRECONTO ORD-80 TOTALE 100,00",
            parse_confidence=100,
            evidence_level="CONFIRMED",
            source_manifest_sha256="a" * 64,
            source_payload_sha256="c" * 64,
            source_path="/spool/job-one/client.raw",
            complete=True,
            chain_scope=f"document:{ids['job']}",
            chain_sequence=1,
            previous_record_hash="0" * 64,
            record_hash="e" * 64,
        )
        session.add(version)
        session.flush()
        session.add(
            DocumentLine(
                document_version_id=version.id,
                sequence=1,
                course_code="2",
                description="Crudo e melone",
                quantity=Decimal("1"),
                unit_price=Decimal("100.00"),
                line_total=Decimal("100.00"),
            )
        )
        session.add(
            DocumentCorrelation(
                id=ids["correlation"],
                transaction_id=ids["transaction"],
                algorithm_version="test-1",
                input_fingerprint="f" * 64,
                score=95,
                explanation="Riferimento ordine condiviso",
            )
        )
        session.flush()
        session.add(
            DocumentCorrelationMember(
                correlation_id=ids["correlation"],
                document_id=ids["document"],
                role="PRE_BILL",
                contribution_score=95,
            )
        )
        session.add(
            FraudRule(
                id=ids["rule"],
                code="PREBILL_FISCAL_AMOUNT_DROP",
                name="Calo importo",
                description="Riduzione tra preconto e fiscale",
            )
        )
        session.flush()
        session.add(
            FraudRuleVersion(
                id=ids["rule_version"],
                fraud_rule_id=ids["rule"],
                version=1,
                implementation_version="test-1",
                configuration_fingerprint="9" * 64,
                severity="HIGH",
                threshold=Decimal("20"),
                weight=Decimal("1"),
                effective_from=NOW,
            )
        )
        session.flush()
        session.add(
            FraudAlert(
                id=ids["alert"],
                fraud_rule_version_id=ids["rule_version"],
                correlation_id=ids["correlation"],
                transaction_id=ids["transaction"],
                finding_key="f" * 64,
                severity="HIGH",
                score=90,
                status="OPEN",
                description="Calo sospetto",
                explanation="100 -> 50",
                difference_amount=Decimal("50.00"),
                confidence=95,
                opened_at=NOW,
            )
        )
        session.flush()
        session.add(
            FraudAlert(
                id=ids["duplicate_alert"],
                fraud_rule_version_id=ids["rule_version"],
                correlation_id=ids["correlation"],
                transaction_id=ids["transaction"],
                finding_key="8" * 64,
                severity="HIGH",
                score=90,
                status="OPEN",
                is_canonical=False,
                duplicate_of_alert_id=ids["alert"],
                deduplicated_at=NOW + timedelta(seconds=1),
                deduplication_reason="duplicate regression fixture",
                description="Calo sospetto duplicato storico",
                explanation="100 -> 50",
                difference_amount=Decimal("50.00"),
                confidence=95,
                opened_at=NOW + timedelta(seconds=1),
            )
        )
        session.flush()
        session.add(
            FraudAlertEvidence(
                fraud_alert_id=ids["alert"],
                sequence=1,
                document_id=ids["document"],
                raw_payload_id=ids["raw"],
                evidence_type="AMOUNT_DIFF",
                summary="Differenza 50 euro",
                evidence={"difference": "50.00"},
            )
        )
        session.add(
            SystemEvent(
                service="parser",
                severity="WARNING",
                event_type="SYNTHETIC_DIAGNOSTIC",
                message="Evento diagnostico sintetico",
                device_id=ids["device"],
                session_id=ids["session"],
                job_id=ids["job"],
                correlation_id="diagnostic-request-1",
                occurred_at=NOW,
            )
        )
    return ids


def _add_empty_incomplete_evidence(factory, ids):
    """Add a parsed RCH fragment with no structured sale observation."""

    job_id = uuid4()
    document_id = uuid4()
    with factory.begin() as session:
        session.add(
            PrintJob(
                id=job_id,
                device_id=ids["device"],
                session_id=ids["session"],
                source_key=f"test:one:{job_id}",
                source_system="test",
                source_instance="one",
                source_scope="192.0.2.20:9100",
                source_job_id=str(job_id),
                source_schema="test.v1",
                manifest_sha256=hashlib.sha256(str(job_id).encode()).hexdigest(),
                manifest_path=f"/spool/{job_id}/manifest.json",
                started_at=NOW + timedelta(seconds=1),
                captured_at=NOW + timedelta(seconds=1),
                status="INCOMPLETE",
                capture_complete=False,
                timeline_complete=False,
                import_status="PARSED",
            )
        )
        session.flush()
        session.add(
            Document(
                id=document_id,
                device_id=ids["device"],
                session_id=ids["session"],
                job_id=job_id,
                source_document_key=f"empty-{document_id}",
                document_type="COMMERCIAL_DOCUMENT",
                subtype="RCH_COMMERCIAL_INFERRED",
                captured_at=NOW + timedelta(seconds=1),
            )
        )
        session.flush()
        version = DocumentVersion(
            document_id=document_id,
            parser_version_id=ids["parser"],
            version_sequence=1,
            document_type="COMMERCIAL_DOCUMENT",
            subtype="RCH_COMMERCIAL_INFERRED",
            status="PARTIAL",
            normalized_text="document_close_not_observed protocol fragment",
            parse_confidence=52,
            evidence_level="INFERRED",
            source_manifest_sha256=hashlib.sha256(str(job_id).encode()).hexdigest(),
            source_payload_sha256=hashlib.sha256(str(document_id).encode()).hexdigest(),
            source_path=f"/spool/{job_id}/client.raw",
            complete=False,
            warnings=["document_close_not_observed"],
            chain_scope=f"document:{document_id}",
            chain_sequence=1,
            previous_record_hash="0" * 64,
            record_hash=hashlib.sha256(f"record:{document_id}".encode()).hexdigest(),
        )
        session.add(version)
        session.flush()
        version_id = version.id
    return job_id, document_id, version_id


def test_empty_incomplete_evidence_is_technical_only_without_byte_threshold() -> None:
    engine, factory = _factory()
    ids = _seed_api(factory)
    noise_job_id, noise_document_id, noise_version_id = _add_empty_incomplete_evidence(
        factory, ids
    )
    repository = SqlAlchemyApiRepository(factory)

    primary, primary_total = repository.list_documents(
        limit=20, offset=0, filters={}
    )
    assert primary_total == 1
    assert [item.id for item in primary] == [ids["document"]]
    technical, technical_total = repository.list_documents(
        limit=20, offset=0, filters={"include_technical": True}
    )
    assert technical_total == 2
    assert noise_document_id in {item.id for item in technical}

    hidden_hits, hidden_total = repository.search(
        query="protocol fragment", limit=20, offset=0
    )
    assert hidden_total == 0
    assert hidden_hits == []
    technical_hits, technical_hit_total = repository.search(
        query="protocol fragment",
        limit=20,
        offset=0,
        filters={"include_technical": True},
    )
    assert technical_hit_total == 1
    assert [item.entity_id for item in technical_hits] == [noise_document_id]

    actionable_jobs, actionable_total = repository.list_jobs(
        limit=20,
        offset=0,
        filters={"incomplete": True, "review_state": "PENDING"},
    )
    assert actionable_total == 0
    assert actionable_jobs == []
    all_jobs, all_total = repository.list_jobs(
        limit=20,
        offset=0,
        filters={
            "incomplete": True,
            "review_state": "PENDING",
            "include_technical": True,
        },
    )
    assert all_total == 1
    assert [item.id for item in all_jobs] == [noise_job_id]
    assert repository.dashboard().incomplete_jobs == 0
    assert repository.dashboard().documents == 1
    assert repository.diagnostics().incomplete_jobs == 1

    # A line without an amount is still observed sale content (for example a
    # kitchen order).  It must become operator-visible regardless of byte size.
    with factory.begin() as session:
        session.add(
            DocumentLine(
                document_version_id=noise_version_id,
                sequence=1,
                description="Espresso",
                quantity=Decimal("1"),
            )
        )
    visible, visible_total = repository.list_documents(
        limit=20, offset=0, filters={"type": "COMMERCIAL_DOCUMENT"}
    )
    assert visible_total == 1
    assert [item.id for item in visible] == [noise_document_id]
    actionable_jobs, actionable_total = repository.list_jobs(
        limit=20, offset=0, filters={"incomplete": True}
    )
    assert actionable_total == 1
    assert [item.id for item in actionable_jobs] == [noise_job_id]
    assert repository.dashboard().incomplete_jobs == 1
    engine.dispose()


def _add_correlated_document(
    session,
    ids,
    *,
    document_type: str,
    total: str | None,
    complete: bool,
    minute: int = 1,
    raw_metadata: dict[str, object] | None = None,
    line_total: str | None = None,
    correlation_id=None,
):
    document_id = uuid4()
    document = Document(
        id=document_id,
        device_id=ids["device"],
        session_id=ids["session"],
        job_id=ids["job"],
        source_document_key=f"doc-{document_id}",
        document_type=document_type,
        subtype=document_type,
        external_document_code=f"{document_type}-{document_id}",
        order_code="ORD-80",
        table_code="LAB-25",
        document_timestamp=NOW + timedelta(minutes=minute),
        captured_at=NOW + timedelta(minutes=minute, seconds=1),
    )
    session.add(document)
    session.flush()
    version = DocumentVersion(
        document_id=document_id,
        parser_version_id=ids["parser"],
        raw_payload_id=ids["raw"],
        version_sequence=1,
        document_type=document_type,
        subtype=document_type,
        external_document_code=document.external_document_code,
        order_code=document.order_code,
        table_code=document.table_code,
        document_timestamp=document.document_timestamp,
        gross_total=None if total is None else Decimal(total),
        status="COMPLETE" if complete else "PARTIAL",
        normalized_text=document_type,
        parse_confidence=100,
        evidence_level="CONFIRMED",
        source_manifest_sha256="a" * 64,
        source_payload_sha256=hashlib.sha256(str(document_id).encode()).hexdigest(),
        source_path=f"/spool/{document_id}.raw",
        complete=complete,
        raw_metadata=raw_metadata or {},
        chain_scope=f"document:{document_id}",
        chain_sequence=1,
        previous_record_hash="0" * 64,
        record_hash=hashlib.sha256(f"record:{document_id}".encode()).hexdigest(),
    )
    session.add(version)
    session.flush()
    if line_total is not None:
        session.add(
            DocumentLine(
                document_version_id=version.id,
                sequence=1,
                description="Crudo e melone",
                quantity=Decimal("1"),
                unit_price=Decimal(line_total),
                line_total=Decimal(line_total),
            )
        )
    session.add(
        DocumentCorrelationMember(
            correlation_id=correlation_id or ids["correlation"],
            document_id=document_id,
            role=document_type,
            contribution_score=95,
        )
    )
    return document_id, version.id


def test_document_sort_is_global_stable_and_uses_acquisition_date_by_default() -> None:
    engine, factory = _factory()
    ids = _seed_api(factory)
    start = datetime(2026, 8, 13, tzinfo=UTC)
    end = datetime(2026, 9, 1, tzinfo=UTC)
    sample: dict[str, UUID] = {}
    with factory.begin() as session:
        other_device_id = uuid4()
        session.add(Device(
            id=other_device_id, external_id="pos_2", name="AAA Cucina",
            device_type="pos", parser_kind="escpos",
            department="Cucina", role="comande_cucina",
            listen_ip="192.0.2.11", listen_port=9101,
            target_ip="192.0.2.21", target_port=9101,
        ))
        for label, captured, document_time, kind, reference, total, confidence in (
            ("early_a", start + timedelta(hours=9), start + timedelta(hours=8),
             "PRE_BILL", "Z9", "100.00", 70),
            ("late", datetime(2026, 8, 31, 10, tzinfo=UTC), None,
             "KITCHEN_ORDER", "A1", "2.00", 90),
            ("early_b", start + timedelta(hours=9), start + timedelta(days=1),
             "COMMERCIAL_DOCUMENT", "M5", "10.00", 80),
        ):
            document_id, version_id = _add_correlated_document(
                session, ids, document_type=kind, total=total,
                complete=True, line_total=total,
            )
            session.flush()
            document = session.get(Document, document_id)
            version = session.get(DocumentVersion, version_id)
            assert document is not None and version is not None
            document.captured_at = captured
            if label == "late":
                document.device_id = other_device_id
            document.document_timestamp = version.document_timestamp = document_time
            document.application_timestamp = version.application_timestamp = None
            document.external_document_code = version.external_document_code = reference
            version.parse_confidence = confidence
            sample[label] = document_id

    repository = SqlAlchemyApiRepository(factory)
    base = {"from": start, "to": end}
    expected = sorted((sample["early_a"], sample["early_b"])) + [sample["late"]]
    for scope in ("all", "complete"):
        filters = {**base, "document_scope": scope}
        pages = [
            repository.list_documents(limit=1, offset=offset, filters=filters)
            for offset in range(3)
        ]
        assert [page[1] for page in pages] == [3, 3, 3]
        assert [page[0][0].id for page in pages] == expected
        reverse, count = repository.list_documents(
            limit=3, offset=0,
            filters={**filters, "sort_by": "captured_at", "sort_dir": "desc"},
        )
        assert count == 3
        assert [item.id for item in reverse] == [sample["late"], *expected[:2]]

    for sort_by, expected_labels in (
        ("document_time", ("early_a", "early_b", "late")),
        ("type", ("late", "early_b", "early_a")),
        ("references", ("late", "early_b", "early_a")),
        ("total", ("late", "early_b", "early_a")),
        ("confidence", ("early_a", "early_b", "late")),
    ):
        items, count = repository.list_documents(
            limit=3, offset=0, filters={**base, "sort_by": sort_by},
        )
        assert count == 3
        assert [item.id for item in items] == [sample[label] for label in expected_labels]
    by_device, device_count = repository.list_documents(
        limit=3, offset=0, filters={**base, "sort_by": "device"},
    )
    assert device_count == 3
    assert [item.id for item in by_device] == [sample["late"], *expected[:2]]
    latest_document_time, _ = repository.list_documents(
        limit=3, offset=0,
        filters={**base, "sort_by": "document_time", "sort_dir": "desc"},
    )
    assert [item.id for item in latest_document_time] == [
        sample["early_b"], sample["early_a"], sample["late"],
    ]
    engine.dispose()


def test_document_status_sort_uses_displayed_pdf_policy_before_pagination() -> None:
    engine, factory = _factory()
    ids = _seed_api(factory)
    start = datetime(2026, 8, 13, tzinfo=UTC)
    sample: dict[str, UUID] = {}
    with factory.begin() as session:
        for label, complete, body in (
            ("partial", False, "PRECONTO prodotto 2,00"),
            ("excluded", True, ""),
            ("complete", True, "PRECONTO prodotto 2,00"),
        ):
            document_id, version_id = _add_correlated_document(
                session, ids, document_type="PRE_BILL", total="2.00",
                complete=complete, line_total="2.00",
            )
            session.flush()
            document = session.get(Document, document_id)
            version = session.get(DocumentVersion, version_id)
            assert document is not None and version is not None
            document.captured_at = start + timedelta(hours=len(sample))
            version.normalized_text = body
            sample[label] = document_id

    repository = SqlAlchemyApiRepository(factory)
    filters = {"from": start, "to": start + timedelta(days=1),
               "include_technical": True, "sort_by": "status"}
    ordered = [
        repository.list_documents(limit=1, offset=offset, filters=filters)[0][0]
        for offset in range(3)
    ]
    assert [item.id for item in ordered] == [
        sample["complete"], sample["excluded"], sample["partial"],
    ]
    assert [item.pdf_category for item in ordered] == ["complete", "excluded", "partial"]
    reverse, count = repository.list_documents(
        limit=3, offset=0, filters={**filters, "sort_dir": "desc"},
    )
    assert count == 3
    assert [item.id for item in reverse] == [
        sample["partial"], sample["excluded"], sample["complete"],
    ]
    engine.dispose()


def test_commercial_progressive_is_resolved_only_from_strong_current_correlation() -> None:
    engine, factory = _factory()
    ids = _seed_api(factory)
    strong_correlation_id = uuid4()
    with factory.begin() as session:
        fiscal_id, fiscal_version_id = _add_correlated_document(
            session,
            ids,
            document_type="COMMERCIAL_DOCUMENT",
            total="0.10",
            complete=True,
            line_total="0.10",
        )
        management_id, management_version_id = _add_correlated_document(
            session,
            ids,
            document_type="MANAGEMENT_DOCUMENT",
            total="0.10",
            complete=True,
            minute=2,
            line_total="0.10",
        )
        fiscal = session.get(Document, fiscal_id)
        fiscal_version = session.get(DocumentVersion, fiscal_version_id)
        management = session.get(Document, management_id)
        management_version = session.get(DocumentVersion, management_version_id)
        assert fiscal is not None and fiscal_version is not None
        assert management is not None and management_version is not None
        fiscal.external_document_code = None
        fiscal.external_document_code_suffix = "0042"
        fiscal_version.external_document_code = None
        fiscal_version.external_document_code_suffix = "0042"
        management.external_document_code = None
        management.commercial_reference_code = "9901-0042"
        management_version.external_document_code = None
        management_version.commercial_reference_code = "9901-0042"
        session.add(
            DocumentCorrelation(
                id=strong_correlation_id,
                transaction_id=uuid4(),
                algorithm_version="rpg-correlation-1.4.0",
                input_fingerprint=hashlib.sha256(b"strong-progressive").hexdigest(),
                score=100,
                status="AUTOMATIC",
                matched_criteria=[
                    "commercial_reference_to_observed_fiscal_suffix",
                    "table_code",
                    "line_identity_overlap",
                    "time_proximity",
                ],
                explanation="Correlazione progressivo sintetica forte",
            )
        )
        session.flush()
        session.add_all(
            [
                DocumentCorrelationMember(
                    correlation_id=strong_correlation_id,
                    document_id=fiscal_id,
                    role="FISCAL",
                    contribution_score=100,
                ),
                DocumentCorrelationMember(
                    correlation_id=strong_correlation_id,
                    document_id=management_id,
                    role="MANAGEMENT_COPY",
                    contribution_score=100,
                ),
            ]
        )

    selected = SqlAlchemyApiRepository(factory).get_document(fiscal_id)
    assert selected is not None
    assert selected.external_document_code is None
    assert selected.external_document_code_suffix == "0042"
    assert selected.resolved_external_document_code == "9901-0042"
    assert (
        selected.resolved_external_document_code_provenance
        == "CORRELATED_MANAGEMENT_REFERENCE"
    )
    assert selected.progressive_observation_status == "SUFFIX_ONLY_OBSERVED_IN_CAPTURE"
    engine.dispose()


def test_sqlalchemy_api_repository_read_models_workflow_and_audit_chain() -> None:
    engine, factory = _factory()
    ids = _seed_api(factory)
    repository = SqlAlchemyApiRepository(factory)

    principal = repository.authenticate("AUDITOR", "correct-password")
    assert principal is not None and principal.roles == (RoleName.AUDITOR,)
    assert repository.authenticate("auditor", "bad-password") is None
    rule_view = repository.set_rule_enabled("PREBILL_FISCAL_AMOUNT_DROP", False, principal)
    assert rule_view is not None and rule_view.enabled is False and rule_view.version == 2
    dashboard = repository.dashboard()
    assert dashboard.open_alerts == 1
    assert dashboard.economic_difference == Decimal("50.0000")
    device = repository.list_devices()[0]
    assert (device.id, device.mac_address, device.department, device.role) == (
        "pos_1",
        "02:00:00:00:01:01",
        "Bar",
        "comande_bar",
    )
    documents, total = repository.list_documents(
        limit=20, offset=0, filters={"order_code": "ORD-80"}
    )
    assert total == 1 and documents[0].lines[0].description == "Crudo e melone"
    assert documents[0].lines[0].course_code == "2"
    assert repository.get_document_raw(ids["document"]).content == b"PRECONTO 100,00"
    hits, hit_count = repository.search(query="melone", limit=10, offset=0)
    assert hit_count == 1 and hits[0].entity_id == ids["document"]
    transactions, transaction_count = repository.list_transactions(
        limit=20,
        offset=0,
        filters={"from": NOW - timedelta(minutes=1), "to": NOW + timedelta(minutes=1)},
    )
    assert transaction_count == 1 and transactions[0].id == ids["transaction"]
    _, future_transaction_count = repository.list_transactions(
        limit=20,
        offset=0,
        filters={"from": NOW + timedelta(days=1)},
    )
    assert future_transaction_count == 0
    alerts, alert_count = repository.list_alerts(limit=20, offset=0, filters={})
    assert alert_count == 1 and [alert.id for alert in alerts] == [ids["alert"]]
    assert repository.get_alert(ids["duplicate_alert"]) is not None
    diagnostics = repository.diagnostics()
    assert diagnostics.database == "ok"
    assert diagnostics.parser_errors == 0 and diagnostics.incomplete_jobs == 0
    assert diagnostics.recent_events[0].correlation_id == "diagnostic-request-1"

    updated = repository.update_alert(
        ids["alert"],
        AlertUpdate(status="UNDER_REVIEW", assigned_to_me=True, note="verifica"),
        principal,
    )
    assert updated is not None and updated.status == "UNDER_REVIEW"
    assert updated.assigned_to == principal.id and len(updated.history) == 1

    for sequence in range(2):
        repository.append_audit(
            AuditEntry(
                actor_id=principal.id,
                action="TEST_ACTION",
                entity_type="document",
                entity_id=str(ids["document"]),
                correlation_id=f"request-{sequence}",
                occurred_at=NOW + timedelta(seconds=sequence),
                metadata={"sequence": sequence},
            )
        )
    with factory() as session:
        history = session.scalars(
            select(FraudAlertHistory).order_by(FraudAlertHistory.sequence)
        ).all()
        audits = session.scalars(select(AuditLog).order_by(AuditLog.sequence)).all()
        rule_versions = session.scalars(
            select(FraudRuleVersion).order_by(FraudRuleVersion.version)
        ).all()
        assert history[0].previous_record_hash == "0" * 64
        assert [version.enabled for version in rule_versions] == [True, False]
        assert rule_versions[0].effective_until is not None
        assert rule_versions[1].created_by_user_id == principal.id
        assert [row.sequence for row in audits] == [1, 2]
        assert audits[1].previous_record_hash == audits[0].record_hash
    engine.dispose()


def test_alert_sort_is_global_and_period_and_csv_match_the_displayed_occurrence() -> None:
    engine, factory = _factory()
    ids = _seed_api(factory)
    with factory.begin() as session:
        for index, severity in enumerate(("CRITICAL", "LOW", "MEDIUM"), start=1):
            session.add(FraudAlert(
                fraud_rule_version_id=ids["rule_version"], correlation_id=ids["correlation"],
                transaction_id=ids["transaction"], finding_key=f"{100 + index:064x}",
                severity=severity, score=index, status="OPEN", description=severity,
                explanation="Synthetic finding", confidence=index,
                opened_at=NOW + timedelta(days=1),
            ))
        session.add(FraudAlert(
            fraud_rule_version_id=ids["rule_version"], correlation_id=None,
            transaction_id=uuid4(), finding_key="a" * 64, severity="LOW", score=0, status="OPEN",
            description="Missing date", explanation="Synthetic finding",
            confidence=0, opened_at=NOW,
        ))

    repository = SqlAlchemyApiRepository(factory)
    filters = {"view": "all", "from": NOW, "to": NOW + timedelta(hours=1), "sort_by": "severity"}
    for direction, expected in (
        ("asc", ["LOW", "MEDIUM", "HIGH", "CRITICAL"]),
        ("desc", ["CRITICAL", "HIGH", "MEDIUM", "LOW"]),
    ):
        query = filters | {"sort_dir": direction}
        pages = [repository.list_alerts(limit=2, offset=n, filters=query) for n in (0, 2)]
        assert all(total == 4 for _, total in pages)
        alerts = [item for items, _ in pages for item in items]
        assert [item.severity for item in alerts] == expected
        rows = list(repository.alert_export_rows(filters=query))
        assert [row[0] for row in rows] == [item.id for item in alerts]
        for row, item in zip(rows, alerts, strict=True):
            assert row[-1] == item.occurred_at == NOW
    for direction in ("asc", "desc"):
        items, total = repository.list_alerts(
            limit=10, offset=0, filters={"view": "all", "sort_by": "occurred_at",
                                        "sort_dir": direction},
        )
        assert total == 5 and items[-1].occurred_at is None
        assert all(item.occurred_at is not None for item in items[:-1])
    items, total = repository.list_alerts(limit=10, offset=0, filters={"view": "all", "to": NOW})
    assert total == 0 and not items
    engine.dispose()


def test_alert_filters_combine_device_with_active_and_legacy_operator_semantics() -> None:
    engine, factory = _factory()
    ids = _seed_api(factory)
    shadow_parser_id = uuid4()
    with factory.begin() as session:
        document = session.get(Document, ids["document"])
        active_version = session.scalar(
            select(DocumentVersion).where(
                DocumentVersion.document_id == ids["document"],
                DocumentVersion.version_sequence == 1,
            )
        )
        assert document is not None and active_version is not None
        # The mutable projection and a newer shadow parse must not affect the
        # operator filter while parser version 1 remains active.
        document.operator_code = "MUTABLE-SHADOW"
        active_version.operator_code = "ACTIVE-42"
        session.add(
            ParserVersion(
                id=shadow_parser_id,
                name="synthetic",
                version="2",
                build_sha256="1" * 64,
                protocol="test",
            )
        )
        session.add(
            ActiveParserVersion(
                parser_name="synthetic",
                parser_version_id=ids["parser"],
                activation_reason="keep validated operator semantics active",
            )
        )
        session.flush()
        session.add(
            DocumentVersion(
                document_id=ids["document"],
                parser_version_id=shadow_parser_id,
                raw_payload_id=ids["raw"],
                version_sequence=2,
                document_type="PRE_BILL",
                operator_code="SHADOW-99",
                gross_total=Decimal("100.00"),
                status="COMPLETE",
                normalized_text="SHADOW OPERATOR",
                parse_confidence=90,
                evidence_level="INFERRED",
                source_manifest_sha256="a" * 64,
                source_payload_sha256="1" * 64,
                source_path="/spool/job-one/client.raw",
                complete=True,
                chain_scope=f"document:{ids['job']}:operator-shadow",
                chain_sequence=1,
                previous_record_hash="0" * 64,
                record_hash="1" * 64,
            )
        )
        legacy_document_id, legacy_version_id = _add_correlated_document(
            session,
            ids,
            document_type="KITCHEN_ORDER",
            total=None,
            complete=True,
            minute=2,
        )
        legacy_document = session.get(Document, legacy_document_id)
        legacy_version = session.get(DocumentVersion, legacy_version_id)
        assert legacy_document is not None and legacy_version is not None
        legacy_document.operator_code = "LEGACY-7"
        for field in (
            "document_type",
            "subtype",
            "external_document_code",
            "order_code",
            "table_code",
            "operator_code",
            "terminal_code",
            "document_timestamp",
        ):
            setattr(legacy_version, field, None)

    repository = SqlAlchemyApiRepository(factory)
    active_alerts, active_count = repository.list_alerts(
        limit=10,
        offset=0,
        filters={"device_id": "pos_1", "operator_code": "ACTIVE-42"},
    )
    legacy_alerts, legacy_count = repository.list_alerts(
        limit=10,
        offset=0,
        filters={"device_id": "pos_1", "operator_code": "LEGACY-7"},
    )
    for leaked_operator in ("SHADOW-99", "MUTABLE-SHADOW"):
        leaked, leaked_count = repository.list_alerts(
            limit=10,
            offset=0,
            filters={"device_id": "pos_1", "operator_code": leaked_operator},
        )
        assert leaked_count == 0 and leaked == []
    assert active_count == 1 and [alert.id for alert in active_alerts] == [ids["alert"]]
    assert legacy_count == 1 and [alert.id for alert in legacy_alerts] == [ids["alert"]]
    engine.dispose()


def test_incomplete_job_review_is_audited_and_preserves_evidence() -> None:
    engine, factory = _factory()
    ids = _seed_api(factory)
    with factory.begin() as session:
        job = session.get(PrintJob, ids["job"])
        assert job is not None
        job.capture_complete = False
        job.status = "PARTIAL"
    repository = SqlAlchemyApiRepository(factory)
    principal = repository.authenticate("auditor", "correct-password")
    assert principal is not None

    reviewed = repository.review_job(
        ids["job"],
        JobReviewRequest(
            action="VERIFY_USABLE",
            reason="Documento semanticamente completo nonostante il tail tecnico.",
            confirmation_password="not-persisted-password",
        ),
        principal,
        correlation_id="review-request-1",
    )
    assert reviewed is not None
    assert reviewed.review_state == "VERIFIED_USABLE"
    assert reviewed.analysis_excluded is False
    assert repository.diagnostics().incomplete_jobs == 0

    excluded = repository.review_job(
        ids["job"],
        JobReviewRequest(
            action="EXCLUDE_FROM_ANALYSIS",
            reason="Evidenza tecnicamente incompleta esclusa dalla sola analisi.",
            confirmation_password="not-persisted-password",
        ),
        principal,
        correlation_id="review-request-2",
    )
    assert excluded is not None and excluded.analysis_excluded is True

    reopened = repository.review_job(
        ids["job"],
        JobReviewRequest(
            action="REOPEN_REVIEW",
            reason=(
                "Il job deve essere rivalutato dagli engine correnti "
                "senza riesumare lo storico."
            ),
            confirmation_password="not-persisted-password",
        ),
        principal,
        correlation_id="review-request-3",
    )
    assert reopened is not None
    assert reopened.review_state == "PENDING"
    assert reopened.analysis_excluded is True
    with factory() as session:
        job = session.get(PrintJob, ids["job"])
        assert job is not None and job.manifest_sha256 == "a" * 64
        raw_count = session.scalar(
            select(func.count()).select_from(RawPayload).where(RawPayload.job_id == ids["job"])
        )
        alert = session.get(FraudAlert, ids["alert"])
        assert alert is not None and alert.status == "JUSTIFIED"
        assert alert.closure_reason is not None and "esclusa" in alert.closure_reason
        correlation = session.get(DocumentCorrelation, ids["correlation"])
        assert correlation is not None and correlation.status == "SUPERSEDED"
        audit_actions = session.scalars(
            select(AuditLog.event_type).order_by(AuditLog.sequence)
        ).all()
    assert raw_count == 1
    assert audit_actions == [
        "JOB_REVIEW_VERIFY_USABLE",
        "JOB_REVIEW_EXCLUDE_FROM_ANALYSIS",
        "JOB_REVIEW_REOPEN_REVIEW",
    ]
    engine.dispose()


def test_get_transaction_prefers_current_correlation_then_latest_historical_fallback() -> None:
    engine, factory = _factory()
    ids = _seed_api(factory)
    historical_correlation_id = uuid4()
    with factory.begin() as session:
        current = session.get(DocumentCorrelation, ids["correlation"])
        assert current is not None
        current.status = "AUTOMATIC"
        current.score = 88
        current.created_at = NOW
        session.add(
            DocumentCorrelation(
                id=historical_correlation_id,
                transaction_id=ids["transaction"],
                algorithm_version="test-history",
                input_fingerprint="2" * 64,
                score=1,
                status="SUPERSEDED",
                explanation="Newer historical projection must not shadow current state",
                created_at=NOW + timedelta(minutes=1),
            )
        )
        session.flush()
        session.add(
            DocumentCorrelationMember(
                correlation_id=historical_correlation_id,
                document_id=ids["document"],
                role="PRE_BILL",
                contribution_score=1,
            )
        )

    repository = SqlAlchemyApiRepository(factory)
    current_view = repository.get_transaction(ids["transaction"])
    assert current_view is not None
    assert current_view.correlation_confidence == 88
    assert current_view.document_count == 1

    with factory.begin() as session:
        current = session.get(DocumentCorrelation, ids["correlation"])
        assert current is not None
        current.status = "SUPERSEDED"
    historical_view = repository.get_transaction(ids["transaction"])
    assert historical_view is not None
    assert historical_view.correlation_confidence == 1
    assert historical_view.document_count == 1
    engine.dispose()


def test_archived_alerts_do_not_keep_transaction_or_dashboard_operational() -> None:
    engine, factory = _factory()
    ids = _seed_api(factory)
    repository = SqlAlchemyApiRepository(factory)
    before = repository.get_transaction(ids["transaction"])
    assert before is not None and before.status == "ALERT" and before.alert_count == 1
    with factory.begin() as session:
        alert = session.get(FraudAlert, ids["alert"])
        assert alert is not None
        alert.status = "FALSE_POSITIVE"
        alert.closed_at = NOW + timedelta(minutes=1)
        correlation = session.get(DocumentCorrelation, ids["correlation"])
        assert correlation is not None
        correlation.status = "SUPERSEDED"
    after = repository.get_transaction(ids["transaction"])
    assert after is not None and after.status == "CORRELATED" and after.alert_count == 0
    dashboard = repository.dashboard()
    assert dashboard.operational_alerts == 0
    assert dashboard.operational_economic_difference == Decimal("0.0000")
    assert dashboard.false_positive_alerts == 1
    operational, operational_count = repository.list_alerts(
        limit=10, offset=0, filters={"view": "operational"}
    )
    archived, archived_count = repository.list_alerts(
        limit=10,
        offset=0,
        filters={
            "view": "archive",
            "from": NOW - timedelta(minutes=1),
            "to": NOW + timedelta(minutes=1),
        },
    )
    contradictory, contradictory_count = repository.list_alerts(
        limit=10,
        offset=0,
        filters={"view": "operational", "status": "FALSE_POSITIVE"},
    )
    all_alerts, all_count = repository.list_alerts(
        limit=10, offset=0, filters={"view": "all"}
    )
    assert operational_count == 0 and operational == []
    assert archived_count == 1 and archived[0].id == ids["alert"]
    assert contradictory_count == 0 and contradictory == []
    assert all_count == 1 and all_alerts[0].id == ids["alert"]
    engine.dispose()


def test_dashboard_economic_cards_use_sale_occurrence_primary_rule_and_one_episode() -> None:
    engine, factory = _factory()
    ids = _seed_api(factory)
    primary_rule_id, primary_version_id = uuid4(), uuid4()
    with factory.begin() as session:
        legacy_alert = session.get(FraudAlert, ids["alert"])
        assert legacy_alert is not None
        legacy_alert.opened_at = NOW + timedelta(days=10)
        session.add(
            FraudRule(
                id=primary_rule_id,
                code="MODIFICA_POST_PRECONTO",
                name="Riduzione operativa",
                description="Riduzione economica primaria",
            )
        )
        session.flush()
        session.add(
            FraudRuleVersion(
                id=primary_version_id,
                fraud_rule_id=primary_rule_id,
                version=1,
                implementation_version="test-primary",
                configuration_fingerprint="1" * 64,
                severity="HIGH",
                weight=Decimal("1"),
                effective_from=NOW,
            )
        )
        session.flush()
        session.add(
            FraudAlert(
                fraud_rule_version_id=primary_version_id,
                correlation_id=ids["correlation"],
                transaction_id=ids["transaction"],
                finding_key="2" * 64,
                severity="HIGH",
                score=90,
                status="OPEN",
                description="Riduzione primaria",
                explanation="100 -> 60",
                difference_amount=Decimal("40.00"),
                confidence=95,
                opened_at=NOW + timedelta(days=11),
            )
        )

    repository = SqlAlchemyApiRepository(factory)
    dashboard = repository.dashboard(
        filters={"from": NOW - timedelta(minutes=1), "to": NOW + timedelta(minutes=2)}
    )
    assert dashboard.economic_reduction_episodes == 1
    assert dashboard.operational_economic_difference == Decimal("40.0000")
    assert dashboard.operational_alerts == 2
    drilldown_alerts, drilldown_count = repository.list_alerts(
        limit=10,
        offset=0,
        filters={
            "view": "operational",
            "from": NOW - timedelta(minutes=1),
            "to": NOW + timedelta(minutes=2),
        },
    )
    assert drilldown_count == 2 and len(drilldown_alerts) == 2
    outside_sale_period = repository.dashboard(
        filters={"from": NOW + timedelta(days=9), "to": NOW + timedelta(days=12)}
    )
    assert outside_sale_period.economic_reduction_episodes == 0
    assert outside_sale_period.operational_alerts == 0
    outside_drilldown, outside_drilldown_count = repository.list_alerts(
        limit=10,
        offset=0,
        filters={
            "view": "operational",
            "from": NOW + timedelta(days=9),
            "to": NOW + timedelta(days=12),
        },
    )
    assert outside_drilldown_count == 0 and outside_drilldown == []
    engine.dispose()


def test_dashboard_does_not_treat_non_economic_alert_difference_as_revenue_loss() -> None:
    engine, factory = _factory()
    ids = _seed_api(factory)
    with factory.begin() as session:
        rule = session.get(FraudRule, ids["rule"])
        assert rule is not None
        rule.code = "DUPLICATE_DOCUMENT"

    dashboard = SqlAlchemyApiRepository(factory).dashboard()
    assert dashboard.operational_alerts == 1
    assert dashboard.economic_reduction_episodes == 0
    assert dashboard.operational_economic_difference == Decimal("0.0000")
    engine.dispose()


def test_management_employee_discount_requires_adjacent_30_percent_and_balanced_total() -> None:
    version = DocumentVersion(gross_total=Decimal("153.10"))
    lines = (
        DocumentLine(
            sequence=1,
            description="Coperti ed espresso non scontati",
            line_total=Decimal("18.00"),
        ),
        DocumentLine(
            sequence=2,
            description="Articoli dipendenti",
            line_total=Decimal("193.00"),
        ),
        DocumentLine(
            sequence=3,
            description="SCONTO DIPENDENTI 30% [-30%]",
            line_total=Decimal("-57.90"),
        ),
        DocumentLine(sequence=4, description="TOT", line_total=Decimal("153.10")),
        # Everything after the first exact total is outside the sale section.
        DocumentLine(
            sequence=5,
            description="Carta di credito",
            line_total=Decimal("153.10"),
        ),
        DocumentLine(
            sequence=6,
            description="A 10% 10% 139,18",
            line_total=Decimal("13.92"),
        ),
    )
    assert _validated_management_employee_discount_total(version, lines) == Decimal(
        "57.90"
    )

    wrong_amount = (
        *lines[:2],
        DocumentLine(
            sequence=3,
            description="SCONTO DIPENDENTI 30% [-30%]",
            line_total=Decimal("-57.80"),
        ),
        DocumentLine(sequence=4, description="TOT", line_total=Decimal("153.20")),
        *lines[4:],
    )
    wrong_version = DocumentVersion(gross_total=Decimal("153.20"))
    # The document still balances arithmetically, but -57.80 is not 30% of the
    # immediately preceding 193.00 basis and is therefore not authorised KPI.
    assert (
        _validated_management_employee_discount_total(wrong_version, wrong_amount)
        == Decimal("0.0000")
    )
    late_discount = (
        *lines,
        DocumentLine(
            sequence=7,
            description="SCONTO DIPENDENTI 30% [-30%]",
            line_total=Decimal("-45.93"),
        ),
    )
    assert (
        _validated_management_employee_discount_total(version, late_discount)
        == Decimal("0.0000")
    )
    for ambiguous_label in (
        "SCONTO PROMO SPECIALE 30%",
        "SCONTO DIPENDENTI 20% note 30%",
    ):
        ambiguous = (
            *lines[:2],
            DocumentLine(
                sequence=3,
                description=ambiguous_label,
                line_total=Decimal("-57.90"),
            ),
            *lines[3:],
        )
        assert (
            _validated_management_employee_discount_total(version, ambiguous)
            == Decimal("0.0000")
        )


def test_dashboard_counts_net_department_sales_and_employee_discount_once() -> None:
    engine, factory = _factory()
    ids = _seed_api(factory)
    kitchen_device_id = uuid4()
    pizzeria_device_id = uuid4()

    with factory.begin() as session:
        session.add_all(
            (
                Device(
                    id=kitchen_device_id,
                    external_id="pos_2",
                    name="POS cucina sintetica",
                    device_type="pos",
                    parser_kind="escpos",
                    department=" cucina ",
                    listen_ip="192.0.2.11",
                    listen_port=9100,
                    target_ip="192.0.2.21",
                    target_port=9100,
                ),
                Device(
                    id=pizzeria_device_id,
                    external_id="pos_3",
                    name="POS pizzeria sintetica",
                    device_type="pos",
                    parser_kind="escpos",
                    department="PIZZERIA",
                    listen_ip="192.0.2.12",
                    listen_port=9100,
                    target_ip="192.0.2.22",
                    target_port=9100,
                ),
            )
        )

        def add_pos_line(
            device_id,
            document_type: str,
            quantity: str,
            *,
            minute: int,
            table_code: str | None = None,
            order_code: str | None = None,
            complete: bool = True,
            cancelled: bool = False,
        ) -> None:
            document_id = uuid4()
            labels = "\n".join(
                label for label in (
                    f"Tavolo: {table_code}" if table_code else "",
                    f"Ordine: {order_code}" if order_code else "",
                ) if label
            )
            session.add(
                Document(
                    id=document_id,
                    device_id=device_id,
                    session_id=ids["session"],
                    job_id=ids["job"],
                    source_document_key=f"department-sale-{document_id}",
                    document_type=document_type,
                    subtype=document_type,
                    table_code=table_code,
                    order_code=order_code,
                    captured_at=NOW + timedelta(minutes=minute),
                )
            )
            session.flush()
            version = DocumentVersion(
                document_id=document_id,
                parser_version_id=ids["parser"],
                raw_payload_id=ids["raw"],
                version_sequence=1,
                document_type=document_type,
                subtype=document_type,
                table_code=table_code,
                order_code=order_code,
                status="COMPLETE" if complete else "PARTIAL",
                normalized_text=f"1x Prodotto sintetico {document_id}\n{labels}",
                parse_confidence=100,
                evidence_level="CONFIRMED",
                source_manifest_sha256="a" * 64,
                source_payload_sha256=hashlib.sha256(str(document_id).encode()).hexdigest(),
                source_path=f"/spool/{document_id}.raw",
                complete=complete,
                chain_scope=f"document:{document_id}",
                chain_sequence=1,
                previous_record_hash="0" * 64,
                record_hash=hashlib.sha256(f"record:{document_id}".encode()).hexdigest(),
            )
            session.add(version)
            session.flush()
            session.add(
                DocumentLine(
                    document_version_id=version.id,
                    sequence=1,
                    description="Prodotto sintetico ripetibile",
                    quantity=Decimal(quantity),
                    cancelled=cancelled,
                )
            )

        # Equal descriptions are separate observed rows and therefore both
        # count.  The signed change reduces the BAR table total: 2 - 1 = 1.
        add_pos_line(ids["device"], "KITCHEN_ORDER", "2", minute=1, table_code="TABLE-TEST-1")
        add_pos_line(ids["device"], "KITCHEN_ORDER", "2", minute=2, order_code="ORDER-TEST-1")
        add_pos_line(ids["device"], "ORDER_CHANGE", "-1", minute=3, table_code="TABLE-TEST-1")
        add_pos_line(ids["device"], "KITCHEN_ORDER", "100", minute=4, complete=False)
        add_pos_line(ids["device"], "ORDER", "0.5", minute=5)
        add_pos_line(kitchen_device_id, "ORDER", "3", minute=5, table_code="TABLE-TEST-2")
        add_pos_line(
            kitchen_device_id,
            "KITCHEN_ORDER",
            "4",
            minute=6,
            table_code="TABLE-TEST-2",
            cancelled=True,
        )
        add_pos_line(
            pizzeria_device_id,
            "KITCHEN_ORDER",
            "1.5",
            minute=9,
            table_code="TABLE-TEST-2",
            order_code="ORDER-TEST-1",
        )
        # The half-open upper bound must exclude this exact timestamp.
        add_pos_line(pizzeria_device_id, "KITCHEN_ORDER", "9", minute=10, table_code="TABLE-TEST-2")
        # A partial range containing only a removal keeps its negative net value.
        add_pos_line(kitchen_device_id, "ORDER_CHANGE", "-5", minute=10, order_code="ORDER-TEST-1")

        stream_id, stream_version_id = _add_correlated_document(
            session,
            ids,
            document_type="MANAGEMENT_DOCUMENT",
            total="5.10",
            complete=True,
            minute=7,
            line_total="2.00",
        )
        dgfe_id, dgfe_version_id = _add_correlated_document(
            session,
            ids,
            document_type="COMMERCIAL_DOCUMENT",
            total="5.10",
            complete=True,
            minute=8,
            line_total="2.00",
        )
        twenty_id, twenty_version_id = _add_correlated_document(
            session,
            ids,
            document_type="COMMERCIAL_DOCUMENT",
            total="1.60",
            complete=True,
            minute=9,
            line_total="-0.40",
        )
        _unverified_id, unverified_version_id = _add_correlated_document(
            session,
            ids,
            document_type="MANAGEMENT_DOCUMENT",
            total="7.00",
            complete=True,
            minute=9,
            line_total="10.00",
        )
        stream_document = session.get(Document, stream_id)
        dgfe_document = session.get(Document, dgfe_id)
        assert stream_document is not None and dgfe_document is not None
        stream_document.external_document_code = "MGT-0042"
        stream_document.commercial_reference_code = "0040-0001"
        stream_document.table_code = None
        dgfe_document.external_document_code = None
        dgfe_document.external_document_code_suffix = "0001"
        dgfe_document.table_code = None
        stream_version = session.get(DocumentVersion, stream_version_id)
        dgfe_version = session.get(DocumentVersion, dgfe_version_id)
        assert stream_version is not None and dgfe_version is not None
        stream_version.external_document_code = "MGT-0042"
        stream_version.commercial_reference_code = "0040-0001"
        stream_version.table_code = None
        dgfe_version.external_document_code = None
        dgfe_version.external_document_code_suffix = "0001"
        dgfe_version.table_code = None
        dgfe_version.raw_metadata = {
            "provenance": "RCH_DGFE_EXPORT",
            "external_document_code_suffix_evidence": (
                "RCH_STATUS_RESPONSE_SUFFIX_SEQUENCE_CONFIRMED"
            ),
            "lines": [
                {
                    "description": "Espresso",
                    "modifiers": [
                        {"description": "Sconto", "sign": "-", "amount": "0.90"}
                    ],
                }
            ],
        }
        session.flush()
        stream_line = session.scalar(
            select(DocumentLine).where(
                DocumentLine.document_version_id == stream_version_id
            )
        )
        dgfe_line = session.scalar(
            select(DocumentLine).where(DocumentLine.document_version_id == dgfe_version_id)
        )
        twenty_line = session.scalar(
            select(DocumentLine).where(DocumentLine.document_version_id == twenty_version_id)
        )
        unverified_line = session.scalar(
            select(DocumentLine).where(
                DocumentLine.document_version_id == unverified_version_id
            )
        )
        assert (
            stream_line is not None
            and dgfe_line is not None
            and twenty_line is not None
            and unverified_line is not None
        )
        stream_line.description = "Espresso"
        stream_line.raw_text = "Espresso 2,00"
        stream_line.unit_price = Decimal("2.00")
        stream_line.line_total = Decimal("2.00")
        session.add_all(
            (
                DocumentLine(
                    document_version_id=stream_version_id,
                    sequence=2,
                    description="Coperto",
                    quantity=Decimal("1"),
                    unit_price=Decimal("1.00"),
                    line_total=Decimal("1.00"),
                ),
                DocumentLine(
                    document_version_id=stream_version_id,
                    sequence=3,
                    description="Pasto dipendente",
                    quantity=Decimal("1"),
                    unit_price=Decimal("3.00"),
                    line_total=Decimal("3.00"),
                ),
                DocumentLine(
                    document_version_id=stream_version_id,
                    sequence=4,
                    description="SCONTO DIPENDENTI 30% [-30%]",
                    quantity=Decimal("1"),
                    unit_price=Decimal("-0.90"),
                    line_total=Decimal("-0.90"),
                    raw_text="SCONTO DIPENDENTI 30% [-30%] -0,90",
                ),
                DocumentLine(
                    document_version_id=stream_version_id,
                    sequence=5,
                    description="TOT",
                    quantity=Decimal("1"),
                    unit_price=Decimal("5.10"),
                    line_total=Decimal("5.10"),
                ),
                DocumentLine(
                    document_version_id=stream_version_id,
                    sequence=6,
                    description="Carta di credito",
                    quantity=Decimal("1"),
                    unit_price=Decimal("5.10"),
                    line_total=Decimal("5.10"),
                ),
            )
        )
        dgfe_line.description = "Espresso"
        dgfe_line.discount = Decimal("0.90")
        member = session.get(DocumentCorrelationMember, (ids["correlation"], dgfe_id))
        assert member is not None
        member.criteria = ["ECONOMIC_LINE_AUTHORITY"]
        management_member = session.get(
            DocumentCorrelationMember,
            (ids["correlation"], stream_id),
        )
        assert management_member is not None
        management_member.criteria = [
            "order_code",
            "time_proximity",
            "amount_relationship",
            "line_similarity",
            "document_sequence",
            "device_context",
        ]
        twenty_line.description = "SCONTO DIPENDENTI 20% [-20%]"
        twenty_line.raw_text = "SCONTO DIPENDENTI 20% [-20%] -0,40"
        twenty_line.unit_price = Decimal("-0.40")
        twenty_line.line_total = Decimal("-0.40")
        twenty_member = session.get(
            DocumentCorrelationMember,
            (ids["correlation"], twenty_id),
        )
        assert twenty_member is not None
        twenty_member.criteria = ["ECONOMIC_LINE_AUTHORITY"]
        unverified_line.description = "Pasto dipendente non correlato"
        unverified_line.unit_price = Decimal("10.00")
        unverified_line.line_total = Decimal("10.00")
        session.add(
            DocumentLine(
                document_version_id=unverified_version_id,
                sequence=2,
                description="SCONTO DIPENDENTI 30% [-30%]",
                quantity=Decimal("1"),
                unit_price=Decimal("-3.00"),
                line_total=Decimal("-3.00"),
            )
        )
        session.add(
            DocumentLine(
                document_version_id=unverified_version_id,
                sequence=3,
                description="TOT",
                quantity=Decimal("1"),
                unit_price=Decimal("7.00"),
                line_total=Decimal("7.00"),
            )
        )

    repository = SqlAlchemyApiRepository(factory)
    dashboard = repository.dashboard(
        filters={"from": NOW, "to": NOW + timedelta(minutes=10)}
    )
    assert dashboard.sold_product_quantity_bar == Decimal("3.5000")
    assert dashboard.sold_product_quantity_kitchen == Decimal("3.0000")
    assert dashboard.sold_product_quantity_pizzeria == Decimal("1.5000")
    assert dashboard.sold_product_quantity_bar_dine_in == Decimal("1.0000")
    assert dashboard.sold_product_quantity_bar_takeaway == Decimal("2.0000")
    assert dashboard.sold_product_quantity_bar_undetermined == Decimal("0.5000")
    assert dashboard.sold_product_quantity_kitchen_dine_in == Decimal("3.0000")
    assert dashboard.sold_product_quantity_kitchen_takeaway == Decimal("0.0000")
    assert dashboard.sold_product_quantity_pizzeria_undetermined == Decimal("1.5000")
    for department in ("bar", "kitchen", "pizzeria"):
        assert getattr(dashboard, f"sold_product_quantity_{department}") == sum(
            getattr(dashboard, f"sold_product_quantity_{department}_{mode}")
            for mode in ("dine_in", "takeaway", "undetermined")
        )
    bar_documents, _ = repository.list_documents(
        limit=100,
        offset=0,
        filters={"device_id": "pos_1", "from": NOW, "to": NOW + timedelta(minutes=10)},
    )
    assert any(
        doc.table_code == "TABLE-TEST-1" and doc.service_mode == "DINE_IN"
        for doc in bar_documents
    )
    assert any(
        doc.order_code == "ORDER-TEST-1" and doc.service_mode == "TAKEAWAY"
        for doc in bar_documents
    )
    pizzeria_documents, _ = repository.list_documents(
        limit=100,
        offset=0,
        filters={"device_id": "pos_3", "from": NOW, "to": NOW + timedelta(minutes=10)},
    )
    assert any(
        doc.table_code == "TABLE-TEST-2"
        and doc.order_code == "ORDER-TEST-1"
        and doc.service_mode == "UNDETERMINED"
        for doc in pizzeria_documents
    )
    # The management/pre-fiscal evidence carries the exact production -30%
    # label and refers to the commercial document.  It counts once despite the
    # generic DGFE modifier; the otherwise identical -20% row and the larger
    # management singleton without a strong fiscal reference are excluded.
    assert dashboard.employee_discount_total == Decimal("0.90")

    outside = repository.dashboard(
        filters={
            "from": NOW + timedelta(minutes=10),
            "to": NOW + timedelta(minutes=11),
        }
    )
    assert outside.sold_product_quantity_bar == Decimal("0.0000")
    assert outside.sold_product_quantity_kitchen == Decimal("-5.0000")
    assert outside.sold_product_quantity_pizzeria == Decimal("9.0000")
    assert outside.sold_product_quantity_kitchen_takeaway == Decimal("-5.0000")
    assert outside.sold_product_quantity_pizzeria_dine_in == Decimal("9.0000")
    assert outside.employee_discount_total == Decimal("0")
    engine.dispose()


def test_dashboard_separates_fiscal_sales_and_shift_reports_by_acquisition() -> None:
    engine, factory = _factory()
    ids = _seed_api(factory)
    with factory.begin() as session:
        def add(kind, total, minute=1, *, subtype=None, complete=True, **metadata):
            doc, version = _add_correlated_document(
                session, ids, document_type=kind, total=total, complete=complete,
                minute=minute, raw_metadata=metadata,
            )
            if subtype:
                session.get(DocumentVersion, version).subtype = subtype
            return doc, version

        add("COMMERCIAL_DOCUMENT", "2.80")
        add("COMMERCIAL_DOCUMENT", "2.80")
        add("INVOICE", "10.40")
        add("COMMERCIAL_DOCUMENT", "100.00", complete=False)
        add("COMMERCIAL_DOCUMENT", None)
        add("MANAGEMENT_DOCUMENT", "77.00", settlement_kind="ROOM_CHARGE")
        add("REPRINT", "16.00")
        add("INVOICE", "23.00", settlement_kind="ROOM_CHARGE")
        add("KITCHEN_ORDER", "150.00")
        _, report = add(
            "SHIFT_END_REPORT", "21.00", 2, subtype="RCH_REPORT_FINE_TURNO_LITERAL",
            shift_end_payment_total_evidence="RCH_PRINTED_PAYMENT_SECTION_SUM",
        )
        for method, amount in (("BANCOMAT", "16.00"), ("ADDEBITO IN CAMERA", "5.00")):
            session.add(Payment(
                document_version_id=report, method=method, amount=Decimal(amount),
                currency="EUR", status="RECORDED", evidence_level="INFERRED",
            ))
        add("SHIFT_END_REPORT", "5.00", 2, subtype="RCH_REPORT_FINE_TURNO_LITERAL")
        add("SHIFT_END_REPORT", "6.00", 2, report_kind="X", z_report_number="3")
        add("SHIFT_END_REPORT", "7.00", 2, report_kind="XZ", z_report_number="3")
        add("SHIFT_END_REPORT", None, 2)
        add("SHIFT_END_REPORT", "9.50", 2, complete=False)
        add("SHIFT_END_REPORT", "7.00", 3, report_kind="Z", z_report_number="3")
        add("SHIFT_END_REPORT", "0.00", 3, report_kind="Z", z_report_number="4")

    repo = SqlAlchemyApiRepository(factory)
    all_time = repo.dashboard()
    assert all_time.observed_receipts_total == Decimal("16.00")
    assert all_time.observed_receipts_count == 3
    assert all_time.shift_reports_total == Decimal("28.00")
    assert all_time.shift_reports_count == 3
    assert all_time.shift_reports_excluded == 5
    assert all_time.shift_room_charges_total == Decimal("5.00")
    first = NOW + timedelta(minutes=1, seconds=1)
    sales = repo.dashboard(filters={"from": first, "to": first + timedelta(minutes=1)})
    assert sales.observed_receipts_total == Decimal("16.00")
    assert sales.shift_reports_count == 0
    assert sales.shift_room_charges_total is None
    late = repo.dashboard(filters={"from": first + timedelta(minutes=2)})
    assert late.observed_receipts_count == 0
    assert late.shift_reports_total == Decimal("0.00")
    assert late.shift_reports_count == late.shift_reports_excluded == 1
    assert late.shift_room_charges_total is None
    engine.dispose()


def test_dashboard_receipts_respect_total_authority_split_and_unlinked_sales() -> None:
    engine, factory = _factory()
    ids = _seed_api(factory)
    with factory.begin() as session:
        for index, value in enumerate(("15.00", "15.00", "4.00", "2.40")):
            doc, _ = _add_correlated_document(
                session, ids, document_type="COMMERCIAL_DOCUMENT", total=value,
                minute=index, complete=True,
            )
            session.flush()
            member = session.get(DocumentCorrelationMember, (ids["correlation"], doc))
            assert member is not None
            if index in (1, 2):
                member.criteria = ["ECONOMIC_TOTAL_AUTHORITY"]
            if index == 3:
                session.delete(member)

    repo = SqlAlchemyApiRepository(factory)
    all_time = repo.dashboard()
    assert all_time.observed_receipts_total == Decimal("21.40")
    assert all_time.observed_receipts_count == 3
    copy_only = repo.dashboard(filters={"to": NOW + timedelta(minutes=1)})
    assert copy_only.observed_receipts_count == 0
    assert copy_only.observed_receipts_total == Decimal("0")
    engine.dispose()


def test_dashboard_covers_count_each_sale_once_with_rch_fallback_and_periods() -> None:
    engine, factory = _factory()
    ids = _seed_api(factory)
    rch_parser_id = uuid4()
    second_correlation, third_correlation, fourth_correlation = uuid4(), uuid4(), uuid4()
    with factory.begin() as session:
        pos_parser = session.get(ParserVersion, ids["parser"])
        assert pos_parser is not None
        pos_parser.name = "retailprintguard-escpos"
        pos_parser.version = "1.3.1"
        session.add(ParserVersion(
            id=rch_parser_id, name="retailprintguard-rch-observed", version="1.7.3",
            build_sha256="1" * 64, protocol="test",
        ))
        for correlation_id, transaction_id, fingerprint in (
            (second_correlation, uuid4(), "2" * 64),
            (third_correlation, uuid4(), "3" * 64),
            (fourth_correlation, uuid4(), "4" * 64),
        ):
            session.add(DocumentCorrelation(
                id=correlation_id, transaction_id=transaction_id,
                algorithm_version="test-1", input_fingerprint=fingerprint,
                score=95, explanation="Vendita sintetica distinta",
            ))
        session.flush()

        def add(
            kind: str, minute: int, *, covers: int | None = None,
            rch_quantity: str | None = None, correlation_id=None,
        ):
            document_id, version_id = _add_correlated_document(
                session, ids, document_type=kind, total=None, complete=True,
                minute=minute, raw_metadata={"covers": covers} if covers is not None else {},
                correlation_id=correlation_id,
            )
            version = session.get(DocumentVersion, version_id)
            assert version is not None
            if rch_quantity is not None:
                version.parser_version_id = rch_parser_id
                session.add_all((
                    DocumentLine(
                        document_version_id=version_id, sequence=1,
                        description="Coperto", quantity=Decimal(rch_quantity),
                        line_total=Decimal(rch_quantity) * Decimal("2.00"),
                    ),
                    DocumentLine(
                        document_version_id=version_id, sequence=2,
                        description="Coperto extra", quantity=Decimal("100"),
                        line_total=Decimal("100.00"),
                    ),
                ))
            return document_id, version_id

        first_id, _ = add("KITCHEN_ORDER", 1, covers=2)
        add("ORDER_CHANGE", 2, covers=2)
        add("REPRINT", 2, covers=100)
        add("MANAGEMENT_DOCUMENT", 3, rch_quantity="2")
        add("MANAGEMENT_DOCUMENT", 4, rch_quantity="3", correlation_id=second_correlation)
        add("COMMERCIAL_DOCUMENT", 5, rch_quantity="3", correlation_id=second_correlation)
        add("KITCHEN_ORDER", 5, covers=0, correlation_id=second_correlation)
        add("KITCHEN_ORDER", 6, covers=2, correlation_id=third_correlation)
        add("KITCHEN_ORDER", 7, covers=3, correlation_id=third_correlation)
        unlinked_id, _ = add("KITCHEN_ORDER", 8, covers=4)
        unlinked_rch_id, _ = add("MANAGEMENT_DOCUMENT", 9, rch_quantity="1")
        oversized_id, _ = add("KITCHEN_ORDER", 9, covers=1001)
        zero_id, _ = add("KITCHEN_ORDER", 9, covers=0)
        add("KITCHEN_ORDER", 10, covers=2, correlation_id=fourth_correlation)
        add("MANAGEMENT_DOCUMENT", 11, rch_quantity="3", correlation_id=fourth_correlation)
        session.flush()
        for document_id in (unlinked_id, unlinked_rch_id, oversized_id, zero_id):
            member = session.get(DocumentCorrelationMember, (ids["correlation"], document_id))
            assert member is not None
            session.delete(member)
        session.add(DocumentVersion(
            document_id=first_id, parser_version_id=ids["parser"],
            raw_payload_id=ids["raw"], version_sequence=0,
            document_type="KITCHEN_ORDER", subtype="KITCHEN_ORDER",
            status="COMPLETE", normalized_text="Vecchia interpretazione sintetica",
            parse_confidence=85, evidence_level="CONFIRMED",
            source_manifest_sha256="a" * 64, source_payload_sha256="9" * 64,
            source_path="/spool/old-synthetic.raw", complete=True,
            raw_metadata={"covers": 900},
            chain_scope=f"document:old:{first_id}", chain_sequence=1,
            previous_record_hash="0" * 64, record_hash="8" * 64,
        ))

    repository = SqlAlchemyApiRepository(factory)
    full = repository.dashboard()
    assert (
        full.observed_covers,
        full.covers_counted_episodes,
        full.covers_ambiguous_episodes,
        full.covers_source_disagreements,
        full.covers_unlinked_documents,
        full.covers_unlinked_observations,
    ) == (7, 3, 1, 1, 2, 5)
    first = repository.dashboard(filters={
        "from": NOW + timedelta(minutes=1), "to": NOW + timedelta(minutes=2),
    })
    assert (first.observed_covers, first.covers_counted_episodes) == (2, 1)
    second = repository.dashboard(filters={
        "from": NOW + timedelta(minutes=4), "to": NOW + timedelta(minutes=5),
    })
    assert (second.observed_covers, second.covers_counted_episodes) == (3, 1)
    outside = repository.dashboard(filters={
        "from": NOW + timedelta(minutes=8), "to": NOW + timedelta(minutes=9),
    })
    assert outside.observed_covers == 0
    assert (outside.covers_unlinked_documents, outside.covers_unlinked_observations) == (1, 4)
    engine.dispose()


def test_dashboard_traffic_trend_counts_takeaway_orders_once_per_episode_and_department() -> None:
    engine, factory = _factory()
    ids = _seed_api(factory)
    kitchen_device, pizzeria_device = uuid4(), uuid4()
    cancellation_correlation, dine_in_correlation = uuid4(), uuid4()
    with factory.begin() as session:
        parser = session.get(ParserVersion, ids["parser"])
        assert parser is not None
        parser.name = "retailprintguard-escpos"
        for device_id, department, index in (
            (kitchen_device, "Cucina", 2),
            (pizzeria_device, "Pizzeria", 3),
        ):
            session.add(Device(
                id=device_id, external_id=f"pos_{index}", name=f"POS {department}",
                device_type="pos", parser_kind="escpos",
                mac_address=f"02:00:00:00:01:0{index}",
                department=department, role=f"comande_{department.lower()}",
                listen_ip="192.0.2.10", listen_port=9100 + index,
                target_ip="192.0.2.20", target_port=9100 + index,
            ))
        for correlation_id, fingerprint in (
            (cancellation_correlation, "2" * 64),
            (dine_in_correlation, "3" * 64),
        ):
            session.add(DocumentCorrelation(
                id=correlation_id, transaction_id=uuid4(),
                algorithm_version="test-1", input_fingerprint=fingerprint,
                score=95, explanation="Vendita sintetica distinta",
            ))
        session.flush()

        def add_sale(
            *, minute: int, department_device, correlation_id,
            mode: str, quantity: str, covers: int | None = None,
            kind: str = "KITCHEN_ORDER",
        ) -> None:
            document_id, version_id = _add_correlated_document(
                session, ids, document_type=kind, total=None, complete=True,
                minute=minute, raw_metadata={"covers": covers} if covers is not None else {},
                line_total="5.00", correlation_id=correlation_id,
            )
            session.flush()
            document = session.get(Document, document_id)
            version = session.get(DocumentVersion, version_id)
            line = session.scalar(select(DocumentLine).where(
                DocumentLine.document_version_id == version_id,
            ))
            assert document is not None and version is not None and line is not None
            document.device_id = department_device
            document.order_code = version.order_code = "ORDER-TEST" if mode == "TAKEAWAY" else None
            document.table_code = version.table_code = "TABLE-TEST" if mode == "DINE_IN" else None
            line.quantity = Decimal(quantity)

        add_sale(
            minute=1, department_device=ids["device"],
            correlation_id=ids["correlation"], mode="TAKEAWAY", quantity="1", covers=2,
        )
        add_sale(
            minute=2, department_device=kitchen_device,
            correlation_id=ids["correlation"], mode="TAKEAWAY", quantity="2",
        )
        add_sale(
            minute=3, department_device=ids["device"],
            correlation_id=ids["correlation"], mode="TAKEAWAY", quantity="1",
            kind="ORDER_CHANGE",
        )
        add_sale(
            minute=65, department_device=ids["device"],
            correlation_id=cancellation_correlation, mode="TAKEAWAY", quantity="1",
        )
        add_sale(
            minute=66, department_device=ids["device"],
            correlation_id=cancellation_correlation, mode="TAKEAWAY", quantity="-1",
            kind="ORDER_CHANGE",
        )
        add_sale(
            minute=125, department_device=pizzeria_device,
            correlation_id=dine_in_correlation, mode="DINE_IN", quantity="1", covers=3,
        )

    repository = SqlAlchemyApiRepository(factory)
    filters = {"from": NOW, "to": NOW + timedelta(hours=3)}
    trend = repository.dashboard_traffic_trend(filters=filters, timezone="Europe/Rome")
    assert trend.granularity == "hour"
    assert trend.covers_total == repository.dashboard(filters=filters).observed_covers == 5
    assert trend.takeaways_total.model_dump() == {"bar": 1, "kitchen": 1, "pizzeria": 0}
    assert sum(bucket.covers for bucket in trend.buckets) == 5
    assert [bucket.covers for bucket in trend.buckets] == [2, 0, 3]
    assert sum(bucket.takeaways.bar for bucket in trend.buckets) == 1
    assert sum(bucket.takeaways.kitchen for bucket in trend.buckets) == 1
    engine.dispose()


def test_dashboard_traffic_buckets_distinguish_repeated_local_dst_hour() -> None:
    zone = ZoneInfo("Europe/Rome")
    first = datetime(2026, 10, 25, 0, 30, tzinfo=UTC)
    second = datetime(2026, 10, 25, 1, 30, tzinfo=UTC)
    granularity, buckets, zero_filled = _dashboard_traffic_buckets(
        filters={"from": datetime(2026, 10, 25, 0, tzinfo=UTC),
                 "to": datetime(2026, 10, 25, 3, tzinfo=UTC)},
        timezone=zone,
        cover_points=[(first, 2), (second, 3)],
        takeaway_points=[(second, "BAR")],
    )
    assert granularity == "hour" and zero_filled
    assert [bucket.start.hour for bucket in buckets] == [2, 2, 3]
    assert [bucket.start.utcoffset() for bucket in buckets[:2]] == [
        timedelta(hours=2), timedelta(hours=1),
    ]
    assert [bucket.covers for bucket in buckets] == [2, 3, 0]
    assert [bucket.takeaways.bar for bucket in buckets] == [0, 1, 0]


def test_dashboard_traffic_buckets_all_history_fills_days_without_losing_totals() -> None:
    first = datetime(2026, 11, 20, 9, tzinfo=UTC)
    last = datetime(2026, 11, 23, 10, tzinfo=UTC)
    granularity, buckets, zero_filled = _dashboard_traffic_buckets(
        filters={},
        timezone=ZoneInfo("Europe/Rome"),
        cover_points=[(first, 2), (last, 3)],
        takeaway_points=[(first, "BAR"), (last, "PIZZERIA")],
    )
    assert granularity == "day" and zero_filled
    assert [bucket.start.date().isoformat() for bucket in buckets] == [
        "2026-11-20", "2026-11-21", "2026-11-22", "2026-11-23",
    ]
    assert [bucket.covers for bucket in buckets] == [2, 0, 0, 3]
    assert sum(bucket.covers for bucket in buckets) == 5
    assert sum(bucket.takeaways.bar for bucket in buckets) == 1
    assert sum(bucket.takeaways.pizzeria for bucket in buckets) == 1


def test_transaction_reduction_drilldown_requires_closure_and_operational_economic_alert() -> None:
    engine, factory = _factory()
    ids = _seed_api(factory)
    repository = SqlAlchemyApiRepository(factory)

    open_transaction = repository.get_transaction(ids["transaction"])
    assert open_transaction is not None
    assert open_transaction.fiscal_total is None
    assert open_transaction.difference is None
    assert open_transaction.diff["settlement_basis"] == "NONE"
    filtered, count = repository.list_transactions(
        limit=10,
        offset=0,
        filters={
            "operational_economic_only": True,
            "reduction_only": True,
            "minimum_difference": Decimal("0.01"),
        },
    )
    assert count == 0 and filtered == []

    with factory.begin() as session:
        _, fiscal_version_id = _add_correlated_document(
            session,
            ids,
            document_type="COMMERCIAL_DOCUMENT",
            total="50.00",
            complete=True,
            line_total="50.00",
        )
    filtered, count = repository.list_transactions(
        limit=10,
        offset=0,
        filters={
            "operational_economic_only": True,
            "reduction_only": True,
            "minimum_difference": Decimal("0.01"),
        },
    )
    assert count == 1
    assert filtered[0].id == ids["transaction"]
    assert filtered[0].difference == Decimal("50.0000")

    with factory.begin() as session:
        fiscal_version = session.get(DocumentVersion, fiscal_version_id)
        assert fiscal_version is not None
        fiscal_version.gross_total = Decimal("120.00")
    filtered, count = repository.list_transactions(
        limit=10,
        offset=0,
        filters={
            "operational_economic_only": True,
            "reduction_only": True,
            "minimum_difference": Decimal("0.01"),
        },
    )
    assert count == 0 and filtered == []

    with factory.begin() as session:
        alert = session.get(FraudAlert, ids["alert"])
        assert alert is not None
        alert.status = "FALSE_POSITIVE"
    filtered, count = repository.list_transactions(
        limit=10,
        offset=0,
        filters={"operational_economic_only": True, "reduction_only": True},
    )
    assert count == 0 and filtered == []
    engine.dispose()


def test_transaction_uses_correlated_management_pre_fiscal_baseline() -> None:
    engine, factory = _factory()
    ids = _seed_api(factory)
    with factory.begin() as session:
        correlation = session.get(DocumentCorrelation, ids["correlation"])
        management = session.get(Document, ids["document"])
        management_version = session.scalar(
            select(DocumentVersion).where(
                DocumentVersion.document_id == ids["document"]
            )
        )
        assert management_version is not None
        management_line = session.scalar(
            select(DocumentLine).where(
                DocumentLine.document_version_id == management_version.id
            )
        )
        assert correlation is not None
        assert management is not None
        assert management_line is not None
        correlation.algorithm_version = "rpg-correlation-1.4.0"
        correlation.status = "AUTOMATIC"
        correlation.score = 100
        correlation.matched_criteria = [
            "table_sale_sequence",
            "line_identity_overlap",
            "time_proximity",
        ]
        management.document_type = DocumentType.MANAGEMENT_DOCUMENT.value
        management.subtype = "GESTIONALE_PRE_FISCALE"
        management.external_document_code = "MGT-LAB-0014"
        management.commercial_reference_code = None
        management_version.gross_total = Decimal("3.00")
        management_version.complete = True
        management_version.status = "COMPLETE"
        management_version.raw_metadata = {}
        management_line.description = "Prodotto laboratorio"
        management_line.unit_price = Decimal("3.00")
        management_line.line_total = Decimal("3.00")

        fiscal_id, _fiscal_version_id = _add_correlated_document(
            session,
            ids,
            document_type="COMMERCIAL_DOCUMENT",
            total="0.10",
            complete=True,
            minute=1,
            line_total="0.10",
        )
        session.flush()
        fiscal = session.get(Document, fiscal_id)
        assert fiscal is not None
        fiscal.external_document_code = None
        fiscal.external_document_code_suffix = "0042"
        fiscal_version = session.scalar(
            select(DocumentVersion).where(DocumentVersion.document_id == fiscal_id)
        )
        assert fiscal_version is not None
        fiscal_version.external_document_code = None
        fiscal_version.external_document_code_suffix = "0042"
        fiscal_line = session.scalar(
            select(DocumentLine).where(
                DocumentLine.document_version_id == fiscal_version.id
            )
        )
        assert fiscal_line is not None
        fiscal_line.description = "Prodotto laboratorio"

        copy_id, copy_version_id = _add_correlated_document(
            session,
            ids,
            document_type="MANAGEMENT_DOCUMENT",
            total="0.10",
            complete=True,
            minute=2,
            line_total="0.10",
        )
        management_copy = session.get(Document, copy_id)
        management_copy_version = session.get(DocumentVersion, copy_version_id)
        assert management_copy is not None and management_copy_version is not None
        management_copy.commercial_reference_code = "FSC-LAB-0042"
        management_copy_version.commercial_reference_code = "FSC-LAB-0042"

    repository = SqlAlchemyApiRepository(factory)
    transaction = repository.get_transaction(ids["transaction"])
    assert transaction is not None
    assert transaction.pre_bill_total == Decimal("3.00")
    assert transaction.fiscal_total == Decimal("0.10")
    assert transaction.difference == Decimal("2.90")
    assert transaction.diff["baseline_basis"] == "CORRELATED_MANAGEMENT_PRE_FISCAL"
    assert transaction.diff["baseline_document_id"] == str(ids["document"])
    assert transaction.diff["baseline_document_type"] == "MANAGEMENT_DOCUMENT"
    assert transaction.diff["lines"]["removed"] == []
    assert len(transaction.diff["lines"]["price_changed"]) == 1

    dashboard_rows, count = repository.list_transactions(
        limit=10,
        offset=0,
        filters={
            "operational_economic_only": True,
            "reduction_only": True,
            "minimum_difference": Decimal("0.01"),
        },
    )
    assert count == 1
    assert dashboard_rows[0].pre_bill_total == Decimal("3.00")
    assert dashboard_rows[0].fiscal_total == Decimal("0.10")
    assert dashboard_rows[0].difference == Decimal("2.90")
    engine.dispose()


def test_transaction_does_not_infer_management_baseline_without_line_evidence() -> None:
    engine, factory = _factory()
    ids = _seed_api(factory)
    with factory.begin() as session:
        correlation = session.get(DocumentCorrelation, ids["correlation"])
        management = session.get(Document, ids["document"])
        management_version = session.scalar(
            select(DocumentVersion).where(
                DocumentVersion.document_id == ids["document"]
            )
        )
        assert correlation is not None
        assert management is not None and management_version is not None
        correlation.algorithm_version = "rpg-correlation-1.4.0"
        correlation.status = "AUTOMATIC"
        correlation.matched_criteria = ["table_sale_sequence", "time_proximity"]
        management.document_type = DocumentType.MANAGEMENT_DOCUMENT.value
        management_version.gross_total = Decimal("3.00")
        management_version.complete = True
        management_version.raw_metadata = {}
        _add_correlated_document(
            session,
            ids,
            document_type="COMMERCIAL_DOCUMENT",
            total="0.10",
            complete=True,
            minute=1,
            line_total="0.10",
        )

    transaction = SqlAlchemyApiRepository(factory).get_transaction(ids["transaction"])
    assert transaction is not None
    assert transaction.pre_bill_total is None
    assert transaction.fiscal_total == Decimal("0.10")
    assert transaction.difference is None
    assert transaction.diff["baseline_basis"] is None
    engine.dispose()


def test_transaction_prefers_room_close_over_incomplete_fiscal_and_uses_room_lines() -> None:
    engine, factory = _factory()
    ids = _seed_api(factory)
    with factory.begin() as session:
        _add_correlated_document(
            session,
            ids,
            document_type="COMMERCIAL_DOCUMENT",
            total="25.00",
            complete=False,
            minute=1,
            line_total="25.00",
        )
        _add_correlated_document(
            session,
            ids,
            document_type="MANAGEMENT_DOCUMENT",
            total="50.00",
            complete=True,
            minute=2,
            raw_metadata={"settlement_kind": "ROOM_CHARGE", "economic_close": True},
            line_total="50.00",
        )

    transaction = SqlAlchemyApiRepository(factory).get_transaction(ids["transaction"])
    assert transaction is not None
    assert transaction.fiscal_total == Decimal("50.0000")
    assert transaction.difference == Decimal("50.0000")
    assert transaction.diff["fiscal_total"] is None
    assert transaction.diff["settlement_basis"] == "ECONOMIC_MANAGEMENT_CLOSE"
    assert transaction.diff["lines"]["removed"] == []
    assert len(transaction.diff["lines"]["price_changed"]) == 1
    engine.dispose()


def test_transaction_order_is_selected_from_member_event_not_reused_global_code() -> None:
    engine, factory = _factory()
    ids = _seed_api(factory)
    linked_order_id, newer_order_id = uuid4(), uuid4()
    with factory.begin() as session:
        session.add_all(
            [
                Order(
                    id=linked_order_id,
                    source_device_id=ids["device"],
                    business_date=NOW.date(),
                    order_code="ORD-80",
                    status="OPEN",
                    opened_at=NOW,
                ),
                Order(
                    id=newer_order_id,
                    source_device_id=ids["device"],
                    business_date=(NOW + timedelta(days=1)).date(),
                    order_code="ORD-80",
                    status="OPEN",
                    opened_at=NOW + timedelta(days=1),
                ),
            ]
        )
        session.flush()
        session.add(
            OrderEvent(
                order_id=linked_order_id,
                source_document_id=ids["document"],
                sequence=1,
                event_type="PRE_BILL_PRINTED",
                occurred_at=NOW,
                details={},
                previous_record_hash="0" * 64,
                record_hash="3" * 64,
            )
        )

    transaction = SqlAlchemyApiRepository(factory).get_transaction(ids["transaction"])
    assert transaction is not None and transaction.order_id == linked_order_id
    engine.dispose()


def test_partial_version_semantics_do_not_mix_with_legacy_projection() -> None:
    engine, factory = _factory()
    ids = _seed_api(factory)
    with factory.begin() as session:
        version = session.scalar(
            select(DocumentVersion).where(
                DocumentVersion.document_id == ids["document"]
            )
        )
        assert version is not None
        # A row with any immutable semantic value is not a pre-migration row.
        # Its remaining NULL values must stay NULL instead of being filled from
        # the mutable Document projection.
        version.external_document_code = "VERSION-ONLY"

    repository = SqlAlchemyApiRepository(factory)
    documents, document_count = repository.list_documents(
        limit=20,
        offset=0,
        filters={"type": "PRE_BILL"},
    )
    assert document_count == 0
    assert documents == []
    leaked, leaked_count = repository.search(
        query="PB-0001",
        limit=20,
        offset=0,
    )
    assert leaked_count == 0
    assert leaked == []
    assert repository.dashboard().pre_bills == 0
    engine.dispose()


def test_document_views_honor_active_parser_and_exclude_technical_responses() -> None:
    engine, factory = _factory()
    ids = _seed_api(factory)
    newer_parser_id = uuid4()
    response_document_id = uuid4()
    with factory.begin() as session:
        document = session.get(Document, ids["document"])
        assert document is not None
        active_version = session.scalar(
            select(DocumentVersion).where(
                DocumentVersion.document_id == ids["document"],
                DocumentVersion.version_sequence == 1,
            )
        )
        assert active_version is not None
        active_version.document_type = "PRE_BILL"
        active_version.subtype = "PRECONTO"
        active_version.external_document_code = "PB-0001"
        active_version.external_document_code_suffix = "0001"
        active_version.commercial_reference_code = "COMM-0007"
        active_version.order_code = None
        active_version.table_code = "LAB-25"
        active_version.application_timestamp = NOW
        active_version.rch_footer_timestamp = NOW - timedelta(minutes=2)
        active_version.rch_serial_number = "99LAB123456"
        active_version.raw_metadata = {
            "document_timestamp_precision": "MINUTE",
            "document_timestamp_evidence": "ESC_POS_PRINTED_OPERATOR_LINE",
            "application_timestamp_precision": "MINUTE",
            "application_timestamp_evidence": "RCH_APPLICATION_PRINTED_TEXT",
            "rch_footer_timestamp_precision": "MINUTE",
            "rch_footer_timestamp_evidence": "RCH_FOOTER_PRINTED_TEXT",
            "rch_serial_number_evidence": "RCH_PRINTED_RT_PREFIX",
        }
        document.document_type = "KITCHEN_ORDER"
        document.subtype = "SHADOW_NEW"
        document.commercial_reference_code = "SHADOW-REF"
        document.order_code = "SHADOW-NEW"
        newer_parser = ParserVersion(
            id=newer_parser_id,
            name="synthetic",
            version="2",
            build_sha256="7" * 64,
            protocol="test",
        )
        session.add(newer_parser)
        session.add(
            ActiveParserVersion(
                parser_name="synthetic",
                parser_version_id=ids["parser"],
                activation_reason="keep validated version active",
            )
        )
        session.flush()
        session.add(
            DocumentVersion(
                document_id=ids["document"],
                parser_version_id=newer_parser_id,
                raw_payload_id=ids["raw"],
                version_sequence=2,
                document_type="KITCHEN_ORDER",
                subtype="SHADOW_NEW",
                order_code="SHADOW-NEW",
                gross_total=Decimal("9.00"),
                status="COMPLETE",
                normalized_text="SHADOW PARSER OUTPUT",
                parse_confidence=90,
                evidence_level="INFERRED",
                source_manifest_sha256="a" * 64,
                source_payload_sha256="7" * 64,
                source_path="/spool/job-one/client.raw",
                complete=True,
                chain_scope=f"document:{ids['job']}:shadow",
                chain_sequence=1,
                previous_record_hash="0" * 64,
                record_hash="7" * 64,
            )
        )
        session.add(
            Document(
                id=response_document_id,
                device_id=ids["device"],
                session_id=ids["session"],
                job_id=ids["job"],
                source_document_key="response-one",
                document_type="DEVICE_RESPONSE",
                subtype="ACK",
                captured_at=NOW + timedelta(seconds=1),
            )
        )
        session.flush()
        session.add(
            DocumentVersion(
                document_id=response_document_id,
                parser_version_id=ids["parser"],
                raw_payload_id=ids["raw"],
                version_sequence=1,
                document_type="DEVICE_RESPONSE",
                subtype="ACK",
                status="COMPLETE",
                normalized_text="ACK",
                parse_confidence=100,
                evidence_level="CONFIRMED",
                source_manifest_sha256="a" * 64,
                source_payload_sha256="8" * 64,
                source_path="/spool/job-one/device.raw",
                complete=True,
                chain_scope=f"document:{ids['job']}:response",
                chain_sequence=1,
                previous_record_hash="0" * 64,
                record_hash="8" * 64,
            )
        )

    repository = SqlAlchemyApiRepository(factory)
    selected = repository.get_document(ids["document"])
    assert selected is not None
    assert (selected.type, selected.subtype, selected.order_code) == (
        "PRE_BILL",
        "PRECONTO",
        None,
    )
    assert selected.normalized_text == "PRECONTO ORD-80 TOTALE 100,00"
    assert selected.receipt_text == "PRECONTO ORD-80 TOTALE 100,00"
    assert selected.external_document_code == "PB-0001"
    assert selected.external_document_code_suffix == "0001"
    assert selected.external_code == "PB-0001"
    assert selected.commercial_reference_code == "COMM-0007"
    assert selected.application_timestamp == NOW
    assert selected.application_timestamp_precision == "MINUTE"
    assert selected.application_timestamp_evidence == "RCH_APPLICATION_PRINTED_TEXT"
    assert selected.rch_footer_timestamp == NOW - timedelta(minutes=2)
    assert selected.rch_footer_timestamp_precision == "MINUTE"
    assert selected.rch_footer_timestamp_evidence == "RCH_FOOTER_PRINTED_TEXT"
    assert selected.rch_serial_number == "99LAB123456"
    assert selected.rch_serial_number_evidence == "RCH_PRINTED_RT_PREFIX"
    assert selected.rch_clock_offset_seconds == -120
    assert selected.document_timestamp_precision == "MINUTE"
    assert selected.document_timestamp_evidence == "ESC_POS_PRINTED_OPERATOR_LINE"
    assert selected.progressive_observation_status == "FULL_CODE_OBSERVED_IN_CAPTURE"
    by_reference, reference_total = repository.list_documents(
        limit=20,
        offset=0,
        filters={"commercial_reference_code": "COMM-0007"},
    )
    assert reference_total == 1
    assert [item.id for item in by_reference] == [ids["document"]]
    search_hits, search_total = repository.search(
        query="COMM-0007",
        limit=20,
        offset=0,
    )
    assert search_total == 1
    assert [item.entity_id for item in search_hits] == [ids["document"]]
    leaked, leaked_total = repository.list_documents(
        limit=20,
        offset=0,
        filters={"order_code": "SHADOW-NEW"},
    )
    assert leaked_total == 0
    assert leaked == []
    search_leak, search_leak_total = repository.search(
        query="SHADOW-NEW",
        limit=20,
        offset=0,
    )
    assert search_leak_total == 0
    assert search_leak == []
    transaction_leak, transaction_leak_total = repository.list_transactions(
        limit=20,
        offset=0,
        filters={"order_code": "SHADOW-NEW"},
    )
    assert transaction_leak_total == 0
    assert transaction_leak == []

    primary, primary_total = repository.list_documents(
        limit=20,
        offset=0,
        filters={"exclude_type": "DEVICE_RESPONSE"},
    )
    assert primary_total == 1
    assert [item.id for item in primary] == [ids["document"]]
    technical, technical_total = repository.list_documents(
        limit=20,
        offset=0,
        filters={"type": "DEVICE_RESPONSE"},
    )
    assert technical_total == 1
    assert [item.id for item in technical] == [response_document_id]
    dashboard = repository.dashboard()
    assert (dashboard.documents, dashboard.orders, dashboard.pre_bills) == (1, 0, 1)

    with factory.begin() as session:
        job = session.get(PrintJob, ids["job"])
        assert job is not None
        job.import_status = "PARSE_FAILED"
    assert repository.diagnostics().parser_errors == 1
    engine.dispose()


def test_document_view_uses_configured_rch_serial_only_as_parser_fallback() -> None:
    engine, factory = _factory()
    ids = _seed_api(factory)
    with factory.begin() as session:
        device = session.get(Device, ids["device"])
        assert device is not None
        device.device_type = "rch"
        device.non_sensitive_config = {
            "fiscal_serial_number": " 99cfg123456 ",
        }

    repository = SqlAlchemyApiRepository(factory)
    configured = repository.get_document(ids["document"])
    assert configured is not None
    assert configured.rch_serial_number == "99CFG123456"
    assert configured.rch_serial_number_evidence == "DEVICE_METADATA_CONFIGURED"
    listed, total = repository.list_documents(limit=20, offset=0, filters={})
    assert total == 1
    assert listed[0].rch_serial_number == "99CFG123456"
    assert listed[0].rch_serial_number_evidence == "DEVICE_METADATA_CONFIGURED"

    with factory.begin() as session:
        version = session.scalar(
            select(DocumentVersion).where(
                DocumentVersion.document_id == ids["document"]
            )
        )
        assert version is not None
        version.document_type = "PRE_BILL"
        version.subtype = "PRECONTO"
        version.rch_serial_number = "99OBS123456"
        version.raw_metadata = {
            "rch_serial_number_evidence": "RCH_PRINTED_RT_PREFIX",
        }

    observed = repository.get_document(ids["document"])
    assert observed is not None
    assert observed.rch_serial_number == "99OBS123456"
    assert observed.rch_serial_number_evidence == "RCH_PRINTED_RT_PREFIX"
    engine.dispose()


def test_document_view_uses_versioned_configured_header_only_without_observed_header() -> None:
    engine, factory = _factory()
    ids = _seed_api(factory)
    with factory.begin() as session:
        device = session.get(Device, ids["device"])
        assert device is not None
        device.device_type = "rch"
        device.non_sensitive_config = {
            "receipt_header": {
                "schema_version": 1,
                "merchant_name": "SYNTHETIC HOTEL",
                "legal_name": "EXAMPLE LABS S.R.L.",
                "address_lines": ["VIA ESEMPIO 4", "00100 CITTA LAB"],
                "phone": "+39 000 0000000",
                "tax_code": "SYNTHCF01",
                "vat_number": "SYNTHVAT01",
            }
        }

    repository = SqlAlchemyApiRepository(factory)
    configured = repository.get_document(ids["document"])
    assert configured is not None
    assert configured.receipt_header is not None
    assert configured.receipt_header.merchant_name == "SYNTHETIC HOTEL"
    assert configured.receipt_header.address_lines == [
        "VIA ESEMPIO 4",
        "00100 CITTA LAB",
    ]
    assert configured.receipt_header.evidence == "DEVICE_METADATA_CONFIGURED"

    with factory.begin() as session:
        version = session.scalar(
            select(DocumentVersion).where(
                DocumentVersion.document_id == ids["document"]
            )
        )
        assert version is not None
        version.document_type = "PRE_BILL"
        version.subtype = "PRECONTO"
        version.receipt_header = {
            "schema_version": 1,
            "merchant_name": "OBSERVED SYNTHETIC HOTEL",
            "legal_name": None,
            "address_lines": [],
            "phone": None,
            "tax_code": None,
            "vat_number": "OBSERVED01",
            "evidence": "RCH_PRINTED_HEADER",
        }

    observed = repository.get_document(ids["document"])
    assert observed is not None
    assert observed.receipt_header is not None
    assert observed.receipt_header.merchant_name == "OBSERVED SYNTHETIC HOTEL"
    assert observed.receipt_header.vat_number == "OBSERVED01"
    assert observed.receipt_header.evidence == "RCH_PRINTED_HEADER"
    engine.dispose()


@pytest.mark.parametrize(
    ("device_type", "configured_header"),
    [
        ("pos", {"merchant_name": "SYNTHETIC HOTEL"}),
        ("rch", "SYNTHETIC HOTEL"),
        ("rch", {"schema_version": 2, "merchant_name": "SYNTHETIC HOTEL"}),
        ("rch", {"merchant_name": "SYNTHETIC HOTEL", "unexpected": "value"}),
        ("rch", {"merchant_name": " "}),
        ("rch", {"address_lines": ["X" * 192]}),
        ("rch", {"address_lines": ["A"] * 9}),
    ],
)
def test_document_view_ignores_invalid_or_non_rch_configured_header(
    device_type: str,
    configured_header: object,
) -> None:
    engine, factory = _factory()
    ids = _seed_api(factory)
    with factory.begin() as session:
        device = session.get(Device, ids["device"])
        assert device is not None
        device.device_type = device_type
        device.non_sensitive_config = {"receipt_header": configured_header}

    selected = SqlAlchemyApiRepository(factory).get_document(ids["document"])
    assert selected is not None
    assert selected.receipt_header is None
    engine.dispose()


@pytest.mark.parametrize(
    ("device_type", "configured_value"),
    [
        ("rch", None),
        ("rch", 99123456),
        ("rch", "12345678"),
        ("rch", "ABCDEFGH"),
        ("rch", "99BAD-123"),
        ("rch", "99\u00c0123456"),
        ("rch", "99" + "A" * 31),
        ("pos", "99POS123456"),
    ],
)
def test_document_view_ignores_invalid_or_non_rch_configured_serial(
    device_type: str,
    configured_value: object,
) -> None:
    engine, factory = _factory()
    ids = _seed_api(factory)
    with factory.begin() as session:
        device = session.get(Device, ids["device"])
        assert device is not None
        device.device_type = device_type
        device.non_sensitive_config = {
            "fiscal_serial_number": configured_value,
        }

    selected = SqlAlchemyApiRepository(factory).get_document(ids["document"])
    assert selected is not None
    assert selected.rch_serial_number is None
    assert selected.rch_serial_number_evidence is None
    engine.dispose()


def _envelope(*, source_key: str, manifest_sha256: str) -> NormalizedEnvelope:
    payload = b"synthetic raw"
    artifact = ArtifactSnapshot(
        role=ArtifactRole.REQUEST_RAW,
        original_path=Path("/spool/test/client.raw"),
        sha256=_sha(payload),
        size=len(payload),
        content=payload,
    )
    chunk = StreamChunk(
        sequence=1,
        direction=StreamDirection.CLIENT_TO_DEVICE,
        received_at=NOW,
        received_unix_ns=int(NOW.timestamp() * 1_000_000_000),
        forwarded_unix_ns=int((NOW + timedelta(milliseconds=1)).timestamp() * 1_000_000_000),
        local_write_drain_unix_ns=None,
        monotonic_ns=1,
        job_offset=0,
        session_offset=0,
        byte_count=len(payload),
        sha256=_sha(payload),
        local_write_drain_completed=True,
        forward_status="FORWARDED",
        error=None,
        observed_sequence=0,
        direction_sequence=0,
    )
    document = NormalizedDocument(
        external_id="candidate-1",
        document_type=DocumentType.COMMERCIAL_DOCUMENT,
        subtype="COMMERCIALE",
        complete=True,
        evidence="CONFIRMED",
        capture_time=NOW,
        timezone="Europe/Rome",
        source_start_offset=0,
        source_end_offset=len(payload),
        source_frame_ids=(1,),
        semantic={
            "external_document_code": "0400-0001",
            "order_code": "ORD-80",
            "gross_total": "50.00",
            "normalized_text": "DOCUMENTO COMMERCIALE 50,00",
            "lines": [
                {
                    "sequence": 1,
                    "description": "Espresso",
                    "quantity": "1",
                    "unit_price": "50.00",
                    "line_total": "50.00",
                }
            ],
            "payments": [{"method": "CONTANTI", "amount": "50.00"}],
        },
    )
    return NormalizedEnvelope(
        source_key=source_key,
        source_kind=SourceKind.COMMERCIAL_RCH_PARSED_V1,
        source_instance_id="rch-primary",
        device_id="rch_1",
        source_job_id="job-1",
        source_session_id="session-1",
        connection_id="connection-1",
        opened_at=NOW,
        closed_at=NOW + timedelta(seconds=1),
        source_endpoint=Endpoint("192.0.2.30", 50000),
        proxy_endpoint=Endpoint("192.0.2.10", 23),
        device_endpoint=Endpoint("192.0.2.20", 23),
        status="COMPLETE",
        complete=True,
        boundary_source="protocol",
        boundary_confidence=1.0,
        delivery_evidence="LOCAL_DRAIN",
        manifest_sha256=manifest_sha256,
        parser_version="1.0.0",
        artifacts=(artifact,),
        chunks=(chunk,),
        documents=(document,),
        metadata={},
    )


def test_sqlalchemy_ingestion_is_atomic_idempotent_and_keeps_decimal_raw_timeline() -> None:
    engine, factory = _factory()
    with factory.begin() as session:
        session.add(
            Device(
                external_id="rch_1",
                name="RCH",
                device_type="rch",
                parser_kind="rch_observed",
                listen_ip="192.0.2.10",
                listen_port=23,
                target_ip="192.0.2.20",
                target_port=23,
            )
        )
    repository = SqlAlchemyIngestionRepository(factory)
    envelope = _envelope(source_key="rch:test:job-1", manifest_sha256="a" * 64)
    first = repository.store_import(envelope)
    second = repository.store_import(envelope)
    assert first.disposition is ImportDisposition.IMPORTED
    assert second.disposition is ImportDisposition.DUPLICATE

    with factory() as session:
        assert session.scalar(select(func.count()).select_from(PrintJob)) == 1
        assert session.scalar(select(func.count()).select_from(RawPayload)) == 1
        assert session.scalar(select(func.count()).select_from(StoredChunk)) == 1
        assert session.scalar(select(func.count()).select_from(ImportBatch)) == 2
        assert session.scalar(select(func.count()).select_from(ImportItem)) == 1
        batch_statuses = session.scalars(
            select(ImportBatch.report).order_by(ImportBatch.started_at, ImportBatch.id)
        ).all()
        assert {report["status"] for report in batch_statuses} == {"IMPORTED", "DUPLICATE"}
        device_status = session.scalar(
            select(DeviceStatus).order_by(DeviceStatus.observed_at.desc())
        )
        assert device_status is not None and device_status.status == "ONLINE"
        assert device_status.spool_bytes == len(b"synthetic raw")
        assert device_status.metrics["chunks"] == 1
        version = session.scalar(select(DocumentVersion))
        assert version is not None and version.gross_total == Decimal("50.0000")
        assert session.scalar(select(func.count()).select_from(DocumentLine)) == 1
        chunk = session.scalar(select(StoredChunk))
        assert chunk is not None and chunk.forwarded is True
        assert chunk.observed_sequence == 0 and chunk.direction_sequence == 0
        assert chunk.payload == b"synthetic raw" and chunk.raw_payload_id is not None
        assert chunk.previous_record_hash == "0" * 64

    conflicting = _envelope(source_key="rch:test:job-1", manifest_sha256="b" * 64)
    with pytest.raises(ValueError, match="different manifest"):
        repository.store_import(conflicting)
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(PrintJob)) == 1
    engine.dispose()


def test_device_status_refresh_reports_spool_bytes_partial_and_pending_jobs(
    tmp_path: Path,
) -> None:
    engine, factory = _factory()
    with factory.begin() as session:
        session.add(
            Device(
                external_id="rch_1",
                name="RCH",
                device_type="rch",
                parser_kind="rch_observed",
                listen_ip="192.0.2.10",
                listen_port=23,
                target_ip="192.0.2.20",
                target_port=23,
            )
        )
    spool = tmp_path / "spool"
    imported = spool / "rch_1" / "2042-08-12" / "imported"
    pending = spool / "rch_1" / "2042-08-12" / "pending"
    partial = spool / "rch_1" / "2042-08-12" / "crashed.partial"
    for directory in (imported, pending, partial):
        directory.mkdir(parents=True)
    (imported / ".ready").write_text(json.dumps({"job_id": "job-1"}), encoding="utf-8")
    (pending / ".ready").write_text(json.dumps({"job_id": "job-not-imported"}), encoding="utf-8")
    (imported / "client.raw").write_bytes(b"one")
    (pending / "client.raw").write_bytes(b"two")
    (partial / "client.raw").write_bytes(b"partial")
    repository = SqlAlchemyIngestionRepository(factory, spool_root=spool)
    repository.store_import(_envelope(source_key="rch:test:job-1", manifest_sha256="a" * 64))

    repository.refresh_device_statuses()

    with factory() as session:
        status = session.scalar(select(DeviceStatus).order_by(DeviceStatus.observed_at.desc()))
        assert status is not None
        assert status.pending_imports == 1
        assert status.metrics["ready_jobs"] == 2
        assert status.metrics["partial_jobs"] == 1
        assert status.spool_bytes == sum(
            path.stat().st_size for path in spool.rglob("*") if path.is_file()
        )
    engine.dispose()


def test_api_spool_health_uses_fresh_persisted_device_metrics() -> None:
    engine, factory = _factory()
    now = datetime.now(UTC)
    with factory.begin() as session:
        device = Device(
            external_id="pos_health",
            name="POS health",
            device_type="pos",
            parser_kind="escpos",
            listen_ip="192.0.2.30",
            listen_port=9100,
            target_ip="192.0.2.40",
            target_port=9100,
        )
        session.add(device)
        session.flush()
        device_id = device.id

    repository = SqlAlchemyApiRepository(
        factory,
        spool_metric_stale_after=timedelta(minutes=5),
        spool_warning_bytes=1_000,
    )
    assert repository.spool_health() == "unknown"

    with factory.begin() as session:
        session.add(
            DeviceStatus(
                device_id=device_id,
                observed_at=now,
                status="ONLINE",
                spool_bytes=120,
                metrics={"spool_scanned_at": now.isoformat(), "partial_jobs": 0},
            )
        )
    assert repository.spool_health() == "ok"
    assert repository.diagnostics().spool == "ok"

    with factory.begin() as session:
        session.add(
            DeviceStatus(
                device_id=device_id,
                observed_at=now + timedelta(seconds=1),
                status="ONLINE",
                spool_bytes=120,
                metrics={
                    "spool_scanned_at": (now - timedelta(minutes=6)).isoformat(),
                    "partial_jobs": 0,
                },
            )
        )
    assert repository.spool_health() == "unknown"

    with factory.begin() as session:
        session.add(
            DeviceStatus(
                device_id=device_id,
                observed_at=now + timedelta(seconds=2),
                status="ONLINE",
                spool_bytes=120,
                metrics={
                    "spool_scanned_at": now.isoformat(),
                    "spool_metric_error": "PermissionError",
                    "partial_jobs": 0,
                },
            )
        )
    assert repository.spool_health() == "degraded"

    with factory.begin() as session:
        session.add(
            DeviceStatus(
                device_id=device_id,
                observed_at=now + timedelta(seconds=3),
                status="ONLINE",
                spool_bytes=1_000,
                metrics={"spool_scanned_at": now.isoformat(), "partial_jobs": 0},
            )
        )
    assert repository.spool_health() == "degraded"

    with factory.begin() as session:
        session.add(
            DeviceStatus(
                device_id=device_id,
                observed_at=now + timedelta(seconds=4),
                status="ONLINE",
                spool_bytes=120,
                metrics={"spool_scanned_at": now.isoformat(), "partial_jobs": 1},
            )
        )
    assert repository.spool_health() == "degraded"
    engine.dispose()


def test_ingestion_scan_batch_aggregates_import_and_duplicate_report(tmp_path: Path) -> None:
    engine, factory = _factory()
    with factory.begin() as session:
        session.add(
            Device(
                external_id="rch_1",
                name="RCH",
                device_type="rch",
                parser_kind="rch_observed",
                listen_ip="192.0.2.10",
                listen_port=23,
                target_ip="192.0.2.20",
                target_port=23,
            )
        )
    repository = SqlAlchemyIngestionRepository(factory, spool_root=tmp_path)
    batch_id = repository.begin_import_batch(
        source_system="RCHCaptureV1Adapter",
        source_instance="rch-primary",
        source_root=tmp_path,
    )
    envelope = _envelope(source_key="rch:batch:job-1", manifest_sha256="c" * 64)
    assert repository.store_import(envelope).disposition is ImportDisposition.IMPORTED
    assert repository.store_import(envelope).disposition is ImportDisposition.DUPLICATE
    repository.complete_import_batch(
        batch_id,
        {
            "discovered": 2,
            "imported": 1,
            "duplicates": 1,
            "quarantined": 0,
            "retry_exhausted": 0,
            "source_busy": 0,
            "errors": [],
        },
    )

    with factory() as session:
        batch = session.scalar(select(ImportBatch))
        assert batch is not None
        assert batch.status == "COMPLETED"
        assert (batch.scanned_count, batch.imported_count, batch.skipped_count) == (2, 1, 1)
        assert batch.report["source_kinds"] == ["commercialrchproxy.pharsed.v1"]
        assert session.scalar(select(func.count()).select_from(ImportItem)) == 1
    engine.dispose()


def test_duplicate_only_scans_do_not_grow_import_batch_history(tmp_path: Path) -> None:
    engine, factory = _factory()
    with factory.begin() as session:
        session.add(
            Device(
                external_id="rch_1",
                name="RCH",
                device_type="rch",
                parser_kind="rch_observed",
                listen_ip="192.0.2.10",
                listen_port=23,
                target_ip="192.0.2.20",
                target_port=23,
            )
        )
    repository = SqlAlchemyIngestionRepository(factory, spool_root=tmp_path)
    envelope = _envelope(source_key="rch:batch:stable", manifest_sha256="c" * 64)

    imported_batch = repository.begin_import_batch(
        source_system="RCHCaptureV1Adapter",
        source_instance="rch-primary",
        source_root=tmp_path,
    )
    assert repository.store_import(envelope).disposition is ImportDisposition.IMPORTED
    repository.complete_import_batch(
        imported_batch,
        {
            "discovered": 1,
            "imported": 1,
            "duplicates": 0,
            "quarantined": 0,
            "retry_exhausted": 0,
            "errors": [],
        },
    )

    for _ in range(3):
        duplicate_batch = repository.begin_import_batch(
            source_system="RCHCaptureV1Adapter",
            source_instance="rch-primary",
            source_root=tmp_path,
        )
        assert repository.store_import(envelope).disposition is ImportDisposition.DUPLICATE
        repository.complete_import_batch(
            duplicate_batch,
            {
                "discovered": 1,
                "imported": 0,
                "duplicates": 1,
                "quarantined": 0,
                "retry_exhausted": 0,
                "errors": [],
            },
        )

    with factory() as session:
        batches = session.scalars(select(ImportBatch)).all()
        assert len(batches) == 1
        assert batches[0].imported_count == 1
        assert session.scalar(select(func.count()).select_from(ImportItem)) == 1
    engine.dispose()
