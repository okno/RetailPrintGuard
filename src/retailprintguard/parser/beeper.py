"""Bounded, parser-side POS80 command beeper dispatch.

The ESC/POS decoder remains pure. This module provides a fast, OCR-free
classification pass plus an optional notification adapter used only by the
parser worker for POS kitchen orders.
"""

from __future__ import annotations

import logging
import os
import queue
import re
import socket
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime

from retailprintguard.common.domain import DocumentType
from retailprintguard.parser import escpos as escpos_parser

LOGGER = logging.getLogger("retailprintguard.parser.beeper")

# ESC ( A, payload length 5, function 97, fixed parameter n=100.
_BEEP_PREFIX = bytes((0x1B, 0x28, 0x41, 0x05, 0x00, 0x61, 0x64))
_POS_DEVICE_NUMBER = re.compile(r"^pos_0*(?P<number>[1-9][0-9]*)$")
_POS_DEVICE_SELECTOR = re.compile(r"^pos_[a-z0-9][a-z0-9_-]{0,59}$")
_RECENT_EVENT_LIMIT = 10_000


@dataclass(frozen=True, slots=True)
class _BeeperTrigger:
    enqueued_at: float
    generation: int


def is_complete_pos_command(payload: bytes, *, encoding: str = "cp858") -> bool:
    """Classify a complete POS command without invoking raster OCR.

    Reusing the bounded text/framing stages keeps notification semantics in
    lockstep with the versioned parser. Raster OCR is irrelevant to document
    type and must not delay the audible notification.
    """

    bounded = payload[: escpos_parser._MAX_INPUT_BYTES]
    for segment in escpos_parser._segments(bounded):
        if not segment.payload or not segment.cut_observed:
            continue
        lines, text, _warnings = escpos_parser._extract_lines(
            segment.payload,
            base_offset=segment.base_offset,
            default_encoding=encoding,
        )
        document_type, _evidence = escpos_parser._classify(text)
        semantic_lines, _metadata = escpos_parser._semantic_lines(lines, segment.base_offset)
        if any(line.quantity is not None and line.quantity < 0 for line in semantic_lines):
            document_type = DocumentType.ORDER_CHANGE
        if document_type is DocumentType.KITCHEN_ORDER:
            return True
    return False


def _environment_bool(environ: Mapping[str, str], name: str, default: bool) -> bool:
    raw = environ.get(name)
    if raw is None:
        return default
    normalized = raw.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be true or false")


def _environment_int(
    environ: Mapping[str, str],
    name: str,
    default: int,
    *,
    minimum: int,
    maximum: int,
) -> int:
    raw = environ.get(name)
    try:
        value = default if raw is None else int(raw, 10)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer") from exc
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return value


def _environment_float(
    environ: Mapping[str, str],
    name: str,
    default: float,
    *,
    minimum: float,
    maximum: float,
) -> float:
    raw = environ.get(name)
    try:
        value = default if raw is None else float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be numeric") from exc
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return value


def _environment_printer_selectors(
    environ: Mapping[str, str],
) -> frozenset[str] | None:
    raw = environ.get("RPG_POS_BEEPER_PRINTER")
    if raw is None or raw.strip().lower() == "all":
        return None
    if not raw.strip():
        raise ValueError("RPG_POS_BEEPER_PRINTER cannot be empty")
    result: set[str] = set()
    for item in raw.split(","):
        selector = item.strip().lower()
        if selector.isdecimal():
            number = int(selector, 10)
            if not 1 <= number <= 256:
                raise ValueError("beeper printer number must be between 1 and 256")
            selector = str(number)
        elif not _POS_DEVICE_SELECTOR.fullmatch(selector):
            raise ValueError("RPG_POS_BEEPER_PRINTER must contain POS numbers or device ids")
        if selector in result:
            raise ValueError("RPG_POS_BEEPER_PRINTER contains a duplicate selector")
        result.add(selector)
    return frozenset(result)


