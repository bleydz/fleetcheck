"""Turn results into a table, JSON, or Prometheus text."""

import json
import time

from fleetcheck.runner import Result


def table(results: list[Result]) -> str:
    rows = [("RESULT", "CHECK", "HOST", "TARGET", "TIME", "DETAIL")]
    for r in results:
        detail = r.detail if r.attempts == 1 else f"{r.detail} (attempt {r.attempts})"
        rows.append(
            (
                "ok" if r.ok else "FAIL",
                r.job.check,
                r.job.host,
                r.job.probe.target,
                f"{r.seconds * 1000:.0f} ms",
                detail,
            )
        )
    widths = [max(map(len, column)) for column in zip(*rows, strict=True)]
    lines = [
        "  ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True)).rstrip()
        for row in rows
    ]
    passed = sum(r.ok for r in results)
    return "\n".join([*lines, "", f"{passed} of {len(results)} checks passed"])


def as_json(results: list[Result]) -> str:
    document = {
        "ok": all(r.ok for r in results),
        "passed": sum(r.ok for r in results),
        "failed": sum(not r.ok for r in results),
        "results": [
            {
                "check": r.job.check,
                "host": r.job.host,
                "target": r.job.probe.target,
                "ok": r.ok,
                "detail": r.detail,
                "ms": round(r.seconds * 1000, 1),
                "attempts": r.attempts,
            }
            for r in results
        ],
    }
    return json.dumps(document, indent=2)


def prom(results: list[Result]) -> str:
    """Text for node_exporter's textfile collector."""
    lines = [
        "# HELP fleetcheck_success Whether the check passed (1) or failed (0).",
        "# TYPE fleetcheck_success gauge",
        *(f"fleetcheck_success{_labels(r)} {int(r.ok)}" for r in results),
        "# HELP fleetcheck_duration_seconds How long the last attempt took.",
        "# TYPE fleetcheck_duration_seconds gauge",
        *(f"fleetcheck_duration_seconds{_labels(r)} {r.seconds:.6f}" for r in results),
        "# HELP fleetcheck_last_run_timestamp_seconds When fleetcheck finished.",
        "# TYPE fleetcheck_last_run_timestamp_seconds gauge",
        f"fleetcheck_last_run_timestamp_seconds {time.time():.0f}",
    ]
    return "\n".join(lines)


def _labels(result: Result) -> str:
    return f'{{check="{_escape(result.job.check)}",host="{_escape(result.job.host)}"}}'


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


FORMATS = {"table": table, "json": as_json, "prom": prom}
