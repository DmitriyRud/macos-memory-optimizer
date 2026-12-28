"""Read-only native calls: process footprint and path (libproc) and the GPU limit (Metal).

phys_footprint works for processes the caller may inspect; others report an error and
the caller marks the footprint UNKNOWN. RSS is secondary and never summed as usage.
executable_path returns the path of the program file only: command arguments are never read.
metal_working_set_bytes asks the default Metal device for its working-set limit; it
allocates no GPU memory and needs no root.
"""

from __future__ import annotations

import ctypes

RUSAGE_INFO_V0 = 0
PATH_BUFFER_BYTES = 4096  # PROC_PIDPATHINFO_MAXSIZE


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


def executable_path(pid: int) -> str | None:
    """Path of the program file of a process, without its arguments; None when unavailable."""
    lib = _lib()
    if lib is None:
        return None
    buffer = ctypes.create_string_buffer(PATH_BUFFER_BYTES)
    length = lib.proc_pidpath(ctypes.c_int(pid), buffer, ctypes.c_uint32(PATH_BUFFER_BYTES))
    return buffer.raw[:length].decode("utf-8", "replace") if length > 0 else None


LIBOBJC_PATH = "/usr/lib/libobjc.A.dylib"
METAL_PATH = "/System/Library/Frameworks/Metal.framework/Metal"


def metal_working_set_bytes() -> tuple[int | None, str | None]:
    """MTLDevice.recommendedMaxWorkingSetSize as (bytes, None) or (None, reason)."""
    try:
        objc = ctypes.CDLL(LIBOBJC_PATH)
        metal = ctypes.CDLL(METAL_PATH)
        create = metal.MTLCreateSystemDefaultDevice
        register = objc.sel_registerName
        # A typed prototype: objc_msgSend must be called with the exact signature on arm64.
        send_u64 = ctypes.CFUNCTYPE(ctypes.c_uint64, ctypes.c_void_p, ctypes.c_void_p)(
            ("objc_msgSend", objc)
        )
    except (OSError, AttributeError):
        return None, "Metal недоступен"
    create.restype = ctypes.c_void_p
    create.argtypes = []
    register.restype = ctypes.c_void_p
    register.argtypes = [ctypes.c_char_p]
    device = create()
    if not device:
        return None, "Metal не нашёл устройство GPU"
    value = int(send_u64(device, register(b"recommendedMaxWorkingSetSize")))
    return (value, None) if value > 0 else (None, "Metal вернул нулевой лимит")
