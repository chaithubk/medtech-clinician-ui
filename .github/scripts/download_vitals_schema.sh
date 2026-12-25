#!/usr/bin/env bash
set -euo pipefail

TAG="${1:?Usage: download_vitals_schema.sh <tag>}"
mkdir -p contracts/schemas/vitals
curl -fsSL \
  "https://raw.githubusercontent.com/chaithubk/medtech-telemetry-contract/${TAG}/schemas/vitals/vitals.schema.json" \
  -o contracts/schemas/vitals/vitals.schema.json

# Predictions ship in the same contract release: vendor them at the same tag so the repo
# never pins vitals and predictions to different versions.
mkdir -p contracts/schemas/predictions
for name in predictions prediction-status; do
  curl -fsSL \
    "https://raw.githubusercontent.com/chaithubk/medtech-telemetry-contract/${TAG}/schemas/predictions/${name}.schema.json" \
    -o "contracts/schemas/predictions/${name}.schema.json"
done

mkdir -p contracts/schemas/alarms
for name in alarm-state alarm-ack; do
  curl -fsSL \
    "https://raw.githubusercontent.com/chaithubk/medtech-telemetry-contract/${TAG}/schemas/alarms/${name}.schema.json" \
    -o "contracts/schemas/alarms/${name}.schema.json"
done

echo "Downloaded schema for ${TAG}"
