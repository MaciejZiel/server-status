"""Builds the public JSON document from the sampler, the store and the checker."""

from __future__ import annotations

import math
import re
import time
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from .checker import PUBLIC_PREFIX, Checker
from .config import Downtime
from .host import HostSampler
from .store import DAY, Store

HOURLY_BUCKETS = 24
WEEK_BUCKETS = 28  # 6 h each

# What the public document may say about a failed check. Anything else becomes GENERIC_ERROR,
# so a message that carries a URL, host:port or path (e.g. from an older database row) never leaks.
GENERIC_ERROR = "unreachable"
KNOWN_ERRORS = frozenset(
    {"timeout", "connection refused", "connection reset", "dns error", "tls error", GENERIC_ERROR}
)
_HTTP_ERROR = re.compile(r"HTTP [1-5]\d\d")


def public_error(error: str) -> str:
    if error.startswith(PUBLIC_PREFIX):
        return PUBLIC_PREFIX + public_error(error.removeprefix(PUBLIC_PREFIX))
    if error in KNOWN_ERRORS or _HTTP_ERROR.fullmatch(error):
        return error
    return GENERIC_ERROR


def coverage(begin: float, size: float, gaps: list[tuple[float, float]]) -> float:
    """The share of [begin, begin + size) not covered by any of the gaps."""
    end = begin + size
    missing = sum(max(0.0, min(end, g_end) - max(begin, g_begin)) for g_begin, g_end in gaps)
    return round(max(0.0, 1 - missing / size), 2)


