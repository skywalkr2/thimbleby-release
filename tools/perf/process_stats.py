"""What the measurements read about a process and the machine: when a process started, how much memory it holds, and
the machine's memory and processor. Linux keeps these in `/proc`; a Mac has no `/proc` and gives the same facts through
the kernel's `sysctl` records and `proc_pid_rusage`. Each reader can be handed in, so both ways are tested anywhere."""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import struct
import time
from collections.abc import Callable
from pathlib import Path

PROC = Path("/proc")
MB = 1024 * 1024
# sysctl's names for a process's own record: CTL_KERN, KERN_PROC, KERN_PROC_PID.
_KERN_PROC_PID = (1, 14, 1)
# `proc_pid_rusage` flavour RUSAGE_INFO_V0: a 16-byte id, then 64-bit counters; the resident size is the seventh.
_RUSAGE_INFO_V0 = 0
_RUSAGE_RESIDENT_AT = 16 + 6 * 8
# The kernel's record of a process starts with its start time, a `timeval` (64-bit seconds, 32-bit microseconds).
_TIMEVAL = "qi"

SysctlRead = Callable[[str], bytes]


def _libc() -> ctypes.CDLL:
    return ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)


def _sysctl_mib(mib: tuple[int, ...], size: int = 4096) -> bytes:
    libc = _libc()
    names = (ctypes.c_int * len(mib))(*mib)
    buffer = ctypes.create_string_buffer(size)
    length = ctypes.c_size_t(size)
    if libc.sysctl(names, len(mib), buffer, ctypes.byref(length), None, ctypes.c_size_t(0)) != 0:
        raise OSError(ctypes.get_errno(), f"sysctl {mib} failed")
    return buffer.raw[: length.value]


def mac_sysctl(name: str) -> bytes:
    """A Mac's `sysctl` value by name (`hw.memsize`), or a process's record (`kern.proc.pid.<pid>`), as raw bytes."""
    if name.startswith("kern.proc.pid."):
        return _sysctl_mib((*_KERN_PROC_PID, int(name.rsplit(".", 1)[1])))
    libc = _libc()
    length = ctypes.c_size_t(0)
    if libc.sysctlbyname(name.encode(), None, ctypes.byref(length), None, ctypes.c_size_t(0)) != 0:
        raise OSError(ctypes.get_errno(), f"sysctl {name} failed")
    buffer = ctypes.create_string_buffer(length.value)
    if libc.sysctlbyname(name.encode(), buffer, ctypes.byref(length), None, ctypes.c_size_t(0)) != 0:
        raise OSError(ctypes.get_errno(), f"sysctl {name} failed")
    return buffer.raw[: length.value]


def mac_resident_bytes(pid: int) -> int:
    """A process's resident memory on a Mac, from `proc_pid_rusage`."""
    libproc = ctypes.CDLL(ctypes.util.find_library("proc") or ctypes.util.find_library("c"), use_errno=True)
    buffer = ctypes.create_string_buffer(256)
    if libproc.proc_pid_rusage(pid, _RUSAGE_INFO_V0, buffer) != 0:
        raise OSError(ctypes.get_errno(), f"proc_pid_rusage {pid} failed")
    return struct.unpack_from("Q", buffer.raw, _RUSAGE_RESIDENT_AT)[0]


def _number(raw: bytes) -> int:
    return int.from_bytes(raw, "little")


def _text(raw: bytes) -> str:
    return raw.split(b"\0", 1)[0].decode()


def started_at(pid: int, proc: Path = PROC, sysctl: SysctlRead = mac_sysctl) -> float:
    """When a process started, in seconds since the epoch."""
    stat = proc / str(pid) / "stat"
    if stat.exists():
        fields = stat.read_text(encoding="utf-8").rsplit(")", 1)[1].split()
        since_boot = int(fields[19]) / os.sysconf("SC_CLK_TCK")
        uptime = float((proc / "uptime").read_text(encoding="utf-8").split()[0])
        return time.time() - uptime + since_boot
    seconds, micros = struct.unpack_from(_TIMEVAL, sysctl(f"kern.proc.pid.{pid}"))
    return seconds + micros / 1e6


def resident_mb(pid: int, proc: Path = PROC, resident: Callable[[int], int] = mac_resident_bytes) -> float | None:
    """A process's resident memory now, in MB."""
    status = proc / str(pid) / "status"
    if status.exists():
        for line in status.read_text(encoding="utf-8").splitlines():
            if line.startswith("VmRSS"):
                return round(int(line.split()[1]) / 1024, 1)
        return None
    return round(resident(pid) / MB, 1)


def own_memory_mb(proc: Path = PROC, resident: Callable[[int], int] = mac_resident_bytes) -> dict[str, float]:
    """This process's resident memory now (`VmRSS`) and at its highest (`VmHWM`), in MB."""
    status = proc / "self" / "status"
    if status.exists():
        fields = {}
        for line in status.read_text(encoding="utf-8").splitlines():
            if line.startswith(("VmRSS", "VmHWM")):
                fields[line.split(":")[0]] = round(int(line.split()[1]) / 1024, 1)
        return fields
    import resource

    # On a Mac the highest resident size is counted in bytes (on Linux in kilobytes).
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return {"VmRSS": round(resident(os.getpid()) / MB, 1), "VmHWM": round(peak / MB, 1)}


def memory_gb(proc: Path = PROC, sysctl: SysctlRead = mac_sysctl) -> dict[str, float]:
    """The machine's memory (`MemTotal`) and the part nothing holds (`MemFree`), in GB."""
    meminfo = proc / "meminfo"
    if meminfo.exists():
        mem = {}
        for line in meminfo.read_text(encoding="utf-8").splitlines()[:2]:
            key, value = line.split(":")
            mem[key] = round(int(value.split()[0]) / MB, 1)
        return mem
    page = _number(sysctl("hw.pagesize"))
    return {
        "MemTotal": round(_number(sysctl("hw.memsize")) / 1024**3, 1),
        "MemFree": round(_number(sysctl("vm.page_free_count")) * page / 1024**3, 1),
    }


def cpu_name(proc: Path = PROC, sysctl: SysctlRead = mac_sysctl) -> str:
    """The processor's name, or nothing when the machine doesn't say."""
    cpuinfo = proc / "cpuinfo"
    if cpuinfo.exists():
        return next(
            (
                line.split(":")[1].strip()
                for line in cpuinfo.read_text(encoding="utf-8").splitlines()
                if "model name" in line
            ),
            "",
        )
    try:
        return _text(sysctl("machdep.cpu.brand_string"))
    except OSError:
        return ""
