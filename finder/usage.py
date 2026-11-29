"""Measure scan socket data and the application's resident memory."""

import ctypes
from ctypes import wintypes
import socket
import sys
from threading import Lock


class Traffic:
    def __init__(self) -> None:
        self._lock = Lock()
        self._sent = 0
        self._received = 0

    def snapshot(self) -> tuple[int, int]:
        with self._lock:
            return self._sent, self._received

    def add(self, sent: int = 0, received: int = 0) -> None:
        with self._lock:
            self._sent += sent
            self._received += received

    def create_socket(self, family=socket.AF_INET, kind=socket.SOCK_STREAM, protocol=0) -> socket.socket:
        return MeteredSocket(self, family, kind, protocol)

    def socket_factory(self, address_info) -> socket.socket:
        return self.create_socket(*address_info[:3])


class MeteredSocket(socket.socket):
    def __init__(self, traffic: Traffic, family, kind, protocol) -> None:
        super().__init__(family, kind, protocol)
        self.traffic = traffic

    def send(self, data, flags=0):
        sent = super().send(data, flags)
        self.traffic.add(sent=sent)
        return sent

    def recv(self, size, flags=0):
        data = super().recv(size, flags)
        self.traffic.add(received=len(data))
        return data

    def recv_into(self, buffer, nbytes=0, flags=0):
        received = super().recv_into(buffer, nbytes, flags)
        self.traffic.add(received=received)
        return received

    if hasattr(socket.socket, "sendmsg"):
        def sendmsg(self, buffers, ancdata=(), flags=0, address=None):
            sent = super().sendmsg(buffers, ancdata, flags, address)
            self.traffic.add(sent=sent)
            return sent


class ProcessMemoryCounters(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
    ]


if sys.platform == "win32":
    kernel = ctypes.WinDLL("kernel32")
    current_process = kernel.GetCurrentProcess
    current_process.argtypes = ()
    current_process.restype = wintypes.HANDLE
    read_memory = kernel.K32GetProcessMemoryInfo
    read_memory.argtypes = (wintypes.HANDLE, ctypes.POINTER(ProcessMemoryCounters), wintypes.DWORD)
    read_memory.restype = wintypes.BOOL


def working_set_bytes() -> int | None:
    if sys.platform != "win32":
        return None
    counters = ProcessMemoryCounters()
    counters.cb = ctypes.sizeof(counters)
    if read_memory(current_process(), ctypes.byref(counters), counters.cb):
        return counters.WorkingSetSize
    return None


def format_bytes(size: int) -> str:
    amount = float(size)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if amount < 1024 or unit == "TiB":
            return f"{size:,} B" if unit == "B" else f"{amount:.1f} {unit}"
        amount /= 1024
