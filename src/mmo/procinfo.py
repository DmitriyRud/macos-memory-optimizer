"""Physical footprint of a process via proc_pid_rusage (read-only libproc call).

Works for processes the caller may inspect; others report an error and the
caller marks the footprint UNKNOWN. RSS is secondary and never summed as usage.
"""

from __future__ import annotations

import ctypes

RUSAGE_INFO_V0 = 0


class _RUsageInfoV0(ctypes.Structure):
    _fields_ = [
        ("ri_uuid", ctypes.c_uint8 * 16),
        ("ri_user_time", ctypes.c_uint64),
        ("ri_system_time", ctypes.c_uint64),
        ("ri_pkg_idle_wkups", ctypes.c_uint64),
        ("ri_interrupt_wkups", ctypes.c_uint64),
        ("ri_pageins", ctypes.c_uint64),
        ("ri_wired_size", ctypes.c_uint64),
        ("ri_resident_size", ctypes.c_uint64),
        ("ri_phys_footprint", ctypes.c_uint64),
        ("ri_proc_start_abstime", ctypes.c_uint64),
        ("ri_proc_exit_abstime", ctypes.c_uint64),
    ]


_LIB = None


def _lib() -> ctypes.CDLL | None:
    global _LIB
    if _LIB is None:
        try:
            _LIB = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
        except OSError:
            return None
    return _LIB


def phys_footprint(pid: int) -> tuple[int | None, str | None]:
    """Return (bytes, None) or (None, reason)."""
    lib = _lib()
    if lib is None:
        return None, "libproc unavailable"
    info = _RUsageInfoV0()
    rc = lib.proc_pid_rusage(ctypes.c_int(pid), ctypes.c_int(RUSAGE_INFO_V0), ctypes.byref(info))
    if rc != 0:
        err = ctypes.get_errno()
        if err in (1, 13):
            return None, "permission denied"
        return None, f"proc_pid_rusage failed (errno {err})"
    return int(info.ri_phys_footprint), None
