# Project structure and checks

Moved from the root README.

## Checks

```bash
bash tools/check_ci.sh   # black, flake8, mypy, secrets, bandit, pytest (80% coverage gate)
```

CI runs the tests on paho-mqtt 1.6.1 (the device image) and 2.x, then builds the container and
runs `.github/actions/smoke-test` against a live `medtech-vitals-publisher`.

## SBOM

Each GitHub release has `medtech-clinician-ui-<version>.spdx.json` attached: an SPDX 2.2 list of every package
in the image, with the image digest, for audit tools and scanners. `.packages.txt` is the same list
for people. `.github/actions/generate-sbom` writes it, and CI runs the same
action on every pull request (artifact `sbom`).

CI then checks the SBOM for known vulnerabilities with Grype (`.github/actions/scan-sbom`), including
the Debian packages that pip-audit does not see. A release does the same for the published image.
The fixes to make are listed on the **Summary** page of the run, and in the artifact `vulnerability-report`
of a release. It reports only and blocks nothing. To change that, see `vulnerability-report` in `release.yml`.

## Project structure

```
clinician_ui/          service package (config, contract, state, mqtt_client, server, static/)
tests/                 pytest suite
contracts/             contract pin (do not hand-edit)
deploy/                systemd unit, env file and a reference Yocto recipe
docs/design/           architecture decision records (ADR-001: Qt → web UI)
Dockerfile             runtime image published to GHCR by release.yml
```
