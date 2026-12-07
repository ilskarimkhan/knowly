"""Content-free operational degradation alerts for queues, worker heartbeats, DB pool, and AI providers."""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable

_log = logging.getLogger("knowly.ops_alerts")

_MAX_PROVIDERS = 64
_lock = threading.Lock()
_provider_stats: dict[str, dict[str, Any]] = {}
_alert_hooks: list[Callable[[dict[str, Any]], Any]] = []


def record_provider_outcome(provider: str, ok: bool, *, error_code: str = "") -> None:
    """Records provider success/failure outcome without storing payloads or PII."""
    clean = str(provider or "").strip().lower()[:40]
    if not clean:
        return
    now = time.time()
    with _lock:
        if clean not in _provider_stats and len(_provider_stats) >= _MAX_PROVIDERS:
            oldest_key = min(
                _provider_stats, key=lambda k: _provider_stats[k].get("last_updated_at", 0.0)
            )
            _provider_stats.pop(oldest_key, None)
        entry = _provider_stats.setdefault(
            clean,
            {
                "consecutive_errors": 0,
                "total_errors": 0,
                "last_error_code": "",
                "last_updated_at": now,
            },
        )
        if ok:
            entry["consecutive_errors"] = 0
            entry["last_error_code"] = ""
        else:
            entry["consecutive_errors"] += 1
            entry["total_errors"] += 1
            entry["last_error_code"] = str(error_code or "error")[:40]
        entry["last_updated_at"] = now


def reset_provider_health() -> None:
    """Resets in-memory provider health counters (for test isolation)."""
    with _lock:
        _provider_stats.clear()


def provider_health_snapshot() -> dict[str, dict[str, Any]]:
    """Returns a shallow copy of provider error streak metrics."""
    with _lock:
        return {k: dict(v) for k, v in _provider_stats.items()}


def register_alert_hook(hook: Callable[[dict[str, Any]], Any]) -> None:
    """Registers a synchronous callback invoked when `evaluate_alerts(..., emit=True)` fires."""
    with _lock:
        if hook not in _alert_hooks:
            _alert_hooks.append(hook)


def clear_alert_hooks() -> None:
    with _lock:
        _alert_hooks.clear()


def evaluate_alerts(
    *,
    queues: dict[str, Any] | None = None,
    worker: dict[str, Any] | None = None,
    worker_required: bool = False,
    db_snapshot: dict[str, Any] | None = None,
    providers: dict[str, dict[str, Any]] | None = None,
    emit: bool = False,
) -> list[dict[str, Any]]:
    """Evaluates degradation thresholds across queues, worker heartbeats, DB, and providers."""
    alerts: list[dict[str, Any]] = []

    # 1. Queue depth & backpressure alerts
    if isinstance(queues, dict):
        for group_key in ("lanes", "classes"):
            group = queues.get(group_key) or {}
            if not isinstance(group, dict):
                continue
            for name, stats in group.items():
                util = float(stats.get("utilization") or 0.0)
                if util >= 0.95:
                    alerts.append(
                        {
                            "code": "QUEUE_SATURATED",
                            "severity": "critical",
                            "component": f"queue:{group_key}:{name}",
                            "detail": f"utilization={util:.3f}",
                        }
                    )
                elif util >= 0.75:
                    alerts.append(
                        {
                            "code": "QUEUE_PRESSURE_HIGH",
                            "severity": "warning",
                            "component": f"queue:{group_key}:{name}",
                            "detail": f"utilization={util:.3f}",
                        }
                    )

    # 2. Worker heartbeat & lane freshness alerts
    if isinstance(worker, dict):
        instances = worker.get("instances") or {}
        stale = int(instances.get("stale") or 0)
        degraded = int(instances.get("degraded") or 0)
        latest = worker.get("latest") or {}
        hb_age = latest.get("heartbeat_age_seconds") if isinstance(latest, dict) else None
        hb_ttl = float(worker.get("heartbeat_ttl_seconds") or 30)

        if worker_required and worker.get("status") != "ready":
            alerts.append(
                {
                    "code": "WORKER_UNAVAILABLE",
                    "severity": "critical",
                    "component": "worker",
                    "detail": f"status={worker.get('status')}",
                }
            )
        if stale > 0 or degraded > 0:
            alerts.append(
                {
                    "code": "WORKER_STALE",
                    "severity": "critical" if worker_required else "warning",
                    "component": "worker",
                    "detail": f"stale={stale},degraded={degraded}",
                }
            )
        elif hb_age is not None and float(hb_age) >= 0.7 * hb_ttl:
            alerts.append(
                {
                    "code": "WORKER_STALE",
                    "severity": "warning",
                    "component": "worker",
                    "detail": f"heartbeat_age_seconds={hb_age}",
                }
            )

    # 3. Database timeout / lock / pool exhaustion errors
    if isinstance(db_snapshot, dict):
        err_map = db_snapshot.get("timeout_errors_since_process_start") or {}
        if isinstance(err_map, dict):
            total_db_errs = sum(int(v) for v in err_map.values() if isinstance(v, (int, float)))
            if total_db_errs >= 5:
                alerts.append(
                    {
                        "code": "DB_TIMEOUT_ERRORS",
                        "severity": "critical",
                        "component": "database",
                        "detail": f"total_timeout_errors={total_db_errs}",
                    }
                )
            elif total_db_errs > 0:
                alerts.append(
                    {
                        "code": "DB_TIMEOUT_ERRORS",
                        "severity": "warning",
                        "component": "database",
                        "detail": f"total_timeout_errors={total_db_errs}",
                    }
                )

    # 4. External AI / service provider error streaks
    prov_source = providers if providers is not None else provider_health_snapshot()
    if isinstance(prov_source, dict):
        for prov_name, stats in prov_source.items():
            streak = int(stats.get("consecutive_errors") or 0)
            if streak >= 5:
                alerts.append(
                    {
                        "code": "PROVIDER_ERROR_STREAK",
                        "severity": "critical",
                        "component": f"provider:{prov_name}",
                        "detail": f"consecutive_errors={streak}",
                    }
                )
            elif streak >= 3:
                alerts.append(
                    {
                        "code": "PROVIDER_ERROR_STREAK",
                        "severity": "warning",
                        "component": f"provider:{prov_name}",
                        "detail": f"consecutive_errors={streak}",
                    }
                )

    if emit and alerts:
        with _lock:
            hooks = list(_alert_hooks)
        for alert in alerts:
            _log.warning(
                "ops_alert code=%s severity=%s component=%s detail=%s",
                alert["code"],
                alert["severity"],
                alert["component"],
                alert["detail"],
            )
            for hook in hooks:
                try:
                    hook(dict(alert))
                except Exception:
                    pass

    return alerts