@dataclass(frozen=True, slots=True)
class PosBeeperConfiguration:
    """Validated parser-only configuration for the POS80 built-in beeper."""

    enabled: bool = False
    count: int = 3
    on_ms: int = 300
    off_ms: int = 200
    connect_timeout_seconds: float = 1.0
    queue_size_per_device: int = 64
    printer_selectors: frozenset[str] | None = None
    spool_poll_seconds: float = 0.1

    def __post_init__(self) -> None:
        if not 1 <= self.count <= 63:
            raise ValueError("beeper count must be between 1 and 63")
        for name, value in (("on_ms", self.on_ms), ("off_ms", self.off_ms)):
            if not 0 <= value <= 25_500:
                raise ValueError(f"beeper {name} must be between 0 and 25500 ms")
            if value % 100:
                raise ValueError(f"beeper {name} must be a multiple of 100 ms")
        if not 0.1 <= self.connect_timeout_seconds <= 10:
            raise ValueError("beeper connect timeout must be between 0.1 and 10 seconds")
        if not 1 <= self.queue_size_per_device <= 1_000:
            raise ValueError("beeper queue size must be between 1 and 1000")
        if not 0.05 <= self.spool_poll_seconds <= 1:
            raise ValueError("beeper spool poll interval must be between 0.05 and 1 seconds")

    @classmethod
    def from_environment(cls, environ: Mapping[str, str] | None = None) -> PosBeeperConfiguration:
        values = os.environ if environ is None else environ
        return cls(
            enabled=_environment_bool(values, "RPG_POS_BEEPER_ENABLED", False),
            count=_environment_int(values, "RPG_POS_BEEPER_COUNT", 3, minimum=1, maximum=63),
            on_ms=_environment_int(values, "RPG_POS_BEEPER_ON_MS", 300, minimum=0, maximum=25_500),
            off_ms=_environment_int(
                values, "RPG_POS_BEEPER_OFF_MS", 200, minimum=0, maximum=25_500
            ),
            connect_timeout_seconds=_environment_float(
                values,
                "RPG_POS_BEEPER_CONNECT_TIMEOUT_SECONDS",
                1.0,
                minimum=0.1,
                maximum=10,
            ),
            queue_size_per_device=_environment_int(
                values,
                "RPG_POS_BEEPER_QUEUE_SIZE_PER_DEVICE",
                64,
                minimum=1,
                maximum=1_000,
            ),
            printer_selectors=_environment_printer_selectors(values),
            spool_poll_seconds=_environment_float(
                values,
                "RPG_POS_BEEPER_SPOOL_POLL_SECONDS",
                0.1,
                minimum=0.05,
                maximum=1,
            ),
        )

    @property
    def command(self) -> bytes:
        return build_pos80_beep_command(self.count, self.on_ms, self.off_ms)

    @property
    def pattern_seconds(self) -> float:
        return self.count * (self.on_ms + self.off_ms) / 1000

    def selects(self, device_id: str) -> bool:
        """Match either a configured id (``pos_2``) or its numeric suffix (``2``)."""

        selectors = self.printer_selectors
        if selectors is None:
            return True
        normalized = device_id.strip().lower()
        if normalized in selectors:
            return True
        match = _POS_DEVICE_NUMBER.fullmatch(normalized)
        return bool(match and str(int(match.group("number"))) in selectors)

    def validate_selection(self, device_ids: Sequence[str]) -> None:
        selectors = self.printer_selectors
        if selectors is None:
            return
        unmatched = {
            selector
            for selector in selectors
            if not any(
                selector == device_id.lower()
                or (
                    (match := _POS_DEVICE_NUMBER.fullmatch(device_id.lower())) is not None
                    and selector == str(int(match.group("number")))
                )
                for device_id in device_ids
            )
        }
        if unmatched:
            raise ValueError("RPG_POS_BEEPER_PRINTER selects an unknown POS printer")


@dataclass(frozen=True, slots=True)
class PosBeeperTarget:
    device_id: str
    host: str
    port: int
    after_close: bool = False

    def __post_init__(self) -> None:
        if not self.device_id:
            raise ValueError("beeper device id cannot be empty")
        if not self.host:
            raise ValueError("beeper target host cannot be empty")
        if not 1 <= self.port <= 65_535:
            raise ValueError("beeper target port must be between 1 and 65535")


