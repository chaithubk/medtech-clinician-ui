"""Telemetry contract validation against vendored JSON Schemas (fail closed).

Uses fastjsonschema (pure Python, draft-04/06/07). jsonschema >= 4.18 pulls
rpds-py (Rust), which forces a Rust toolchain build into the device image.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict

import fastjsonschema


class ContractError(ValueError):
    """Payload or schema does not satisfy the pinned telemetry contract."""


class OutOfRangeError(ContractError):
    """A value is outside a schema minimum/maximum (ADR 0002 validity limit).

    The payload is well formed but not credible: callers drop it and keep the last
    valid state instead of treating the stream as broken.
    """


class SchemaContract:
    """One payload type validated against one vendored JSON Schema."""

    kind = "telemetry"

    def __init__(self, schema_path: Path) -> None:
        self.schema_path = schema_path
        try:
            schema = json.loads(Path(schema_path).read_text())
            self._validate = fastjsonschema.compile(schema)
        except (OSError, ValueError, fastjsonschema.JsonSchemaDefinitionException) as exc:
            raise ContractError(f"Cannot load {self.kind} schema from {schema_path}: {exc}") from exc
        if not isinstance(schema.get("required"), list) or not isinstance(schema.get("properties"), dict):
            raise ContractError(f"Schema {schema_path} lacks 'required'/'properties'")

    def parse(self, raw: bytes | str) -> Dict[str, Any]:
        try:
            payload = json.loads(raw)
        except ValueError as exc:
            raise ContractError(f"Payload is not valid JSON: {exc}") from exc
        if not isinstance(payload, dict):
            raise ContractError("Payload is not a JSON object")
        try:
            self._validate(payload)
        except fastjsonschema.JsonSchemaValueException as exc:
            # exc.path starts with the root name ("data"); drop it.
            where = "/".join(str(p) for p in exc.path[1:]) or "<root>"
            error_cls = OutOfRangeError if exc.rule in ("minimum", "maximum") else ContractError
            raise error_cls(
                f"Contract violation at {where}: {exc.message} (schema: {self.schema_path})"
            ) from exc
        return payload


class VitalsContract(SchemaContract):
    kind = "vitals"


class PredictionContract(SchemaContract):
    kind = "prediction"


class PredictionStatusContract(SchemaContract):
    kind = "prediction status"
