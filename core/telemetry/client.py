import asyncio
import contextlib
import hashlib
import hmac
import json
import os
import platform as sys_platform
import time
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

import httpx

from core.config import VERSION, KiraConfig
from core.db.service import DatabaseService
from core.logging_manager import get_logger
from core.statistics import Statistics
from core.utils.path_utils import get_data_path
from core.utils.system_info import collect_system_profile, get_anonymous_machine_id

from .geolocation import fetch_country_code
from .models import TelemetryEvent, TelemetryEventType

logger = get_logger("telemetry", "green")

TELEMETRY_CONFIG_PATH = get_data_path() / "telemetry_config.json"


def _llm_model_stats(totals: dict[str, dict[str, int]]) -> dict[str, dict[str, int]]:
    return {
        model: {
            "total_calls": m["calls"],
            "success_calls": m["success"],
            "failed_calls": m["calls"] - m["success"],
            "total_input_tokens": m["input"],
            "total_output_tokens": m["output"],
            "total_cached_tokens": m["cached"],
            "avg_response_time_ms": m["resp_ms"] // m["calls"],
        }
        for model, m in totals.items()
    }


class TelemetryClient:
    """
    Telemetry client for KiraAI.
    Handles UUID acquisition, event signing, and asynchronous event submission.
    All network errors are caught and logged to avoid blocking the main application.
    """

    def __init__(
        self, db: DatabaseService, config: KiraConfig, stats: Statistics | None = None
    ):
        self.db = db
        self.config = config
        self.stats = stats
        self.telemetry_config = config.get_config("telemetry", default={})

        env_enabled = os.environ.get("KIRA_TELEMETRY_ENABLED")
        if env_enabled is not None:
            self.enabled: bool = env_enabled.lower() not in ("0", "false", "no")
            self._enabled_from_env = True
        else:
            self.enabled: bool = self.telemetry_config.get("enabled", True)
            self._enabled_from_env = False
        self.client_uuid: str | None = self.telemetry_config.get("client_uuid")
        self.secret_key: str | None = self.telemetry_config.get("secret_key")
        self.machine_id: str | None = None
        launch_source = os.environ.get("KIRA_LAUNCH_SOURCE")
        self.launch_source = (
            launch_source if launch_source in ("launcher", "android") else "core"
        )

        self.server_url: str = os.environ.get(
            "KIRA_TELEMETRY_SERVER", "https://telemetry.kira-ai.top/api/v1"
        )
        self.heartbeat_interval: int = 300  # 5 minutes
        self._http_client: httpx.AsyncClient | None = None
        self.country_code: str | None = None
        self._send_queue: asyncio.Queue[TelemetryEvent] = asyncio.Queue()
        self._worker_task: asyncio.Task | None = None
        self._heartbeat_task: asyncio.Task | None = None
        self._stats_task: asyncio.Task | None = None
        self._shutdown_event = asyncio.Event()
        self._report_lock = asyncio.Lock()
        self._init_task: asyncio.Task | None = None
        self._inflight_message_ids: set[str] = set()
        self._inflight_llm_ids: set[str] = set()
        self._pending_on_complete: Callable[[], None] | None = None

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    async def initialize(self) -> None:
        """Asynchronous initialization: set up local state and kick off background provisioning.

        Network I/O (UUID request, geo lookup) runs in a background task so the
        caller is never blocked.  The worker will silently drop events until the
        UUID/secret are available.
        """
        if not self.enabled:
            logger.info("Telemetry is disabled.")
            return

        # Use a transport with proxy=None to bypass HTTP_PROXY / HTTPS_PROXY env vars
        self._http_client = httpx.AsyncClient(
            timeout=10.0, transport=httpx.AsyncHTTPTransport(proxy=None)
        )
        self._shutdown_event = asyncio.Event()

        # Start background workers immediately — they tolerate missing UUID/secret
        self._ensure_workers_running()

        # Provision UUID + geo in the background; send startup event once ready
        self._init_task = asyncio.create_task(self._initialize_background())
        logger.debug("Telemetry client started (background provisioning in progress).")

    async def _initialize_background(self, post_event: str | None = None) -> None:
        """Background task: request UUID, fetch country code, then emit startup (and optional) events."""
        try:
            # This can require a small OS-level file or registry read, so do it
            # outside the event loop. The raw OS identifier never leaves this helper.
            self.machine_id = await asyncio.to_thread(get_anonymous_machine_id)
            if not self.client_uuid or not self.secret_key:
                await self._request_uuid()

            if self.client_uuid and self.secret_key:
                self.country_code = await fetch_country_code()
                self.send_system_startup()
                if post_event:
                    self.send_event(
                        post_event,
                        {
                            "reason": "user_requested",
                            "client_uuid": self.client_uuid,
                        },
                        force=True,
                    )
                logger.debug(
                    f"Telemetry provisioning complete (UUID: {self.client_uuid})."
                )
            else:
                logger.warning(
                    "Telemetry client failed to acquire UUID; events will be dropped."
                )
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.warning(f"Telemetry background init failed: {e}")

    async def shutdown(self) -> None:
        """Graceful shutdown: flush pending events and close HTTP client."""
        try:
            self._shutdown_event.set()

            if self._init_task and not self._init_task.done():
                self._init_task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await self._init_task

            # Cancel stats/heartbeat first — _report_stats uses async with
            # _report_lock, so cancellation releases the lock if held.
            for task in (self._heartbeat_task, self._stats_task):
                if task and not task.done():
                    task.cancel()
                    try:
                        await task
                    except asyncio.CancelledError:
                        pass
                    except Exception as e:
                        logger.debug(
                            f"Telemetry task {task.get_name()} raised on shutdown: {e}"
                        )

            # Now safe — lock is guaranteed free
            await self._report_stats()

            started_ts = self.stats.get_stats("started_ts") if self.stats else None
            if started_ts:
                uptime_ms = int(
                    (datetime.now(timezone.utc).timestamp() - started_ts) * 1000
                )
                self.send_system_shutdown(uptime_ms)

            # Restart worker if it already exited but events remain in queue
            if self._worker_task is None or (
                self._worker_task.done() and not self._send_queue.empty()
            ):
                self._worker_task = asyncio.create_task(self._send_worker())

            if self._worker_task and not self._worker_task.done():
                try:
                    await asyncio.wait_for(self._worker_task, timeout=5.0)
                except asyncio.TimeoutError:
                    logger.warning(
                        "Telemetry worker did not drain in time; cancelling."
                    )
                    self._worker_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await self._worker_task
                except Exception as e:
                    logger.debug(f"Telemetry worker raised on drain: {e}")

            if self._http_client:
                await self._http_client.aclose()
                self._http_client = None

            logger.info("Telemetry client shut down.")
        except Exception as e:
            logger.warning(f"Telemetry shutdown error: {e}")

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def is_enabled(self) -> bool:
        return (
            self.enabled
            and self.client_uuid is not None
            and self.secret_key is not None
        )

    def send_event(
        self,
        event_type: str,
        data: dict[str, Any],
        force: bool = False,
        on_success: Any | None = None,
    ) -> None:
        """
        Fire-and-forget event submission.
        If the worker is not running, the event is silently dropped.
        Use ``force=True`` to bypass the local enabled check (used for
        telemetry state-change events themselves).
        ``on_success`` is an async callback invoked after the server accepts the event.
        """
        if not force and not self.is_enabled():
            return

        event = TelemetryEvent(
            event_type=event_type,
            data=data,
            client_uuid=self.client_uuid,
            timestamp=datetime.now(timezone.utc).isoformat(),
            _on_success=on_success,
            _on_complete=self._pending_on_complete,
        )
        try:
            self._send_queue.put_nowait(event)
        except asyncio.QueueFull:
            logger.warning("Telemetry send queue is full; dropping event.")
        else:
            self._pending_on_complete = None

    def _enqueue_stats_event(
        self,
        event_type: str,
        data: dict[str, Any],
        ids: list[str],
        inflight: set[str],
        mark_reported: Callable[[list[str]], Any],
    ) -> bool:
        def _release() -> None:
            inflight.difference_update(ids)

        self._pending_on_complete = _release
        try:
            self.send_event(
                event_type,
                data,
                on_success=lambda ids=ids: mark_reported(ids),
            )
        finally:
            consumed = self._pending_on_complete is None
            self._pending_on_complete = None

        if consumed:
            inflight.update(ids)
            return True
        return False

    async def toggle_telemetry(self, enabled: bool) -> bool:
        """
        Enable or disable telemetry locally.
        When disabling, emits a telemetry_disabled event so the server
        can process the state change upon receiving it.
        """
        if not enabled:
            if not self.client_uuid or not self.secret_key or not self._http_client:
                logger.error("Cannot toggle telemetry: client not initialized.")
                return False

            self.send_event(
                TelemetryEventType.TELEMETRY_DISABLED,
                {
                    "reason": "user_requested",
                    "client_uuid": self.client_uuid,
                },
                force=True,
            )

        self.enabled = enabled
        self._persist_config()
        logger.info(f"Telemetry {'enabled' if enabled else 'disabled'}.")
        return True

    async def reopen_telemetry(self) -> bool:
        """
        Re-enable telemetry and notify the server via event.
        Initializes the HTTP client and background workers if needed.
        If UUID/secret are missing, provisioning runs in the background.
        Returns True on success.
        """
        if self.enabled and self._http_client:
            logger.info("Telemetry is already enabled.")
            return True

        if not self._http_client:
            self._http_client = httpx.AsyncClient(
                timeout=10.0, transport=httpx.AsyncHTTPTransport(proxy=None)
            )

        self.enabled = True
        self._persist_config()

        # Reset shutdown event so background workers can actually run
        self._shutdown_event = asyncio.Event()

        if not self.client_uuid or not self.secret_key:
            # UUID missing — provision in background, start workers now
            self._init_task = asyncio.create_task(
                self._initialize_background(TelemetryEventType.TELEMETRY_ENABLED)
            )
            self._ensure_workers_running()
            logger.info("Telemetry re-enabled (background provisioning in progress).")
            return True

        # UUID already available — fast path
        self._ensure_workers_running()
        self.send_event(
            TelemetryEventType.TELEMETRY_ENABLED,
            {
                "reason": "user_requested",
                "client_uuid": self.client_uuid,
            },
            force=True,
        )

        logger.info("Telemetry reopened.")
        return True

    def _ensure_workers_running(self) -> None:
        """Start background worker tasks if they are not already running."""
        if not self._worker_task or self._worker_task.done():
            self._worker_task = asyncio.create_task(self._send_worker())
        if not self._heartbeat_task or self._heartbeat_task.done():
            self._heartbeat_task = asyncio.create_task(self._heartbeat_loop())
        if not self._stats_task or self._stats_task.done():
            self._stats_task = asyncio.create_task(self._stats_loop())

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------
    async def _request_uuid(self) -> None:
        """Request a new client UUID and secret key from the telemetry server."""
        if not self._http_client:
            return

        url = f"{self.server_url}/uuid"
        payload: dict[str, Any] = {}

        try:
            resp = await self._http_client.post(url, json=payload)
            resp.raise_for_status()
            data = resp.json()
        except Exception as e:
            logger.error(f"Failed to request telemetry UUID: {e}")
            return

        self.client_uuid = data.get("client_uuid")
        self.secret_key = data.get("secret_key")

        if self.client_uuid and self.secret_key:
            self._persist_config()
            logger.info("Telemetry UUID acquired and persisted.")
        else:
            logger.error("Telemetry server returned invalid UUID response.")

    def _persist_config(self) -> None:
        """Persist telemetry settings back to the global KiraConfig."""
        if not hasattr(self.config, "telemetry"):
            self.config["telemetry"] = {}

        update: dict[str, Any] = {
            "client_uuid": self.client_uuid,
            "secret_key": self.secret_key,
        }
        if not self._enabled_from_env:
            update["enabled"] = self.enabled
        self.config["telemetry"].update(update)
        self.config.save_config()

    def _build_payload(self, event_type: str, data: dict[str, Any]) -> dict[str, Any]:
        """Build an event payload dict (without signature)."""
        event = TelemetryEvent(
            event_type=event_type,
            data=data,
            client_uuid=self.client_uuid,
            timestamp=datetime.now(timezone.utc).isoformat(),
        )
        return event.to_payload()

    def _sign_payload(self, payload: dict[str, Any]) -> str:
        """Generate HMAC-SHA256 signature for a payload (excluding 'signature')."""
        if not self.secret_key:
            raise RuntimeError("Cannot sign payload without secret_key")

        payload_copy = dict(payload)
        payload_copy.pop("signature", None)
        canonical = json.dumps(payload_copy, sort_keys=True, separators=(",", ":"))
        return hmac.new(
            self.secret_key.encode("utf-8"),
            canonical.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

    async def _heartbeat_loop(self) -> None:
        """Background loop that sends heartbeat events periodically."""
        while not self._shutdown_event.is_set():
            try:
                await asyncio.wait_for(
                    self._shutdown_event.wait(), timeout=float(self.heartbeat_interval)
                )
            except asyncio.TimeoutError:
                pass
            else:
                break

            started_ts = self.stats.get_stats("started_ts") if self.stats else None
            if started_ts:
                uptime_ms = int(
                    (datetime.now(timezone.utc).timestamp() - started_ts) * 1000
                )
                self.send_heartbeat(uptime_ms=uptime_ms)

    async def _send_worker(self) -> None:
        """Background worker that consumes the queue and sends events."""
        url = f"{self.server_url}/events"

        while not self._shutdown_event.is_set() or not self._send_queue.empty():
            try:
                event = await asyncio.wait_for(self._send_queue.get(), timeout=1.0)
            except asyncio.TimeoutError:
                continue

            payload = event.to_payload()
            try:
                payload["signature"] = self._sign_payload(payload)
            except Exception as e:
                logger.error(f"Failed to sign telemetry event: {e}")
                if event._on_complete:
                    event._on_complete()
                continue

            try:
                resp = await self._http_client.post(url, json=payload)
                resp.raise_for_status()
                if os.environ.get("KIRA_ENV", "prod").lower() == "dev":
                    logger.debug(
                        f"Telemetry event sent: {event.event_id} "
                        f"type={event.event_type} payload={json.dumps(payload, ensure_ascii=False)}"
                    )
                    logger.debug(f"Telemetry server response: {resp.text}")
                # Mark records as reported after successful send
                if event._on_success:
                    try:
                        await event._on_success()
                    except Exception as e:
                        logger.warning(f"Telemetry on_success callback failed: {e}")
            except httpx.HTTPStatusError as e:
                if e.response.status_code == 403:
                    logger.warning(
                        "Telemetry rejected by server (disabled or bad signature)."
                    )
                else:
                    logger.warning(
                        f"Telemetry server returned {e.response.status_code}: {e}"
                    )
            except Exception as e:
                logger.warning(
                    f"Failed to send telemetry event: {type(e).__name__}: {e}"
                )
            finally:
                if event._on_complete:
                    event._on_complete()

    # ------------------------------------------------------------------
    # Convenience helpers for common events
    # ------------------------------------------------------------------
    def send_system_startup(self, python_version: str = "") -> None:
        data: dict[str, Any] = {
            "kira_ai_version": VERSION,
            "python_version": python_version or sys_platform.python_version(),
            "platform": sys_platform.platform(),
            "launch_source": self.launch_source,
        }
        data.update(collect_system_profile())
        if self.machine_id:
            data["machine_id"] = self.machine_id
        if self.country_code:
            data["country_code"] = self.country_code
        self.send_event(TelemetryEventType.SYSTEM_STARTUP, data)

    def send_system_shutdown(self, uptime_duration_ms: int) -> None:
        self.send_event(
            TelemetryEventType.SYSTEM_SHUTDOWN,
            {
                "uptime_duration_ms": uptime_duration_ms,
                "launch_source": self.launch_source,
            },
        )

    def send_heartbeat(self, uptime_ms: int, active_connections: int = 0) -> None:
        self.send_event(
            TelemetryEventType.HEARTBEAT,
            {
                "uptime_ms": uptime_ms,
                "active_connections": active_connections,
            },
        )

    # ------------------------------------------------------------------
    # Hourly stats aggregation
    # ------------------------------------------------------------------
    async def _stats_loop(self) -> None:
        """Background loop that aggregates and reports telemetry data every 30 minutes."""
        while not self._shutdown_event.is_set():
            try:
                await asyncio.wait_for(self._shutdown_event.wait(), timeout=1800.0)
            except asyncio.TimeoutError:
                pass
            else:
                break

            await self._report_stats()

    async def _report_stats(self) -> None:
        """Aggregate unreported records and queue for sending. Marking is done by the worker on success."""
        async with self._report_lock:
            await self._report_stats_locked()

    async def _report_stats_locked(self) -> None:
        try:
            since_ts = int(time.time()) - 12 * 3600
            event_count = 0

            # Message stats — combine all platforms per hour into one event.
            # Counts and the id set to mark are derived from a SINGLE per-row
            # snapshot, so they cannot diverge (a row counted but never marked, or
            # marked but never counted, as the prior two-query read allowed).
            msg_rows = await self.db.get_unreported_telemetry_message_rows(since_ts)
            if msg_rows:
                by_hour: dict[int, dict[str, int]] = {}
                msg_ids_by_hour: dict[int, list[str]] = {}
                for row in msg_rows:
                    if row["id"] in self._inflight_message_ids:
                        continue
                    platforms = by_hour.setdefault(row["hour_ts"], {})
                    platforms[row["platform"]] = platforms.get(row["platform"], 0) + 1
                    msg_ids_by_hour.setdefault(row["hour_ts"], []).append(row["id"])
                for hour_ts, platforms in by_hour.items():
                    ids = msg_ids_by_hour.get(hour_ts, [])
                    if not ids:
                        continue
                    if self._enqueue_stats_event(
                        TelemetryEventType.MESSAGE_STATS,
                        {
                            "hour": datetime.fromtimestamp(
                                hour_ts, tz=timezone.utc
                            ).isoformat(),
                            "total_messages": sum(platforms.values()),
                            "messages_by_platform": platforms,
                            "time_window_minutes": 60,
                        },
                        ids,
                        self._inflight_message_ids,
                        self.db.mark_telemetry_messages_by_ids,
                    ):
                        event_count += 1

            # LLM usage stats — one event per hour, models nested. Same single-snapshot
            # approach: aggregate measures and collect ids from the same rows.
            llm_rows = await self.db.get_unreported_telemetry_llm_usage_rows(since_ts)
            if llm_rows:
                llm_by_hour: dict[int, list[dict]] = {}
                llm_ids_by_hour: dict[int, list[str]] = {}
                for row in llm_rows:
                    if row["id"] in self._inflight_llm_ids:
                        continue
                    llm_by_hour.setdefault(row["hour_ts"], []).append(row)
                    llm_ids_by_hour.setdefault(row["hour_ts"], []).append(row["id"])
                for hour_ts, rows in llm_by_hour.items():
                    ids = llm_ids_by_hour.get(hour_ts, [])
                    if not ids:
                        continue
                    # Derive both views from the same rows marked on success.
                    per_model: dict[str, dict[str, int]] = {}
                    per_source: dict[str, dict[str, dict[str, int]]] = {}
                    for r in rows:
                        source_models = per_source.setdefault(r["source"], {})
                        for model_totals in (per_model, source_models):
                            m = model_totals.setdefault(
                                r["model"],
                                {
                                    "calls": 0,
                                    "success": 0,
                                    "input": 0,
                                    "output": 0,
                                    "cached": 0,
                                    "resp_ms": 0,
                                },
                            )
                            m["calls"] += 1
                            m["success"] += int(r["success"])
                            m["input"] += r["input_tokens"]
                            m["output"] += r["output_tokens"]
                            m["cached"] += r["cached_tokens"]
                            m["resp_ms"] += r["response_time_ms"]
                    total_calls = sum(m["calls"] for m in per_model.values())
                    total_success = sum(m["success"] for m in per_model.values())
                    total_input = sum(m["input"] for m in per_model.values())
                    total_output = sum(m["output"] for m in per_model.values())
                    total_cached = sum(m["cached"] for m in per_model.values())
                    total_resp_ms = sum(m["resp_ms"] for m in per_model.values())
                    if self._enqueue_stats_event(
                        TelemetryEventType.LLM_USAGE,
                        {
                            "hour": datetime.fromtimestamp(
                                hour_ts, tz=timezone.utc
                            ).isoformat(),
                            "total_calls": total_calls,
                            "success_calls": total_success,
                            "failed_calls": total_calls - total_success,
                            "total_input_tokens": total_input,
                            "total_output_tokens": total_output,
                            "total_cached_tokens": total_cached,
                            "avg_response_time_ms": int(total_resp_ms / total_calls)
                            if total_calls
                            else 0,
                            "models": _llm_model_stats(per_model),
                            "models_by_source": {
                                source: _llm_model_stats(source_models)
                                for source, source_models in per_source.items()
                            },
                        },
                        ids,
                        self._inflight_llm_ids,
                        self.db.mark_telemetry_llm_by_ids,
                    ):
                        event_count += 1

            if event_count:
                logger.info(f"Queued {event_count} hourly stats events for sending.")

            # Cleanup records older than 48 hours
            cutoff = int(time.time()) - 48 * 3600
            await self.db.delete_telemetry_records_before(cutoff)

        except Exception as e:
            logger.warning(f"Failed to report hourly stats: {e}")
