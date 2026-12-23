"""Database-backed deterministic fraud evaluation worker."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, sessionmaker

from retailprintguard.analysis.discounts import analyze_document_discounts
from retailprintguard.common.domain import (
    NON_SALE_DOCUMENT_TYPES,
    AlertSeverity,
    OrderEventType,
)
from retailprintguard.common.domain import OrderEvent as DomainOrderEvent
from retailprintguard.common.hashchain import ZERO_HASH, canonical_json, chained_hash
from retailprintguard.correlation.engine import (
    ALGORITHM_VERSION,
    CorrelatedTransaction,
    CorrelationEngine,
)
from retailprintguard.correlation.worker import (
    LoadedDocument,
    correlation_input_fingerprint,
    load_latest_documents,
)
from retailprintguard.db.models import (
    Document,
    DocumentCorrelation,
    DocumentCorrelationMember,
    FraudAlert,
    FraudAlertEvidence,
    FraudAlertHistory,
    FraudRule,
    FraudRuleVersion,
    FraudWhitelist,
    OrderEvent,
    RawPayload,
)
from retailprintguard.fraud.engine import (
    DEFAULT_RULES,
    AuthorizedEmployeeDiscount,
    FraudContext,
    FraudEngine,
    OperatorPatternStats,
    RuleDefinition,
    SuppressedFinding,
    WhitelistEntry,
    WhitelistScope,
    authorized_employee_discount,
    finding_fingerprint,
    technical_non_sale_line,
)
from retailprintguard.fraud.versioning import rule_configuration_fingerprint

FRAUD_ENGINE_VERSION = "rpg-fraud-1.5.2"
_AUXILIARY_ECONOMIC_RULE_CODES = (
    "PREBILL_FISCAL_AMOUNT_DROP",
    "ITEM_REMOVED_AFTER_PREBILL",
    "PRICE_REDUCED_AFTER_PREBILL",
    "EXTREME_PRICE_CHANGE",
    "SAME_REFERENCE_DIFFERENT_AMOUNT",
)


@dataclass(frozen=True, slots=True)
class FraudRunReport:
    correlations_loaded: int
    transactions_evaluated: int
    findings_detected: int
    findings_suppressed: int
    alerts_inserted: int
    evidence_inserted: int
    alerts_superseded: int
    alerts_reclassified: int


def _json_safe(value: Any) -> Any:
    return json.loads(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str))


class FraudWorker:
    """Evaluate current correlations and append alerts without changing source evidence."""

    def __init__(
        self,
        factory: sessionmaker[Session],
        *,
        minimum_score: int = 60,
        time_window_seconds: int = 7200,
        default_amount_drop_percent: int = 20,
        order_without_fiscal_close_minutes: int = 120,
        extreme_price_change_percent: int = 70,
    ) -> None:
        self._factory = factory
        self.correlation_engine = CorrelationEngine(
            minimum_score=minimum_score,
            time_window_seconds=time_window_seconds,
        )
        self._parameter_overrides: dict[str, dict[str, Any]] = {
            "MODIFICA_POST_PRECONTO": {
                "minimum_percent": Decimal(default_amount_drop_percent)
            },
            "PREBILL_FISCAL_AMOUNT_DROP": {"minimum_percent": Decimal(default_amount_drop_percent)},
            "ORDER_WITHOUT_FISCAL_CLOSE": {"close_minutes": order_without_fiscal_close_minutes},
            "EXTREME_PRICE_CHANGE": {"minimum_percent": Decimal(extreme_price_change_percent)},
        }

    def run_once(self, *, max_transactions: int | None = 10_000) -> FraudRunReport:
        if max_transactions is not None and max_transactions < 1:
            raise ValueError("max_transactions must be positive")
        now = datetime.now(UTC)
        with self._factory.begin() as session:
            alerts_superseded = 0
            alerts_reclassified = 0
            rule_rows = self._ensure_and_load_rules(session, now)
            rules = tuple(definition for definition, _ in rule_rows.values())
            engine = FraudEngine(rules)
            correlations = self._current_correlations(session, limit=max_transactions)
            # Clean known legacy defects before computing operator statistics,
            # otherwise the very alerts being retired would influence the new
            # anomaly rate for one additional worker cycle.
            alerts_reclassified = self._reclassify_known_false_positives(session, now)
            member_ids = {
                document_id
                for correlation in correlations
                for document_id in session.scalars(
                    select(DocumentCorrelationMember.document_id).where(
                        DocumentCorrelationMember.correlation_id == correlation.id
                    )
                )
            }
            comparison_ids = set(member_ids)
            member_rows = session.execute(
                select(
                    Document.external_document_code, Document.device_id, Document.captured_at
                ).where(Document.id.in_(member_ids))
            ).all()
            for external_code, device_id, captured_at in member_rows:
                if not external_code:
                    continue
                comparison_ids.update(
                    session.scalars(
                        select(Document.id).where(
                            Document.device_id == device_id,
                            Document.external_document_code == external_code,
                            Document.captured_at >= captured_at - timedelta(days=1),
                            Document.captured_at <= captured_at + timedelta(days=1),
                        )
                    )
                )
            comparison_loaded = load_latest_documents(session, document_ids=comparison_ids)
            comparison_documents = tuple(item.value for item in comparison_loaded)
            comparison_by_id = {item.value.id: item for item in comparison_loaded}
            whitelists = self._load_whitelists(session, now)
            prepared: dict[
                UUID,
                tuple[CorrelatedTransaction, dict[UUID, LoadedDocument], set[UUID]],
            ] = {}
            # Resolve fully proven employee discounts before operator statistics.
            # Otherwise legacy economic alerts could inflate the operator anomaly
            # rate for one final cycle and manufacture a secondary false positive.
            for correlation in correlations:
                ids = set(
                    session.scalars(
                        select(DocumentCorrelationMember.document_id).where(
                            DocumentCorrelationMember.correlation_id == correlation.id
                        )
                    )
                )
                loaded = [comparison_by_id[item] for item in ids if item in comparison_by_id]
                if len(loaded) != len(ids):
                    continue
                by_id = {item.value.id: item for item in loaded}
                current_fingerprint = correlation_input_fingerprint(
                    tuple(item.value for item in loaded), by_id
                )
                if current_fingerprint != correlation.input_fingerprint:
                    continue
                transaction = next(
                    (
                        candidate
                        for candidate in self.correlation_engine.correlate(
                            item.value for item in loaded
                        )
                        if candidate.transaction_id == correlation.transaction_id
                        and {document.id for document in candidate.documents} == ids
                    ),
                    None,
                )
                if transaction is None:
                    continue
                employee_discount = authorized_employee_discount(transaction)
                if employee_discount is not None:
                    alerts_reclassified += self._justify_authorized_employee_discount_alerts(
                        session,
                        correlation,
                        employee_discount,
                        by_id,
                        now,
                    )
                prepared[correlation.id] = (transaction, by_id, ids)
            operator_counts, anomalous_transactions, void_counts = self._operator_statistics(
                session, correlations, comparison_by_id
            )
            evaluated = 0
            findings_detected = 0
            findings_suppressed = 0
            alerts_inserted = 0
            evidence_inserted = 0
            completed_evaluations: dict[UUID, set[str]] = {}
            for correlation in correlations:
                prepared_item = prepared.get(correlation.id)
                if prepared_item is None:
                    continue
                transaction, by_id, ids = prepared_item
                order_events = self._load_order_events(session, ids)
                operator = next(
                    (
                        document.operator_code
                        for document in transaction.documents
                        if document.operator_code
                    ),
                    None,
                )
                stats = None
                if operator is not None:
                    stats = OperatorPatternStats(
                        operator_code=operator,
                        transaction_count=len(operator_counts[operator]),
                        anomalous_transaction_count=len(
                            operator_counts[operator] & anomalous_transactions
                        ),
                        void_or_cancellation_count=void_counts[operator],
                    )
                evaluation = engine.evaluate_with_suppressions(
                    FraudContext(
                        transaction=transaction,
                        order_events=order_events,
                        comparison_documents=tuple(
                            document
                            for document in comparison_documents
                            if (
                                document.source_device_id,
                                document.type,
                                (document.document_timestamp or document.captured_at).date(),
                            )
                            in {
                                (
                                    member.source_device_id,
                                    member.type,
                                    (
                                        member.document_timestamp or member.captured_at
                                    ).date(),
                                )
                                for member in transaction.documents
                            }
                        ),
                        operator_stats=stats,
                        whitelist_entries=whitelists,
                        evaluated_at=now,
                    )
                )
                evaluated += 1
                findings_detected += len(evaluation.findings)
                findings_suppressed += len(evaluation.suppressed)
                for finding in evaluation.findings:
                    inserted, evidence_count = self._persist_finding(
                        session,
                        correlation,
                        finding,
                        rule_rows,
                        by_id,
                    )
                    alerts_inserted += int(inserted)
                    evidence_inserted += evidence_count
                for suppressed in evaluation.suppressed:
                    inserted, evidence_count = self._persist_finding(
                        session,
                        correlation,
                        suppressed.finding,
                        rule_rows,
                        by_id,
                        suppression=suppressed,
                    )
                    alerts_inserted += int(inserted)
                    evidence_inserted += evidence_count
                completed_evaluations[correlation.id] = {
                    finding.rule_code for finding in evaluation.findings
                } | {
                    suppressed.finding.rule_code for suppressed in evaluation.suppressed
                }
            # Resolve stale alerts only after replacement correlations have been
            # evaluated in this transaction.  This lets us distinguish an amount
            # discrepancy genuinely fixed by late evidence (for example the second
            # half of a split payment) from an anomaly that is still present.
            alerts_superseded = self._resolve_prior_rule_versions(
                session, now, rule_rows, completed_evaluations
            )
            alerts_superseded += self._resolve_superseded_alerts(session, now)
            return FraudRunReport(
                correlations_loaded=len(correlations),
                transactions_evaluated=evaluated,
                findings_detected=findings_detected,
                findings_suppressed=findings_suppressed,
                alerts_inserted=alerts_inserted,
                evidence_inserted=evidence_inserted,
                alerts_superseded=alerts_superseded,
                alerts_reclassified=alerts_reclassified,
            )

    @staticmethod
    def _justify_authorized_employee_discount_alerts(
        session: Session,
        correlation: DocumentCorrelation,
        authorization: AuthorizedEmployeeDiscount,
        loaded_by_id: dict[UUID, LoadedDocument],
        now: datetime,
    ) -> int:
        """Close only economic alerts fully explained by the legal 30% benefit."""

        alerts = session.scalars(
            select(FraudAlert)
            .join(
                FraudRuleVersion,
                FraudRuleVersion.id == FraudAlert.fraud_rule_version_id,
            )
            .join(FraudRule, FraudRule.id == FraudRuleVersion.fraud_rule_id)
            .where(
                FraudAlert.correlation_id == correlation.id,
                FraudAlert.is_canonical.is_(True),
                FraudAlert.status.in_(("OPEN", "UNDER_REVIEW", "CONFIRMED")),
                FraudRule.code.in_(
                    ("MODIFICA_POST_PRECONTO", *_AUXILIARY_ECONOMIC_RULE_CODES)
                ),
            )
            .order_by(FraudAlert.opened_at, FraudAlert.id)
            .with_for_update()
        ).all()
        if not alerts:
            return 0
        evidence_payload = authorization.model_dump(mode="json")
        try:
            observed_document_id = UUID(
                str(authorization.observations[0].get("document_id"))
            )
        except (IndexError, TypeError, ValueError):
            observed_document_id = authorization.document_ids[0]
        primary_document_id = (
            observed_document_id
            if observed_document_id in loaded_by_id
            else authorization.document_ids[0]
        )
        loaded = loaded_by_id.get(primary_document_id)
        raw = (
            session.get(RawPayload, loaded.raw_payload_id)
            if loaded is not None and loaded.raw_payload_id is not None
            else None
        )
        reason = (
            "Riduzione interamente spiegata dallo sconto dipendenti autorizzato del 30%, "
            "provato da literal fiscale/DGFE e riconciliato al centesimo senza altre "
            "rimozioni o variazioni di prezzo."
        )
        justified = 0
        for alert in alerts:
            previous_status = alert.status
            alert.status = "JUSTIFIED"
            alert.closed_at = now
            alert.updated_at = now
            alert.closure_reason = reason
            evidence_sequence = (
                session.scalar(
                    select(func.max(FraudAlertEvidence.sequence)).where(
                        FraudAlertEvidence.fraud_alert_id == alert.id
                    )
                )
                or 0
            ) + 1
            session.add(
                FraudAlertEvidence(
                    fraud_alert_id=alert.id,
                    sequence=evidence_sequence,
                    document_id=primary_document_id,
                    print_job_id=(loaded.database_job_id if loaded is not None else None),
                    raw_payload_id=None if raw is None else raw.id,
                    evidence_type="AUTHORIZED_EMPLOYEE_DISCOUNT",
                    summary="Sconto dipendenti autorizzato del 30%",
                    evidence={
                        "kind": "authorized_employee_discount",
                        **evidence_payload,
                    },
                    artifact_path=None if raw is None else raw.source_path,
                    artifact_sha256=None if raw is None else raw.sha256,
                )
            )
            latest = session.scalar(
                select(FraudAlertHistory)
                .where(FraudAlertHistory.fraud_alert_id == alert.id)
                .order_by(FraudAlertHistory.sequence.desc())
                .limit(1)
                .with_for_update()
            )
            history_sequence = 1 if latest is None else latest.sequence + 1
            previous_hash = ZERO_HASH if latest is None else latest.record_hash
            payload = {
                "alert_id": str(alert.id),
                "sequence": history_sequence,
                "actor_user_id": None,
                "event_type": "ALERT_AUTO_JUSTIFIED_EMPLOYEE_DISCOUNT",
                "previous_status": previous_status,
                "new_status": "JUSTIFIED",
                "note": None,
                "reason": reason,
                "occurred_at": now.isoformat(),
                "previous_hash": previous_hash,
            }
            session.add(
                FraudAlertHistory(
                    fraud_alert_id=alert.id,
                    sequence=history_sequence,
                    event_type="ALERT_AUTO_JUSTIFIED_EMPLOYEE_DISCOUNT",
                    previous_status=previous_status,
                    new_status="JUSTIFIED",
                    reason=reason,
                    occurred_at=now,
                    previous_record_hash=previous_hash,
                    record_hash=chained_hash(payload, previous_hash),
                )
            )
            justified += 1
        return justified

    @staticmethod
    def _only_reconciled_epson_subtotal_discounts(
        session: Session, alert: FraudAlert
    ) -> bool:
        """Prove a legacy non-positive finding contained only Epson adjustments.

        Re-read the selected immutable document version.  The old finding's
        text alone cannot establish that a negative amount was a discount.
        A mixed finding containing any actual non-positive item stays open.
        """

        evidence_rows = session.scalars(
            select(FraudAlertEvidence)
            .where(FraudAlertEvidence.fraud_alert_id == alert.id)
            .order_by(FraudAlertEvidence.sequence)
        ).all()
        if not evidence_rows or any(
            row.evidence_type != "non_positive_item"
            or row.document_id is None
            or not isinstance(row.evidence, dict)
            for row in evidence_rows
        ):
            return False
        document_ids = {row.document_id for row in evidence_rows}
        loaded = load_latest_documents(session, document_ids=document_ids)
        if len(loaded) != len(document_ids):
            return False
        documents = {item.value.id: item.value for item in loaded}
        for document in documents.values():
            if (
                document.type.value != "COMMERCIAL_DOCUMENT"
                or document.parser_name != "retailprintguard-epson-observed"
                or document.parser_version != "1.1.0"
                or document.subtype != "EPSON_COMMERCIAL_SALE_SOAP_OBSERVED"
                or not analyze_document_discounts(document).arithmetic_reconciled
            ):
                return False
        for row in evidence_rows:
            evidence = row.evidence
            if (
                evidence.get("kind") != "non_positive_item"
                or evidence.get("document_id") != str(row.document_id)
                or type(evidence.get("line_sequence")) is not int
                or evidence.get("line_sequence") < 1
            ):
                return False
            document = documents[row.document_id]
            lines = [
                line for line in document.lines
                if line.sequence == evidence["line_sequence"]
            ]
            if len(lines) != 1:
                return False
            line = lines[0]
            reported_total = evidence.get("line_total")
            if not isinstance(reported_total, str) or len(reported_total) > 64:
                return False
            try:
                amount = Decimal(reported_total)
            except (ArithmeticError, ValueError):
                return False
            if (
                not amount.is_finite()
                or line.state != "SUBTOTAL_DISCOUNT"
                or line.discount is None
                or line.discount <= 0
                or line.line_total != -line.discount
                or line.line_total != amount
                or line.quantity is not None
                or line.unit_price is not None
                or line.modified_unit_price is not None
                or line.description != evidence.get("description")
                or evidence.get("unit_price") != "None"
            ):
                return False
        return True

    @staticmethod
    def _reclassify_known_false_positives(session: Session, now: datetime) -> int:
        primary_rule_enabled = bool(
            session.scalar(
                select(FraudRule.enabled).where(
                    FraudRule.code == "MODIFICA_POST_PRECONTO"
                )
            )
        )
        legacy_codes = (
            "DUPLICATE_DOCUMENT",
            "UNUSUAL_OPERATOR_PATTERN",
            "LATE_ORDER_MODIFICATION",
            "NEGATIVE_OR_ZERO_VALUE_ITEM",
            *_AUXILIARY_ECONOMIC_RULE_CODES,
        )
        candidates = session.execute(
            select(FraudAlert, FraudRule.code, FraudRuleVersion.implementation_version)
            .join(
                FraudRuleVersion,
                FraudRuleVersion.id == FraudAlert.fraud_rule_version_id,
            )
            .join(FraudRule, FraudRule.id == FraudRuleVersion.fraud_rule_id)
            .where(
                FraudAlert.status == "OPEN",
                or_(
                    and_(
                        FraudRule.code.in_(legacy_codes),
                        FraudRuleVersion.implementation_version.in_(
                            ("rpg-fraud-1.0.0", "rpg-fraud-1.1.0")
                        ),
                    ),
                    and_(
                        FraudRule.code == "NEGATIVE_OR_ZERO_VALUE_ITEM",
                        FraudRuleVersion.implementation_version.in_(
                            ("rpg-fraud-1.5.0", "rpg-fraud-1.5.1")
                        ),
                        FraudAlert.is_canonical.is_(True),
                    ),
                ),
            )
            .order_by(FraudAlert.opened_at, FraudAlert.id)
            .with_for_update()
        ).all()
        reclassified = 0
        for alert, rule_code, implementation_version in candidates:
            reason: str | None = None
            diagnostic: dict[str, Any] = {
                "kind": "engine_false_positive_reclassification",
                "rule_code": rule_code,
                "previous_implementation_version": implementation_version,
                "current_implementation_version": FRAUD_ENGINE_VERSION,
            }
            if (
                rule_code == "UNUSUAL_OPERATOR_PATTERN"
                and implementation_version == "rpg-fraud-1.0.0"
            ):
                reason = (
                    "La versione precedente includeva alert non operativi e la stessa regola "
                    "nel tasso operatore, producendo auto-amplificazione. Il risultato viene "
                    "ricalcolato dalla versione corretta."
                )
                diagnostic["defect"] = "operator_rate_self_amplification"
            elif (
                rule_code in _AUXILIARY_ECONOMIC_RULE_CODES
                and primary_rule_enabled
                and alert.original_amount is not None
            ):
                reason = (
                    "La regola era un sintomo ausiliario della riduzione post-preconto. "
                    "Nel profilo operativo corrente la perdita viene rappresentata una sola "
                    "volta da MODIFICA_POST_PRECONTO, rispettandone le soglie di materialita'."
                )
                diagnostic["defect"] = "auxiliary_post_prebill_alert_noise"
                diagnostic["canonical_rule_code"] = "MODIFICA_POST_PRECONTO"
            elif rule_code == "LATE_ORDER_MODIFICATION":
                evidence_rows = session.scalars(
                    select(FraudAlertEvidence).where(
                        FraudAlertEvidence.fraud_alert_id == alert.id,
                        FraudAlertEvidence.evidence_type == "late_order_event",
                    )
                ).all()
                event_ids: set[UUID] = set()
                for evidence in evidence_rows:
                    try:
                        event_ids.add(UUID(str((evidence.evidence or {}).get("event_id"))))
                    except (TypeError, ValueError):
                        continue
                source_types = set(
                    session.scalars(
                        select(Document.document_type)
                        .join(OrderEvent, OrderEvent.source_document_id == Document.id)
                        .where(OrderEvent.id.in_(event_ids))
                    )
                )
                output_types = {
                    "COMMERCIAL_DOCUMENT",
                    "MANAGEMENT_DOCUMENT",
                    "CONFORMING_COPY",
                    "REPRINT",
                    "DEVICE_RESPONSE",
                }
                if event_ids and source_types and source_types <= output_types:
                    reason = (
                        "Gli eventi provenivano esclusivamente da documenti di output o copie "
                        "stampate dopo la chiusura, non da una modifica POS dell'ordine."
                    )
                    diagnostic["defect"] = "printed_output_treated_as_late_action"
                    diagnostic["source_document_types"] = sorted(source_types)
            elif rule_code == "NEGATIVE_OR_ZERO_VALUE_ITEM":
                if implementation_version in ("rpg-fraud-1.5.0", "rpg-fraud-1.5.1"):
                    if FraudWorker._only_reconciled_epson_subtotal_discounts(
                        session, alert
                    ):
                        reason = (
                            "Le sole righe segnalate erano sconti di subtotale di una ricevuta "
                            "fiscale Epson SOAP riconciliata, non articoli a valore negativo."
                        )
                        diagnostic["defect"] = "epson_subtotal_discount_treated_as_item"
                    if reason is None:
                        continue
                else:
                    evidence_rows = session.scalars(
                        select(FraudAlertEvidence).where(
                            FraudAlertEvidence.fraud_alert_id == alert.id,
                            FraudAlertEvidence.evidence_type == "non_positive_item",
                        )
                    ).all()
                    observed_values: list[Decimal] = []
                    descriptions: list[str] = []
                    for evidence in evidence_rows:
                        description = (evidence.evidence or {}).get("description")
                        if description is not None:
                            descriptions.append(str(description))
                        for key in ("unit_price", "line_total"):
                            value = (evidence.evidence or {}).get(key)
                            if value is not None:
                                try:
                                    observed_values.append(Decimal(str(value)))
                                except (ArithmeticError, TypeError, ValueError):
                                    continue
                    if (
                        observed_values
                        and all(value >= 0 for value in observed_values)
                        and descriptions
                        and all(technical_non_sale_line(item) for item in descriptions)
                    ):
                        reason = (
                            "L'alert conteneva esclusivamente righe a valore zero, tipiche di "
                            "footer/proiezioni tecniche riconosciute. Le riduzioni economiche "
                            "restano coperte dal confronto preconto-chiusura."
                        )
                        diagnostic["defect"] = "zero_value_technical_line_noise"
            elif rule_code == "DUPLICATE_DOCUMENT" and alert.correlation_id is not None:
                member_ids = set(
                    session.scalars(
                        select(DocumentCorrelationMember.document_id).where(
                            DocumentCorrelationMember.correlation_id == alert.correlation_id
                        )
                    )
                )
                evidence_rows = session.scalars(
                    select(FraudAlertEvidence).where(
                        FraudAlertEvidence.fraud_alert_id == alert.id,
                        FraudAlertEvidence.evidence_type == "duplicate_document",
                    )
                ).all()
                involved_ids: set[UUID] = set()
                for evidence in evidence_rows:
                    for candidate_id in (evidence.evidence or {}).get("document_ids", []):
                        try:
                            involved_ids.add(UUID(str(candidate_id)))
                        except (TypeError, ValueError):
                            continue
                involved_rows = session.execute(
                    select(
                        Document.id,
                        Document.document_type,
                        Document.commercial_reference_code,
                    ).where(Document.id.in_(involved_ids))
                ).all()
                benign_output_types = {
                    "REPRINT",
                    "CONFORMING_COPY",
                    "DEVICE_RESPONSE",
                }
                only_output_artifacts = (
                    involved_ids
                    and len(involved_rows) == len(involved_ids)
                    and all(
                        document_type in benign_output_types
                        or (
                            document_type == "MANAGEMENT_DOCUMENT"
                            and commercial_reference_code is not None
                        )
                        for _, document_type, commercial_reference_code in involved_rows
                    )
                )
                if only_output_artifacts:
                    reason = (
                        "Il gruppo era composto esclusivamente da risposte dispositivo o "
                        "copie/proiezioni di output, non da documenti di vendita duplicati."
                    )
                    diagnostic["defect"] = "output_artifact_duplicate_noise"
                    diagnostic["source_document_types"] = sorted(
                        {row.document_type for row in involved_rows}
                    )
                elif involved_ids and not (member_ids & involved_ids):
                    reason = (
                        "La precedente valutazione globale ha assegnato alla transazione un "
                        "gruppo duplicato composto esclusivamente da documenti esterni."
                    )
                    diagnostic.update(
                        {
                            "defect": "global_finding_outside_transaction",
                            "correlation_member_count": len(member_ids),
                            "finding_document_count": len(involved_ids),
                        }
                    )
            if reason is None:
                continue

            previous_status = alert.status
            alert.status = "FALSE_POSITIVE"
            alert.closed_at = now
            alert.updated_at = now
            alert.closure_reason = reason
            evidence_sequence = (
                session.scalar(
                    select(func.max(FraudAlertEvidence.sequence)).where(
                        FraudAlertEvidence.fraud_alert_id == alert.id
                    )
                )
                or 0
            ) + 1
            session.add(
                FraudAlertEvidence(
                    fraud_alert_id=alert.id,
                    sequence=evidence_sequence,
                    evidence_type="ENGINE_FALSE_POSITIVE",
                    summary="Riclassificazione automatica verificabile",
                    evidence=diagnostic,
                )
            )
            latest = session.scalar(
                select(FraudAlertHistory)
                .where(FraudAlertHistory.fraud_alert_id == alert.id)
                .order_by(FraudAlertHistory.sequence.desc())
                .limit(1)
                .with_for_update()
            )
            history_sequence = 1 if latest is None else latest.sequence + 1
            previous_hash = ZERO_HASH if latest is None else latest.record_hash
            payload = {
                "alert_id": str(alert.id),
                "sequence": history_sequence,
                "actor_user_id": None,
                "event_type": "ALERT_AUTO_FALSE_POSITIVE",
                "previous_status": previous_status,
                "new_status": "FALSE_POSITIVE",
                "note": None,
                "reason": reason,
                "occurred_at": now.isoformat(),
                "previous_hash": previous_hash,
            }
            session.add(
                FraudAlertHistory(
                    fraud_alert_id=alert.id,
                    sequence=history_sequence,
                    event_type="ALERT_AUTO_FALSE_POSITIVE",
                    previous_status=previous_status,
                    new_status="FALSE_POSITIVE",
                    reason=reason,
                    occurred_at=now,
                    previous_record_hash=previous_hash,
                    record_hash=chained_hash(payload, previous_hash),
                )
            )
            reclassified += 1
        if reclassified:
            session.flush()
        return reclassified

    @staticmethod
    def _resolve_superseded_alerts(session: Session, now: datetime) -> int:
        """Justify stale alerts after a current replacement correlation exists."""

        alerts = session.scalars(
            select(FraudAlert)
            .join(DocumentCorrelation, DocumentCorrelation.id == FraudAlert.correlation_id)
            .where(
                DocumentCorrelation.status == "SUPERSEDED",
                FraudAlert.status.in_(("OPEN", "UNDER_REVIEW", "CONFIRMED")),
            )
            .order_by(FraudAlert.opened_at, FraudAlert.id)
            .with_for_update()
        ).all()
        resolved = 0
        for alert in alerts:
            if alert.correlation_id is None:
                continue
            old_members = set(
                session.scalars(
                    select(DocumentCorrelationMember.document_id).where(
                        DocumentCorrelationMember.correlation_id == alert.correlation_id
                    )
                )
            )
            candidates = session.scalars(
                select(DocumentCorrelation)
                .join(
                    DocumentCorrelationMember,
                    DocumentCorrelationMember.correlation_id == DocumentCorrelation.id,
                )
                .where(
                    DocumentCorrelation.id != alert.correlation_id,
                    DocumentCorrelation.algorithm_version == ALGORITHM_VERSION,
                    DocumentCorrelation.status.in_(("AUTOMATIC", "UNCORRELATED")),
                    DocumentCorrelationMember.document_id.in_(old_members),
                )
                .distinct()
            ).all()
            replacements: list[DocumentCorrelation] = []
            for candidate in candidates:
                candidate_members = set(
                    session.scalars(
                        select(DocumentCorrelationMember.document_id).where(
                            DocumentCorrelationMember.correlation_id == candidate.id
                        )
                    )
                )
                if old_members & candidate_members:
                    replacements.append(candidate)
            latest_members = load_latest_documents(
                session,
                document_ids=old_members,
            )
            retired_as_non_sale = (
                len(latest_members) == len(old_members)
                and all(
                    member.value.type in NON_SALE_DOCUMENT_TYPES
                    for member in latest_members
                )
            )
            if not replacements and not retired_as_non_sale:
                continue

            previous_status = alert.status
            alert.status = "JUSTIFIED"
            alert.closed_at = now
            alert.updated_at = now
            alert.closure_reason = (
                "Il parser corrente ha riclassificato tutte le evidenze della correlazione "
                "come documenti non di vendita; l'alert originario non rappresenta più lo "
                "stato corrente."
                if retired_as_non_sale and not replacements
                else (
                    "Correlazione sostituita da una valutazione corrente di algoritmo, "
                    "parser o insieme documentale; l'alert originario non rappresenta più "
                    "lo stato corrente."
                )
            )
            evidence_sequence = (
                session.scalar(
                    select(func.max(FraudAlertEvidence.sequence)).where(
                        FraudAlertEvidence.fraud_alert_id == alert.id
                    )
                )
                or 0
            ) + 1
            replacement_id_strings = sorted(str(item.id) for item in replacements)
            session.add(
                FraudAlertEvidence(
                    fraud_alert_id=alert.id,
                    sequence=evidence_sequence,
                    evidence_type="CORRELATION_SUPERSEDED",
                    summary="Alert giustificato dopo sostituzione della correlazione",
                    evidence={
                        "kind": "correlation_superseded",
                        "previous_correlation_id": str(alert.correlation_id),
                        "replacement_correlation_ids": replacement_id_strings,
                        "previous_document_ids": sorted(str(value) for value in old_members),
                        "retired_as_non_sale": retired_as_non_sale,
                        "current_document_types": sorted(
                            member.value.type.value for member in latest_members
                        ),
                    },
                )
            )
            latest = session.scalar(
                select(FraudAlertHistory)
                .where(FraudAlertHistory.fraud_alert_id == alert.id)
                .order_by(FraudAlertHistory.sequence.desc())
                .limit(1)
                .with_for_update()
            )
            history_sequence = 1 if latest is None else latest.sequence + 1
            previous_hash = ZERO_HASH if latest is None else latest.record_hash
            payload = {
                "alert_id": str(alert.id),
                "sequence": history_sequence,
                "actor_user_id": None,
                "event_type": "ALERT_AUTO_SUPERSEDED",
                "previous_status": previous_status,
                "new_status": "JUSTIFIED",
                "note": None,
                "reason": alert.closure_reason,
                "occurred_at": now.isoformat(),
                "previous_hash": previous_hash,
            }
            session.add(
                FraudAlertHistory(
                    fraud_alert_id=alert.id,
                    sequence=history_sequence,
                    event_type="ALERT_AUTO_SUPERSEDED",
                    previous_status=previous_status,
                    new_status="JUSTIFIED",
                    reason=alert.closure_reason,
                    occurred_at=now,
                    previous_record_hash=previous_hash,
                    record_hash=chained_hash(payload, previous_hash),
                )
            )
            resolved += 1
        return resolved

    @staticmethod
    def _resolve_prior_rule_versions(
        session: Session,
        now: datetime,
        rule_rows: dict[str, tuple[RuleDefinition, FraudRuleVersion]],
        completed: dict[UUID, set[str]],
    ) -> int:
        """Close old open rule revisions only after a full current evaluation.

        A changed rule version has a different immutable finding key.  Retain
        both alert/evidence histories, but present only the current rule's
        finding as open.  Human-reviewed dispositions are left untouched.
        """

        if not completed:
            return 0
        resolved = 0
        correlation_ids = list(completed)
        for start in range(0, len(correlation_ids), 500):
            batch = correlation_ids[start:start + 500]
            rows = session.execute(
                select(
                    FraudAlert, FraudRule.code,
                    FraudRuleVersion.version,
                    FraudRuleVersion.implementation_version,
                )
                .join(FraudRuleVersion, FraudRuleVersion.id == FraudAlert.fraud_rule_version_id)
                .join(FraudRule, FraudRule.id == FraudRuleVersion.fraud_rule_id)
                .where(FraudAlert.correlation_id.in_(batch))
                .order_by(FraudAlert.opened_at, FraudAlert.id)
                .with_for_update()
            ).all()
            replacements = {
                (alert.correlation_id, code): alert.id
                for alert, code, _, _ in rows
                if (
                    code in completed.get(alert.correlation_id, set())
                    and code in rule_rows
                    and alert.fraud_rule_version_id == rule_rows[code][1].id
                )
            }
            for alert, code, old_number, old_implementation in rows:
                current = rule_rows.get(code)
                if (
                    current is None
                    or not current[0].enabled
                    or alert.status != "OPEN"
                    or not alert.is_canonical
                    or alert.fraud_rule_version_id == current[1].id
                    or old_number >= current[1].version
                ):
                    continue
                finding_detected = code in completed[alert.correlation_id]
                replacement_id = replacements.get((alert.correlation_id, code))
                if finding_detected and replacement_id is None:
                    # An unpersisted current result must never retire an old alert.
                    continue
                reason = (
                    "La stessa correlazione è stata rivalutata con la versione corrente "
                    "della regola; l'alert precedente è sostituito dalla nuova valutazione."
                    if finding_detected else
                    "La stessa correlazione è stata rivalutata con la versione corrente "
                    "della regola, che non riproduce il finding precedente."
                )
                alert.status = "JUSTIFIED"
                alert.closed_at = now
                alert.updated_at = now
                alert.closure_reason = reason
                sequence = (
                    session.scalar(
                        select(func.max(FraudAlertEvidence.sequence)).where(
                            FraudAlertEvidence.fraud_alert_id == alert.id
                        )
                    ) or 0
                ) + 1
                session.add(FraudAlertEvidence(
                    fraud_alert_id=alert.id,
                    sequence=sequence,
                    evidence_type="RULE_VERSION_SUPERSEDED",
                    summary="Alert storico sostituito dalla regola corrente",
                    evidence={
                        "kind": "rule_version_superseded",
                        "correlation_id": str(alert.correlation_id),
                        "rule_code": code,
                        "old_rule_version": old_number,
                        "old_implementation_version": old_implementation,
                        "current_rule_version": current[1].version,
                        "current_implementation_version": current[1].implementation_version,
                        "current_finding_detected": finding_detected,
                        "replacement_alert_id": (
                            str(replacement_id) if replacement_id is not None else None
                        ),
                    },
                ))
                latest = session.scalar(
                    select(FraudAlertHistory)
                    .where(FraudAlertHistory.fraud_alert_id == alert.id)
                    .order_by(FraudAlertHistory.sequence.desc())
                    .limit(1)
                    .with_for_update()
                )
                history_sequence = 1 if latest is None else latest.sequence + 1
                previous_hash = ZERO_HASH if latest is None else latest.record_hash
                payload = {
                    "alert_id": str(alert.id),
                    "sequence": history_sequence,
                    "actor_user_id": None,
                    "event_type": "ALERT_AUTO_RULE_VERSION_SUPERSEDED",
                    "previous_status": "OPEN",
                    "new_status": "JUSTIFIED",
                    "note": None,
                    "reason": reason,
                    "occurred_at": now.isoformat(),
                    "previous_hash": previous_hash,
                }
                session.add(FraudAlertHistory(
                    fraud_alert_id=alert.id,
                    sequence=history_sequence,
                    event_type="ALERT_AUTO_RULE_VERSION_SUPERSEDED",
                    previous_status="OPEN",
                    new_status="JUSTIFIED",
                    reason=reason,
                    occurred_at=now,
                    previous_record_hash=previous_hash,
                    record_hash=chained_hash(payload, previous_hash),
                ))
                resolved += 1
        if resolved:
            session.flush()
        return resolved

    def _ensure_and_load_rules(
        self, session: Session, now: datetime
    ) -> dict[str, tuple[RuleDefinition, FraudRuleVersion]]:
        for default in DEFAULT_RULES:
            rule = session.scalar(select(FraudRule).where(FraudRule.code == default.code))
            if rule is None:
                rule = FraudRule(
                    code=default.code,
                    name=default.code.replace("_", " ").title(),
                    description=f"Regola deterministica {default.code}",
                    enabled=default.enabled,
                )
                session.add(rule)
                session.flush()
            parameters = dict(default.parameters)
            parameters.update(self._parameter_overrides.get(default.code, {}))
            safe_parameters = _json_safe(parameters)
            # Only these two rules consume the new typed Epson item adjustment.
            implementation = (
                "rpg-fraud-1.5.3" if default.code in {
                    "NEGATIVE_OR_ZERO_VALUE_ITEM", "EXTREME_PRINTED_DISCOUNT",
                } else FRAUD_ENGINE_VERSION
            )
            desired_fingerprint = rule_configuration_fingerprint(
                implementation_version=implementation,
                enabled=rule.enabled,
                severity=default.severity.value,
                weight=default.weight,
                configuration=safe_parameters,
            )
            latest = session.scalar(
                select(FraudRuleVersion)
                .where(FraudRuleVersion.fraud_rule_id == rule.id)
                .order_by(FraudRuleVersion.version.desc())
                .limit(1)
                .with_for_update()
            )
            if latest is None or latest.configuration_fingerprint != desired_fingerprint:
                if latest is not None and latest.effective_until is None:
                    latest.effective_until = now
                version = FraudRuleVersion(
                    fraud_rule_id=rule.id,
                    version=1 if latest is None else latest.version + 1,
                    implementation_version=implementation,
                    configuration_fingerprint=desired_fingerprint,
                    enabled=rule.enabled,
                    severity=default.severity.value,
                    threshold=next(
                        (
                            Decimal(str(parameters[key]))
                            for key in (
                                "minimum_amount",
                                "minimum_percent",
                                "tolerance",
                                "minimum_count",
                                "maximum_count",
                            )
                            if key in parameters
                        ),
                        None,
                    ),
                    weight=default.weight,
                    configuration=safe_parameters,
                    effective_from=now,
                )
                session.add(version)
        session.flush()

        result: dict[str, tuple[RuleDefinition, FraudRuleVersion]] = {}
        rules = session.scalars(select(FraudRule).order_by(FraudRule.code)).all()
        for rule in rules:
            version = session.scalar(
                select(FraudRuleVersion)
                .where(
                    FraudRuleVersion.fraud_rule_id == rule.id,
                    FraudRuleVersion.effective_from <= now,
                    (
                        (FraudRuleVersion.effective_until.is_(None))
                        | (FraudRuleVersion.effective_until > now)
                    ),
                )
                .order_by(FraudRuleVersion.version.desc())
                .limit(1)
            )
            if version is None or rule.code not in {item.code for item in DEFAULT_RULES}:
                continue
            try:
                severity = AlertSeverity(version.severity)
            except ValueError:
                severity = AlertSeverity.MEDIUM
            result[rule.code] = (
                RuleDefinition(
                    code=rule.code,
                    version=version.version,
                    enabled=rule.enabled and version.enabled,
                    severity=severity,
                    weight=version.weight,
                    parameters=dict(version.configuration or {}),
                ),
                version,
            )
        return result

    @staticmethod
    def _current_correlations(
        session: Session, *, limit: int | None
    ) -> tuple[DocumentCorrelation, ...]:
        statement = (
            select(DocumentCorrelation)
            .where(
                DocumentCorrelation.algorithm_version == ALGORITHM_VERSION,
                DocumentCorrelation.status.in_(("AUTOMATIC", "UNCORRELATED")),
            )
            .order_by(DocumentCorrelation.created_at.desc(), DocumentCorrelation.id.desc())
        )
        if limit is not None:
            statement = statement.limit(limit)
        rows = session.scalars(statement).all()
        current: dict[UUID, DocumentCorrelation] = {}
        for row in rows:
            current.setdefault(row.transaction_id, row)
        return tuple(current.values())

    @staticmethod
    def _load_order_events(
        session: Session, document_ids: set[UUID]
    ) -> tuple[DomainOrderEvent, ...]:
        rows = session.scalars(
            select(OrderEvent)
            .where(OrderEvent.source_document_id.in_(document_ids))
            .order_by(OrderEvent.occurred_at, OrderEvent.sequence, OrderEvent.id)
        ).all()
        result: list[DomainOrderEvent] = []
        for row in rows:
            try:
                event_type = OrderEventType(row.event_type)
            except ValueError:
                continue
            result.append(
                DomainOrderEvent(
                    id=row.id,
                    order_id=row.order_id,
                    type=event_type,
                    occurred_at=row.occurred_at,
                    source_document_id=row.source_document_id,
                    operator_code=row.operator_code,
                    details=row.details or {},
                    previous_hash=row.previous_record_hash,
                    record_hash=row.record_hash,
                )
            )
        return tuple(result)

    @staticmethod
    def _load_whitelists(session: Session, now: datetime) -> tuple[WhitelistEntry, ...]:
        rows = session.execute(
            select(FraudWhitelist, FraudRule.code)
            .outerjoin(FraudRule, FraudRule.id == FraudWhitelist.fraud_rule_id)
            .where(
                FraudWhitelist.active.is_(True),
                FraudWhitelist.valid_from <= now,
                (FraudWhitelist.valid_until.is_(None)) | (FraudWhitelist.valid_until > now),
            )
            .order_by(FraudWhitelist.created_at, FraudWhitelist.id)
        ).all()
        entries: list[WhitelistEntry] = []
        for row, rule_code in rows:
            try:
                scope = WhitelistScope(row.scope_type)
            except ValueError:
                continue
            entries.append(
                WhitelistEntry(
                    id=row.id,
                    rule_code=rule_code,
                    scope=scope,
                    scope_value=row.scope_value,
                    reason=row.reason,
                    valid_from=row.valid_from,
                    valid_until=row.valid_until,
                )
            )
        return tuple(entries)

    @staticmethod
    def _operator_statistics(
        session: Session,
        correlations: tuple[DocumentCorrelation, ...],
        loaded_by_id: dict[UUID, LoadedDocument],
    ) -> tuple[dict[str, set[UUID]], set[UUID], dict[str, int]]:
        counts: dict[str, set[UUID]] = defaultdict(set)
        void_counts: dict[str, int] = defaultdict(int)
        for correlation in correlations:
            ids = session.scalars(
                select(DocumentCorrelationMember.document_id).where(
                    DocumentCorrelationMember.correlation_id == correlation.id
                )
            )
            seen_void: set[UUID] = set()
            for document_id in ids:
                item = loaded_by_id.get(document_id)
                if item is None or item.value.operator_code is None:
                    continue
                operator = item.value.operator_code
                counts[operator].add(correlation.transaction_id)
                if item.value.type.value in {"CANCELLATION", "REFUND"}:
                    seen_void.add(item.value.id)
                    void_counts[operator] += 1
        transaction_ids = {correlation.transaction_id for correlation in correlations}
        anomalous = set(
            session.scalars(
                select(FraudAlert.transaction_id)
                .join(
                    FraudRuleVersion,
                    FraudRuleVersion.id == FraudAlert.fraud_rule_version_id,
                )
                .join(FraudRule, FraudRule.id == FraudRuleVersion.fraud_rule_id)
                .where(
                    FraudAlert.transaction_id.in_(transaction_ids),
                    FraudAlert.status.in_(("OPEN", "UNDER_REVIEW", "CONFIRMED")),
                    FraudAlert.is_canonical.is_(True),
                    FraudRule.code != "UNUSUAL_OPERATOR_PATTERN",
                )
                .distinct()
            )
        )
        return counts, anomalous, void_counts

    @staticmethod
    def _append_primary_document_reference_evidence(
        session: Session,
        alert: FraudAlert,
        finding: Any,
        loaded_by_id: dict[UUID, LoadedDocument],
    ) -> int:
        """Append one idempotent, file-backed reference record per involved document.

        The rule finding fingerprint deliberately remains based on the economic
        outcome.  Progressive codes are stored as append-only evidence instead,
        so enriching their projection cannot create a duplicate operational
        alert for the same transaction.
        """

        if finding.rule_code != "MODIFICA_POST_PRECONTO":
            return 0
        existing_document_ids = set(
            session.scalars(
                select(FraudAlertEvidence.document_id).where(
                    FraudAlertEvidence.fraud_alert_id == alert.id,
                    FraudAlertEvidence.evidence_type == "CORRELATED_DOCUMENT_REFERENCE",
                    FraudAlertEvidence.document_id.is_not(None),
                )
            )
        )
        sequence = (
            session.scalar(
                select(func.max(FraudAlertEvidence.sequence)).where(
                    FraudAlertEvidence.fraud_alert_id == alert.id
                )
            )
            or 0
        )
        inserted = 0
        for document_id in finding.document_ids:
            if document_id in existing_document_ids:
                continue
            loaded = loaded_by_id.get(document_id)
            if loaded is None:
                continue
            document = loaded.value
            raw = (
                session.get(RawPayload, loaded.raw_payload_id)
                if loaded.raw_payload_id is not None
                else None
            )
            total = document.gross_total if document.gross_total is not None else document.net_total
            document_type = document.type.value
            if document_type == "PRE_BILL":
                role = "PRE_BILL"
            elif document_type == "COMMERCIAL_DOCUMENT":
                role = "COMMERCIAL_CLOSE"
            elif document_type == "MANAGEMENT_DOCUMENT":
                if bool(document.raw_metadata.get("economic_close")) or document.raw_metadata.get(
                    "settlement_kind"
                ) == "ROOM_CHARGE":
                    role = "NON_FISCAL_CLOSE"
                elif getattr(document, "commercial_reference_code", None) is not None:
                    role = "MANAGEMENT_COPY"
                else:
                    role = "MANAGEMENT_PREBILL"
            else:
                role = "SUPPORTING_DOCUMENT"
            occurred_at = document.document_timestamp or document.captured_at
            sequence += 1
            inserted += 1
            session.add(
                FraudAlertEvidence(
                    fraud_alert_id=alert.id,
                    sequence=sequence,
                    document_id=document.id,
                    print_job_id=loaded.database_job_id,
                    raw_payload_id=None if raw is None else raw.id,
                    evidence_type="CORRELATED_DOCUMENT_REFERENCE",
                    summary="Documento correlato alla riduzione post-preconto",
                    evidence={
                        "kind": "correlated_document_reference",
                        "role": role,
                        "document_id": str(document.id),
                        "document_type": document_type,
                        "external_document_code": document.external_document_code,
                        "external_document_code_suffix": getattr(
                            document, "external_document_code_suffix", None
                        ),
                        "commercial_reference_code": getattr(
                            document, "commercial_reference_code", None
                        ),
                        "table_code": document.table_code,
                        "total": None if total is None else str(total),
                        "occurred_at": occurred_at.isoformat(),
                    },
                    artifact_path=None if raw is None else raw.source_path,
                    artifact_sha256=None if raw is None else raw.sha256,
                )
            )
        return inserted

    @staticmethod
    def _persist_finding(
        session: Session,
        correlation: DocumentCorrelation,
        finding: Any,
        rule_rows: dict[str, tuple[RuleDefinition, FraudRuleVersion]],
        loaded_by_id: dict[UUID, LoadedDocument],
        *,
        suppression: SuppressedFinding | None = None,
    ) -> tuple[bool, int]:
        row = rule_rows.get(finding.rule_code)
        if row is None:
            return False, 0
        _, rule_version = row
        finding_key = hashlib.sha256(
            canonical_json(
                {
                    "finding": finding_fingerprint(finding),
                    "correlation_algorithm": correlation.algorithm_version,
                    "correlation_input": correlation.input_fingerprint,
                }
            )
        ).hexdigest()
        existing = session.scalar(
            select(FraudAlert)
            .join(
                FraudRuleVersion,
                FraudRuleVersion.id == FraudAlert.fraud_rule_version_id,
            )
            .join(FraudRule, FraudRule.id == FraudRuleVersion.fraud_rule_id)
            .where(
                FraudRule.code == finding.rule_code,
                FraudAlert.transaction_id == finding.transaction_id,
                FraudAlert.finding_key == finding_key,
            )
            .order_by(
                FraudAlert.is_canonical.desc(),
                FraudAlert.opened_at.desc(),
                FraudAlert.id.desc(),
            )
            .limit(1)
        )
        if existing is None and finding.rule_code == "MODIFICA_POST_PRECONTO":
            # Rule-version numbers are part of the immutable finding fingerprint.
            # Reusing the canonical incident for the same immutable correlation
            # prevents an engine upgrade from duplicating the economic loss while
            # still allowing a replacement correlation to open a new finding.
            existing = session.scalar(
                select(FraudAlert)
                .join(
                    FraudRuleVersion,
                    FraudRuleVersion.id == FraudAlert.fraud_rule_version_id,
                )
                .join(FraudRule, FraudRule.id == FraudRuleVersion.fraud_rule_id)
                .where(
                    FraudRule.code == finding.rule_code,
                    FraudAlert.transaction_id == finding.transaction_id,
                    FraudAlert.correlation_id == correlation.id,
                    FraudAlert.is_canonical.is_(True),
                )
                .order_by(FraudAlert.opened_at.desc(), FraudAlert.id.desc())
                .limit(1)
            )
        if existing is not None:
            reference_evidence_inserted = FraudWorker._append_primary_document_reference_evidence(
                session, existing, finding, loaded_by_id
            )
            # A job re-inclusion only clears the analysis exclusion and rewinds the
            # correlation worker.  Reopen a previously justified alert solely when
            # this exact finding has just been reproduced by the current engines and
            # its latest transition was the audited job exclusion.  Other historical
            # or superseded findings remain closed.
            latest = session.scalar(
                select(FraudAlertHistory)
                .where(FraudAlertHistory.fraud_alert_id == existing.id)
                .order_by(FraudAlertHistory.sequence.desc())
                .limit(1)
                .with_for_update()
            )
            if (
                suppression is None
                and existing.status == "JUSTIFIED"
                and latest is not None
                and latest.event_type == "ALERT_JOB_EXCLUDED"
            ):
                now = datetime.now(UTC)
                previous_status = existing.status
                existing.status = "OPEN"
                existing.closed_at = None
                existing.updated_at = now
                existing.closure_reason = None
                exclusion_evidence = session.scalar(
                    select(FraudAlertEvidence)
                    .where(
                        FraudAlertEvidence.fraud_alert_id == existing.id,
                        FraudAlertEvidence.evidence_type
                        == "JOB_EXCLUDED_FROM_ANALYSIS",
                    )
                    .order_by(FraudAlertEvidence.sequence.desc())
                    .limit(1)
                )
                evidence_sequence = (
                    session.scalar(
                        select(func.max(FraudAlertEvidence.sequence)).where(
                            FraudAlertEvidence.fraud_alert_id == existing.id
                        )
                    )
                    or 0
                ) + 1
                session.add(
                    FraudAlertEvidence(
                        fraud_alert_id=existing.id,
                        sequence=evidence_sequence,
                        print_job_id=(
                            None if exclusion_evidence is None else exclusion_evidence.print_job_id
                        ),
                        evidence_type="JOB_REINCLUDED_FINDING_CONFIRMED",
                        summary="Finding nuovamente confermato dal ricalcolo dopo la riapertura",
                        evidence={
                            "kind": "job_reincluded_finding_confirmed",
                            "finding_key": finding_key,
                            "correlation_id": str(correlation.id),
                        },
                    )
                )
                history_sequence = latest.sequence + 1
                history_payload = {
                    "alert_id": str(existing.id),
                    "sequence": history_sequence,
                    "actor_user_id": None,
                    "event_type": "ALERT_AUTO_REOPENED_AFTER_JOB_REVIEW",
                    "previous_status": previous_status,
                    "new_status": "OPEN",
                    "note": None,
                    "reason": "Finding confermato dal ricalcolo corrente",
                    "occurred_at": now.isoformat(),
                    "previous_hash": latest.record_hash,
                }
                session.add(
                    FraudAlertHistory(
                        fraud_alert_id=existing.id,
                        sequence=history_sequence,
                        event_type="ALERT_AUTO_REOPENED_AFTER_JOB_REVIEW",
                        previous_status=previous_status,
                        new_status="OPEN",
                        reason="Finding confermato dal ricalcolo corrente",
                        occurred_at=now,
                        previous_record_hash=latest.record_hash,
                        record_hash=chained_hash(history_payload, latest.record_hash),
                    )
                )
                return False, 1 + reference_evidence_inserted
            return False, reference_evidence_inserted
        documents = [
            loaded_by_id[document_id].value
            for document_id in finding.document_ids
            if document_id in loaded_by_id
        ]
        serialized_evidence = finding.model_dump(mode="json")["evidence"]
        prebills = [item for item in documents if item.type.value == "PRE_BILL"]
        fiscals = [
            item
            for item in documents
            if item.type.value == "COMMERCIAL_DOCUMENT"
            and item.complete
            and (item.gross_total is not None or item.net_total is not None)
        ]
        original_amount = (
            prebills[-1].gross_total
            if prebills and prebills[-1].gross_total is not None
            else prebills[-1].net_total
            if prebills
            else None
        )
        final_amount = (
            sum(
                (
                    item.gross_total
                    if item.gross_total is not None
                    else item.net_total
                    if item.net_total is not None
                    else Decimal("0")
                )
                for item in fiscals
            )
            if fiscals
            else None
        )
        difference = (
            None
            if original_amount is None or final_amount is None
            else original_amount - final_amount
        )
        difference_percent = (
            None
            if difference is None or original_amount == 0
            else (difference / original_amount * Decimal("100")).quantize(Decimal("0.0001"))
        )
        if finding.rule_code == "MODIFICA_POST_PRECONTO":
            outcome = next(
                (
                    evidence
                    for evidence in serialized_evidence
                    if evidence.get("kind") == "post_prebill_economic_outcome"
                ),
                None,
            )
            if outcome is not None:
                # These values are generated by the deterministic fraud engine from
                # Decimal-backed correlation totals.  Persist the same economic
                # outcome even when no valid fiscal document exists (for example a
                # cancelled attempt followed by a room settlement).
                original_amount = Decimal(str(outcome["prebill_total"]))
                final_amount = Decimal(str(outcome["observed_final_total"]))
                difference = Decimal(str(outcome["difference_amount"]))
                difference_percent = Decimal(str(outcome["difference_percent"]))
        status = "JUSTIFIED" if suppression is not None else "OPEN"
        alert = FraudAlert(
            fraud_rule_version_id=rule_version.id,
            correlation_id=correlation.id,
            transaction_id=finding.transaction_id,
            finding_key=finding_key,
            severity=finding.severity.value,
            score=finding.score,
            status=status,
            description=finding.description,
            explanation=finding.explanation,
            original_amount=original_amount,
            final_amount=final_amount,
            difference_amount=difference,
            difference_percent=difference_percent,
            confidence=finding.confidence,
            closed_at=finding.opened_at if suppression is not None else None,
            closure_reason=(
                None
                if suppression is None
                else f"Whitelist {suppression.whitelist_id}: {suppression.reason}"
            ),
            opened_at=finding.opened_at,
        )
        session.add(alert)
        session.flush()
        for sequence, evidence in enumerate(serialized_evidence, start=1):
            candidate_id = evidence.get("document_id")
            try:
                document_id = UUID(candidate_id) if candidate_id else None
            except (TypeError, ValueError):
                document_id = None
            if document_id not in loaded_by_id:
                document_id = (
                    finding.document_ids[sequence - 1]
                    if sequence <= len(finding.document_ids)
                    and finding.document_ids[sequence - 1] in loaded_by_id
                    else None
                )
            loaded = loaded_by_id.get(document_id) if document_id is not None else None
            raw = (
                session.get(RawPayload, loaded.raw_payload_id)
                if loaded is not None and loaded.raw_payload_id is not None
                else None
            )
            session.add(
                FraudAlertEvidence(
                    fraud_alert_id=alert.id,
                    sequence=sequence,
                    document_id=document_id,
                    print_job_id=None if loaded is None else loaded.database_job_id,
                    raw_payload_id=None if raw is None else raw.id,
                    evidence_type=str(evidence.get("kind", "RULE_EVIDENCE"))[:64],
                    summary=finding.description,
                    evidence=evidence,
                    artifact_path=None if raw is None else raw.source_path,
                    artifact_sha256=None if raw is None else raw.sha256,
                )
            )
        reference_evidence_inserted = FraudWorker._append_primary_document_reference_evidence(
            session, alert, finding, loaded_by_id
        )
        history_payload = {
            "alert_id": str(alert.id),
            "sequence": 1,
            "actor_user_id": None,
            "event_type": "ALERT_SUPPRESSED" if suppression else "ALERT_OPENED",
            "previous_status": None,
            "new_status": status,
            "note": None,
            "reason": None if suppression is None else suppression.reason,
            "occurred_at": finding.opened_at.isoformat(),
            "previous_hash": ZERO_HASH,
        }
        session.add(
            FraudAlertHistory(
                fraud_alert_id=alert.id,
                sequence=1,
                event_type=history_payload["event_type"],
                new_status=status,
                reason=history_payload["reason"],
                occurred_at=finding.opened_at,
                previous_record_hash=ZERO_HASH,
                record_hash=chained_hash(history_payload, ZERO_HASH),
            )
        )
        return True, len(serialized_evidence) + reference_evidence_inserted


__all__ = ["FRAUD_ENGINE_VERSION", "FraudRunReport", "FraudWorker"]
