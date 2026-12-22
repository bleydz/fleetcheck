# fleetcheck

[![CI](https://github.com/bleydz/fleetcheck/actions/workflows/ci.yml/badge.svg)](https://github.com/bleydz/fleetcheck/actions/workflows/ci.yml)

A post-deploy gate: it reads an Ansible inventory, probes every host at once, and exits non-zero unless the service is really up. "Ansible finished" does not mean "the service works", because the app may still be starting, the wrong version may be live, or the load balancer may point at nothing.

It takes the place of a `sleep 30` and a `curl` in the pipeline, with checks that wait, name the host that failed, and stop the pipeline.

> **What has been tested:** the tests use real sockets and HTTP servers on localhost, and `make demo` checks two containers. It has not been run against live cloud hosts.

[Quick start](#quick-start) · [Example output](#example-output) · [Options](#options) · [Use in CI](#use-in-ci) · [How it works](#how-it-works) · [Testing](#testing) · [Limits](#limits-and-what-is-left-out)

## What it does

```
 inventory.yml ──┐
 (who to check)  ├──► one job per check and host ──► probe in parallel ──► table, JSON or
 checks.yml ─────┘                                    │            ▲       Prometheus text,
 (what to check)                                      └─ --wait ───┘       and an exit code
                                                    retry the failures
```

There are two kinds of check: a TCP port accepts a connection, or an HTTP URL returns the right status, text and speed. The hosts come from the inventory you already deploy with, so there is no second list to keep up to date.

## Requirements

- Python 3.11 or later. The only dependency is PyYAML.
- `pipx` and `git`, to install it
- Docker and `make`, for the demo only

On Windows, use WSL 2 and clone inside its own filesystem (`~/`), not `/mnt/c`.

## Quick start

To see it work against two containers:

```bash
git clone https://github.com/bleydz/fleetcheck.git
cd fleetcheck
make demo     # starts two web servers on ports 8101 and 8102, then checks them
make down     # removes them
```

To use it on your own hosts:

```bash
pipx install git+https://github.com/bleydz/fleetcheck.git
fleetcheck -i inventory.yml -c checks.yml --wait 60
```

A checks file looks like this. `${...}` is filled in from each host's inventory variables.

```yaml
checks:
  - name: ssh
    hosts: all                      # a group, one host, or all
    tcp:
      address: "${ansible_host}"
      port: "${ansible_port}"       # or just 22

  - name: site
    hosts: lb
    http:
      url: "${service_url}/healthz"
      status: 200                   # optional, 200 by default
      contains: "1.1.0"             # optional, text the body must include
      max_ms: 500                   # optional, slowest acceptable response
```

[examples/](examples/) has this file and an inventory to go with it.

## Example output

From `make demo`. In the lab, `web2` starts five seconds late on purpose:

```
== web2 takes 5 seconds to start, so wait for it
1 of 4 failing, retrying for 30s more
1 of 4 failing, retrying for 28s more
1 of 4 failing, retrying for 26s more
RESULT  CHECK    HOST  TARGET                         TIME  DETAIL
ok      port     web1  127.0.0.1:8101                 4 ms  connected
ok      port     web2  127.0.0.1:8102                 0 ms  connected
ok      healthz  web1  http://127.0.0.1:8101/healthz  2 ms  status 200
ok      healthz  web2  http://127.0.0.1:8102/healthz  4 ms  status 200 (attempt 4)

4 of 4 checks passed

== now with a dead host and the wrong release
RESULT  CHECK    HOST  TARGET                         TIME   DETAIL
ok      port     web1  127.0.0.1:8101                 7 ms   connected
ok      port     web2  127.0.0.1:8102                 5 ms   connected
FAIL    port     web3  127.0.0.1:8109                 5 ms   Connection refused
FAIL    healthz  web1  http://127.0.0.1:8101/healthz  10 ms  body does not contain '1.2.0'
FAIL    healthz  web2  http://127.0.0.1:8102/healthz  10 ms  body does not contain '1.2.0'

2 of 5 checks passed

exit code: 1
```

In the first run, `port` passed on `web2` straight away and only `healthz` had to be retried. Docker accepts connections on a published port before the app behind it is listening. An open port is weak evidence, so check a URL as well where you can.

## Options

| Option | Default | Meaning |
|---|---|---|
| `-i`, `--inventory` | required | Inventory file, or `-` for stdin |
| `-c`, `--checks` | required | Checks file |
| `--wait SEC` | 0 | Keep retrying failed checks, every 2 seconds, for this long |
| `--timeout SEC` | 3 | Limit for one probe |
| `--workers N` | 20 | Probes running at once |
| `--format` | `table` | `table`, `json` or `prom` |

| Exit code | Meaning |
|---|---|
| 0 | Every check passed |
| 1 | At least one check failed |
| 2 | The inventory, checks file or an option is wrong. Nothing was probed |

Codes 1 and 2 are separate so that a pipeline can tell "the service is down" from "the check is broken". A missing variable, an unknown key or a group with no hosts gives 2. None of them counts as a pass:

```
$ fleetcheck -i inventory.yml -c typo.yml
fleetcheck: check 'ssh' on lb1: port uses ${ansibel_port}, which this host does not have
```

## Use in CI

Put it straight after the deploy. A non-zero exit fails the job, so later steps do not run. In GitHub Actions:

```yaml
- run: ansible-playbook -i inventory.yml site.yml
- run: pipx install git+https://github.com/bleydz/fleetcheck.git
- run: fleetcheck -i inventory.yml -c checks.yml --wait 60
```

Progress messages go to stderr, so `--format json > result.json` is always valid JSON.

**Dynamic inventories.** For AWS, GCP, Azure or anything else Ansible has a plugin for, let Ansible do the lookup:

```bash
ansible-inventory -i demo.aws_ec2.yml --list | fleetcheck -i - -c checks.yml
```

**Prometheus.** `--format prom` writes text for node_exporter's textfile collector. Write to a temporary file and rename it, so that a half-written file is never read. Codes 0 and 1 both produce metrics; 2 does not:

```bash
fleetcheck -i inventory.yml -c checks.yml --format prom > fleetcheck.tmp
[ $? -le 1 ] && mv fleetcheck.tmp /var/lib/node_exporter/textfile/fleetcheck.prom
```

## All three repos together

```
terraform-multicloud-hosts ──► build/inventory.yml ─┬─► ansible-web-stack ─► running service
                                                    └─► fleetcheck ────────► checks it
```

[terraform-multicloud-hosts](https://github.com/bleydz/terraform-multicloud-hosts) creates the hosts and writes the inventory. [ansible-web-stack](https://github.com/bleydz/ansible-web-stack) deploys to them. fleetcheck reads the same file and confirms the release is being served. With the three repos side by side, after the first two have run:

```bash
fleetcheck -i ../terraform-multicloud-hosts/build/inventory.yml -c examples/checks.yml --wait 60
```

The inventory is all they share. It has the groups `web` and `lb`, and these variables:

| Variable | Hosts | Meaning |
|---|---|---|
| `ansible_host`, `ansible_port`, `ansible_user` | all | How the control machine reaches the host |
| `private_address` | all | IP or DNS name the other hosts use |
| `service_url` | `lb` | Where the service answers, such as `http://127.0.0.1:8080` |

fleetcheck does not depend on these names. It works with any inventory, using whichever variables your checks file mentions.

A separate lab, [ztp-lab](https://github.com/bleydz/ztp-lab), covers zero-touch provisioning of network devices.

## How it works

| File | Job |
|---|---|
| [inventory.py](src/fleetcheck/inventory.py) | Reads YAML or `ansible-inventory --list` JSON and merges variables: `all`, then parent groups, child groups, and the host last |
| [config.py](src/fleetcheck/config.py) | Validates the checks file and expands it into one job per check and host |
| [probes.py](src/fleetcheck/probes.py) | The TCP and HTTP probes |
| [runner.py](src/fleetcheck/runner.py) | Thread pool and the `--wait` loop |
| [report.py](src/fleetcheck/report.py), [cli.py](src/fleetcheck/cli.py) | Output formats, options, exit codes |

- **Threads, not asyncio.** The work is waiting on sockets for up to a few hundred hosts. A thread pool does that with plain blocking code.
- **`http.client`, not requests.** One GET per check does not need a dependency. Redirects are not followed, so a 302 to a login page is reported as a 302.
- **A deadline as well as a socket timeout.** A socket timeout restarts on every read, so a server that drips out one byte at a time would never trigger it.
- **Only failures are retried.** Once a check has passed, `--wait` does not probe it again.

## Testing

```bash
make test    # unit and integration tests
make lint    # ruff and mypy --strict
make demo    # against real containers
```

The tests use real sockets and HTTP servers on localhost, not mocks: refused, hung, slow, wrong status, wrong body, bad certificate, and a server that recovers during `--wait`. The inventory merging is compared with saved output from `ansible-inventory`. CI runs the tests on Python 3.11 and 3.14, and the demo.

## Limits and what is left out

- It is a one-shot gate, not monitoring. For continuous checks use Prometheus with [blackbox_exporter](https://github.com/prometheus/blackbox_exporter).
- One pass is enough. A service that flaps can pass and then fail again.
- Checks run from where you run fleetcheck. It does not log in to hosts or test links between them.
- `group_vars/` and `host_vars/` directories, INI files, host ranges (`web[1:3]`) and `ansible_group_priority` are not read directly. Pipe `ansible-inventory --list` in instead, which handles them all.
- Vault-encrypted variables cannot be used in a check.
- Jinja values (`{{ ... }}`) are not evaluated. Using one in a check is an error.
- HTTPS certificates are always verified. For a private CA, set `SSL_CERT_FILE`. `HTTP_PROXY` is ignored.
- `contains` looks at the first 1 MiB of the body. `--timeout` does not cover slow DNS lookups.
- Left out on purpose: certificate expiry, commands over SSH, a daemon mode, notifications and plugins.

## Licence

[MIT](LICENSE)
