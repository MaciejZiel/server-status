"""What each process on the host uses, for the administrator view only.

Android hides /proc/stat and /proc/uptime from apps but leaves /proc/<pid> of the app's own user readable, so
everything here comes from per-process files. Command lines can hold secrets: they are read to
recognise a process and never leave this module. `safe_name()` is the only way to a visible name.
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import ServiceConfig
from .host import parse_meminfo
from .store import Store

log = logging.getLogger(__name__)

# Reading `stat` of ~100 processes takes about 10 ms on the phone; `smaps_rollup` (PSS and swap) about
# 340 ms, because the kernel walks every mapping. So memory is read less often than CPU.
MIN_INTERVAL = 10.0
MEMORY_INTERVAL = 60.0
HISTORY_INTERVAL = 300.0
HISTORY_WINDOW = 86400.0
HISTORY_POINTS = 48

POSTGRES, TUNNEL, STATUS, OTHER = "_postgres", "_tunnel", "_status", "_other"
FIXED_GROUPS = {
    POSTGRES: "PostgreSQL",
    TUNNEL: "Tunnel, nginx",
    STATUS: "Status page",
    OTHER: "Everything else",
}


@dataclass(frozen=True)
class Proc:
    pid: int
    ppid: int
    comm: str
    argv: tuple[str, ...]
    cwd: str
    cpu_s: float
    threads: int
    started: float  # seconds after boot
    rss: int

    @property
    def key(self) -> tuple[int, float]:
        """A pid is reused; together with the start time it is unique."""
        return self.pid, self.started


@dataclass(frozen=True)
class Memory:
    bytes: int
    swap: int | None
    pss: bool  # False: RSS, which counts pages shared between processes once per process


# ---- names -----------------------------------------------------------------------------------

_WORD = re.compile(r"[A-Za-z][\w.+-]{0,47}")
_MODULE = re.compile(r"[A-Za-z_]\w{0,30}(\.\w{1,30}){0,4}")
_INTERPRETER = re.compile(r"(python[\d.]*|bash|sh|dash|node)")
_PYTHON_FLAGS = {"-u", "-O", "-OO", "-B", "-I", "-E", "-s", "-S"}
_SUBCOMMANDS = {"run", "backfill", "serve", "run_outbox_worker", "run_scheduler"}
_POSTGRES_KINDS = (
    "io worker",
    "checkpointer",
    "background writer",
    "walwriter",
    "autovacuum launcher",
    "autovacuum worker",
    "logical replication launcher",
    "parallel worker",
)
_NGINX_KINDS = ("master process", "worker process", "cache manager process", "cache loader process")


def _base(path: str) -> str:
    return path.rsplit("/", 1)[-1]


def _script(argv: tuple[str, ...]) -> tuple[str, str]:
    """(script or module, subcommand) an interpreter was started with; empty when not certain.

    Only the position the interpreter itself defines is read. An option that is not on the list
    may take a value, so it ends the search: `bash -c '...'` stays just `bash`.
    """
    args = list(argv[1:])
    while _base(argv[0]).startswith("python") and args and args[0] in _PYTHON_FLAGS:
        args.pop(0)
    if len(args) > 1 and args[0] == "-m" and _MODULE.fullmatch(args[1]):
        name, rest = args[1], args[2:]
    elif args and not args[0].startswith("-") and "://" not in args[0] and _WORD.fullmatch(_base(args[0])):
        name, rest = _base(args[0]), args[1:]
    else:
        return "", ""
    return name, rest[0] if rest and rest[0] in _SUBCOMMANDS else ""


def safe_name(proc: Proc, service_ids: Iterable[str] = ()) -> str:
    """A short name without anything from the command line that is not a program, script or module."""
    argv0 = proc.argv[0] if proc.argv else ""
    if argv0.startswith("postgres:"):
        title = argv0[len("postgres:") :].strip()
        kind = next((k for k in _POSTGRES_KINDS if title.startswith(k)), None)
        if kind:
            return f"postgres {kind}"
        database = title.split(" ")[1:2]
        known = bool(database) and database[0].lower() in set(service_ids)
        return f"postgres connection ({database[0]})" if known else "postgres connection"
    if argv0.startswith("nginx:"):
        kind = next((k for k in _NGINX_KINDS if argv0[len("nginx:") :].strip().startswith(k)), None)
        return f"nginx {kind}" if kind else "nginx"
    program = _base(argv0)
    if _INTERPRETER.fullmatch(program):
        name, command = _script(proc.argv)
        if name:
            return f"{name} {command}".strip()
    # The kernel's name comes from the executable's file name, cut to 15 characters.
    comm = proc.comm.split(" ", 1)[0]
    if len(comm) == 15 and program.startswith(comm) and _WORD.fullmatch(program):
        return program
    return comm if _WORD.fullmatch(comm) else "unnamed"


# ---- groups ----------------------------------------------------------------------------------


def _own_group(proc: Proc, service_ids: list[str], home: str) -> str | None:
    argv0 = proc.argv[0] if proc.argv else ""
    script = _script(proc.argv)[0] if _INTERPRETER.fullmatch(_base(argv0)) else ""
    if proc.comm == "postgres" or script == "run-postgres.sh":
        return POSTGRES
    if proc.comm in ("cloudflared", "nginx") or script == "run-tunnel.sh":
        return TUNNEL
    if proc.pid == os.getpid() or script in ("server_status", "run-status.sh"):
        return STATUS
    top = proc.cwd[len(home) + 1 :].split("/", 1)[0].lower() if proc.cwd.startswith(home + "/") else ""
    if top in service_ids:
        return top
    # `plan` and `plan-bot`: the longest name that fits run-plan-bot.sh is the right one.
    return max(
        (s for s in service_ids if re.match(rf"run-{re.escape(s)}[-.]", script)), key=len, default=None
    )


def group_processes(procs: dict[int, Proc], service_ids: Iterable[str], home: str) -> dict[int, str]:
    """pid -> group: a service (by its directory or run script), a fixed group, or the parent's."""
    ids = [s.lower() for s in service_ids]
    own = {pid: _own_group(p, ids, home) for pid, p in procs.items()}
    result = {}
    for pid in procs:
        seen: set[int] = set()
        at = pid
        while at in procs and at not in seen and own[at] is None:
            seen.add(at)
            at = procs[at].ppid
        result[pid] = own.get(at) or OTHER
    return result


