"""Local inference defaults. Explicit model choices remain available."""
import ctypes
import gc
import os
import threading
from contextvars import ContextVar
from functools import wraps

_lock = threading.Lock()
_cpu = ContextVar("force_cpu", default=False)


def ram_gb():
    if os.name == "nt":
        class Memory(ctypes.Structure):
            _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong),
                        ("total", ctypes.c_ulonglong), ("rest", ctypes.c_ulonglong * 6)]
        info = Memory()
        info.length = ctypes.sizeof(info)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(info)):
            return round(info.total / 2**30)
    return 8


def defaults(ram, vram, cores):
    gpu = vram >= 3
    low = ram < 8
    light_whisper = low or (not gpu and cores <= 4)
    large = vram >= 8 and ram >= 12
    return {
        "device": "cuda" if gpu else "cpu",
        "ram_gb": ram, "vram_gb": vram,
        "default_model": "htdemucs_ft" if large else "htdemucs",
        "segment": 3 if low else (7 if vram >= 6 else 5),
        "whisper_model": "tiny" if light_whisper else ("small" if gpu or ram >= 16 else "base"),
        "threads": max(1, min(4 if low else 8, cores - 1)),
    }


def profile():
    vram = 0
    if not _cpu.get():
        try:
            import torch
            if torch.cuda.is_available():
                vram = round(torch.cuda.get_device_properties(0).total_memory / 2**30, 1)
        except Exception:
            pass
    return defaults(ram_gb(), vram, os.cpu_count() or 1)


def adaptive(fn):
    """Run one AI task at a time and retry GPU failures once outside the traceback."""
    @wraps(fn)
    def run(*args, **kwargs):
        with _lock:
            settings = profile()
            try:
                import torch
                torch.set_num_threads(settings["threads"])
            except ImportError:
                pass
            try:
                return fn(*args, **kwargs)
            except (RuntimeError, OSError, ValueError) as exc:
                if settings["device"] != "cuda" or not any(
                    word in str(exc).lower() for word in
                    ("cuda", "cudnn", "cublas", "out of memory", "gpu")
                ):
                    raise
                print(f"{fn.__name__}: GPU failed, retrying on CPU: {exc}")
            gc.collect()
            torch.cuda.empty_cache()
            token = _cpu.set(True)
            try:
                return fn(*args, **kwargs)
            finally:
                _cpu.reset(token)
    return run
