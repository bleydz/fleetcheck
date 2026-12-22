import time
from threading import Timer

from conftest import Server

from fleetcheck.config import Job
from fleetcheck.probes import HttpProbe, TcpProbe
from fleetcheck.runner import run


def test_results_keep_the_order_of_the_jobs(server: Server, closed_port: int) -> None:
    jobs = [
        Job("slow", "a", HttpProbe(f"{server.url}/slow")),
        Job("refused", "b", TcpProbe("127.0.0.1", closed_port)),
        Job("fast", "c", HttpProbe(f"{server.url}/")),
    ]
    results = run(jobs)
    assert [(r.job.check, r.ok) for r in results] == [
        ("slow", True),
        ("refused", False),
        ("fast", True),
    ]


def test_probes_run_at_the_same_time(server: Server) -> None:
    jobs = [Job("slow", str(i), HttpProbe(f"{server.url}/slow")) for i in range(10)]
    started = time.monotonic()
    assert all(result.ok for result in run(jobs, workers=10))
    assert time.monotonic() - started < 1.5  # one at a time would take 3 seconds


def test_wait_until_healthy(server: Server) -> None:
    server.broken = True
    Timer(0.3, lambda: setattr(server, "broken", False)).start()
    jobs = [
        Job("healthz", "a", HttpProbe(f"{server.url}/healthz")),
        Job("home", "a", HttpProbe(f"{server.url}/")),
    ]
    seen: list[int] = []
    healthz, home = run(
        jobs, wait=10, interval=0.1, on_retry=lambda failing, left: seen.append(failing)
    )
    assert healthz.ok and healthz.attempts > 1
    assert home.ok and home.attempts == 1  # a check that passed is left alone
    assert set(seen) == {1}


def test_wait_gives_up(closed_port: int) -> None:
    started = time.monotonic()
    (result,) = run([Job("ssh", "a", TcpProbe("127.0.0.1", closed_port))], wait=0.3, interval=0.1)
    assert not result.ok and result.attempts > 1
    assert 0.3 <= time.monotonic() - started < 2
