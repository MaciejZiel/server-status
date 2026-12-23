from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any

import pytest

from server_status.config import ServiceConfig
from server_status.procs import (
    HISTORY_WINDOW,
    OTHER,
    POSTGRES,
    STATUS,
    TUNNEL,
    Memory,
    Proc,
    ProcessMonitor,
    ProcFs,
    group_processes,
    safe_name,
)
from server_status.store import Store

HOME = "/home/me"
SECRET = "hunter2SECRETtoken"
IDS = ["reroute", "undercut"]
TICK = os.sysconf("SC_CLK_TCK")
SERVICES = (
    ServiceConfig("reroute", "Reroute", "http://r/h"),
    ServiceConfig("undercut", "Undercut", "http://u/h"),
)


def _proc(argv: str | list[str], comm: str = "", cwd: str = HOME, pid: int = 10, ppid: int = 1) -> Proc:
    args = argv.split(" ") if isinstance(argv, str) else argv
    return Proc(pid, ppid, comm or args[0].rsplit("/", 1)[-1][:15], tuple(args), cwd, 1.0, 1, 5.0, 4096)


# ---- names: nothing secret gets out ------------------------------------------------------------


@pytest.mark.parametrize(
    ("argv", "name"),
    [
        (f"cloudflared tunnel run --token {SECRET}", "cloudflared"),
        (f"python -c print('{SECRET}')", "python"),
        (f"python -W {SECRET} app.py", "python"),
        (f"python -m app.render {SECRET}", "app.render"),
        (f"python -m app.render backfill {SECRET}", "app.render backfill"),
        (f"python -m {SECRET}=1", "python"),
        (f"/srv/.venv/bin/python manage.py run_scheduler --key={SECRET}", "manage.py run_scheduler"),
        (f"python -u /srv/.venv/bin/uvicorn --password {SECRET}", "uvicorn"),
        (f"python postgres://u:{SECRET}@db/x?y={SECRET}", "python"),
        (f"bash -c curl -H {SECRET}", "bash"),
        (f"bash -s {SECRET}", "bash"),
        (f"bash /home/me/services/run-reroute-api.sh {SECRET}", "run-reroute-api.sh"),
        (f"node server.js --secret {SECRET}", "server.js"),
        (f"env PASSWORD={SECRET} thing", "env"),
        (f"node --token=ab12/{SECRET} server.js", "node"),
        (f"python3 -cconnect/{SECRET}", "python3"),
        (f"node https://x/{SECRET}", "node"),
        ([f"postgres: {SECRET} {SECRET} 127.0.0.1(5) idle"], "postgres connection"),
        (["postgres: me reroute 127.0.0.1(5) idle"], "postgres connection (reroute)"),
        (["postgres: checkpointer "], "postgres checkpointer"),
        (["nginx: worker process"], "nginx worker process"),
        ([f"nginx: {SECRET}"], "nginx"),
    ],
)
def test_safe_name_never_shows_arguments(argv: str | list[str], name: str) -> None:
    comm = argv[0].split(":")[0] if isinstance(argv, list) else ""
    assert safe_name(_proc(argv, comm), IDS) == name


def test_safe_name_of_titles_and_odd_kernel_names() -> None:
    assert safe_name(_proc(["next-server (v16.4.5)"], "next-server (v1")) == "next-server"
    long = "/opt/gpx_loki_datasource_linux_arm64"
    assert safe_name(_proc([long], "gpx_loki_dataso")) == "gpx_loki_datasource_linux_arm64"
    assert safe_name(_proc([f"key={SECRET}"], f"a={SECRET}"[:15])) == "unnamed"


# ---- groups --------------------------------------------------------------------------------------


def test_groups_come_from_directory_script_and_parent() -> None:
    procs = [
        _proc("python -m app.collector", cwd=f"{HOME}/Reroute/backend", pid=1),
        _proc("bash run-undercut-worker.sh", pid=2),
        _proc("sleep 60", pid=3, ppid=2),  # inherits
        _proc("bash run-postgres.sh", pid=4),
        _proc(["postgres: me reroute x idle"], "postgres", pid=5, ppid=4),
        _proc("cloudflared tunnel", pid=6),
        _proc(["nginx: worker process"], "nginx", pid=7),
        _proc("python3 -m server_status", pid=8),
        _proc("sshd", pid=9, ppid=99),
        _proc("vim", cwd=f"{HOME}/rerouted", pid=10, ppid=99),
        _proc("a", pid=11, ppid=12),
        _proc("b", pid=12, ppid=11),  # a loop must not hang
    ]
    groups = group_processes({p.pid: p for p in procs}, IDS, HOME)
    expected = ["reroute", "undercut", "undercut", POSTGRES, POSTGRES, TUNNEL, TUNNEL, STATUS]
    assert list(groups.values()) == [*expected, OTHER, OTHER, OTHER, OTHER]


