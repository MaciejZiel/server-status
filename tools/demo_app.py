"""The status page with a made-up host, for demos and screenshots (not used in production).

Every host figure below is invented, so screenshots never show the machine they were taken on.
The administrator token is the obviously fake DEMO_TOKEN below.
usage: PYTHONPATH=src python tools/demo_app.py <port> <db> <services.toml>
"""

from __future__ import annotations

import sys
import threading
from pathlib import Path

from server_status.__main__ import periodic
from server_status.admin import AdminAuth
from server_status.checker import Checker
from server_status.config import load_file
from server_status.host import Battery, HostReaders, HostSampler
from server_status.procs import Memory, Proc, ProcessMonitor, ProcFs
from server_status.server import make_server
from server_status.status import StatusBuilder
from server_status.store import Store

DEMO_TOKEN = "demo-token-for-screenshots-only-0000"


HOME = "/home/demo"
MIB = 1024 * 1024
EPOCH = ProcFs().now()
# (parent index or None, comm, argv, cwd below HOME, PSS MiB, swap MiB, share of one core, threads, hours up)
PROCESSES = [
    (None, "bash", ["bash", "run-reroute-api.sh"], "", 0.4, 0.9, 0, 1, 700),
    (0, "python", ["python", ".venv/bin/uvicorn", "x"], "Reroute/backend", 143, 6, 0.012, 2, 14),
    (None, "python", ["python", "-m", "app.collector", "run"], "Reroute/backend", 100, 0, 0.05, 2, 2.3),
    (None, "python", ["python", "-m", "app.render", "run"], "Reroute/backend", 111, 0, 0.31, 2, 0.1),
    (None, "python", ["python", "-m", "flightmap"], "contrail/server", 73, 5, 0.072, 3, 107),
    (None, "next-server (v1", ["next-server (v16)"], "undercut/frontend", 259, 186, 0.011, 11, 61),
    (None, "python", ["python", "-m", "gunicorn", "x"], "undercut/backend", 67, 1.5, 0.007, 3, 1.5),
    (None, "python", ["python", "manage.py", "run_scheduler"], "undercut/backend", 27, 39, 0.001, 1, 107),
    (None, "postgres", ["postgres"], "", 0.5, 0.3, 0.001, 2, 700),
    (8, "postgres", ["postgres: reroute reroute 127.0.0.1(1) idle"], "", 60, 1.7, 0.003, 1, 14),
    (8, "postgres", ["postgres: undercut undercut 127.0.0.1(2) idle"], "", 5.6, 2.2, 0.005, 1, 107),
    (8, "postgres", ["postgres: checkpointer "], "", 51, 0.6, 0.002, 1, 700),
    (None, "cloudflared", ["cloudflared", "tunnel"], "", 41, 6, 0.018, 17, 700),
    (None, "nginx", ["nginx: worker process"], "", 1.8, 0.4, 0.002, 1, 2.2),
    (None, "python3", ["python3", "-m", "server_status"], "", 18, 9, 0.004, 4, 62),
    (None, "sshd", ["sshd"], "", 1, 1.3, 0, 1, 700),
    (None, "python", ["python", "-m", "planbot", "run"], "plan-bot", 39, 51, 0.005, 6, 700),
]


class DemoProcFs(ProcFs):
    """Invented processes, so no screenshot shows the machine it was taken on."""

    def processes(self) -> dict[int, Proc]:
        found = {}
        for i, (parent, comm, argv, cwd, _pss, _swap, core, threads, hours) in enumerate(PROCESSES):
            found[5000 + i] = Proc(
                pid=5000 + i,
                ppid=1 if parent is None else 5000 + parent,
                comm=comm,
                argv=tuple(argv),
                cwd=f"{HOME}/{cwd}" if cwd else HOME,
                cpu_s=self.now() * core,
                threads=threads,
                started=EPOCH - hours * 3600,
                rss=0,
            )
        return found

    def memory(self, proc: Proc) -> Memory:
        row = PROCESSES[proc.pid - 5000]
        return Memory(int(row[4] * MIB), int(row[5] * MIB), pss=True)

    def host_memory(self) -> dict[str, int | None]:
        return {
            "total": 7605 * MIB,
            "available": 2066 * MIB,
            "swap_total": 3072 * MIB,
            "swap_used": 2210 * MIB,
        }


def main(port: int, db: str, services_file: str) -> None:
    ticks = iter(range(10**9))
    readers = HostReaders(
        uptime=lambda: 9 * 86400 + 5 * 3600 + 1234.0,
        loadavg=lambda: (0.62, 0.48, 0.41),
        cpu_times=lambda: (next(ticks) * 7, next(ticks) * 10 + 100),
        memory=lambda: (8_000_000_000, 2_650_000_000),
        net_bytes=lambda: (next(ticks) * 90_000, next(ticks) * 30_000),
        storage=lambda _path: (128_000_000_000, 61_400_000_000, 66_600_000_000),
        battery=lambda: Battery(76.0, "charging", 31.5),
        cpu_count=lambda: 8,
        clock=lambda: next(ticks) * 5.0,
    )
    store = Store(db)
    sampler = HostSampler(readers)
    services, downtime = load_file(Path(services_file))
    checker = Checker(services, store, 8)
    builder = StatusBuilder("Home server status", sampler, checker, store, 45.0, downtime=downtime)
    for _ in range(3):
        sampler.sample()
    # Checks right away, then every 45 s; otherwise every service would read "No recent data"
    # two minutes after start.
    periodic(threading.Event(), 45.0, checker.run_once, "checker")
    monitor = ProcessMonitor(store, lambda: checker.services, DemoProcFs(), HOME, 8)
    server = make_server(
        "127.0.0.1",
        port,
        "",
        builder.build,
        "Home server status",
        admin=AdminAuth(DEMO_TOKEN),
        build_admin=builder.build_admin,
        build_processes=monitor.document,
    )
    server.serve_forever()


if __name__ == "__main__":
    main(int(sys.argv[1]), sys.argv[2], sys.argv[3])
