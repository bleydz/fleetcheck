import io
import json
from pathlib import Path

import pytest
from conftest import Server

from fleetcheck.cli import main
from fleetcheck.report import _escape

CHECKS = """
checks:
  - name: port
    hosts: all
    tcp: { address: "${ansible_host}", port: "${ansible_port}" }
  - name: site
    hosts: lb
    http: { url: "${service_url}/healthz", contains: "1.1.0" }
"""


@pytest.fixture
def args(tmp_path: Path, server: Server) -> list[str]:
    (tmp_path / "inventory.yml").write_text(
        f"lb: {{hosts: {{lb1: {{ansible_host: 127.0.0.1, ansible_port: {server.server_port},"
        f" service_url: '{server.url}'}}}}}}"
    )
    (tmp_path / "checks.yml").write_text(CHECKS)
    return ["-i", str(tmp_path / "inventory.yml"), "-c", str(tmp_path / "checks.yml")]


def test_all_pass(args: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    assert main(args) == 0
    assert "2 of 2 checks passed" in capsys.readouterr().out


def test_failure_exits_1(
    args: list[str], server: Server, capsys: pytest.CaptureFixture[str]
) -> None:
    server.broken = True
    assert main(args) == 1
    out = capsys.readouterr().out
    assert "status 503, expected 200" in out
    assert "1 of 2 checks passed" in out


def test_bad_input_exits_2(args: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    assert main([*args, "-i", "/no/such/file"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "cannot read /no/such/file" in captured.err


@pytest.mark.parametrize(
    "option", [["--timeout", "0"], ["--wait", "-1"], ["--wait", "nan"], ["--workers", "0"]]
)
def test_bad_option_exits_2(args: list[str], option: list[str]) -> None:
    with pytest.raises(SystemExit) as caught:
        main([*args, *option])
    assert caught.value.code == 2


def test_inventory_from_stdin(
    args: list[str], server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    listing = {
        "_meta": {
            "hostvars": {
                "lb1": {
                    "ansible_host": "127.0.0.1",
                    "ansible_port": server.server_port,
                    "service_url": server.url,
                }
            }
        },
        "all": {"children": ["ungrouped", "lb"]},
        "lb": {"hosts": ["lb1"]},
    }
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(listing)))
    assert main([*args, "-i", "-"]) == 0


def test_json_stays_clean_while_waiting(
    args: list[str], server: Server, capsys: pytest.CaptureFixture[str]
) -> None:
    server.broken = True
    assert main([*args, "--format", "json", "--wait", "0.1"]) == 1
    captured = capsys.readouterr()
    document = json.loads(captured.out)
    assert (document["ok"], document["passed"], document["failed"]) == (False, 1, 1)
    assert document["results"][1]["attempts"] == 2
    assert "1 of 2 failing, retrying" in captured.err


def test_prom(args: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    assert main([*args, "--format", "prom"]) == 0
    assert 'fleetcheck_success{check="site",host="lb1"} 1\n' in capsys.readouterr().out


def test_prom_labels_are_escaped() -> None:
    assert _escape('a"b\\c\nd') == 'a\\"b\\\\c\\nd'