def test_the_longest_service_name_that_fits_a_run_script_wins() -> None:
    procs = {1: _proc("bash run-plan-bot.sh", pid=1), 2: _proc("bash run-plan.sh", pid=2)}
    assert group_processes(procs, ["plan", "plan-bot"], HOME) == {1: "plan-bot", 2: "plan"}


# ---- reading /proc -------------------------------------------------------------------------------


class FakeProc(ProcFs):
    def __init__(self, root: Path) -> None:
        super().__init__(str(root))
        self.root = root
        self.t = 1000.0
        self.rollups = 0
        (root / "meminfo").write_text(
            "MemTotal: 8000 kB\nMemAvailable: 2000 kB\nSwapTotal: 3000 kB\nSwapFree: 500 kB\n"
        )

    def now(self) -> float:
        return self.t

    def memory(self, proc: Proc) -> Memory | None:
        self.rollups += 1
        return super().memory(proc)

    def add(
        self, pid: int, argv: str, cpu_s: float, started: float, pss: int | None, state: str = "S"
    ) -> None:
        d = self.root / str(pid)
        d.mkdir(exist_ok=True)
        fields = [state, "1", *["0"] * 9, str(int(cpu_s * TICK)), "0", *["0"] * 4, "7", "0"]
        fields += [str(int(started * TICK)), "0", "25"]
        (d / "stat").write_text(f"{pid} (a) b (c) {' '.join(fields)}\n")
        (d / "cmdline").write_bytes(argv.replace(" ", "\0").encode())
        if pss is not None:
            (d / "smaps_rollup").write_text(f"0-1 [rollup]\nRss: 9999 kB\nPss: {pss} kB\nSwapPss: 40 kB\n")


@pytest.fixture
def fs(tmp_path: Path) -> FakeProc:
    return FakeProc(tmp_path)


def _monitor(fs: ProcFs, store: Store | None = None) -> ProcessMonitor:
    return ProcessMonitor(
        store or Store(":memory:"), lambda: SERVICES, fs, home=HOME, cores=8, clock=lambda: 5e6 + fs.now()
    )


def test_reads_stat_with_odd_names_and_skips_kernel_threads_and_zombies(fs: FakeProc) -> None:
    fs.add(10, "python -m app.collector", 12.5, 400, 100)
    fs.add(11, "", 1, 1, None)
    fs.add(12, "gone", 1, 1, None, state="Z")
    procs = fs.processes()
    assert list(procs) == [10]
    p = procs[10]
    assert (p.comm, p.ppid, p.cpu_s, p.threads, p.started) == ("a) b (c", 1, 12.5, 7, 400)
    assert p.rss == 25 * os.sysconf("SC_PAGE_SIZE")


def _row(doc: dict[str, Any], pid: int) -> dict[str, Any]:
    return next(p for g in doc["groups"] for p in g["processes"] if p["pid"] == pid)


def test_document_cpu_is_measured_between_two_samples(fs: FakeProc) -> None:
    fs.add(10, "bash run-reroute-api.sh", 100, 400, 100)
    monitor = _monitor(fs)
    first = monitor.document()
    assert first["cpu_window_s"] is None
    assert _row(first, 10)["cpu"] is None
    fs.t += 20
    fs.add(10, "bash run-reroute-api.sh", 130, 400, 100)  # 30 s of CPU in 20 s: one and a half cores
    fs.add(11, "bash run-undercut-web.sh", 2, 1010, 50)  # started inside the window
    second = monitor.document()
    assert second["cpu_window_s"] == 20
    assert _row(second, 10)["cpu"] == 150.0
    assert _row(second, 11)["cpu"] == 10.0
    assert _row(second, 10)["running_s"] == 620
    fs.t += 20
    fs.add(10, "bash run-reroute-api.sh", 1, 1030, 100)  # the pid was reused
    assert _row(monitor.document(), 10)["cpu"] == 5.0


