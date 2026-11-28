"""Run network work off the GUI thread and report one event per checked IP."""

import asyncio
from dataclasses import dataclass
from ipaddress import IPv4Address
from queue import SimpleQueue
import threading

import aiohttp

from .models import ScanOptions, ServerStatus
from .protocols import scan_host


@dataclass(frozen=True, slots=True)
class HostChecked:
    servers: tuple[ServerStatus, ...]


@dataclass(frozen=True, slots=True)
class ScanFinished:
    outcome: str
    error: str = ""


class ScanSession:
    def __init__(self, options: ScanOptions, messages: SimpleQueue[HostChecked | ScanFinished]) -> None:
        self.options = options
        self.messages = messages
        self._lock = threading.Lock()
        self._paused = False
        self._stopped = False
        self._loop = None
        self._gate = None
        self._task = None
        self._thread = threading.Thread(target=self._run, name="minecraft-scan", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def pause(self, paused: bool) -> None:
        with self._lock:
            self._paused = paused
            if not paused and self._loop is not None:
                self._loop.call_soon_threadsafe(self._gate.set)

    def stop(self) -> None:
        with self._lock:
            if self._stopped:
                return
            self._stopped = True
            if self._loop is not None:
                self._loop.call_soon_threadsafe(self._task.cancel)

    def _run(self) -> None:
        try:
            asyncio.run(self._scan())
        except asyncio.CancelledError:
            finished = ScanFinished("Stopped")
        except Exception as error:
            finished = ScanFinished("Failed", f"{type(error).__name__}: {error}")
        else:
            with self._lock:
                finished = ScanFinished("Stopped" if self._stopped else "Complete")
        self.messages.put(finished)

    async def _scan(self) -> None:
        gate = asyncio.Event()
        with self._lock:
            if self._stopped:
                raise asyncio.CancelledError
            self._gate = gate
            self._loop = asyncio.get_running_loop()
            self._task = asyncio.current_task()

        addresses = iter(range(int(self.options.first), int(self.options.last) + 1))

        async def worker(client: aiohttp.ClientSession) -> None:
            # Each worker claims one IP before yielding, so no IP is checked twice.
            for address in addresses:
                while True:
                    with self._lock:
                        if self._stopped:
                            return
                        if not self._paused:
                            break
                        gate.clear()
                    await gate.wait()
                servers = await scan_host(client, str(IPv4Address(address)), self.options)
                self.messages.put(HostChecked(servers))

        try:
            # Connect directly to the selected IP and discard cookies from status servers.
            connector = aiohttp.TCPConnector(force_close=True)
            async with aiohttp.ClientSession(
                connector=connector,
                cookie_jar=aiohttp.DummyCookieJar(),
                auto_decompress=False,
                headers={"Accept": "application/json", "Accept-Encoding": "identity"},
            ) as client:
                async with asyncio.TaskGroup() as group:
                    for _ in range(min(self.options.size, self.options.workers)):
                        group.create_task(worker(client))
        finally:
            with self._lock:
                self._loop = self._task = self._gate = None
