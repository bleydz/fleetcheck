"""Run the probes in a thread pool and, if asked, keep retrying the ones that fail."""

import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace

from fleetcheck.config import Job
from fleetcheck.probes import ProbeFailed

RETRY_INTERVAL = 2.0


@dataclass(frozen=True)
class Result:
    job: Job
    ok: bool
    detail: str
    seconds: float
    attempts: int = 1


def run_job(job: Job, timeout: float) -> Result:
    started = time.monotonic()
    try:
        ok, detail = True, job.probe.run(timeout)
    except ProbeFailed as exc:
        ok, detail = False, str(exc)
    return Result(job, ok, detail, time.monotonic() - started)


def run(
    jobs: list[Job],
    *,
    timeout: float = 3.0,
    workers: int = 20,
    wait: float = 0.0,
    interval: float = RETRY_INTERVAL,
    on_retry: Callable[[int, float], None] = lambda failing, left: None,
) -> list[Result]:
    """Return one result per job, in order. A check that has passed is not probed again."""
    deadline = time.monotonic() + wait
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(lambda job: run_job(job, timeout), jobs))
        while True:
            failing = [i for i, result in enumerate(results) if not result.ok]
            left = deadline - time.monotonic()
            if not failing or left <= 0:
                return results
            on_retry(len(failing), left)
            time.sleep(min(interval, left))
            retried = pool.map(lambda i: run_job(jobs[i], timeout), failing)
            for i, result in zip(failing, retried, strict=True):
                results[i] = replace(result, attempts=results[i].attempts + 1)
