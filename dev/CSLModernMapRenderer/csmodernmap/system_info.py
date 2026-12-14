# -*- coding: utf-8 -*-
"""渲染器硬件信息和默认抗锯齿设置。"""

import os
import sys


def total_memory_gb() -> float | None:
    """在不强制依赖 psutil 的情况下读取物理内存容量。"""
    try:
        if sys.platform == "win32":
            import ctypes

            class _MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            st = _MEMORYSTATUSEX()
            st.dwLength = ctypes.sizeof(st)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
                return st.ullTotalPhys / (1024 ** 3)
        try:
            import psutil  # noqa: PLC0415  可选依赖，非 Windows 兜底
            memory = psutil.virtual_memory()
            return memory.total / (1024 ** 3)
        except Exception:
            pass
    except Exception:
        pass
    return None


def cpu_cores() -> int:
    """逻辑核心数；检测失败回退 4。"""
    return os.cpu_count() or 4


def automatic_antialias() -> bool:
    """低于 8 GiB 或不超过 4 个逻辑核心时默认关闭抗锯齿。"""
    memory = total_memory_gb()
    return (memory is None or memory >= 8) and cpu_cores() > 4
