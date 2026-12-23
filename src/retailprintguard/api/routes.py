"""Versioned API routes with role checks and server-side pagination."""

import base64
import csv
import hashlib
import re
import tempfile
import time
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
from urllib.parse import quote
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import jwt
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from starlette.background import BackgroundTask

from retailprintguard import __version__
from retailprintguard.api.analyses import (
    AnalysisCreate,
    AnalysisError,
    AnalysisResultView,
    AnalysisService,
    AnalysisView,
)
from retailprintguard.api.auth import LoginThrottle, TokenService, constant_time_dummy_verify
from retailprintguard.api.discounts import DiscountPage
from retailprintguard.api.exports import (
    ExportCreate,
    ExportDocumentPage,
    ExportError,
    ExportService,
    ExportView,
)
from retailprintguard.api.reachability import DeviceReachabilityMonitor
from retailprintguard.api.repository import ApiRepository, BeeperConflict, RawArtifact
from retailprintguard.api.review_secret import ReviewSecretVerifier
from retailprintguard.api.schemas import (
    AlertUpdate,
    AlertView,
    AuditEntry,
    BeeperPattern,
    BeeperUpdate,
    BeeperView,
    DashboardTrafficTrend,
    DashboardView,
    DeviceView,
    DiagnosticsView,
    DocumentView,
    HealthView,
    ImportBatchView,
    JobReviewRequest,
    JobView,
    LoginRequest,
    OrderView,
    Page,
    RoleName,
    RuleView,
    SearchHit,
    SessionView,
    TokenResponse,
    TransactionView,
    UserPrincipal,
)
from retailprintguard.render.pdf import (
    PDF_RENDERER_VERSION,
    DocumentRenderError,
    render_document_pdf,
)
from retailprintguard.render.text import document_text_export

bearer = HTTPBearer(auto_error=False)
_DOWNLOAD_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@")


def _safe_download_name(value: str) -> str:
    result = _DOWNLOAD_NAME_RE.sub("_", value).strip("._")
    return result[:191] or "evidence.bin"


def _csv_safe(value: object) -> object:
    if isinstance(value, str) and (
        value.lstrip().startswith(_CSV_FORMULA_PREFIXES) or value.startswith(("\t", "\r", "\n"))
    ):
        return "'" + value
    return value


def _content_digest(payload: bytes) -> str:
    digest = base64.b64encode(hashlib.sha256(payload).digest()).decode("ascii")
    return f"sha-256=:{digest}:"


def _stream_bytes(payload: bytes, *, chunk_size: int = 64 * 1024) -> Any:
    view = memoryview(payload)
    for offset in range(0, len(view), chunk_size):
        yield bytes(view[offset : offset + chunk_size])


def _utc_period(
    period_from: datetime | None,
    period_to: datetime | None,
) -> tuple[datetime | None, datetime | None]:
    """Validate a half-open, timezone-aware interval and normalize it to UTC."""

    for label, value in (("from", period_from), ("to", period_to)):
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise HTTPException(
                status_code=422,
                detail=f"Il parametro {label} deve includere il fuso orario",
            )
    normalized_from = period_from.astimezone(UTC) if period_from is not None else None
    normalized_to = period_to.astimezone(UTC) if period_to is not None else None
    if (
        normalized_from is not None
        and normalized_to is not None
        and normalized_to <= normalized_from
    ):
        raise HTTPException(
            status_code=422,
            detail="Il parametro to deve essere successivo a from",
        )
    return normalized_from, normalized_to


def _alert_filters(
    severity: str | None = None,
    rule: str | None = None,
    alert_status: str | None = Query(default=None, alias="status"),
    device_id: str | None = None,
    operator_code: str | None = None,
    view: Literal["operational", "archive", "all"] | None = None,
    period_from: Annotated[datetime | None, Query(alias="from")] = None,
    period_to: Annotated[datetime | None, Query(alias="to")] = None,
    sort_by: Literal[
        "occurred_at", "opened_at", "rule_code", "severity", "score",
        "description", "status", "confidence",
    ] = "opened_at",
    sort_dir: Literal["asc", "desc"] = "desc",
) -> dict[str, Any]:
    start, end = _utc_period(period_from, period_to)
    return {
        "severity": severity, "rule": rule, "status": alert_status,
        "device_id": device_id, "operator_code": operator_code, "view": view,
        "from": start, "to": end, "sort_by": sort_by, "sort_dir": sort_dir,
    }


class ApiContext:
    def __init__(
        self,
        repository: ApiRepository,
        tokens: TokenService,
        throttle: LoginThrottle,
        review_secret: ReviewSecretVerifier | None = None,
        review_throttle: LoginThrottle | None = None,
        reachability_monitor: DeviceReachabilityMonitor | None = None,
        export_service: ExportService | None = None,
        device_additional_ports: dict[str, tuple[int, ...]] | None = None,
        analysis_service: AnalysisService | None = None,
    ) -> None:
        self.repository = repository
        self.tokens = tokens
        self.throttle = throttle
        self.review_secret = review_secret or ReviewSecretVerifier(None)
        self.review_throttle = review_throttle or LoginThrottle(limit=5, delay_seconds=2)
        self.reachability_monitor = reachability_monitor
        self.export_service = export_service
        self.analysis_service = analysis_service
        self.device_additional_ports = dict(device_additional_ports or {})


