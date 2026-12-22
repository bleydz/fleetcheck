"""Read the checks file and expand it into one job per check and host."""

from dataclasses import dataclass
from string import Template
from typing import Any
from urllib.parse import urlsplit

import yaml

from fleetcheck.inventory import InputError, Inventory
from fleetcheck.probes import HttpProbe, Probe, TcpProbe


@dataclass(frozen=True)
class Job:
    check: str
    host: str
    probe: Probe


class _Loader(yaml.SafeLoader):
    """Refuses a repeated key. PyYAML keeps only the last one, which would drop a check unseen."""

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
        seen: list[Any] = []
        for key, _ in node.value:
            if key.value in seen:
                raise yaml.MarkedYAMLError(
                    problem=f"'{key.value}' appears twice", problem_mark=key.start_mark
                )
            seen.append(key.value)
        return super().construct_mapping(node, deep)


def parse_checks(text: str, inventory: Inventory) -> list[Job]:
    try:
        data = yaml.load(text, _Loader)
    except yaml.YAMLError as exc:
        raise InputError(f"checks file is not valid YAML: {exc}") from exc

    checks = _fields(data, "checks file", required={"checks"})["checks"]
    if not isinstance(checks, list) or not checks:
        raise InputError("'checks' must be a list with at least one check")

    jobs: list[Job] = []
    seen: set[str] = set()
    for number, raw in enumerate(checks, start=1):
        check = _fields(raw, f"check {number}", {"name", "hosts"}, {"tcp", "http"})
        name, hosts = check["name"], check["hosts"]
        if not isinstance(name, str) or not isinstance(hosts, str):
            raise InputError(f"check {number}: 'name' and 'hosts' must be text")
        if name in seen:
            raise InputError(f"two checks are called '{name}'")
        seen.add(name)
        if ("tcp" in check) == ("http" in check):
            raise InputError(f"check '{name}' needs exactly one of 'tcp' or 'http'")

        try:
            selected = inventory.select(hosts)
        except InputError as exc:
            raise InputError(f"check '{name}': {exc}") from exc
        for host in selected:
            where = f"check '{name}' on {host}"
            jobs.append(Job(name, host, _probe(check, inventory.hosts[host], where)))
    return jobs


def _probe(check: dict[str, Any], variables: dict[str, Any], where: str) -> Probe:
    if "tcp" in check:
        tcp = _fields(check["tcp"], f"{where}: tcp", {"address", "port"})
        return TcpProbe(
            address=_expand(tcp["address"], variables, f"{where}: address"),
            port=_port(_expand(tcp["port"], variables, f"{where}: port"), where),
        )

    http = _fields(check["http"], f"{where}: http", {"url"}, {"status", "contains", "max_ms"})
    status = http.get("status", 200)
    if type(status) is not int or not 100 <= status <= 599:
        raise InputError(f"{where}: status must be a number from 100 to 599")
    max_ms = http.get("max_ms")
    if max_ms is not None and (type(max_ms) not in (int, float) or not max_ms > 0):
        raise InputError(f"{where}: max_ms must be a number above 0")
    contains = http.get("contains")
    if contains is not None:
        # YAML reads an unquoted 1.10 as the number 1.1, so insist on quotes.
        if not isinstance(contains, str) or not contains:
            raise InputError(f"{where}: contains must be text; put it in quotes")
        contains = _expand(contains, variables, f"{where}: contains")
    url = _url(_expand(http["url"], variables, f"{where}: url"), where)
    return HttpProbe(url, status, contains, max_ms)


def _fields(
    value: Any, where: str, required: set[str], optional: set[str] | None = None
) -> dict[str, Any]:
    """Check that a mapping has the keys it needs and no others, so typos are caught."""
    if not isinstance(value, dict):
        raise InputError(f"{where} must be a mapping")
    keys = set(map(str, value))
    if missing := required - keys:
        raise InputError(f"{where} is missing: {', '.join(sorted(missing))}")
    if unknown := keys - required - (optional or set()):
        raise InputError(f"{where} has unknown keys: {', '.join(sorted(unknown))}")
    return value


def _expand(value: Any, variables: dict[str, Any], where: str) -> str:
    """Replace ${name} with the host's variable. Anything unclear is an error, never a guess."""
    template = Template(str(value))
    for name in template.get_identifiers():
        if name not in variables:
            raise InputError(f"{where} uses ${{{name}}}, which this host does not have")
        found = variables[name]
        if not isinstance(found, str | int | float):
            raise InputError(f"{where} uses ${{{name}}}, which is not a single value")
        if found == "":  # an empty 'contains' would match any page
            raise InputError(f"{where} uses ${{{name}}}, which is empty")
        if "{{" in str(found) or "{%" in str(found):
            raise InputError(f"{where} uses ${{{name}}}, which is a Jinja template")
    try:
        return template.substitute(variables)
    except ValueError as exc:
        raise InputError(f"{where} has a stray '$'; write '$$' for a literal one") from exc


def _port(text: str, where: str) -> int:
    if not text.isdecimal() or not 1 <= int(text) <= 65535:
        raise InputError(f"{where}: port must be 1 to 65535, got '{text}'")
    return int(text)


def _url(text: str, where: str) -> str:
    problem = InputError(f"{where}: '{text}' is not a plain http:// or https:// URL")
    try:
        url = urlsplit(text)
        valid_port = url.port != 0  # reading .port also raises ValueError when it is not a number
    except ValueError as exc:
        raise problem from exc
    has_space = any(char.isspace() for char in text)
    if url.scheme not in ("http", "https") or not url.hostname or not valid_port or has_space:
        raise problem
    if url.username is not None:
        raise InputError(f"{where}: put no user name or password in the URL")
    return text