def build_pos80_beep_command(count: int = 3, on_ms: int = 300, off_ms: int = 200) -> bytes:
    """Build the documented POS80K ESC/POS beeper command without I/O."""

    configuration = PosBeeperConfiguration(count=count, on_ms=on_ms, off_ms=off_ms)
    return _BEEP_PREFIX + bytes(
        (configuration.count, configuration.on_ms // 100, configuration.off_ms // 100)
    )


def send_pos80_beep(target: PosBeeperTarget, payload: bytes, timeout: float) -> None:
    """Send one already validated command directly to the configured POS target."""

    with socket.create_connection((target.host, target.port), timeout=timeout) as connection:
        connection.settimeout(timeout)
        with suppress(OSError):
            connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        connection.sendall(payload)


class PosBeeperDispatcher:
    """Non-blocking bounded queues, isolated per POS target."""

    def __init__(
        self,
        configuration: PosBeeperConfiguration,
        targets: Sequence[PosBeeperTarget],
        *,
        sender: Callable[[PosBeeperTarget, bytes, float], None] = send_pos80_beep,
        managed: bool = False,
    ) -> None:
        self.configuration = configuration
        self._managed = managed
        self._sender = sender
        self._stop = threading.Event()
        self._targets: dict[str, PosBeeperTarget] = {}
        self._queues: dict[str, queue.Queue[_BeeperTrigger]] = {}
        self._threads: list[threading.Thread] = []
        self._recent_events: OrderedDict[tuple[str, str], None] = OrderedDict()
        self._state_lock = threading.Lock()
        if len(targets) > 256:
            raise ValueError("POS beeper supports at most 256 targets")
        for target in targets:
            if target.device_id in self._targets:
                raise ValueError(f"duplicate beeper target: {target.device_id}")
            self._targets[target.device_id] = target
            self._queues[target.device_id] = queue.Queue(
                maxsize=configuration.queue_size_per_device
            )
        if configuration.enabled and not self._targets:
            raise ValueError("POS beeper is enabled but no enabled POS targets exist")
        self._defaults = {
            device_id: configuration
            for device_id in self._targets
            if configuration.enabled and configuration.selects(device_id)
        }
        self._profiles = self._defaults
        self._generation = dict.fromkeys(self._targets, 0)
        self._closed_since = {
            device_id: datetime.now(UTC)
            for device_id, target in self._targets.items()
            if target.after_close
        }
        if configuration.enabled or managed:
            for device_id, target in self._targets.items():
                thread = threading.Thread(
                    target=self._run_device,
                    args=(target, self._queues[device_id]),
                    name=f"rpg-pos-beeper-{device_id}",
                    daemon=True,
                )
                thread.start()
                self._threads.append(thread)

    def set_profiles(self, profiles: Mapping[str, PosBeeperConfiguration]) -> None:
        """Replace device overrides atomically, retaining site defaults and deduplication."""

        if not self._managed:
            raise RuntimeError("live profiles require a managed dispatcher")
        active = self._defaults.copy()
        for device_id, profile in profiles.items():
            if device_id not in self._targets:
                continue
            if profile.enabled:
                active[device_id] = profile
            else:
                active.pop(device_id, None)
        with self._state_lock:
            # Pending orders must stay silent even after a rapid disable/re-enable.
            for device_id in self._profiles.keys() - active.keys():
                self._generation[device_id] += 1
            for device_id in active.keys() - self._profiles.keys():
                if device_id in self._closed_since:
                    self._closed_since[device_id] = datetime.now(UTC)
            self._profiles = active

    def after_close_since(self, device_id: str) -> datetime | None:
        """For post-close targets, return the beginning of the current enabled interval."""
        with self._state_lock:
            return self._closed_since.get(device_id)

    def send_test(self, device_id: str, pattern: PosBeeperConfiguration) -> bool:
        """Send a single explicit preview to a configured target without queuing an order."""

        target = self._targets.get(device_id)
        if target is None or self._stop.is_set():
            return False
        try:
            self._sender(target, pattern.command, self.configuration.connect_timeout_seconds)
        except Exception as exc:  # noqa: BLE001 - isolated notification boundary
            LOGGER.warning(
                "POS beeper test failed",
                extra={
                    "event": "pos_beeper_test_failed",
                    "device_id": device_id,
                    "error": type(exc).__name__,
                },
            )
            return False
        return True

    def enqueue(self, device_id: str, *, event_id: str | None = None) -> bool:
        """Queue one pattern without waiting; return false when it cannot be queued."""

        target_queue = self._queues.get(device_id)
        if target_queue is None:
            LOGGER.warning(
                "POS beeper target is not configured",
                extra={"event": "pos_beeper_target_missing", "device_id": device_id},
            )
            return False
        event_key: tuple[str, str] | None = None
        if event_id is not None:
            normalized_event = event_id.strip()
            if not normalized_event or len(normalized_event) > 256:
                raise ValueError("beeper event id must contain between 1 and 256 characters")
            event_key = (device_id, normalized_event)
        with self._state_lock:
            if device_id not in self._profiles or self._stop.is_set():
                return False
            # Both the watcher and the DB fallback use the proxy's UTC job directory
            # name. Never replay a closed order from before startup or re-enabling.
            since = self._closed_since.get(device_id)
            if since is not None and event_key is not None:
                stamp = event_key[1].partition("_")[0]
                if re.fullmatch(r"[0-9]{8}T[0-9]{12}Z", stamp) and stamp < since.strftime(
                    "%Y%m%dT%H%M%S%fZ"
                ):
                    return False
            if event_key is not None and event_key in self._recent_events:
                LOGGER.info(
                    "duplicate POS beeper event suppressed",
                    extra={
                        "event": "pos_beeper_duplicate_suppressed",
                        "device_id": device_id,
                    },
                )
                return False
            try:
                target_queue.put_nowait(
                    _BeeperTrigger(time.monotonic(), self._generation[device_id])
                )
            except queue.Full:
                LOGGER.warning(
                    "POS beeper queue is full; parser output remains valid",
                    extra={"event": "pos_beeper_queue_full", "device_id": device_id},
                )
                return False
            if event_key is not None:
                self._recent_events[event_key] = None
                while len(self._recent_events) > _RECENT_EVENT_LIMIT:
                    self._recent_events.popitem(last=False)
        LOGGER.info(
            "POS command beeper queued",
            extra={"event": "pos_beeper_queued", "device_id": device_id},
        )
        return True

    def supports(self, device_id: str) -> bool:
        with self._state_lock:
            return device_id in self._profiles and not self._stop.is_set()

    def drain(self, timeout: float) -> bool:
        """Wait bounded time for queued commands to reach their socket send boundary."""

        if timeout < 0:
            raise ValueError("beeper drain timeout cannot be negative")
        deadline = time.monotonic() + timeout
        while any(target_queue.unfinished_tasks for target_queue in self._queues.values()):
            if time.monotonic() >= deadline:
                return False
            time.sleep(min(0.01, max(0.0, deadline - time.monotonic())))
        return True

    def close(self, timeout: float = 2.0) -> None:
        """Stop dispatcher threads without delaying parser shutdown indefinitely."""

        self._stop.set()
        deadline = time.monotonic() + max(0.0, timeout)
        for thread in self._threads:
            thread.join(max(0.0, deadline - time.monotonic()))

    def _run_device(
        self, target: PosBeeperTarget, target_queue: queue.Queue[_BeeperTrigger]
    ) -> None:
        while not self._stop.is_set():
            try:
                trigger = target_queue.get(timeout=0.25)
            except queue.Empty:
                continue
            try:
                with self._state_lock:
                    profile = self._profiles.get(target.device_id)
                    if profile is None or trigger.generation != self._generation[target.device_id]:
                        continue
                command = profile.command
                self._sender(
                    target,
                    command,
                    self.configuration.connect_timeout_seconds,
                )
                LOGGER.info(
                    "POS command beeper sent",
                    extra={
                        "event": "pos_beeper_sent",
                        "device_id": target.device_id,
                        "metrics": {
                            "bytes": len(command),
                            "queue_delay_ms": round(
                                max(0.0, time.monotonic() - trigger.enqueued_at) * 1000,
                                3,
                            ),
                        },
                    },
                )
            except Exception as exc:  # noqa: BLE001 - isolated notification boundary
                LOGGER.warning(
                    "POS command beeper failed; parser output remains valid",
                    extra={
                        "event": "pos_beeper_failed",
                        "device_id": target.device_id,
                        "error": type(exc).__name__,
                    },
                )
            finally:
                target_queue.task_done()


__all__ = [
    "PosBeeperConfiguration",
    "PosBeeperDispatcher",
    "PosBeeperTarget",
    "build_pos80_beep_command",
    "is_complete_pos_command",
    "send_pos80_beep",
]
