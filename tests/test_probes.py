import socket
import ssl
import subprocess
import time
from pathlib import Path
from threading import Thread

import pytest
from conftest import Handler, Server

from fleetcheck.probes import HttpProbe, ProbeFailed, TcpProbe


def test_tcp_connects(server: Server) -> None:
    assert TcpProbe("127.0.0.1", server.server_port).run(1) == "connected"


def test_tcp_refused(closed_port: int) -> None:
    with pytest.raises(ProbeFailed, match="Connection refused"):
        TcpProbe("127.0.0.1", closed_port).run(1)


@pytest.mark.parametrize("address", ["no-such-host.invalid", "a..b"])
def test_tcp_bad_name(address: str) -> None:
    with pytest.raises(ProbeFailed):
        TcpProbe(address, 80).run(1)


def test_http_ok(server: Server) -> None:
    assert HttpProbe(f"{server.url}/", contains="1.1.0", max_ms=2000).run(2) == "status 200"
    assert HttpProbe(f"{server.url}/missing", status=404).run(2) == "status 404"


def test_http_sends_path_and_query(server: Server) -> None:
    HttpProbe(f"{server.url}/echo?a=1&b=2", contains="/echo?a=1&b=2").run(2)


@pytest.mark.parametrize(
    ("path", "options", "message"),
    [
        ("/missing", {}, "status 404, expected 200"),
        ("/moved", {}, "status 302, expected 200"),  # redirects are reported, not followed
        ("/", {"contains": "1.2.0"}, "body does not contain '1.2.0'"),
        ("/slow", {"max_ms": 50}, r"took \d+ ms, limit 50 ms"),
    ],
)
def test_http_fails(server: Server, path: str, options: dict[str, object], message: str) -> None:
    with pytest.raises(ProbeFailed, match=message):
        HttpProbe(server.url + path, **options).run(2)  # type: ignore[arg-type]


def test_http_refused(closed_port: int) -> None:
    with pytest.raises(ProbeFailed, match="Connection refused"):
        HttpProbe(f"http://127.0.0.1:{closed_port}/").run(1)


def test_http_hung_server_times_out(silent_port: int) -> None:
    started = time.monotonic()
    with pytest.raises(ProbeFailed, match="timed out"):
        HttpProbe(f"http://127.0.0.1:{silent_port}/").run(0.2)
    assert time.monotonic() - started < 1


def test_http_dripping_body_hits_the_deadline() -> None:
    """Each byte arrives inside the socket timeout, so only the overall deadline stops it."""

    def drip(listener: socket.socket) -> None:
        connection, _ = listener.accept()
        with connection:
            connection.recv(1024)
            connection.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 1000\r\n\r\n")
            try:
                while True:
                    connection.sendall(b"x")
                    time.sleep(0.05)
            except OSError:
                pass  # the probe gave up and closed the connection

    with socket.create_server(("127.0.0.1", 0)) as listener:
        thread = Thread(target=drip, args=(listener,))
        thread.start()
        started = time.monotonic()
        with pytest.raises(ProbeFailed, match="timed out reading the body"):
            HttpProbe(f"http://127.0.0.1:{listener.getsockname()[1]}/").run(0.3)
        assert time.monotonic() - started < 1
        thread.join()


def test_http_body_cut_short() -> None:
    def cut(listener: socket.socket) -> None:
        connection, _ = listener.accept()
        with connection:
            connection.recv(1024)
            connection.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 1000\r\n\r\n1.1.0")

    with socket.create_server(("127.0.0.1", 0)) as listener:
        thread = Thread(target=cut, args=(listener,))
        thread.start()
        with pytest.raises(ProbeFailed, match="5 bytes read, 995 more expected"):
            HttpProbe(f"http://127.0.0.1:{listener.getsockname()[1]}/", contains="1.1.0").run(1)
        thread.join()


def test_https_certificate_is_verified(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cert, key = tmp_path / "cert.pem", tmp_path / "key.pem"
    name = ["-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost"]
    new_cert = ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", *name]
    subprocess.run([*new_cert, "-keyout", key, "-out", cert], check=True, capture_output=True)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    with Server(("127.0.0.1", 0), Handler) as server:
        server.socket = context.wrap_socket(server.socket, server_side=True)
        Thread(target=server.serve_forever, daemon=True).start()
        probe = HttpProbe(f"https://localhost:{server.server_port}/")

        with pytest.raises(ProbeFailed, match="certificate verify failed"):
            probe.run(2)
        monkeypatch.setenv("SSL_CERT_FILE", str(cert))  # how to trust a private CA
        assert probe.run(2) == "status 200"
        server.shutdown()
