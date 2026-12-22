"""Read an Ansible inventory: YAML, or the JSON that `ansible-inventory --list` prints."""

import json
from dataclasses import dataclass, field
from typing import Any

import yaml

# Ansible itself can flatten anything fleetcheck does not read.
HINT = "try: ansible-inventory -i <inventory> --list | fleetcheck -i - ..."


class InputError(Exception):
    """The inventory or the checks file is wrong. The CLI turns this into exit code 2."""


@dataclass
class Group:
    hosts: list[str] = field(default_factory=list)
    children: list[str] = field(default_factory=list)
    vars: dict[str, Any] = field(default_factory=dict)


@dataclass
class Inventory:
    hosts: dict[str, dict[str, Any]]  # host name -> its final variables
    groups: dict[str, list[str]]  # group name -> hosts, including those in child groups

    def select(self, name: str) -> list[str]:
        """Return the hosts for a group or a single host name. No match is an error."""
        if name in self.groups:
            found = self.groups[name]
        elif name in self.hosts:
            found = [name]
        else:
            raise InputError(f"no group or host called '{name}' in the inventory")
        if not found:
            raise InputError(f"group '{name}' has no hosts")
        return found


def parse_inventory(text: str) -> Inventory:
    # JSON first: it is unambiguous, and an Ansible YAML inventory is never valid JSON by accident.
    try:
        data = json.loads(text)
    except ValueError:
        try:
            data = yaml.safe_load(text)
        except yaml.YAMLError as exc:
            raise InputError(f"inventory is not valid YAML or JSON: {exc}\n{HINT}") from exc

    if not isinstance(data, dict) or not data:
        raise InputError(f"inventory must be a mapping of groups; INI is not supported\n{HINT}")
    if "plugin" in data:
        raise InputError(f"this is a dynamic inventory config, not a list of hosts\n{HINT}")

    groups: dict[str, Group] = {"all": Group()}
    hostvars: dict[str, dict[str, Any]] = {}
    if "_meta" in data:
        _read_list_output(data, groups, hostvars)
    else:
        for name, body in data.items():
            _read_yaml_group(str(name), body, groups, hostvars)
    return _resolve(groups, hostvars)


def _mapping(value: Any, where: str) -> dict[Any, Any]:
    if value is None:  # "web1:" with nothing after it is normal in an inventory
        return {}
    if not isinstance(value, dict):
        raise InputError(f"{where} must be a mapping")
    return value


def _read_yaml_group(
    name: str, body: Any, groups: dict[str, Group], hostvars: dict[str, dict[str, Any]]
) -> None:
    body = _mapping(body, f"group '{name}'")
    unknown = set(map(str, body)) - {"hosts", "children", "vars"}
    if unknown:
        raise InputError(f"group '{name}' has unknown keys: {', '.join(sorted(unknown))}")

    group = groups.setdefault(name, Group())
    group.vars.update(_mapping(body.get("vars"), f"vars of group '{name}'"))
    for key, host_vars in _mapping(body.get("hosts"), f"hosts of group '{name}'").items():
        host = str(key)
        if "[" in host:
            raise InputError(f"host range '{host}' is not supported\n{HINT}")
        group.hosts.append(host)
        hostvars.setdefault(host, {}).update(_mapping(host_vars, f"host '{host}'"))
    for child, child_body in _mapping(body.get("children"), f"children of '{name}'").items():
        group.children.append(str(child))
        _read_yaml_group(str(child), child_body, groups, hostvars)


def _read_list_output(
    data: dict[str, Any], groups: dict[str, Group], hostvars: dict[str, dict[str, Any]]
) -> None:
    """Ansible has already merged group variables into `_meta.hostvars` here."""
    for host, raw in _mapping(_mapping(data["_meta"], "_meta").get("hostvars"), "hostvars").items():
        hostvars[host] = _unwrap(_mapping(raw, f"host '{host}'"))
    for name, raw in data.items():
        if name == "_meta":
            continue
        body = _mapping(raw, f"group '{name}'")
        group = groups.setdefault(name, Group())
        group.hosts.extend(body.get("hosts", []))
        group.children.extend(body.get("children", []))
        group.vars.update(_unwrap(_mapping(body.get("vars"), f"vars of group '{name}'")))
        for child in group.children:
            groups.setdefault(child, Group())


def _unwrap(variables: dict[str, Any]) -> dict[str, Any]:
    """Ansible prints text from a dynamic inventory as {"__ansible_unsafe": "text"}."""
    return {
        name: value["__ansible_unsafe"]
        if isinstance(value, dict) and value.keys() == {"__ansible_unsafe"}
        else value
        for name, value in variables.items()
    }


def _resolve(groups: dict[str, Group], hostvars: dict[str, dict[str, Any]]) -> Inventory:
    """Work out who is in each group and merge variables the way Ansible does.

    Precedence, lowest first: all, parent group, child group, host. Groups at the same depth
    merge in name order, so the last name wins.
    """
    for name, group in groups.items():
        if "ansible_group_priority" in group.vars:
            raise InputError(f"group '{name}': ansible_group_priority is not supported\n{HINT}")

    has_parent = {child for group in groups.values() for child in group.children}
    groups["all"].children += [g for g in groups if g != "all" and g not in has_parent]

    depths: dict[str, int] = {}
    _measure_depth("all", groups, depths, path=())
    if len(depths) < len(groups):  # only a loop can be cut off from "all"
        loop = sorted(set(groups) - set(depths))
        raise InputError(f"groups include each other: {', '.join(loop)}")

    members = {name: _members(name, groups) for name in groups}
    hosts: dict[str, dict[str, Any]] = {}
    for host in members["all"]:
        merged: dict[str, Any] = {}
        for name in sorted(groups, key=lambda g: (depths[g], g)):
            if host in members[name]:
                merged.update(groups[name].vars)
        hosts[host] = merged | hostvars.get(host, {}) | {"inventory_hostname": host}
    return Inventory(hosts, {name: list(found) for name, found in members.items()})


def _measure_depth(
    name: str, groups: dict[str, Group], depths: dict[str, int], path: tuple[str, ...]
) -> None:
    """Depth is the longest route from "all", which is how Ansible ranks groups."""
    if name in path:
        raise InputError(f"groups include each other: {' > '.join([*path, name])}")
    if len(path) >= depths.get(name, 0):
        depths[name] = len(path)
        for child in groups[name].children:
            _measure_depth(child, groups, depths, (*path, name))


def _members(name: str, groups: dict[str, Group]) -> dict[str, None]:
    found = dict.fromkeys(groups[name].hosts)  # a dict, not a set, to keep the file's order
    for child in groups[name].children:
        found |= _members(child, groups)
    return found