def test_a_page_opened_late_averages_since_the_last_history_reading(fs: FakeProc) -> None:
    fs.add(10, "thing", 100, 400, 100)
    monitor = _monitor(fs)
    monitor.document()
    fs.t += 86400
    monitor.record()
    fs.t += 100
    assert monitor.document()["cpu_window_s"] == 100


def test_cpu_right_after_a_history_reading_uses_the_one_before(fs: FakeProc) -> None:
    fs.add(10, "python -m app.collector", 10, 400, 100)
    monitor = _monitor(fs)
    monitor.record()
    fs.t += 0.05
    assert _row(monitor.document(), 10)["cpu"] is None  # nothing to compare with yet
    fs.t += 300
    fs.add(10, "python -m app.collector", 160, 400, 100)
    monitor.record()
    fs.t += 0.05
    doc = monitor.document()
    assert _row(doc, 10)["cpu"] == 50.0
    assert doc["cpu_window_s"] == 300


def test_a_process_that_ends_while_memory_is_read_is_left_out(fs: FakeProc) -> None:
    fs.add(10, "python -m app.collector", 1, 400, 100)
    fs.add(11, "python -m app.render", 1, 400, None)
    gone = fs.processes()[11]
    shutil.rmtree(fs.root / "11")
    assert fs.memory(gone) is None
    fs.processes = lambda: {**ProcFs.processes(fs), 11: gone}  # type: ignore[method-assign]
    doc = _monitor(fs).document()
    assert [p["pid"] for g in doc["groups"] for p in g["processes"]] == [10]


def test_document_memory_kinds_and_host(fs: FakeProc) -> None:
    fs.add(10, "bash run-reroute-api.sh", 1, 1, 100)
    fs.add(11, "thing", 1, 1, None)
    doc = _monitor(fs).document()
    pss, rss = _row(doc, 10), _row(doc, 11)
    assert (pss["memory"], pss["swap"], pss["pss"]) == (100 * 1024, 40 * 1024, True)
    assert (rss["memory"], rss["swap"], rss["pss"]) == (25 * os.sysconf("SC_PAGE_SIZE"), None, False)
    assert doc["host"] == {
        "total": 8000 * 1024, "available": 2000 * 1024, "swap_total": 3000 * 1024, "swap_used": 2500 * 1024,
    }  # fmt: skip
    assert {g["id"]: g["name"] for g in doc["groups"]} == {"reroute": "Reroute", OTHER: "Everything else"}


def test_the_expensive_reading_is_rationed(fs: FakeProc) -> None:
    fs.add(10, "thing", 1, 1, 100)
    monitor = _monitor(fs)
    first = monitor.document()
    fs.t += 5
    assert monitor.document() is first  # within MIN_INTERVAL nothing is read
    fs.t += 10
    monitor.document()
    assert fs.rollups == 1  # CPU only
    fs.add(11, "new", 1, 1012, 100)
    fs.t += 15
    monitor.document()
    assert fs.rollups == 2  # just the new process
    fs.t += 60
    monitor.document()
    assert fs.rollups == 4


def test_history_is_per_group_bounded_and_keeps_gaps(fs: FakeProc) -> None:
    store = Store(":memory:")
    monitor = _monitor(fs, store)
    fs.add(10, "bash run-reroute-api.sh", 1, 1, 100)
    fs.add(12, "bash run-reroute-web.sh", 1, 1, 50)
    monitor.record()
    fs.t += 7200
    monitor.record()
    line = next(g["history"] for g in monitor.document()["groups"])
    assert line[-1] == 150 * 1024
    assert [v for v in line if v is not None] == [150 * 1024] * 2
    fs.t += HISTORY_WINDOW * 2
    monitor.record()
    assert store._db.execute("SELECT COUNT(*) FROM group_memory").fetchone() == (1,)


def test_document_never_contains_a_command_line(fs: FakeProc) -> None:
    fs.add(10, f"python -m app.collector --token={SECRET}", 1, 1, 100)
    fs.add(11, f"cloudflared tunnel --token {SECRET}", 1, 1, 100)
    fs.add(12, f"bash -c {SECRET}", 1, 1, 100)
    assert SECRET not in json.dumps(_monitor(fs).document())


def test_reads_this_machine() -> None:
    if not Path("/proc/self/stat").exists():
        pytest.skip("no /proc")
    row = _row(_monitor(ProcFs()).document(), os.getpid())
    assert row["memory"] > 1024 * 1024
    assert 0 <= row["running_s"] < 3600
