# RacksDock Platform

Marketplace API and the `racksdock` command-line client for renting verified 8× NVIDIA B300 servers on the RacksDock subnet.

[![CI](https://github.com/Racksdock/racksdock-platform/actions/workflows/ci.yml/badge.svg)](https://github.com/Racksdock/racksdock-platform/actions/workflows/ci.yml)
[![License: source-available](https://img.shields.io/badge/license-source--available-lightgrey.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](pyproject.toml)

[Console](https://racksdock.com) · [API reference](https://api.racksdock.com/docs) · [CLI guide](docs/cli.md) · [Marketplace](docs/marketplace.md)

## Contents

- [Overview](#overview)
- [Quick start: rent a server](#quick-start-rent-a-server)
- [REST API](#rest-api)
- [Running the marketplace](#running-the-marketplace)
- [Repository layout](#repository-layout)
- [Development](#development)
- [Documentation](#documentation)
- [Contributing](#contributing)
- [License](#license)

## Overview

RacksDock is a Bittensor subnet that rents whole 8× NVIDIA B300 servers: all eight GPUs, one tenant at a time. This repository is the marketplace between the renters and the miners' servers, and the client that renters use.

What the platform does:

- **Rentals.** A REST API for instances, SSH keys, templates and billing, used by the [console](https://racksdock.com) and the `racksdock` client.
- **Orchestration.** The host agent on every miner's server connects over a WebSocket. A lease reserves a server for exactly one instance.
- **Boot verification.** The platform verifies the NVIDIA GPU attestation of every instance before it reports the instance as active.
- **Public evidence.** Every host event and every verification record is a signed envelope. The verification page of each node and the scoring snapshot that validators use are built from them and are public.
- **Billing.** Running instances are metered per minute against prepaid credits. Credits can be bought with TAO or with other coins.

What the platform never does: hold a renter's private key, open an SSH path into an instance, or forward workload telemetry.

The protocol, the verifier and the miner and validator software are in [racksdock-subnet](https://github.com/Racksdock/racksdock-subnet). The software for the miner's server is in [racksdock-node](https://github.com/Racksdock/racksdock-node).

## Quick start: rent a server

Create an account on the [console](https://racksdock.com), then install the client. Python 3.11 or newer is required.

```bash
pip install "racksdock-subnet @ git+https://github.com/Racksdock/racksdock-subnet" \
            "racksdock-platform @ git+https://github.com/Racksdock/racksdock-platform"

racksdock auth login --api-url https://api.racksdock.com --email <email> --password <password>
racksdock ssh-keys add --name laptop --file ~/.ssh/id_ed25519.pub

racksdock nodes list --available
racksdock instances create --name train-1 --node auto --os ubuntu24.04   # prints the instance id
racksdock instances get <id>                                             # wait until status is "active"
racksdock ssh <id>
racksdock instances delete <id>
```

`racksdock ssh` fails closed. Before it connects, it verifies the NVIDIA attestation of all eight GPUs on your own machine, checks that the server's SSH host key is the attested one, and pins that key. For this it needs NVIDIA's `nvattest` tool installed locally. `--check-only` verifies without connecting, and `--insecure` connects anyway and prints why verification failed.

An instance can also start a script or a Docker container at boot:

```bash
racksdock instances create --name serve-1 --os ubuntu24.04 --docker <image> --args "<args>" --port 8000:8000 --env KEY=value
racksdock instances create --name job-1 --os ubuntu24.04 --script ./start.sh
```

All commands are in [docs/cli.md](docs/cli.md). The client keeps its settings in `~/.racksdock/config.json`.

## REST API

The interactive reference is at [api.racksdock.com/docs](https://api.racksdock.com/docs). Send your API key in the `X-API-KEY` header.

| Area | Endpoints | Access |
|---|---|---|
| Nodes and catalog | `GET /v1/nodes`, `GET /v1/nodes/{node_id}/verification`, `GET /v1/instances/types`, `GET /v1/catalog` | Public |
| Instances | `POST /v1/instances/create`, `GET /v1/instances`, `GET /v1/instances/{id}/info`, `POST /v1/instances/{id}/restart`, `POST /v1/instances/{id}/delete` | API key |
| SSH keys | `GET /v1/sshkeys`, `POST /v1/sshkeys/add`, `POST /v1/sshkeys/{id}/setdefault`, `POST /v1/sshkeys/{id}/delete` | API key |
| Templates | `GET /v1/templates`, `POST /v1/templates/save`, `POST /v1/templates/{id}/update`, `POST /v1/templates/{id}/delete` | API key |
| Billing | `/v1/billing/...`: usage, deposits, payment methods, wallet links | API key |
| Evidence and scoring | `GET /v1/evidence/{content_hash}`, `GET /v1/leases`, `GET /v1/outages`, `GET /v1/revenue`, `GET /v1/scoring/snapshot`, `GET /v1/scoring/params`, `GET /v1/scoring/rounds`, `GET /v1/platform/key` | Public |
| Miners and the verifier | `/v1/miners/...`, `/v1/validators/...` | Signed records, enrolled key |
| Host agents | WebSocket `/v1/hosts/ws` | Host key |

## Running the marketplace

```bash
racksdock-marketplace serve --host 127.0.0.1 --port 8000
```

The service is configured with environment variables. The most important ones:

| Setting | Default | Meaning |
|---|---|---|
| `RACKSDOCK_DB_URL` | `sqlite:///./racksdock-marketplace.db` | Database. Install the `postgres` extra for PostgreSQL. |
| `RACKSDOCK_BASE_URL` | `http://127.0.0.1:8000` | Public address of the API, used in evidence links and payment callbacks |
| `RACKSDOCK_CHAIN` | `mock` | `subtensor` for a Bittensor network; `mock` is a JSON file for tests and local runs |
| `RACKSDOCK_CHAIN_NETWORK`, `RACKSDOCK_NETUID` | `finney`, `1` | The network and subnet that registrations are checked against |
| `RACKSDOCK_SECRET` | Random at every start | Signs the console's session cookie. Set it, or every restart signs everyone out. |
| `RACKSDOCK_ADMIN_TOKEN` | Random at every start | The `X-Admin-Token` of `/v1/admin`. Unset means the admin API is closed. |
| `RACKSDOCK_PLATFORM_KEY` | `/etc/racksdock/platform.key` | Key that signs the scoring snapshot. Created if missing. |
| `RACKSDOCK_CATALOG_STORE` | `/var/lib/racksdock/catalog` | Image catalog, served at `/catalog/<release>/` |

Serve the API over https. Payments are described in [docs/payments.md](docs/payments.md), and the console's sign-in, cookie and CORS settings in [docs/console.md](docs/console.md).

## Repository layout

```
src/racksdock_platform/
  marketplace/   REST API, host-agent orchestration over WebSocket, leases, boot-evidence verification, evidence store,
                 scoring snapshot, billing and payments, validator and miner endpoints, the console's server side
  cli/           the `racksdock` client
dev/             bootstrap.sh and test.sh for all three repositories, catalog/ (image releases), vmtest/ (single-server test on a real node)
tests/           one directory per subpackage
docs/            one guide per topic
```

Command-line entry points: `racksdock` and `racksdock-marketplace`.

## Development

The package depends on the two sibling repositories. Python 3.11 or newer is required.

```bash
git clone https://github.com/Racksdock/racksdock-subnet
git clone https://github.com/Racksdock/racksdock-node
git clone https://github.com/Racksdock/racksdock-platform
pip install -e racksdock-subnet -e racksdock-node -e "racksdock-platform[test,dev]"

cd racksdock-platform
ruff check src tests
pytest
```

## Documentation

| Guide | Covers |
|---|---|
| [docs/cli.md](docs/cli.md) | Every `racksdock` command and how `racksdock ssh` verifies a server |
| [docs/marketplace.md](docs/marketplace.md) | Structure of the marketplace service |
| [docs/payments.md](docs/payments.md) | TAO deposits, other coins through NOWPayments, free credits |
| [docs/console.md](docs/console.md) | Sessions, sign-in limits, Google sign-in, CORS |
| [dev/README.md](dev/README.md) | Developer scripts and the single-server test |

## Contributing

This repository is public so that anyone can inspect how the platform works. Bug reports and questions are welcome as GitHub issues.

## License

Source-available, all rights reserved: see [LICENSE](LICENSE). © 2026 RacksDock.

You may view this repository, and you may install and run the unmodified `racksdock` command-line client to use the RacksDock service. Nothing else here may be copied, modified or run without written permission. The software that miners and validators run is MIT-licensed, in [racksdock-subnet](https://github.com/Racksdock/racksdock-subnet) and [racksdock-node](https://github.com/Racksdock/racksdock-node).