# ---- reading /proc -----------------------------------------------------------------------------


def parse_kib(text: str) -> dict[str, int]:
    """`Key:   123 kB` lines as bytes."""
    found = re.findall(r"^(\w+):\s+(\d+) kB$", text, re.MULTILINE)
    return {key: int(value) * 1024 for key, value in found}


class ProcFs:
    """Reads /proc. A process that ends meanwhile, or that belongs to somebody else, is left out."""

    def __init__(self, root: str = "/proc") -> None:
        self._root = Path(root)
        self._tick = os.sysconf("SC_CLK_TCK")
        self._page = os.sysconf("SC_PAGE_SIZE")

    def now(self) -> float:
        """Seconds since boot, the clock process start times are given in."""
        return time.clock_gettime(getattr(time, "CLOCK_BOOTTIME", time.CLOCK_MONOTONIC))

    def processes(self) -> dict[int, Proc]:
        found = {}
        for name in os.listdir(self._root):
            if name.isdigit():
                proc = self._process(int(name))
                if proc:
                    found[proc.pid] = proc
        return found

    def _process(self, pid: int) -> Proc | None:
        base = self._root / str(pid)
        try:
            stat = (base / "stat").read_text(errors="replace")
            argv = (base / "cmdline").read_bytes().decode(errors="replace").rstrip("\0")
        except OSError:
            return None
        # The name is in parentheses and may contain spaces and parentheses itself.
        head, _, tail = stat.rpartition(")")
        fields = tail.split()
        if len(fields) < 22 or not argv or fields[0] == "Z":  # kernel threads have no command line
            return None
        try:
            cwd = os.readlink(base / "cwd")
        except OSError:
            cwd = ""
        return Proc(
            pid=pid,
            ppid=int(fields[1]),
            comm=head.partition("(")[2],
            argv=tuple(argv.split("\0")),
            cwd=cwd,
            cpu_s=(int(fields[11]) + int(fields[12])) / self._tick,
            threads=int(fields[17]),
            started=int(fields[19]) / self._tick,
            rss=int(fields[21]) * self._page,
        )

    def memory(self, proc: Proc) -> Memory | None:
        """None: the process has ended since it was listed."""
        base = self._root / str(proc.pid)
        try:
            values = parse_kib((base / "smaps_rollup").read_text())
        except ProcessLookupError:
            return None
        except OSError:
            if not base.exists():
                return None
            values = {}
        if "Pss" not in values:
            return Memory(proc.rss, None, pss=False)
        return Memory(values["Pss"], values.get("SwapPss"), pss=True)

    def host_memory(self) -> dict[str, int | None] | None:
        try:
            text = (self._root / "meminfo").read_text()
        except OSError:
            return None
        parsed = parse_meminfo(text)
        if not parsed:
            return None
        values = parse_kib(text)
        total, free = values.get("SwapTotal"), values.get("SwapFree")
        return {
            "total": parsed[0],
            "available": parsed[1],
            "swap_total": total,
            "swap_used": total - free if total is not None and free is not None else None,
        }


