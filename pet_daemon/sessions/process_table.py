"""Read the process table through libproc for hook owners and liveness probes."""

import ctypes
import errno
import os
import struct
from dataclasses import dataclass
from pathlib import Path

from ..domain import SessionSource

# Read processes through libproc and sysctl; harness sandboxes refuse to run the setuid ps.
_LIBPROC = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
_LIBC = ctypes.CDLL("/usr/lib/libc.dylib", use_errno=True)
_PROC_PIDTBSDINFO = 3
_PROC_PIDPATHINFO_MAXSIZE = 4096
_ZOMBIE = 5
_CTL_KERN = 1
_KERN_PROCARGS2 = 49
_ARGUMENTS_LIMIT = 1 << 20
GROK_HOSTS = frozenset({"agent-host", "ah", "host-server", "leader", "worker"})


class _BSDInfo(ctypes.Structure):
    _fields_ = [
        ("flags", ctypes.c_uint32),
        ("status", ctypes.c_uint32),
        ("xstatus", ctypes.c_uint32),
        ("pid", ctypes.c_uint32),
        ("ppid", ctypes.c_uint32),
        ("ids", ctypes.c_uint32 * 6),
        ("rfu", ctypes.c_uint32),
        ("comm", ctypes.c_char * 16),
        ("name", ctypes.c_char * 32),
        ("counts", ctypes.c_uint32 * 5),
        ("nice", ctypes.c_int32),
        ("start_seconds", ctypes.c_uint64),
        ("start_microseconds", ctypes.c_uint64),
    ]


@dataclass(frozen=True)
class ProcessRecord:
    pid: int
    started: str
    parent: int
    is_zombie: bool
    executable: Path | None
    argv: tuple[str, ...]

    def identity_packet(self) -> dict[str, object]:
        return {"pid": self.pid, "started": self.started}


def _executable(pid: int) -> Path | None:
    buffer = ctypes.create_string_buffer(_PROC_PIDPATHINFO_MAXSIZE)
    size = _LIBPROC.proc_pidpath(pid, buffer, _PROC_PIDPATHINFO_MAXSIZE)
    return Path(os.fsdecode(buffer.value)) if size > 0 else None


def _arguments(pid: int) -> tuple[str, ...]:
    mib = (ctypes.c_int * 3)(_CTL_KERN, _KERN_PROCARGS2, pid)
    buffer = ctypes.create_string_buffer(_ARGUMENTS_LIMIT)
    size = ctypes.c_size_t(_ARGUMENTS_LIMIT)
    if _LIBC.sysctl(mib, 3, buffer, ctypes.byref(size), None, 0) != 0:
        return ()
    data = buffer.raw[: size.value]
    (count,) = struct.unpack_from("i", data)
    # Skip the executable path and its padding before argv.
    fields = [field for field in data[4:].split(b"\0")[1:] if field]
    return tuple(os.fsdecode(field) for field in fields[:count])


def read_process(pid: int) -> ProcessRecord | None:
    info = _BSDInfo()
    size = _LIBPROC.proc_pidinfo(
        pid, _PROC_PIDTBSDINFO, 0, ctypes.byref(info), ctypes.sizeof(info)
    )
    if size != ctypes.sizeof(info):
        code = ctypes.get_errno()
        if code == errno.ESRCH:
            return None
        raise OSError(code, os.strerror(code))
    started = f"{info.start_seconds}.{info.start_microseconds:06d}"
    return ProcessRecord(
        pid=pid,
        started=started,
        parent=info.ppid,
        is_zombie=info.status == _ZOMBIE,
        executable=_executable(pid),
        argv=_arguments(pid),
    )


def _ancestors(pid: int) -> list[ProcessRecord]:
    ancestors: list[ProcessRecord] = []
    current = pid
    while current > 0 and len(ancestors) < 32:
        try:
            record = read_process(current)
        except PermissionError:
            # Stop at another user's process, such as login; owners run as the user.
            break
        if record is None or record in ancestors:
            break
        ancestors.append(record)
        current = record.parent
    return ancestors


def _is_grok(record: ProcessRecord) -> bool:
    executable = record.executable
    return (
        executable is not None
        and executable.name.startswith("agent-host-")
        and executable.parent.name == "downloads"
        and executable.parent.parent.name == ".grok"
        and GROK_HOSTS.isdisjoint(record.argv[1:])
    )


def _is_owner(source: SessionSource, record: ProcessRecord) -> bool:
    if source == SessionSource.GROK:
        return _is_grok(record)
    if source not in (SessionSource.CLAUDE, SessionSource.CODEX) or not record.argv:
        return False
    if Path(record.argv[0]).name != source:
        return False
    return source != SessionSource.CODEX or "app-server" not in record.argv[1:]


def discover_owner(
    source: SessionSource, pid: int | None = None
) -> ProcessRecord | None:
    try:
        ancestors = _ancestors(os.getppid() if pid is None else pid)
    except OSError:
        return None
    live = [record for record in ancestors if not record.is_zombie]
    explicit = os.environ.get("PET_OWNER_PID")
    started = os.environ.get("PET_OWNER_STARTED")
    if explicit and started:
        for record in live:
            if str(record.pid) == explicit and record.started == started:
                return record
    return next((record for record in live if _is_owner(source, record)), None)
