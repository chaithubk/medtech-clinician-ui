"""Vitals contract validation against the vendored JSON Schema (fail closed)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict

from jsonschema import Draft7Validator
from jsonschema.exceptions import SchemaError


class ContractError(ValueError):
    """Payload or schema does not satisfy the pinned telemetry contract."""


class VitalsContract:
    def __init__(self, schema_path: Path) -> None:
        self.schema_path = schema_path
        try:
            schema = json.loads(Path(schema_path).read_text())
            Draft7Validator.check_schema(schema)
        except (OSError, ValueError, SchemaError) as exc:
            raise ContractError(f"Cannot load vitals schema from {schema_path}: {exc}") from exc
        if not isinstance(schema.get("required"), list) or not isinstance(schema.get("properties"), dict):
            raise ContractError(f"Schema {schema_path} lacks 'required'/'properties'")
        self._validator = Draft7Validator(schema)

    def parse(self, raw: bytes | str) -> Dict[str, Any]:
        try:
            payload = json.loads(raw)
        except ValueError as exc:
            raise ContractError(f"Payload is not valid JSON: {exc}") from exc
        if not isinstance(payload, dict):
            raise ContractError("Payload is not a JSON object")
        error = next(iter(sorted(self._validator.iter_errors(payload), key=lambda e: list(e.path))), None)
        if error is not None:
            where = "/".join(str(p) for p in error.path) or "<root>"
            raise ContractError(
                f"Contract violation at {where}: {error.message} (schema: {self.schema_path})"
            )
        return payload
