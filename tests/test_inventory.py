from pathlib import Path

import pytest

from fleetcheck.inventory import InputError, parse_inventory

DATA = Path(__file__).parent / "data"


def test_agrees_with_ansible() -> None:
    """nested.json is real `ansible-inventory --list` output for nested.yml."""
    ours = parse_inventory((DATA / "nested.yml").read_text())
    ansible = parse_inventory((DATA / "nested.json").read_text())

    assert ours.hosts == ansible.hosts
    for name, hosts in ours.groups.items():
        assert sorted(hosts) == sorted(ansible.groups[name])


def test_precedence() -> None:
    hosts = parse_inventory((DATA / "nested.yml").read_text()).hosts
    assert hosts["web1"]["level"] == "host"  # host beats group
    assert hosts["web2"]["level"] == "web"  # child beats parent, then the last name wins
    assert hosts["web2"]["tie"] == "app"  # a deeper group beats a shallower one
    assert hosts["web2"]["only_prod"] == 2
    assert hosts["lonely"]["level"] == "all"


def test_select() -> None:
    inventory = parse_inventory("{web: {hosts: {web1: , web2: }}, lb: {hosts: {lb1: }}, empty: }")
    assert inventory.select("all") == ["web1", "web2", "lb1"]
    assert inventory.select("web") == ["web1", "web2"]
    assert inventory.select("lb1") == ["lb1"]
    with pytest.raises(InputError, match="no group or host called 'db'"):
        inventory.select("db")
    with pytest.raises(InputError, match="'empty' has no hosts"):
        inventory.select("empty")


def test_text_from_a_dynamic_inventory() -> None:
    """The shape that aws_ec2, gcp_compute and azure_rm hosts have in `ansible-inventory --list`."""
    text = """{
      "_meta": {"hostvars": {"demo-web1": {
        "ansible_host": {"__ansible_unsafe": "192.0.2.1"},
        "ansible_port": 22,
        "secret": {"__ansible_vault": "$ANSIBLE_VAULT;1.1;AES256"}
      }}},
      "all": {"children": ["web"]},
      "web": {"hosts": ["demo-web1"], "vars": {"region": {"__ansible_unsafe": "eu-west-2"}}}
    }"""
    host = parse_inventory(text).hosts["demo-web1"]
    assert (host["ansible_host"], host["ansible_port"]) == ("192.0.2.1", 22)
    assert host["region"] == "eu-west-2"
    assert host["secret"] == {"__ansible_vault": "$ANSIBLE_VAULT;1.1;AES256"}


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "must be a mapping"),
        ("[web]\nweb1 ansible_host=10.0.0.1\n", "not valid YAML or JSON"),
        ("[web]\n", "INI is not supported"),
        ("web: {hosts: [web1]}", "hosts of group 'web' must be a mapping"),
        ("web: {hosts: {'web[1:3]': }}", "host range"),
        ("web: {host: {web1: }}", "unknown keys: host"),
        ("web: {vars: {ansible_group_priority: 5}}", "ansible_group_priority"),
        ("plugin: amazon.aws.aws_ec2", "dynamic inventory config"),
        ("a: {children: {b: }}\nb: {children: {a: }}", "include each other"),
        ("all: {children: {a: {children: {b: {children: {a: }}}}}}", "include each other"),
    ],
)
def test_rejects(text: str, message: str) -> None:
    with pytest.raises(InputError, match=message):
        parse_inventory(text)
