from pathlib import Path

import pytest

from fleetcheck.config import parse_checks
from fleetcheck.inventory import InputError, parse_inventory
from fleetcheck.probes import HttpProbe, TcpProbe

ROOT = Path(__file__).parent.parent
INVENTORY = parse_inventory(
    """
web:
  hosts:
    web1: {ip: 10.0.0.1, port: 2222, jinja: "{{ other }}", list: [1], blank: "", nothing: }
    web2: {ip: 10.0.0.2, port: 2223, extra: yes}
"""
)


def check(body: str, hosts: str = "web1") -> str:
    return f"checks: [{{name: c, hosts: {hosts}, {body}}}]"


def test_expands_one_job_per_host() -> None:
    jobs = parse_checks(check('tcp: {address: "${ip}", port: "${port}"}', "web"), INVENTORY)
    assert [(job.host, job.probe) for job in jobs] == [
        ("web1", TcpProbe("10.0.0.1", 2222)),
        ("web2", TcpProbe("10.0.0.2", 2223)),
    ]


def test_http_fields() -> None:
    body = 'http: {url: "http://${ip}/", status: 204, contains: "$$5 on ${inventory_hostname}"}'
    assert parse_checks(check(body), INVENTORY)[0].probe == HttpProbe(
        "http://10.0.0.1/", 204, "$5 on web1", None
    )


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "checks file must be a mapping"),
        ("a: [", "not valid YAML"),
        ("checks: []", "at least one check"),
        ("checks: [1]\nchecks: [2]", "'checks' appears twice"),
        (check("tcp: {address: a, port: 1}, tcp: {address: a, port: 2}"), "'tcp' appears twice"),
        ("checks: [{name: c}]", "check 1 is missing: hosts"),
        (check("tcp: {address: a, port: 1}", "db"), "check 'c': no group or host called 'db'"),
        (check("tpc: {address: a, port: 1}"), "unknown keys: tpc"),
        (check("tcp: {address: a, port: 1}, http: {url: http://a}"), "exactly one of"),
        (check("tcp: {address: a}"), "missing: port"),
        (check("tcp: {address: a, port: 70000}"), "1 to 65535"),
        (check('tcp: {address: "${nope}", port: 1}'), "on web1: address uses .*nope.*not have"),
        (check('tcp: {address: "${jinja}", port: 1}'), "Jinja template"),
        (check('tcp: {address: "${list}", port: 1}'), "not a single value"),
        (check('tcp: {address: "${nothing}", port: 1}'), "not a single value"),
        (check('tcp: {address: "cost $ 5", port: 1}'), "stray"),
        (check("http: {url: ftp://a}"), "not a plain http"),
        (check('http: {url: "http://a:port/"}'), "not a plain http"),
        (check('http: {url: "http://a/b c"}'), "not a plain http"),
        (check('http: {url: "http://user:secret@a/"}'), "no user name or password"),
        (check("http: {url: http://a, status: ok}"), "status must be"),
        (check("http: {url: http://a, max_ms: 0}"), "max_ms must be"),
        (check("http: {url: http://a, contains: 1.10}"), "put it in quotes"),
        (check('http: {url: http://a, contains: "${blank}"}'), "which is empty"),
        (
            "checks: [{name: c, hosts: web1, tcp: {address: a, port: 1}},"
            " {name: c, hosts: web1, tcp: {address: a, port: 2}}]",
            "two checks are called 'c'",
        ),
    ],
)
def test_rejects(text: str, message: str) -> None:
    with pytest.raises(InputError, match=message):
        parse_checks(text, INVENTORY)


def test_variable_missing_on_one_host_is_an_error() -> None:
    with pytest.raises(InputError, match="on web1"):
        parse_checks(check('tcp: {address: "${extra}", port: 1}', "web"), INVENTORY)


@pytest.mark.parametrize(
    ("folder", "checks", "count"),
    [("examples", "checks", 4), ("lab", "checks", 4), ("lab", "checks-broken", 5)],
)
def test_files_in_the_repo_load(folder: str, checks: str, count: int) -> None:
    inventory = parse_inventory((ROOT / folder / "inventory.yml").read_text())
    assert len(parse_checks((ROOT / folder / f"{checks}.yml").read_text(), inventory)) == count
