"""The two probes. `run` returns a short success note or raises ProbeFailed with the reason."""

import http.client
import socket
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

from fleetcheck import __version__

MAX_BODY = 1024 * 1024


class ProbeFailed(Exception):
    pass


@dataclass(frozen=True)
class TcpProbe:
    address: str
    port: int

    @property
    def target(self) -> str:
        return f"{self.address}:{self.port}"

    def run(self, timeout: float) -> str:
        try:
            with socket.create_connection((self.address, self.port), timeout):
                return "connected"
        except (OSError, UnicodeError) as exc:  # UnicodeError: a host name DNS cannot encode
            raise ProbeFailed(_reason(exc)) from exc


@dataclass(frozen=True)
class HttpProbe:
    url: str
    status: int = 200
    contains: str | None = None
    max_ms: float | None = None

    @property
    def target(self) -> str:
        return self.url

    def run(self, timeout: float) -> str:
        started = time.monotonic()
        try:
            status, body = self._get(timeout)
        except (OSError, http.client.HTTPException, UnicodeError) as exc:
            raise ProbeFailed(_reason(exc)) from exc
        elapsed_ms = (time.monotonic() - started) * 1000

        if status != self.status:
            raise ProbeFailed(f"status {status}, expected {self.status}")
        if self.contains is not None and self.contains.encode() not in body:
            raise ProbeFailed(f"body does not contain {self.contains!r}")
        if self.max_ms is not None and elapsed_ms > self.max_ms:
            raise ProbeFailed(f"took {elapsed_ms:.0f} ms, limit {self.max_ms:g} ms")
        return f"status {status}"

    def _get(self, timeout: float) -> tuple[int, bytes]:
        url = urlsplit(self.url)
        connect = (
            http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
        )
        connection = connect(url.hostname or "", url.port, timeout=timeout)
        # The socket timeout restarts on every read, so a server that drips bytes needs a deadline.
        deadline = time.monotonic() + timeout
        try:
            path = (url.path or "/") + (f"?{url.query}" if url.query else "")
            connection.request("GET", path, headers={"User-Agent": f"fleetcheck/{__version__}"})
            response = connection.getresponse()
            body = b""
            while len(body) < MAX_BODY and (chunk := response.read1(65536)):
                body += chunk
                if time.monotonic() > deadline:
                    raise TimeoutError("timed out reading the body")
            if response.length and len(body) < MAX_BODY:  # read1 does not report this itself
                raise http.client.IncompleteRead(body, response.length)
            return response.status, body
        finally:
            connection.close()


Probe = TcpProbe | HttpProbe


def _reason(exc: Exception) -> str:
    if isinstance(exc, OSError) and exc.strerror:
        return exc.strerror
    return str(exc) or type(exc).__name__
