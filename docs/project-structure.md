# Project structure and checks

Moved from the root README.

## Checks

```bash
bash tools/check_ci.sh   # black, flake8, mypy, secrets, bandit, pytest (80% coverage gate)
```

CI runs the tests on paho-mqtt 1.6.1 (the device image) and 2.x, then builds the container and
runs `.github/actions/smoke-test` against a live `medtech-vitals-publisher`.

## Project structure

```
clinician_ui/          service package (config, contract, state, mqtt_client, server, static/)
tests/                 pytest suite
contracts/             copied vitals schema and contract pin (do not hand-edit)
deploy/                systemd unit, env file and a reference Yocto recipe
docs/design/           architecture decision records (ADR-001: Qt → web UI)
Dockerfile             runtime image published to GHCR by release.yml
```