def create_router(context: ApiContext) -> APIRouter:
    router = APIRouter(prefix="/api/v1")

    def repository() -> ApiRepository:
        return context.repository

    def current_user(
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ) -> UserPrincipal:
        if credentials is None or credentials.scheme.lower() != "bearer":
            raise HTTPException(status_code=401, detail="Autenticazione richiesta")
        try:
            principal = context.tokens.decode(credentials.credentials)
        except (jwt.InvalidTokenError, ValueError):
            raise HTTPException(status_code=401, detail="Token non valido o scaduto") from None
        if not principal.active:
            raise HTTPException(status_code=403, detail="Utente disabilitato")
        return principal

    def roles(*allowed: RoleName) -> Any:
        def dependency(user: Annotated[UserPrincipal, Depends(current_user)]) -> UserPrincipal:
            if not set(user.roles).intersection(allowed):
                raise HTTPException(status_code=403, detail="Permessi insufficienti")
            return user

        return dependency

    AnyUser = Annotated[UserPrincipal, Depends(current_user)]
    Reviewer = Annotated[
        UserPrincipal,
        Depends(roles(RoleName.ADMIN, RoleName.AUDITOR, RoleName.OPERATOR)),
    ]
    Auditor = Annotated[UserPrincipal, Depends(roles(RoleName.ADMIN, RoleName.AUDITOR))]
    Admin = Annotated[UserPrincipal, Depends(roles(RoleName.ADMIN))]

    def audit(
        request: Request,
        repo: ApiRepository,
        actor: UserPrincipal | None,
        action: str,
        entity_type: str,
        entity_id: str | None = None,
        **metadata: Any,
    ) -> None:
        repo.append_audit(
            AuditEntry(
                actor_id=actor.id if actor else None,
                action=action,
                entity_type=entity_type,
                entity_id=entity_id,
                correlation_id=request.state.correlation_id,
                occurred_at=datetime.now(UTC),
                metadata=metadata,
            )
        )

    def artifact_response(
        request: Request,
        repo: ApiRepository,
        user: UserPrincipal,
        artifact: RawArtifact,
        *,
        action: str,
        entity_type: str,
        entity_id: UUID,
        preview_bytes: int | None = None,
    ) -> StreamingResponse:
        computed_sha256 = hashlib.sha256(artifact.content).hexdigest()
        if computed_sha256 != artifact.sha256:
            audit(
                request,
                repo,
                user,
                "EVIDENCE_INTEGRITY_FAILURE",
                entity_type,
                str(entity_id),
                stored_sha256=artifact.sha256,
                computed_sha256=computed_sha256,
            )
            raise HTTPException(status_code=409, detail="Integrità dell'evidenza non verificata")
        content = artifact.content if preview_bytes is None else artifact.content[:preview_bytes]
        audit(
            request,
            repo,
            user,
            action,
            entity_type,
            str(entity_id),
            sha256=computed_sha256,
            bytes=len(content),
            preview=preview_bytes is not None,
        )
        filename = _safe_download_name(artifact.filename)
        return StreamingResponse(
            _stream_bytes(content),
            media_type=artifact.media_type,
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Content-Digest": _content_digest(content),
                "X-Checksum-SHA256": hashlib.sha256(content).hexdigest(),
                "Content-Length": str(len(content)),
            },
        )

    def analyses() -> AnalysisService:
        if context.analysis_service is None:
            raise HTTPException(status_code=503, detail="Rianalisi non configurata")
        return context.analysis_service

    @router.post("/analyses", response_model=AnalysisView, status_code=202, tags=["analyses"])
    def create_analysis(request: Request, body: AnalysisCreate, user: Auditor) -> AnalysisView:
        try:
            result = analyses().create(body, user)
        except AnalysisError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        audit(request, context.repository, user, "ANALYSIS_REQUESTED", "analysis", str(result.id),
              scope="all_history", total_jobs=result.total_jobs,
              input_sha256=result.input_metadata["input_sha256"])
        return result

    @router.get("/analyses", response_model=Page[AnalysisView], tags=["analyses"])
    def list_analyses(
        _: Auditor,
        limit: Annotated[int, Query(ge=1, le=100)] = 25,
        offset: Annotated[int, Query(ge=0, le=1000000)] = 0,
    ) -> Page[AnalysisView]:
        items, total = analyses().history(limit=limit, offset=offset)
        return Page(items=items, total=total, limit=limit, offset=offset)

    @router.get("/analyses/{analysis_id}", response_model=AnalysisView, tags=["analyses"])
    def get_analysis(analysis_id: UUID, _: Auditor) -> AnalysisView:
        result = analyses().get(analysis_id)
        if result is None:
            raise HTTPException(status_code=404, detail="Rianalisi non trovata")
        return result

    @router.post(
        "/analyses/{analysis_id}/retry", response_model=AnalysisView,
        status_code=202, tags=["analyses"],
    )
    def retry_analysis(request: Request, analysis_id: UUID, user: Auditor) -> AnalysisView:
        try:
            result = analyses().retry(analysis_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail="Rianalisi non trovata") from exc
        except AnalysisError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        audit(request, context.repository, user, "ANALYSIS_RETRIED", "analysis", str(analysis_id))
        return result

    @router.get(
        "/analyses/{analysis_id}/results",
        response_model=Page[AnalysisResultView], tags=["analyses"],
    )
    def analysis_results(
        analysis_id: UUID, _: Auditor,
        limit: Annotated[int, Query(ge=1, le=100)] = 25,
        offset: Annotated[int, Query(ge=0, le=1000000)] = 0,
        period_from: Annotated[datetime | None, Query(alias="from")] = None,
        period_to: Annotated[datetime | None, Query(alias="to")] = None,
        device_id: Annotated[str | None, Query(max_length=64)] = None,
        kind: Literal["employee_30", "generic_30", "other"] | None = None,
        reconciliation: Literal["verified", "unverified"] | None = None,
        with_discounts: bool = False,
    ) -> Page[AnalysisResultView]:
        period_from, period_to = _utc_period(period_from, period_to)
        try:
            items, total = analyses().results(
                analysis_id, limit=limit, offset=offset, period_from=period_from,
                period_to=period_to, device_id=device_id, kind=kind, reconciliation=reconciliation,
                with_discounts=with_discounts,
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail="Rianalisi non trovata") from exc
        except AnalysisError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return Page(items=items, total=total, limit=limit, offset=offset)

    @router.get("/analyses/{analysis_id}/download", tags=["analyses"])
    def download_analysis(
        request: Request, analysis_id: UUID, user: Auditor,
        format: Literal["json", "csv"] = "json",
    ) -> StreamingResponse:
        try:
            payload = analyses().download(analysis_id, format=format)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail="Rianalisi non trovata") from exc
        except AnalysisError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        checksum = hashlib.sha256(payload).hexdigest()
        audit(
            request, context.repository, user, "ANALYSIS_DOWNLOADED", "analysis", str(analysis_id),
              format=format, sha256=checksum, bytes=len(payload))
        return StreamingResponse(_stream_bytes(payload),
            media_type="application/json" if format == "json" else "text/csv; charset=utf-8",
            headers={"Content-Disposition": (
                f'attachment; filename="RetailPrintGuard_rianalisi_{analysis_id}.{format}"'),
                     "Content-Length": str(len(payload)), "X-Checksum-SHA256": checksum,
                     "Cache-Control": "no-store"})

    def exports() -> ExportService:
        if context.export_service is None:
            raise HTTPException(status_code=503, detail="Esportazioni non configurate")
        return context.export_service

    @router.post("/exports", response_model=ExportView, status_code=202, tags=["exports"])
    def create_export(request: Request, body: ExportCreate, user: Auditor) -> ExportView:
        try:
            result = exports().create(body, user)
        except ExportError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        audit(
            request, context.repository, user, "EXPORT_REQUESTED", "export", str(result.id),
            date_from=body.date_from.isoformat() if body.date_from else None,
            date_to=body.date_to.isoformat() if body.date_to else None,
            scope=body.scope, document_scope=body.document_scope,
            device_ids=body.device_ids, total_documents=result.total_documents,
        )
        return result

    @router.get("/exports", response_model=Page[ExportView], tags=["exports"])
    def list_exports(
        _: Auditor,
        limit: Annotated[int, Query(ge=1, le=100)] = 25,
        offset: Annotated[int, Query(ge=0, le=1000000)] = 0,
    ) -> Page[ExportView]:
        items, total = exports().history(limit=limit, offset=offset)
        return Page(items=items, total=total, limit=limit, offset=offset)

    @router.get("/exports/{export_id}", response_model=ExportView, tags=["exports"])
    def get_export(export_id: UUID, _: Auditor) -> ExportView:
        result = exports().get(export_id)
        if result is None:
            raise HTTPException(status_code=404, detail="Richiesta non trovata")
        return result

    @router.get(
        "/exports/{export_id}/documents", response_model=ExportDocumentPage, tags=["exports"]
    )
    def export_documents(
        request: Request, export_id: UUID, user: Auditor,
        limit: Annotated[int, Query(ge=1, le=100)] = 25,
        offset: Annotated[int, Query(ge=0, le=1000000)] = 0,
    ) -> ExportDocumentPage:
        try:
            result = exports().archive_documents(export_id, limit=limit, offset=offset)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail="Richiesta non trovata") from exc
        except ExportError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        audit(
            request, context.repository, user, "EXPORT_CONTENTS_VIEWED", "export", str(export_id),
            limit=limit, offset=offset, total=result.total, legacy=result.legacy,
        )
        return result

    @router.get("/exports/{export_id}/documents/{sequence}/pdf", tags=["exports"])
    def preview_export_pdf(
        request: Request, export_id: UUID, sequence: int, user: Auditor,
    ) -> StreamingResponse:
        try:
            document, payload = exports().archive_pdf(export_id, sequence)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail="PDF non trovato nell'archivio") from exc
        except ExportError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        audit(
            request, context.repository, user, "EXPORT_PDF_PREVIEWED", "export", str(export_id),
            archive_sequence=sequence, document_id=str(document.document_id),
            sha256=document.pdf_sha256, bytes=len(payload),
        )
        return StreamingResponse(_stream_bytes(payload), media_type="application/pdf", headers={
            "Content-Disposition": (
                f'inline; filename="documento_{sequence}.pdf"; '
                f"filename*=UTF-8''{quote(document.filename, safe='')}"
            ),
            "Content-Length": str(len(payload)),
            "X-Checksum-SHA256": document.pdf_sha256,
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        })

    @router.get("/exports/{export_id}/download", tags=["exports"])
    def download_export(request: Request, export_id: UUID, user: Auditor) -> StreamingResponse:
        try:
            result, stream = exports().open_archive(export_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail="Richiesta non trovata") from exc
        except ExportError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        try:
            audit(
                request, context.repository, user, "EXPORT_DOWNLOADED", "export", str(export_id),
                sha256=result.archive_sha256, bytes=result.archive_bytes,
            )
        except Exception:
            stream.close()
            raise

        def chunks() -> Any:
            try:
                while block := stream.read(64 * 1024):
                    yield block
            finally:
                stream.close()

        return StreamingResponse(chunks(), media_type="application/zip", headers={
            "Content-Disposition": f'attachment; filename="{result.archive_filename}"',
            "Content-Length": str(result.archive_bytes),
            "X-Checksum-SHA256": str(result.archive_sha256),
            "Cache-Control": "no-store",
        })

    @router.post("/auth/login", response_model=TokenResponse, tags=["auth"])
    def login(
        request: Request, body: LoginRequest, repo: Annotated[ApiRepository, Depends(repository)]
    ) -> TokenResponse:
        client_ip = request.client.host if request.client else "unknown"
        retry_after = context.throttle.retry_after(client_ip, body.username)
        if retry_after > 0:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Troppi tentativi; riprovare più tardi",
                headers={"Retry-After": str(max(1, int(retry_after)))},
            )
        user = repo.authenticate(body.username, body.password)
        if user is None or not user.active:
            constant_time_dummy_verify(body.password)
            context.throttle.failure(client_ip, body.username)
            raise HTTPException(status_code=401, detail="Credenziali non valide")
        context.throttle.success(client_ip, body.username)
        audit(request, repo, user, "AUTH_LOGIN", "user", str(user.id))
        return TokenResponse(
            access_token=context.tokens.issue(user),
            expires_in=context.tokens.expires_in,
            user=user,
        )

    @router.get("/auth/me", response_model=UserPrincipal, tags=["auth"])
    def me(user: AnyUser) -> UserPrincipal:
        return user

    @router.get("/dashboard", response_model=DashboardView, tags=["dashboard"])
    def dashboard(
        _: AnyUser,
        repo: Annotated[ApiRepository, Depends(repository)],
        period_from: Annotated[datetime | None, Query(alias="from")] = None,
        period_to: Annotated[datetime | None, Query(alias="to")] = None,
    ) -> DashboardView:
        normalized_from, normalized_to = _utc_period(period_from, period_to)
        result = repo.dashboard(filters={"from": normalized_from, "to": normalized_to})
        if context.reachability_monitor is None:
            return result
        counts = context.reachability_monitor.counts()
        if counts is None:
            return result
        return result.model_copy(update={"devices_online": counts[0], "devices_offline": counts[1]})

    @router.get(
        "/dashboard/traffic-trend",
        response_model=DashboardTrafficTrend,
        tags=["dashboard"],
    )
    def dashboard_traffic_trend(
        _: AnyUser,
        repo: Annotated[ApiRepository, Depends(repository)],
        period_from: Annotated[datetime | None, Query(alias="from")] = None,
        period_to: Annotated[datetime | None, Query(alias="to")] = None,
        timezone: Annotated[str, Query(min_length=1, max_length=64)] = "Europe/Rome",
    ) -> DashboardTrafficTrend:
        normalized_from, normalized_to = _utc_period(period_from, period_to)
        try:
            ZoneInfo(timezone)
        except (ValueError, ZoneInfoNotFoundError) as exc:
            raise HTTPException(status_code=422, detail="Fuso orario non valido") from exc
        return repo.dashboard_traffic_trend(
            filters={"from": normalized_from, "to": normalized_to},
            timezone=timezone,
        )

    @router.get("/discounts", response_model=DiscountPage, tags=["documents"])
    def discounts(
        _: AnyUser,
        repo: Annotated[ApiRepository, Depends(repository)],
        period_from: Annotated[datetime | None, Query(alias="from")] = None,
        period_to: Annotated[datetime | None, Query(alias="to")] = None,
        device_id: str | None = None,
        kind: Literal["all", "employee_30", "generic_30", "other"] = "all",
        reconciliation: Literal["all", "verified", "review"] = "all",
        limit: Annotated[int, Query(ge=1, le=200)] = 25,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> DiscountPage:
        normalized_from, normalized_to = _utc_period(period_from, period_to)
        return repo.list_discounts(limit=limit, offset=offset, filters={
            "from": normalized_from, "to": normalized_to, "device_id": device_id,
            "kind": kind, "reconciliation": reconciliation,
        })

    def beeper_audit(
        request: Request, actor: UserPrincipal, action: str, device_id: str
    ) -> AuditEntry:
        return AuditEntry(
            actor_id=actor.id, action=action, entity_type="device", entity_id=device_id,
            correlation_id=request.state.correlation_id, occurred_at=datetime.now(UTC),
        )

    @router.get("/devices/beepers", tags=["devices"])
    def beepers(_: Admin) -> list[BeeperView]:
        return context.repository.list_beepers()

    @router.put("/devices/{device_id}/beeper", tags=["devices"])
    def update_beeper(
        device_id: str, body: BeeperUpdate, request: Request, user: Admin
    ) -> BeeperView:
        entry = beeper_audit(request, user, "BEEPER_UPDATE", device_id)
        try:
            return context.repository.update_beeper(device_id, body, entry)
        except LookupError:
            raise HTTPException(404, "Stampante comande non disponibile") from None
        except BeeperConflict:
            raise HTTPException(409, "Configurazione aggiornata da un altro utente") from None

    @router.post("/devices/{device_id}/beeper/test", tags=["devices"])
    def test_beeper(
        device_id: str, body: BeeperPattern, request: Request, user: Admin
    ) -> dict[str, str]:
        repo = context.repository
        entry = beeper_audit(request, user, "BEEPER_TEST_REQUESTED", device_id)
        try:
            test_id = repo.request_beeper_test(device_id, body, entry)
        except LookupError:
            raise HTTPException(404, "Stampante comande non disponibile") from None
        except BeeperConflict:
            raise HTTPException(
                429, "Attendi 5 secondi tra le prove sulla stessa stampante"
            ) from None
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            result = repo.beeper_test_status(device_id, test_id)
            if result == "sent":
                return {"status": "sent"}
            if result == "failed":
                raise HTTPException(502, "Invio del comando alla stampante fallito")
            if result not in {"queued", "sending"}:
                break
            time.sleep(0.15)
        raise HTTPException(503, "Invio non confermato. Controlla lo stato del parser.")

    @router.get("/devices", response_model=list[DeviceView], tags=["devices"])
    def devices(
        _: AnyUser, repo: Annotated[ApiRepository, Depends(repository)]
    ) -> list[DeviceView]:
        result = [
            item.model_copy(update={
                "additional_ports": list(context.device_additional_ports[item.id]),
            })
            if item.id in context.device_additional_ports else item
            for item in repo.list_devices()
        ]
        if context.reachability_monitor is None:
            return result
        snapshots = context.reachability_monitor.snapshots()
        return [
            item.model_copy(
                update={
                    "online": snapshots[item.id].online,
                    "reachability_checked_at": snapshots[item.id].checked_at,
                    "reachability_error": snapshots[item.id].error,
                }
            )
            if item.id in snapshots
            else item
            for item in result
        ]

    @router.get(
        "/system/diagnostics",
        response_model=DiagnosticsView,
        tags=["system"],
    )
    def diagnostics(
        _: AnyUser, repo: Annotated[ApiRepository, Depends(repository)]
    ) -> DiagnosticsView:
        result = repo.diagnostics()
        return result.model_copy(update={"database": repo.database_health()})

    @router.get("/sessions", response_model=Page[SessionView], tags=["sessions"])
    def sessions(
        _: AnyUser,
        repo: Annotated[ApiRepository, Depends(repository)],
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
        offset: Annotated[int, Query(ge=0)] = 0,
        device_id: str | None = None,
    ) -> Page[SessionView]:
        items, total = repo.list_sessions(
            limit=limit, offset=offset, filters={"device_id": device_id}
        )
        return Page(items=items, total=total, limit=limit, offset=offset)

    @router.get("/jobs", response_model=Page[JobView], tags=["jobs"])
    def jobs(
        _: AnyUser,
        repo: Annotated[ApiRepository, Depends(repository)],
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
        offset: Annotated[int, Query(ge=0)] = 0,
        device_id: str | None = None,
        job_status: str | None = Query(default=None, alias="status"),
        incomplete: bool | None = None,
        include_technical: bool = False,
        review_state: str | None = None,
        period_from: Annotated[datetime | None, Query(alias="from")] = None,
        period_to: Annotated[datetime | None, Query(alias="to")] = None,
    ) -> Page[JobView]:
        normalized_from, normalized_to = _utc_period(period_from, period_to)
        items, total = repo.list_jobs(
            limit=limit,
            offset=offset,
            filters={
                "device_id": device_id,
                "status": job_status,
                "incomplete": incomplete,
                "include_technical": include_technical,
                "review_state": review_state,
                "from": normalized_from,
                "to": normalized_to,
            },
        )
        return Page(items=items, total=total, limit=limit, offset=offset)

    @router.post("/jobs/{job_id}/review", response_model=JobView, tags=["jobs"])
    def review_job(
        job_id: UUID,
        body: JobReviewRequest,
        request: Request,
        user: Admin,
        repo: Annotated[ApiRepository, Depends(repository)],
    ) -> JobView:
        if not context.review_secret.configured:
            raise HTTPException(
                status_code=503,
                detail="Password di conferma revisione non configurata",
            )
        client_ip = request.client.host if request.client else "unknown"
        throttle_identity = f"job-review:{user.username}"
        retry_after = context.review_throttle.retry_after(client_ip, throttle_identity)
        if retry_after > 0:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Troppi tentativi; riprovare più tardi",
                headers={"Retry-After": str(max(1, int(retry_after)))},
            )
        if not context.review_secret.verify(body.confirmation_password):
            context.review_throttle.failure(client_ip, throttle_identity)
            raise HTTPException(status_code=403, detail="Password di conferma non valida")
        context.review_throttle.success(client_ip, throttle_identity)
        try:
            result = repo.review_job(
                job_id,
                body,
                user,
                correlation_id=request.state.correlation_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        if result is None:
            raise HTTPException(status_code=404, detail="Job non trovato")
        return result

    @router.get("/sessions/{session_id}/raw", tags=["sessions"])
    def session_raw(
        session_id: UUID,
        request: Request,
        user: Auditor,
        repo: Annotated[ApiRepository, Depends(repository)],
        direction: Literal["request", "response"] = "request",
    ) -> StreamingResponse:
        artifact = repo.get_session_raw(session_id, direction=direction)
        if artifact is None:
            raise HTTPException(
                status_code=404,
                detail=f"Flusso RAW {direction} della sessione non disponibile",
            )
        return artifact_response(
            request,
            repo,
            user,
            artifact,
            action="SESSION_RAW_DOWNLOAD",
            entity_type="proxy_session",
            entity_id=session_id,
        )

    @router.get("/jobs/{job_id}/raw", tags=["jobs"])
    def job_raw(
        job_id: UUID,
        request: Request,
        user: Auditor,
        repo: Annotated[ApiRepository, Depends(repository)],
        direction: Literal["request", "response"] = "request",
    ) -> StreamingResponse:
        artifact = repo.get_job_raw(job_id, direction=direction)
        if artifact is None:
            raise HTTPException(
                status_code=404,
                detail=f"Payload RAW {direction} del job non disponibile",
            )
        return artifact_response(
            request,
            repo,
            user,
            artifact,
            action="JOB_RAW_DOWNLOAD",
            entity_type="print_job",
            entity_id=job_id,
        )

    @router.get("/documents", response_model=Page[DocumentView], tags=["documents"])
    def documents(
        _: AnyUser,
        repo: Annotated[ApiRepository, Depends(repository)],
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        offset: Annotated[int, Query(ge=0)] = 0,
        sort_by: Literal[
            "document_time", "captured_at", "type", "references",
            "device", "total", "status", "confidence",
        ] = "captured_at",
        sort_dir: Literal["asc", "desc"] = "asc",
        document_type: str | None = Query(default=None, alias="type"),
        exclude_type: str | None = None,
        include_technical: bool = False,
        document_scope: Literal["complete", "partial", "all"] = "all",
        device_id: str | None = None,
        order_code: str | None = None,
        external_document_code: str | None = None,
        external_document_code_suffix: str | None = None,
        commercial_reference_code: str | None = None,
        period_from: Annotated[datetime | None, Query(alias="from")] = None,
        period_to: Annotated[datetime | None, Query(alias="to")] = None,
    ) -> Page[DocumentView]:
        normalized_from, normalized_to = _utc_period(period_from, period_to)
        items, total = repo.list_documents(
            limit=limit,
            offset=offset,
            filters={
                "type": document_type,
                "exclude_type": exclude_type,
                "include_technical": include_technical,
                "document_scope": document_scope,
                "device_id": device_id,
                "order_code": order_code,
                "external_document_code": external_document_code,
                "external_document_code_suffix": external_document_code_suffix,
                "commercial_reference_code": commercial_reference_code,
                "from": normalized_from,
                "to": normalized_to,
                "sort_by": sort_by,
                "sort_dir": sort_dir,
            },
        )
        return Page(items=items, total=total, limit=limit, offset=offset)

    @router.get("/documents/{document_id}", response_model=DocumentView, tags=["documents"])
    def document(
        document_id: UUID, _: AnyUser, repo: Annotated[ApiRepository, Depends(repository)]
    ) -> DocumentView:
        result = repo.get_document(document_id)
        if result is None:
            raise HTTPException(status_code=404, detail="Documento non trovato")
        return result

    @router.get("/documents/{document_id}/raw", tags=["documents"])
    def document_raw(
        document_id: UUID,
        request: Request,
        user: Auditor,
        repo: Annotated[ApiRepository, Depends(repository)],
        direction: Literal["request", "response", "source"] = "request",
        preview_bytes: Annotated[int | None, Query(ge=1, le=65_536)] = None,
    ) -> StreamingResponse:
        artifact = repo.get_document_raw(document_id, direction=direction)
        if artifact is None:
            raise HTTPException(
                status_code=404,
                detail=f"Payload originale {direction} non trovato",
            )
        return artifact_response(
            request,
            repo,
            user,
            artifact,
            action="RAW_DOWNLOAD",
            entity_type="document",
            entity_id=document_id,
            preview_bytes=preview_bytes,
        )

    @router.get("/documents/{document_id}/txt", tags=["documents"])
    def document_txt(
        document_id: UUID,
        request: Request,
        user: Auditor,
        repo: Annotated[ApiRepository, Depends(repository)],
    ) -> StreamingResponse:
        result = repo.get_document(document_id)
        if result is None:
            raise HTTPException(status_code=404, detail="Documento non trovato")
        if not result.normalized_text:
            raise HTTPException(status_code=404, detail="Derivato TXT non disponibile")
        payload = document_text_export(result).encode("utf-8")
        artifact = RawArtifact(
            payload,
            f"{document_id}.txt",
            hashlib.sha256(payload).hexdigest(),
            media_type="text/plain; charset=utf-8",
        )
        return artifact_response(
            request,
            repo,
            user,
            artifact,
            action="TXT_DOWNLOAD",
            entity_type="document",
            entity_id=document_id,
        )

    @router.get("/documents/{document_id}/json", tags=["documents"])
    def document_json(
        document_id: UUID,
        request: Request,
        user: Auditor,
        repo: Annotated[ApiRepository, Depends(repository)],
    ) -> StreamingResponse:
        result = repo.get_document(document_id)
        if result is None:
            raise HTTPException(status_code=404, detail="Documento non trovato")
        payload = (
            result.model_dump_json(indent=2, exclude={
                "receipt_preview", "pdf_filename", "pdf_category", "pdf_reason_code",
                "pdf_policy_version",
            }) + "\n"
        ).encode("utf-8")
        artifact = RawArtifact(
            payload,
            f"{document_id}.json",
            hashlib.sha256(payload).hexdigest(),
            media_type="application/json; charset=utf-8",
        )
        return artifact_response(
            request,
            repo,
            user,
            artifact,
            action="JSON_DOWNLOAD",
            entity_type="document",
            entity_id=document_id,
        )

    @router.get("/documents/{document_id}/pdf", tags=["documents"])
    def document_pdf(
        document_id: UUID,
        request: Request,
        user: Auditor,
        repo: Annotated[ApiRepository, Depends(repository)],
    ) -> StreamingResponse:
        result = repo.get_document(document_id)
        if result is None:
            raise HTTPException(status_code=404, detail="Documento non trovato")
        if result.pdf_category == "excluded":
            raise HTTPException(
                status_code=409,
                detail="Questa evidenza non contiene un documento stampabile; "
                "i dati originali restano consultabili.",
            )
        try:
            payload = render_document_pdf(result)
        except DocumentRenderError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        artifact = RawArtifact(
            payload,
            result.pdf_filename,
            hashlib.sha256(payload).hexdigest(),
            media_type="application/pdf",
        )
        response = artifact_response(
            request,
            repo,
            user,
            artifact,
            action="PDF_DOWNLOAD",
            entity_type="document",
            entity_id=document_id,
        )
        response.headers["X-RetailPrintGuard-Renderer"] = PDF_RENDERER_VERSION
        response.headers["X-RetailPrintGuard-Document-Scope"] = result.pdf_category
        return response

    @router.get("/orders", response_model=Page[OrderView], tags=["orders"])
    def orders(
        _: AnyUser,
        repo: Annotated[ApiRepository, Depends(repository)],
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        offset: Annotated[int, Query(ge=0)] = 0,
        table_code: str | None = None,
        order_code: str | None = None,
    ) -> Page[OrderView]:
        items, total = repo.list_orders(
            limit=limit, offset=offset, filters={"table_code": table_code, "order_code": order_code}
        )
        return Page(items=items, total=total, limit=limit, offset=offset)

    @router.get("/transactions", response_model=Page[TransactionView], tags=["transactions"])
    def transactions(
        _: AnyUser,
        repo: Annotated[ApiRepository, Depends(repository)],
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        offset: Annotated[int, Query(ge=0)] = 0,
        table_code: str | None = None,
        order_code: str | None = None,
        operator_code: str | None = None,
        minimum_difference: Decimal | None = None,
        operational_economic_only: bool = False,
        reduction_only: bool = False,
        period_from: Annotated[datetime | None, Query(alias="from")] = None,
        period_to: Annotated[datetime | None, Query(alias="to")] = None,
    ) -> Page[TransactionView]:
        normalized_from, normalized_to = _utc_period(period_from, period_to)
        items, total = repo.list_transactions(
            limit=limit,
            offset=offset,
            filters={
                "table_code": table_code,
                "order_code": order_code,
                "operator_code": operator_code,
                "minimum_difference": minimum_difference,
                "operational_economic_only": operational_economic_only,
                "reduction_only": reduction_only,
                "from": normalized_from,
                "to": normalized_to,
            },
        )
        return Page(items=items, total=total, limit=limit, offset=offset)

    @router.get(
        "/transactions/{transaction_id}", response_model=TransactionView, tags=["transactions"]
    )
    def transaction(
        transaction_id: UUID, _: AnyUser, repo: Annotated[ApiRepository, Depends(repository)]
    ) -> TransactionView:
        result = repo.get_transaction(transaction_id)
        if result is None:
            raise HTTPException(status_code=404, detail="Transazione non trovata")
        return result

    @router.get("/alerts/export.csv", tags=["alerts"])
    def export_alerts(
        request: Request,
        user: Auditor,
        repo: Annotated[ApiRepository, Depends(repository)],
        filters: Annotated[dict[str, Any], Depends(_alert_filters)],
    ) -> StreamingResponse:
        # Finish the database snapshot and record the actual row count before download.
        buffer = tempfile.SpooledTemporaryFile(  # noqa: SIM115 - closed after HTTP streaming
            max_size=1024 * 1024, mode="w+", newline="", encoding="utf-8"
        )
        try:
            buffer.write("\ufeff")
            writer = csv.writer(buffer)
            writer.writerow([
                "id", "regola", "severita", "punteggio", "stato", "aperto_il", "descrizione",
                "confidenza", "data_transazione",
            ])
            count = 0
            for row in repo.alert_export_rows(filters=filters):
                writer.writerow([
                    value.isoformat() if isinstance(value, datetime) else _csv_safe(value)
                    for value in row
                ])
                count += 1
            buffer.seek(0)
            audit(request, repo, user, "ALERT_EXPORT", "fraud_alert", count=count)
            return StreamingResponse(
                iter(lambda: buffer.read(64 * 1024), ""),
                media_type="text/csv; charset=utf-8",
                headers={"Content-Disposition": 'attachment; filename="alert-antifrode.csv"'},
                background=BackgroundTask(buffer.close),
            )
        except BaseException:
            buffer.close()
            raise

    @router.get("/alerts", response_model=Page[AlertView], tags=["alerts"])
    def alerts(
        _: AnyUser,
        repo: Annotated[ApiRepository, Depends(repository)],
        filters: Annotated[dict[str, Any], Depends(_alert_filters)],
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> Page[AlertView]:
        items, total = repo.list_alerts(limit=limit, offset=offset, filters=filters)
        return Page(items=items, total=total, limit=limit, offset=offset)

    @router.get("/alerts/{alert_id}", response_model=AlertView, tags=["alerts"])
    def alert(
        alert_id: UUID, _: AnyUser, repo: Annotated[ApiRepository, Depends(repository)]
    ) -> AlertView:
        result = repo.get_alert(alert_id)
        if result is None:
            raise HTTPException(status_code=404, detail="Alert non trovato")
        return result

    @router.patch("/alerts/{alert_id}", response_model=AlertView, tags=["alerts"])
    def update_alert(
        alert_id: UUID,
        body: AlertUpdate,
        request: Request,
        user: Reviewer,
        repo: Annotated[ApiRepository, Depends(repository)],
    ) -> AlertView:
        result = repo.update_alert(alert_id, body, user)
        if result is None:
            raise HTTPException(status_code=404, detail="Alert non trovato")
        audit(request, repo, user, "ALERT_UPDATE", "fraud_alert", str(alert_id), status=body.status)
        return result

    @router.get("/rules", response_model=list[RuleView], tags=["rules"])
    def rules(_: AnyUser, repo: Annotated[ApiRepository, Depends(repository)]) -> list[RuleView]:
        return list(repo.list_rules())

    @router.patch("/rules/{code}", response_model=RuleView, tags=["rules"])
    def toggle_rule(
        code: str,
        enabled: bool,
        request: Request,
        user: Admin,
        repo: Annotated[ApiRepository, Depends(repository)],
    ) -> RuleView:
        result = repo.set_rule_enabled(code, enabled, user)
        if result is None:
            raise HTTPException(status_code=404, detail="Regola non trovata")
        audit(request, repo, user, "RULE_TOGGLE", "fraud_rule", code, enabled=enabled)
        return result

    @router.get("/search", response_model=Page[SearchHit], tags=["search"])
    def search(
        _: AnyUser,
        repo: Annotated[ApiRepository, Depends(repository)],
        q: Annotated[str | None, Query(min_length=2, max_length=200)] = None,
        table_code: Annotated[str | None, Query(min_length=1, max_length=128)] = None,
        room_number: Annotated[str | None, Query(min_length=1, max_length=32)] = None,
        document_code: Annotated[str | None, Query(min_length=1, max_length=128)] = None,
        settlement: Literal["ROOM_CHARGE", "CASH", "CARD"] | None = None,
        associated: bool = True,
        time_basis: Literal["captured", "issued"] = "captured",
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        offset: Annotated[int, Query(ge=0)] = 0,
        period_from: Annotated[datetime | None, Query(alias="from")] = None,
        period_to: Annotated[datetime | None, Query(alias="to")] = None,
        include_technical: bool = False,
    ) -> Page[SearchHit]:
        normalized_from, normalized_to = _utc_period(period_from, period_to)
        query = (q or "").strip()
        criteria = {
            "table_code": table_code.strip() if table_code is not None else None,
            "room_number": room_number.strip() if room_number is not None else None,
            "document_code": document_code.strip() if document_code is not None else None,
            "settlement": settlement,
        }
        if (q is not None and len(query) < 2) or "" in criteria.values():
            raise HTTPException(status_code=422, detail="Controlla i criteri di ricerca")
        if not (query or any(criteria.values()) or normalized_from or normalized_to):
            raise HTTPException(status_code=422, detail="Indica un testo, un filtro o un periodo")
        items, total = repo.search(
            query=query,
            limit=limit,
            offset=offset,
            filters={
                **criteria,
                "associated": associated,
                "time_basis": time_basis,
                "from": normalized_from,
                "to": normalized_to,
                "include_technical": include_technical,
            },
        )
        return Page(items=items, total=total, limit=limit, offset=offset)

    @router.get("/imports", response_model=Page[ImportBatchView], tags=["imports"])
    def imports(
        _: Reviewer,
        repo: Annotated[ApiRepository, Depends(repository)],
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> Page[ImportBatchView]:
        items, total = repo.list_imports(limit=limit, offset=offset)
        return Page(items=items, total=total, limit=limit, offset=offset)

    @router.get("/system/health", response_model=HealthView, tags=["system"])
    def health(repo: Annotated[ApiRepository, Depends(repository)]) -> HealthView:
        database = repo.database_health()
        spool = repo.spool_health() if database == "ok" else "unknown"
        overall = "ok" if database == "ok" and spool == "ok" else "degraded"
        return HealthView(
            status=overall,
            version=__version__,
            database=database,
            spool=spool,
            timestamp=datetime.now(UTC),
        )

    return router
