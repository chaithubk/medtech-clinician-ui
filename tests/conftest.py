import json
from pathlib import Path

import pytest

from clinician_ui.contract import VitalsContract
from scripts import contract_schemas

SCHEMA_DIR = contract_schemas.cached()
VITALS_SCHEMA = SCHEMA_DIR / "vitals" / "vitals.schema.json"


class FakeClock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def contract() -> VitalsContract:
    return VitalsContract(VITALS_SCHEMA)


@pytest.fixture
def vitals() -> dict:
    return {
        "version": "2.1.1",
        "patient_id": "SIM-0001",
        "scenario": "sepsis",
        "scenario_stage": "pre_sepsis",
        "timestamp": 1765382400000,
        "hr": 112.4,
        "bp_sys": 98.0,
        "bp_dia": 61.0,
        "o2_sat": 93.2,
        "temperature": 38.66,
        "respiratory_rate": 24.0,
        "wbc": 13.1,
        "lactate": 2.4,
        "creatinine": 1.3,
        "altered_mentation": False,
        "sirs_score": 3,
        "qsofa_score": 1,
        "sepsis_stage": "sirs",
        "sepsis_onset_ts": None,
        "quality": "good",
        "source": "synthetic-simulator",
    }


@pytest.fixture
def raw(vitals: dict) -> bytes:
    return json.dumps(vitals).encode()


@pytest.fixture
def schema_copy(tmp_path: Path) -> Path:
    target = tmp_path / "vitals.schema.json"
    target.write_text(VITALS_SCHEMA.read_text())
    return target
