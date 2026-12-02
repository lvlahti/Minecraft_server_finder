"""Check a lazy IPv4 range or a saved result set with a bounded pool of workers."""

import asyncio
from dataclasses import dataclass
from ipaddress import IPv4Address
import socket
import threading

import aiohttp

from .models import ScanOptions
from .protocols import probe_server, scan_host
from .results import ResultStore
from .usage import Traffic


@dataclass(frozen=True, slots=True)
class ScanProgress:
    checked: int
    found: int
    sent: int
    received: int
    outcome: str | None
    error: str


class ScanSession:
    def __init__(self, options: ScanOptions, store: ResultStore, *, refresh_count: int | None = None,
                 refresh_rows: tuple[int, ...] = ()) -> None:
        self.options = options
        self.store = store
        self.refresh_count = refresh_count
        self.refresh_rows = refresh_rows
        self.traffic = Traffic()
        self._lock = threading.Lock()
        self._checked = self._found = 0
        self._outcome = None
        self._error = ""
        self._paused = False
        self._stopped = False
        self._loop = None
        self._gate = None
        self._task = None
        self._thread = threading.Thread(target=self._run, name="minecraft-scan", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def progress(self) -> ScanProgress:
        with self._lock:
            return ScanProgress(self._checked, self._found, *self.traffic.snapshot(), self._outcome, self._error)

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
        error_text = ""
        try:
            # Use socket methods for actual byte counts. Three sockets per worker remain below the Windows limit.
            asyncio.run(self._scan(), loop_factory=asyncio.SelectorEventLoop)
        except asyncio.CancelledError:
            outcome = "Stopped"
        except Exception as error:
            while isinstance(error, ExceptionGroup) and len(error.exceptions) == 1:
                error = error.exceptions[0]
            outcome = "Failed"
            error_text = f"{type(error).__name__}: {error}"
        else:
            outcome = "Stopped" if self._stopped else "Complete"
        with self._lock:
            self._outcome, self._error = outcome, error_text

    async def _scan(self) -> None:
        gate = asyncio.Event()
        with self._lock:
            if self._stopped:
                raise asyncio.CancelledError
            self._gate = gate
            self._loop = asyncio.get_running_loop()
            self._task = asyncio.current_task()

        refresh_count = self.refresh_count

        async def worker(client: aiohttp.ClientSession) -> None:
            for target in targets:
                while True:
                    with self._lock:
                        if self._stopped:
                            return
                        if not self._paused:
                            break
                        gate.clear()
                    await gate.wait()
                if refresh_count is None:
                    servers = await scan_host(client, str(IPv4Address(target)), self.options, self.traffic)
                    if servers:
                        self.store.append(db, servers)
                    found = len(servers)
                else:
                    row_id, ip, port, edition = target
                    status = await probe_server(client, ip, port, edition, self.options.timeout_ms / 1000, self.traffic)
                    self.store.update_status(db, row_id, status)
                    found = int(status is not None)
                with self._lock:
                    self._checked += 1
                    self._found += found

        try:
            # Connect directly to the selected IP and discard cookies from status servers.
            with self.store.writer() as db:
                if refresh_count is None:
                    targets = iter(range(int(self.options.first), int(self.options.last) + 1))
                    target_count = self.options.size
                else:
                    targets = self.store.refresh_targets(db, refresh_count, self.refresh_rows)
                    target_count = len(self.refresh_rows) or refresh_count
                connector = aiohttp.TCPConnector(force_close=True, family=socket.AF_INET,
                                                  limit=self.options.workers, socket_factory=self.traffic.socket_factory)
                async with aiohttp.ClientSession(
                    connector=connector,
                    cookie_jar=aiohttp.DummyCookieJar(),
                    auto_decompress=False,
                    headers={"Accept": "application/json", "Accept-Encoding": "identity"},
                ) as client:
                    async with asyncio.TaskGroup() as group:
                        for _ in range(min(target_count, self.options.workers)):
                            group.create_task(worker(client))
        finally:
            with self._lock:
                self._loop = self._task = self._gate = None
