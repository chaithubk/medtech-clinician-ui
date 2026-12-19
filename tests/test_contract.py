import json
from pathlib import Path

import pytest

from clinician_ui.contract import ContractError, OutOfRangeError, VitalsContract


def test_valid_payload_parses(contract, raw, vitals):
    assert contract.parse(raw) == vitals


def test_smoke_fixture_matches_pinned_contract(contract):
    # The image smoke test replays this fixture; it must stay valid for the pinned schema.
    fixture = Path(__file__).parent / "fixtures" / "vitals.json"
    assert contract.parse(fixture.read_bytes())


@pytest.mark.parametrize(
    "mutate",
    [
        lambda v: v.pop("hr"),
        lambda v: v.update(o2_sat=101),
        lambda v: v.update(scenario="unknown"),
        lambda v: v.update(version="2.1"),
        lambda v: v.update(extra_field=1),
        lambda v: v.update(sirs_score=1.5),
        lambda v: v.update(sepsis_onset_ts="soon"),
    ],
)
def test_contract_violations_rejected(contract, vitals, mutate):
    mutate(vitals)
    with pytest.raises(ContractError):
        contract.parse(json.dumps(vitals))


@pytest.mark.parametrize("raw", [b"{not json", b"[1, 2]"])
def test_non_object_rejected(contract, raw):
    with pytest.raises(ContractError):
        contract.parse(raw)


def test_missing_schema_fails(tmp_path):
    with pytest.raises(ContractError, match="Cannot load"):
        VitalsContract(tmp_path / "missing.json")


def test_schema_without_properties_fails(tmp_path):
    bad = tmp_path / "s.json"
    bad.write_text('{"type": "object"}')
    with pytest.raises(ContractError, match="lacks"):
        VitalsContract(bad)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda v: None,
        lambda v: v.pop("hr"),
        lambda v: v.update(o2_sat=101),
        lambda v: v.update(scenario="unknown"),
        lambda v: v.update(version="2.1"),
        lambda v: v.update(extra_field=1),
        lambda v: v.update(sirs_score=1.5),
        lambda v: v.update(sepsis_onset_ts="soon"),
        lambda v: v.update(hr="72"),
        lambda v: v.update(timestamp=None),
    ],
)
def test_matches_reference_validator(contract, vitals, mutate):
    """fastjsonschema (device) and jsonschema Draft7Validator (reference) agree."""
    jsonschema = pytest.importorskip("jsonschema")
    mutate(vitals)
    schema = json.loads(contract.schema_path.read_text())
    reference_ok = jsonschema.Draft7Validator(schema).is_valid(vitals)
    try:
        contract.parse(json.dumps(vitals))
        device_ok = True
    except ContractError:
        device_ok = False
    assert device_ok == reference_ok


def test_violation_message_names_field(contract, vitals):
    vitals["o2_sat"] = 101
    with pytest.raises(ContractError, match="at o2_sat"):
        contract.parse(json.dumps(vitals))


@pytest.mark.parametrize("field,value", [("o2_sat", 101), ("o2_sat", -1)])
def test_range_violation_is_out_of_range_error(contract, vitals, field, value):
    vitals[field] = value
    with pytest.raises(OutOfRangeError):
        contract.parse(json.dumps(vitals))


@pytest.mark.parametrize("mutate", [lambda v: v.pop("hr"), lambda v: v.update(hr="72")])
def test_structural_violation_is_not_out_of_range(contract, vitals, mutate):
    mutate(vitals)
    with pytest.raises(ContractError) as info:
        contract.parse(json.dumps(vitals))
    assert not isinstance(info.value, OutOfRangeError)