# ---- monitor -----------------------------------------------------------------------------------


class ProcessMonitor:
    """`document()` samples only when somebody asks; `record()` keeps one memory figure per group."""

    def __init__(
        self,
        store: Store,
        services: Callable[[], Iterable[ServiceConfig]],
        fs: ProcFs | None = None,
        home: str | None = None,
        cores: int | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._store = store
        self._services = services
        self._fs = fs or ProcFs()
        self._home = home or os.path.realpath(os.path.expanduser("~"))  # /proc gives resolved paths
        self._cores = cores or os.cpu_count()
        self._clock = clock
        self._lock = threading.Lock()
        self._memory: dict[tuple[int, float], Memory] = {}
        self._memory_at = float("-inf")
        self._cpu: dict[tuple[int, float], float] = {}
        self._cpu_at: float | None = None
        self._cpu_before: tuple[dict[tuple[int, float], float], float | None] = ({}, None)
        self._doc: dict[str, Any] | None = None
        self._doc_at = 0.0

    def _read_memory(self, procs: dict[int, Proc], now: float, max_age: float) -> None:
        if now - self._memory_at >= max_age:
            self._memory = {}
            self._memory_at = now
        # A process that appeared since the last full reading is read right away.
        read = {pid: self._memory.get(p.key) or self._fs.memory(p) for pid, p in procs.items()}
        for pid, memory in read.items():
            if memory is None:
                del procs[pid]  # ended meanwhile
        self._memory = {procs[pid].key: memory for pid, memory in read.items() if memory}

    def _remember_cpu(self, procs: dict[int, Proc], now: float) -> None:
        self._cpu_before = self._cpu, self._cpu_at
        self._cpu = {p.key: p.cpu_s for p in procs.values()}
        self._cpu_at = now

    def record(self) -> None:
        with self._lock:
            procs = self._fs.processes()
            now_boot = self._fs.now()
            self._read_memory(procs, now_boot, MIN_INTERVAL)
            if self._cpu_at is None or now_boot - self._cpu_at >= MEMORY_INTERVAL:
                self._remember_cpu(procs, now_boot)  # so a page opened later averages minutes, not days
            groups = group_processes(procs, [s.id for s in self._services()], self._home)
            totals: dict[str, int] = {}
            for pid, proc in procs.items():
                totals[groups[pid]] = totals.get(groups[pid], 0) + self._memory[proc.key].bytes
        now = self._clock()
        self._store.record_group_memory(now, totals, now - HISTORY_WINDOW)

    def document(self) -> dict[str, Any]:
        with self._lock:
            now = self._fs.now()
            if self._doc is None or now - self._doc_at >= MIN_INTERVAL:
                self._doc, self._doc_at = self._build(now), now
            return self._doc

    def _build(self, now: float) -> dict[str, Any]:
        procs = self._fs.processes()
        self._read_memory(procs, now, MEMORY_INTERVAL)
        services = {s.id.lower(): s.name for s in self._services()}
        base, base_at = self._cpu, self._cpu_at
        if base_at is not None and now - base_at < MIN_INTERVAL:
            base, base_at = self._cpu_before  # a history reading just now: too short to measure
        window = now - base_at if base_at is not None else None
        history = self._store.group_memory(self._clock(), HISTORY_WINDOW, HISTORY_POINTS)

        groups: dict[str, list[dict[str, Any]]] = {}
        for pid, gid in group_processes(procs, services, self._home).items():
            proc = procs[pid]
            memory = self._memory[proc.key]
            cpu = None
            if window:
                # A process born inside the window used all of its CPU time inside it.
                used = proc.cpu_s - base.get(proc.key, 0.0 if proc.started >= now - window else proc.cpu_s)
                cpu = round(100 * max(0.0, used) / window, 1)
            groups.setdefault(gid, []).append(
                {
                    "pid": pid,
                    "name": safe_name(proc, services),
                    "memory": memory.bytes,
                    "pss": memory.pss,
                    "swap": memory.swap,
                    "cpu": cpu,
                    "threads": proc.threads,
                    "running_s": max(0, int(now - proc.started)),
                }
            )
        self._remember_cpu(procs, now)
        return {
            "generated_at": self._clock(),
            "cores": self._cores,
            "cpu_window_s": round(window) if window else None,
            "host": self._fs.host_memory(),
            "groups": [
                {
                    "id": gid,
                    "name": FIXED_GROUPS.get(gid) or services[gid],
                    "history": history.get(gid),
                    "processes": rows,
                }
                for gid, rows in groups.items()
            ],
        }
