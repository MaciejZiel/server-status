"""Entry point: `python -m server_status`."""

from __future__ import annotations

import logging
import os
import signal
import sys
import threading
from collections.abc import Callable

from .admin import AdminAuth
from .checker import Checker
from .config import ConfigError, ServiceConfig, env_setting, load_settings
from .discover import Discovery
from .host import HostSampler
from .procs import HISTORY_INTERVAL, ProcessMonitor
from .server import make_server
from .status import StatusBuilder
from .store import Store

log = logging.getLogger("server_status")


def periodic(
    stop: threading.Event, interval: float, fn: Callable[[], object], name: str, first_after: float = 0
) -> threading.Thread:
    def loop() -> None:
        stop.wait(first_after)
        while not stop.is_set():
            try:
                fn()
            except Exception:
                log.exception("%s failed", name)
            stop.wait(interval)

    thread = threading.Thread(target=loop, name=name, daemon=True)
    thread.start()
    return thread


def main() -> int:
    logging.basicConfig(
        level=env_setting(os.environ, "LOG", "INFO"), format="%(asctime)s %(levelname)s %(message)s"
    )
    try:
        settings = load_settings(os.environ)
    except ConfigError as exc:
        log.error("configuration error: %s", exc)
        return 2
    store = Store(settings.db_path)
    sampler = HostSampler(storage_path=settings.storage_path)
    checker = Checker(settings.services, store, settings.retention_days)
    builder = StatusBuilder(
        settings.title, sampler, checker, store, settings.check_interval, downtime=settings.downtime
    )
    admin = AdminAuth.from_token(os.environ.get("SERVER_STATUS_ADMIN_TOKEN"))
    monitor = ProcessMonitor(store, lambda: checker.services)
    server = make_server(
        settings.host,
        settings.port,
        settings.base_path,
        builder.build,
        settings.title,
        admin=admin,
        build_admin=builder.build_admin,
        trust_cf_connecting_ip=settings.trust_cf_connecting_ip,
        build_processes=monitor.document,
    )

    stop = threading.Event()
    periodic(stop, settings.host_interval, sampler.sample, "host-sampler")
    if admin:
        # Not before the first discovery: the services it finds would count as "Everything else".
        periodic(stop, HISTORY_INTERVAL, monitor.record, "process-history", first_after=60)
    if settings.discover_url:

        def apply(services: tuple[ServiceConfig, ...]) -> None:
            checker.services = services  # one atomic swap; a run reads it once

        periodic(
            stop,
            settings.discover_interval,
            Discovery(settings.discover_url, settings.services, apply).run_once,
            "discover",
        )
    periodic(stop, settings.check_interval, checker.run_once, "checker")

    def shutdown(*_: object) -> None:
        stop.set()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    log.info("administrator view %s", "enabled" if admin else "disabled")
    if admin and not settings.trust_cf_connecting_ip:
        log.info(
            "login limit keyed on the socket address; behind Cloudflare Tunnel set "
            "SERVER_STATUS_TRUST_CF_CONNECTING_IP=yes so visitors do not share one limit"
        )
    log.info(
        "serving on http://%s:%s%s with %d service(s), %d planned downtime window(s)",
        settings.host,
        server.server_address[1],
        settings.base_path or "/",
        len(settings.services),
        len(settings.downtime),
    )
    server.serve_forever()
    server.server_close()
    store.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