def merge(intervals: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Sorted, non-overlapping intervals covering the same time."""
    out: list[tuple[float, float]] = []
    for begin, end in sorted(intervals):
        if out and begin <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], end))
        else:
            out.append((begin, end))
    return out


def overlap(intervals: list[tuple[float, float]], begin: float, end: float) -> float:
    """Seconds of [begin, end) inside the (merged) intervals."""
    return sum(max(0.0, min(end, i_end) - max(begin, i_begin)) for i_begin, i_end in intervals)


def public_window(w: Downtime) -> dict[str, Any]:
    """A planned downtime window as published. The note is written by the owner to be public."""
    declared = w.declared_at if w.declared_at is not None else w.start
    return {
        "from": w.start,
        "until": w.until,
        "note": w.note,
        "declared_at": declared,
        # Declared only after it began: it may cover an outage that was not planned at all.
        "marked_afterwards": declared > w.start,
    }


def bar(bucket: tuple[int, int] | None, observed: float) -> dict[str, Any] | None:
    """One segment of an uptime bar.

    level: "up" with no failed check, "down" when at least half failed, else "partial". Failed checks
    are already confirmed by a retry, so a single one is a real (short) outage.
    coverage: the share of the bucket that checks observed. A server that was off for part of it
    recorded nothing, and the page draws that part as a gap instead of as uptime.
    """
    if bucket is None:
        return None
    checks, failed = bucket
    level = "up" if not failed else "down" if 2 * failed >= checks else "partial"
    return {"checks": checks, "failed": failed, "level": level, "coverage": observed}


def _round_to(value: object, step: int) -> int | None:
    if not isinstance(value, int | float):
        return None
    return int(max(0, min(100, step * round(value / step))))


def _percent(used: object, total: object) -> int | None:
    if not isinstance(used, int | float) or not isinstance(total, int | float) or total <= 0:
        return None
    return _round_to(100 * used / total, 5)


def public_host(snapshot: dict[str, Any]) -> dict[str, Any]:
    """The part of the host snapshot that is served: coarse figures only.

    Uptime is floored to the hour, load and usage are rounded to 5 %. Everything else the sampler
    collects (exact bytes, cores, load, network, power, temperature) is never published.
    """
    uptime = snapshot.get("uptime_s")
    cpu = snapshot.get("cpu") or {}
    mem = snapshot.get("memory") or {}
    disk = snapshot.get("storage") or {}
    return {
        "uptime_s": int(uptime // 3600 * 3600) if isinstance(uptime, int | float) else None,
        "cpu_percent": _round_to(cpu.get("percent"), 5),
        "memory_percent": _percent(mem.get("used"), mem.get("total")),
        "storage_percent": _percent(disk.get("used"), disk.get("total")),
    }


def _bytes(n: float) -> str:
    value = float(n)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or unit == "TiB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.2f} {unit}"
        value /= 1024
    raise AssertionError("unreachable")


def _rate(bps: float) -> str:
    return f"{_bytes(bps)}/s"


def _num(value: object) -> float | None:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else None


def _exact_percent(used: object, total: object) -> float | None:
    u, t = _num(used), _num(total)
    return round(100 * u / t, 1) if u is not None and t else None


def _usage_sub(block: dict[str, Any]) -> str:
    used, total = _num(block.get("used")), _num(block.get("total"))
    if used is None or total is None:
        return "unreadable"
    return f"{_bytes(used)} of {_bytes(total)} ({int(used):,} of {int(total):,} B)"


def admin_host(snapshot: dict[str, Any]) -> dict[str, Any]:
    """The full host snapshot for the administrator view, plus the cards the page draws from it."""
    cpu = snapshot.get("cpu") or {}
    mem = snapshot.get("memory") or {}
    disk = snapshot.get("storage") or {}
    power = snapshot.get("battery") or {}
    net = snapshot.get("network") or {}
    load = cpu.get("load")
    cores = cpu.get("cores")
    uptime = _num(snapshot.get("uptime_s"))

    if power:
        pct = _num(power.get("percent"))
        status = str(power.get("status", "unknown")).replace("_", " ")
        power_card: dict[str, Any] = {
            "label": "Power",
            "value": f"{pct:g}" if pct is not None else "n/a",
            "unit": "%" if pct is not None else "",
            "sub": f"battery, {status}",
            "pct": pct,
            "low": True,
        }
        temp = _num(power.get("temperature_c"))
        temp_card = {
            "label": "Temperature",
            "value": f"{temp:.1f}" if temp is not None else "n/a",
            "unit": "\u00b0C" if temp is not None else "",
            "sub": "battery sensor" if temp is not None else "unreadable",
        }
    else:
        power_card = {"label": "Power", "value": "n/a", "unit": "", "sub": "no reader available"}
        temp_card = {"label": "Temperature", "value": "n/a", "unit": "", "sub": "no reader available"}

    if isinstance(load, list) and load:
        load_card = {
            "label": "Load",
            "value": f"{load[0]:.2f}",
            "unit": "",
            "sub": " / ".join(f"{x:.2f}" for x in load) + (f" \u00b7 {cores} cores" if cores else ""),
        }
    else:
        load_card = {"label": "Load", "value": "n/a", "unit": "", "sub": "unreadable"}

    if not net:
        net_card = {"label": "Network", "value": "n/a", "unit": "", "sub": "not readable on this host"}
    elif net.get("rx_bps") is None:
        net_card = {"label": "Network", "value": "\u2026", "unit": "", "sub": "measuring"}
    else:
        net_card = {
            "label": "Network",
            "value": _rate(net["rx_bps"]),
            "unit": "down",
            "sub": f"{_rate(net['tx_bps'] or 0)} up",
        }

    return {
        "exact": True,
        "uptime_s": int(uptime) if uptime is not None else None,
        "cpu_percent": _num(cpu.get("percent")),
        "memory_percent": _exact_percent(mem.get("used"), mem.get("total")),
        "storage_percent": _exact_percent(disk.get("used"), disk.get("total")),
        "sub": {
            "cpu": f"{cores} cores" if cores else "core count unknown",
            "memory": _usage_sub(mem),
            "storage": _usage_sub(disk),
        },
        "extra": [power_card, temp_card, load_card, net_card],
        "raw": snapshot,
    }


class StatusBuilder:
    def __init__(
        self,
        title: str,
        sampler: HostSampler,
        checker: Checker,
        store: Store,
        check_interval: float,
        clock: Callable[[], float] = time.time,
        downtime: tuple[Downtime, ...] = (),
    ) -> None:
        self._title = title
        self._sampler = sampler
        self._checker = checker
        self._store = store
        self._interval = check_interval
        self._clock = clock
        # Checks closer together than this are continuous coverage; a longer silence means the status
        # server itself was not running, and a result that old is not shown as current. The next run
        # starts an interval after the last one ends, so slow services stretch the normal spacing.
        # A service checked at the start of one slow run and at the end of the next is two run times
        # plus the interval apart.
        self._max_gap = max(3 * check_interval, 120, check_interval + 2 * checker.worst_case_run())
        # The store remembers when each window was first seen, so one added after the fact says so.
        declared = store.sync_downtime([(w.service, w.start, w.until) for w in downtime], clock())
        self._downtime = tuple(replace(w, declared_at=d) for w, d in zip(downtime, declared, strict=True))

    def build(self) -> dict[str, Any]:
        """The public document."""
        return self._build(public_host, admin=False)

    def build_admin(self) -> dict[str, Any]:
        """The administrator document: full host data and the full text of failed checks."""
        return self._build(admin_host, admin=True)

    def _build(self, host: Callable[[dict[str, Any]], dict[str, Any]], admin: bool) -> dict[str, Any]:
        now = self._clock()
        services = [self._service(svc, now, admin) for svc in self._checker.services]
        up = sum(1 for s in services if s["state"] == "up")
        down = sum(1 for s in services if s["state"] == "down")
        # A service switched off on purpose is neither up nor down, and does not turn the banner red.
        paused = sum(1 for s in services if s["state"] == "paused")
        active = len(services) - paused
        if down:
            state = "down" if down == active else "degraded"
        elif active and up == active:
            state = "up"
        elif services and paused == len(services):
            state = "paused"
        else:
            state = "unknown"
        return {
            "title": self._title,
            "generated_at": now,
            "check_interval_s": self._interval,
            "summary": {"state": state, "up": up, "down": down, "total": len(services)},
            "host": host(self._sampler.snapshot()),
            "services": services,
        }

    def _bars(
        self,
        service: str,
        now: float,
        window: float,
        count: int,
        gaps: list[tuple[float, float]],
        planned: list[tuple[float, float]],
    ) -> list[dict[str, Any] | None]:
        size = window / count
        start = now - window
        bars = [
            bar(b, coverage(start + i * size, size, gaps))
            for i, b in enumerate(self._store.buckets(service, now, window, count))
        ]
        if not overlap(planned, start, now):
            return bars
        # Only segments that overlap a planned window get the two extra keys, so the document does
        # not grow for services that were never switched off on purpose.
        scheduled = self._store.buckets(service, now, window, count, exclude=planned)
        for i, segment in enumerate(bars):
            share = overlap(planned, start + i * size, start + (i + 1) * size) / size
            if segment is not None and share > 0:
                rest = bar(scheduled[i], 1.0)
                segment["planned"] = round(share, 2)
                segment["scheduled_level"] = rest["level"] if rest else None
        return bars

    def _service(self, svc: Any, now: float, admin: bool = False) -> dict[str, Any]:
        last = self._store.latest(svc.id)
        max_gap = self._max_gap
        if last is None or now - last.ts > max_gap:
            state = "unknown"
        elif last.ok:
            state = "up"
        else:
            state = "down"
        windows = [w for w in self._downtime if w.service == svc.id]
        if state != "up" and any(w.start <= now and (w.until is None or now < w.until) for w in windows):
            state = "paused"  # switched off on purpose; one that answers anyway is shown as up
        failing = self._store.failing_since(svc.id) if state == "down" else None
        gaps_7d = self._store.gaps(svc.id, now, 7 * DAY, max_gap)
        gaps_24h = [(max(begin, now - DAY), end) for begin, end in gaps_7d if end > now - DAY]
        # Open-ended windows run to infinity, so a check at exactly `now` is still inside.
        planned = merge([(w.start, w.until if w.until is not None else math.inf) for w in windows])
        planned_24h = overlap(planned, now - DAY, now)
        planned_7d = overlap(planned, now - 7 * DAY, now)
        uptime_24h = self._store.uptime_pct(svc.id, now, DAY)
        uptime_7d = self._store.uptime_pct(svc.id, now, 7 * DAY)
        return {
            "id": svc.id,
            "name": svc.name,
            "description": svc.description,
            "link": svc.link,
            "state": state,
            # A 502 from nginx can come back in 10 ms; that number says nothing about the service.
            "latency_ms": round(last.latency_ms, 1)
            if last and last.ok and last.latency_ms is not None
            else None,
            "error": (last.error if admin else public_error(last.error)) if last and not last.ok else "",
            "down_since": failing[0] if failing else None,
            "down_since_before": failing[1] if failing else False,
            "checked_at": last.ts if last else None,
            "avg_latency_ms_24h": self._store.avg_latency(svc.id, now, DAY),
            # The share of all checks that passed, planned downtime included.
            "uptime_24h": uptime_24h,
            "uptime_7d": uptime_7d,
            # The same with the checks inside planned windows left out.
            "uptime_scheduled_24h": self._store.uptime_pct(svc.id, now, DAY, planned)
            if planned_24h
            else uptime_24h,
            "uptime_scheduled_7d": self._store.uptime_pct(svc.id, now, 7 * DAY, planned)
            if planned_7d
            else uptime_7d,
            "planned_s_24h": planned_24h,
            "planned_s_7d": planned_7d,
            # The share of the period outside planned windows, floored to 0.1 % like uptime.
            "scheduled_pct_24h": math.floor(1000 * (DAY - planned_24h) / DAY) / 10,
            "scheduled_pct_7d": math.floor(1000 * (7 * DAY - planned_7d) / (7 * DAY)) / 10,
            "planned_windows": [
                public_window(w)
                for w in sorted(windows, key=lambda w: w.start)
                if w.start < now and (w.until is None or w.until > now - 7 * DAY)
            ],
            "no_data_s_24h": sum(end - begin for begin, end in gaps_24h),
            "no_data_s_7d": sum(end - begin for begin, end in gaps_7d),
            "bars_24h": self._bars(svc.id, now, DAY, HOURLY_BUCKETS, gaps_24h, planned),
            "bars_7d": self._bars(svc.id, now, 7 * DAY, WEEK_BUCKETS, gaps_7d, planned),
            "metrics": self._checker.metric_values(svc.id),
        }
