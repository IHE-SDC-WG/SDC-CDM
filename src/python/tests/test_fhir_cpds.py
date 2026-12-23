"""IMP-FHIR: CPDS bundles to envelopes, database rows, and OMOP."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from sdc_cdm.cli.intake import detect_format
from sdc_cdm.cli.main import main
from sdc_cdm.fhir import parse_cpds
from sdc_cdm.hl7v2 import parse_envelope, serialize_envelope
from test_bridge import DIALECTS, _count, _database, _snapshot

ROOT = Path(__file__).resolve().parents[3]
FILES = ROOT / "sample_data/fhir"
SCHEMA = Draft202012Validator(json.loads((ROOT / "contracts/envelope.schema.json").read_text()))
SYNTHETIC = FILES / "Bundle-SyntheticCpds.json"
COMMITTED = {name: FILES / f"Bundle-CPDSBundle{name}.json" for name in "AB"}
PRIVATE = ("ZZFIXTURENAME", "999887777")
SUBJECT = {"reference": "Patient/p"}


def _parse(raw: bytes) -> list[dict]:
    envelopes = parse_cpds(raw)
    for envelope in envelopes:
        SCHEMA.validate(envelope)
    return envelopes


def _codes(envelope: dict) -> list[str]:
    return [item["code"] for item in envelope.get("diagnostics", [])]


def _observation(ident: str, **fields: Any) -> dict:
    return {"resourceType": "Observation", "id": ident, "subject": SUBJECT,
            "code": {"coding": [{"system": "https://cap.org/eCC", "code": "1.1000043"}]}, **fields}


def _report(ident: str = "r", *results: str, **fields: Any) -> dict:
    return {"resourceType": "DiagnosticReport", "id": ident, "subject": SUBJECT,
            "effectiveDateTime": "2024-05-06", "specimen": [{"reference": "Specimen/s"}],
            "result": [{"reference": f"Observation/{name}"} for name in results], **fields}


PATIENT = {"resourceType": "Patient", "id": "p", "birthDate": "1957",
           "identifier": [{"system": "urn:a", "value": "1"}]}
SPECIMEN = {"resourceType": "Specimen", "id": "s", "accessionIdentifier": {"value": "ACC"}}


def _bundle(*resources: dict) -> bytes:
    return json.dumps({"resourceType": "Bundle", "type": "collection",
                       "entry": [{"resource": item} for item in resources]}).encode()


def _one(**fields: Any) -> dict:
    """The envelope of a report with a single observation."""
    (envelope,) = _parse(_bundle(
        _report("r", "o"), PATIENT, SPECIMEN, _observation("o", **fields)))
    return envelope


def test_synthetic_bundle_matches_its_golden() -> None:
    (envelope,) = _parse(SYNTHETIC.read_bytes())
    serialized = serialize_envelope(envelope)
    assert serialized == (ROOT / "contracts/golden/fhir-cpds-synthetic.1.envelope.json").read_bytes()
    assert serialize_envelope(parse_envelope(serialized)) == serialized
    assert all(name in SYNTHETIC.read_text() and name not in serialized.decode()
               for name in PRIVATE)


@pytest.mark.parametrize("name", COMMITTED)
def test_every_observation_and_resource_is_a_value_or_a_diagnostic(name: str) -> None:
    """IMP-FHIR-03, 04, 05"""
    raw = COMMITTED[name].read_bytes()
    resources = [entry["resource"] for entry in json.loads(raw)["entry"]]
    (envelope,) = _parse(raw)
    answers = {}
    for item in resources:
        if item["resourceType"] == "Observation" and any(key.startswith("value") for key in item):
            code = next(coding["code"] for coding in item["code"]["coding"]
                        if coding["system"].endswith("cap.org/eCC"))
            answers[code] = (item["valueCodeableConcept"]["coding"][0]["code"]
                             if "valueCodeableConcept" in item else item["valueString"] or None)
    assert len(answers) == 5
    assert {row["ecp_code"]: row.get("value_code", row.get("value_text"))
            for row in envelope["values"]} == answers
    groupers = [item["detail"] for item in envelope["diagnostics"]
                if item["code"] == "GROUPER_NOT_LOADED"]
    observations = sum(item["resourceType"] == "Observation" for item in resources)
    assert len(groupers) + len(answers) == observations
    assert any("section CLINICAL (17537.100004300), which groups 53772.100004300" in detail
               for detail in groupers)
    unread = Counter(item["resourceType"] for item in resources) - Counter(
        DiagnosticReport=1, Patient=1, Specimen=1, Observation=observations)
    assert [item["detail"] for item in envelope["diagnostics"]
            if item["code"] == "UNSUPPORTED_RESOURCE"] == [
        f"{count} {kind} not loaded" for kind, count in sorted(unread.items())]
    assert "BIRTH_DATE_MISSING" in _codes(envelope)


@pytest.mark.parametrize(("fields", "expected"), (
    ({"valueCodeableConcept": {"coding": [
        {"system": "urn:x", "code": "x"}, {"system": "http://cap.org/eCC", "code": "2.1000043"}]}},
     {"value_code": "2.1000043"}),
    ({"valueCodeableConcept": {"coding": [{"system": "urn:x", "code": "x"}]}}, {"value_code": "x"}),
    ({"valueCodeableConcept": {"text": "free"}}, {"value_text": "free"}),
    ({"valueQuantity": {"value": 5, "unit": "cm"}}, {"value_num": "5", "unit_source": "cm"}),
    ({"valueQuantity": {"value": 5, "comparator": ">="}}, {"value_text": ">=5"}),
    ({"valueString": "10"}, {"value_num": "10"}),
    ({"valueString": " "}, {"value_text": None}),
    ({"valueInteger": 3}, {"value_num": "3"}),
    ({"valueBoolean": False}, {"value_text": "false"}),
    ({"valueDateTime": "2024-01"}, {"value_text": "2024-01"}),
))
def test_value_types(fields: dict, expected: dict) -> None:
    (value,) = _one(**fields)["values"]
    assert value == {"ecp_code": "1.1000043", **expected,
                     "observation_date": {"y": 2024, "m": 5, "d": 6, "precision": "day"}}


def test_decimals_keep_their_source_digits() -> None:
    raw = _bundle(_report("r", "o"), PATIENT, SPECIMEN,
                  _observation("o", valueQuantity={"value": 77})).replace(b"77", b"1.2300000000000000001")
    assert _parse(raw)[0]["values"][0]["value_num"] == "1.2300000000000000001"


ANSWER = {"valueCodeableConcept": {"coding": [{"system": "http://cap.org/eCC", "code": "2.1000043"}]}}


def _component(code: str = "2.1000043", system: str = "https://cap.org/eCC", **value: Any) -> dict:
    return {"code": {"coding": [{"system": system, "code": code}]}, **value}


@pytest.mark.parametrize(("value", "expected"), (
    ({"valueString": "typed by hand"}, {"value_text": "typed by hand"}),
    ({"valueQuantity": {"value": 4, "code": "mm"}}, {"value_num": "4", "unit_source": "mm"}),
    ({"valueQuantity": {"value": 4, "comparator": "<"}}, {"value_text": "<4"}),
    ({"valueInteger": 3}, {"value_num": "3"}),
))
def test_a_fill_in_loads_on_the_row_of_its_coded_answer(value: dict, expected: dict) -> None:
    """The eCC system has two schemes, and either one repeats the answer."""
    envelope = _one(**ANSWER, component=[_component(**value)])
    (row,) = envelope["values"]
    assert row == {"ecp_code": "1.1000043", "value_code": "2.1000043", **expected,
                   "observation_date": {"y": 2024, "m": 5, "d": 6, "precision": "day"}}
    assert _codes(envelope) == ["OBSERVATION_DATE_FALLBACK"]


@pytest.mark.parametrize("fields", (
    {**ANSWER, "component": [_component(valueString="ZZFILLIN"), _component(valueString="ZZFILLIN")]},
    {**ANSWER, "component": [_component("9.1000043", valueString="ZZFILLIN")]},
    {**ANSWER, "component": [_component(system="urn:other", valueString="ZZFILLIN")]},
    {**ANSWER, "component": [_component(valueBoolean=True)]},
    {**ANSWER, "component": [_component(valueCodeableConcept={"text": "ZZFILLIN"})]},
    {**ANSWER, "component": {"valueString": "ZZFILLIN"}},
    {"valueString": "x", "component": [_component(valueString="ZZFILLIN")]},
))
def test_a_component_that_is_not_a_fill_in_is_named_and_the_answer_still_loads(fields: dict) -> None:
    envelope = _one(**fields)
    (row,) = envelope["values"]
    assert set(row) == {"ecp_code", "observation_date", "value_code" if "valueCodeableConcept" in fields
                        else "value_text"}
    assert _codes(envelope) == ["COMPONENT_NOT_LOADED", "OBSERVATION_DATE_FALLBACK"]
    assert "ZZFILLIN" not in json.dumps(envelope)


@pytest.mark.parametrize(("fields", "code"), (
    ({"valueRatio": {}}, "UNSUPPORTED_VALUE"),
    ({"valueQuantity": {"value": "5"}}, "UNSUPPORTED_VALUE"),
    ({}, "OBSERVATION_WITHOUT_VALUE"),
    ({"valueString": "x", "status": "entered-in-error"}, "OBSERVATION_WITHDRAWN"),
    ({"valueString": "x", "code": {"coding": [{"system": "http://loinc.org", "code": "1-1"}]}},
     "NON_CAP_IDENTIFIER"),
    ({"valueString": "x", "subject": {"reference": "Patient/other"}}, "SUBJECT_MISMATCH"),
))
def test_an_observation_that_does_not_load_is_named(fields: dict, code: str) -> None:
    envelope = _one(**fields)
    assert "values" not in envelope
    assert _codes(envelope) == [code]


def test_each_report_gets_only_its_own_observations_and_patient() -> None:
    other = {**PATIENT, "id": "q", "identifier": [{"system": "urn:a", "value": "2"}]}
    text = {"valueString": "x"}
    first, second = _parse(_bundle(
        _report("r1", "group"), _report("r2", "b", "gone", subject={"reference": "Patient/q"}),
        PATIENT, other, SPECIMEN,
        # The cycle must not loop.
        _observation("group", hasMember=[{"reference": "Observation/a"},
                                         {"reference": "Observation/group"}]),
        _observation("a", **text), _observation("b", **text, subject={"reference": "Patient/q"}),
        _observation("loose", **text)))
    assert [item["patient"]["person_source_value"] for item in (first, second)] == ["1", "2"]
    assert [item["source"]["obr_ordinal"] for item in (first, second)] == [1, 2]
    assert [len(item["values"]) for item in (first, second)] == [1, 1]
    assert _codes(first) == ["RESOURCE_NOT_USED", "GROUPER_NOT_LOADED", "OBSERVATION_DATE_FALLBACK"]
    assert _codes(second) == ["UNRESOLVED_REFERENCE", "OBSERVATION_DATE_FALLBACK"]


def test_full_urls_resolve() -> None:
    raw = json.loads(_bundle(_report("r", "o"), PATIENT, SPECIMEN))
    raw["entry"][0]["resource"]["subject"] = {"reference": "urn:uuid:1"}
    raw["entry"][1]["fullUrl"] = "urn:uuid:1"
    (envelope,) = _parse(json.dumps(raw).encode())
    assert envelope["patient"]["person_source_value"] == "1"
    assert _codes(envelope) == ["UNRESOLVED_REFERENCE"]


def test_patient_identifier_prefers_the_record_number_and_skips_an_ssn() -> None:
    record = {"type": {"coding": [{"code": "MR"}]}, "system": "urn:mrn", "value": "M1"}
    patient = {**PATIENT, "identifier": [
        {"system": "http://hl7.org/fhir/sid/us-ssn", "value": "999887777"},
        {"system": "urn:a", "value": "1"}, record]}
    (envelope,) = _parse(_bundle(_report(), patient, SPECIMEN))
    assert envelope["patient"]["person_source_value"] == "M1"
    patient["identifier"] = patient["identifier"][:1]
    with pytest.raises(ValueError, match="no usable identifier") as error:
        _parse(_bundle(_report(), patient, SPECIMEN))
    assert "999887777" not in str(error.value)


def test_accession_and_dates_that_are_missing_or_unclear_are_reported() -> None:
    second = {**SPECIMEN, "id": "s2", "accessionIdentifier": {"value": "ACC2"}}
    both = [{"reference": "Specimen/s"}, {"reference": "Specimen/s2"}]
    (envelope,) = _parse(_bundle(
        _report(specimen=both, effectiveDateTime="06/05/2024"), PATIENT, SPECIMEN, second))
    assert envelope["report"] == {
        "report_loinc": None, "accession": "ACC", "observation_date": None}
    assert _codes(envelope) == ["MULTIPLE_ACCESSIONS", "INVALID_DATE", "REPORT_DATE_MISSING"]
    (envelope,) = _parse(_bundle(_report(), PATIENT))
    assert envelope["report"]["accession"] is None
    assert _codes(envelope) == ["ACCESSION_MISSING"]
    # Without a version the report is left out, which stops the bridge for a patient with no other.
    assert "bridge stops" in envelope["diagnostics"][0]["detail"]


@pytest.mark.parametrize(("dates", "codes"), (
    ({"effectiveDateTime": None}, ["REPORT_DATE_MISSING"]),
    ({"effectiveDateTime": "2024-05"}, ["REPORT_DATE_MISSING"]),
    ({"effectiveDateTime": None, "effectivePeriod": {"start": "2024"}}, ["REPORT_DATE_MISSING"]),
    ({"effectiveDateTime": None, "issued": "2024-05-06T07:08:09Z"}, []),
))
def test_a_report_without_a_full_date_is_reported(dates: dict, codes: list[str]) -> None:
    """The bridge needs a day, and it is too late to say so once the run stops."""
    (envelope,) = _parse(_bundle(_report(**dates), PATIENT, SPECIMEN))
    assert _codes(envelope) == codes


INVALID = (
    (b"{", "not valid JSON"),
    (b'{"resourceType": "Bundle", "x": NaN}', "not valid JSON"),
    (b"{\xff}", "not valid JSON"),
    (b'{"resourceType": "Patient"}', "not a FHIR Bundle"),
    (b"[]", "not a FHIR Bundle"),
    (_bundle(PATIENT), "no DiagnosticReport"),
    (_bundle({"id": "x"}), "entry 1 has no resource"),
    (_bundle(_report()), "no subject Patient"),
    (_bundle(_report(), PATIENT, PATIENT), "entries 2 and 3 have the same identity"),
    (_bundle(_report(status="entered-in-error"), PATIENT), "is entered-in-error"),
)


@pytest.mark.parametrize(("raw", "message"), INVALID)
def test_untrustworthy_input_is_rejected(raw: bytes, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        _parse(raw)


def test_a_section_code_that_is_not_a_plain_code_is_not_quoted() -> None:
    section = {"coding": [{"system": "http://x/us-pathology-codesystem", "code": "ZZFIXTURENAME 999887777"}]}
    (detail,) = (item["detail"] for item in _one(code=section)["diagnostics"])
    assert "section unnamed" in detail and not [name for name in PRIVATE if name in detail]


@pytest.mark.parametrize("junk", ([], {}, ["final"], {"a": 1}))
def test_a_wrong_json_type_is_read_as_missing(junk: Any) -> None:
    """An array or object where FHIR has a string must not escape as a TypeError."""
    coding = {"coding": [{"system": junk, "code": "1.1000043"}]}
    bundle = json.loads(_bundle(
        _report("r", "o", status=junk), {**PATIENT, "identifier": [{"system": junk, "value": "1"}]},
        SPECIMEN, _observation("o", status=junk, code=coding, valueCodeableConcept=coding)))
    for entry in bundle["entry"]:
        entry["fullUrl"] = junk
    (envelope,) = _parse(json.dumps(bundle).encode())
    assert envelope["patient"]["assigning_authority"] == ""
    assert _codes(envelope) == ["NON_CAP_IDENTIFIER"]


def test_format_detection() -> None:
    for raw in (SYNTHETIC.read_bytes(), b"\xef\xbb\xbf{}", b"\n {"):
        assert detect_format(raw) == "fhir-cpds"



@DIALECTS
def test_invalid_input_writes_no_report(dialect: str, tmp_path: Path) -> None:
    """IMP-FHIR-06: the bytes and the reason are kept, and nothing else is written."""
    with _database(dialect, tmp_path) as (backend, target):
        bad = tmp_path / "bad.json"
        bad.write_bytes(b'{"resourceType": "Patient"}')
        assert main(["intake", "ingest", *target, str(bad)]) == 0
        assert tuple(backend.fetch_one(
            "SELECT source_format, parse_status, parse_error FROM intake.inbound_message"
        )) == ("fhir-cpds", "failed", "the JSON is not a FHIR Bundle")
        for table in ("intake.inbound_envelope", "intake.patient", "sdc.sdc_report",
                      "naaccr.naaccr_value"):
            assert _count(backend, table) == 0


@DIALECTS
def test_committed_bundles_load(dialect: str, tmp_path: Path) -> None:
    """IMP-FHIR-01, 02, 03"""
    with _database(dialect, tmp_path) as (backend, target):
        first = backend.fetch_one(
            "SELECT COALESCE(MAX(inbound_message_id), 0) FROM intake.inbound_message")[0]
        for path in (*COMMITTED.values(), COMMITTED["A"]):
            assert main(["intake", "ingest", *target, str(path)]) == 0
        ids = [str(row[0]) for row in backend.fetch_all(
            "SELECT inbound_message_id FROM intake.inbound_message WHERE inbound_message_id > ? "
            "ORDER BY inbound_message_id", (first,))]
        assert main(["intake", "load", *target, "--algorithm", "eod_public", *ids]) == 0
        assert [tuple(row) for row in backend.fetch_all(
            "SELECT person_source_value, gender_source_value FROM intake.patient "
            "ORDER BY person_source_value")] == [("0000000011", "M"), ("0000000012", "F")]
        assert [tuple(row) for row in backend.fetch_all(
            "SELECT report_accession, report_loinc FROM sdc.sdc_report")] == [
            ("specimen-id-X", "60568-3")] * 2
        # The bundles share an accession, but each patient's report is its own selected version.
        assert [row[0] for row in backend.fetch_all(
            "SELECT is_selected FROM naaccr.report_version")] == [1, 1]
        stored = Counter(tuple(row) for row in backend.fetch_all(
            "SELECT p.person_source_value, v.ecp_code, v.value_code, v.value_text "
            "FROM naaccr.naaccr_value v JOIN intake.patient p ON p.patient_id = v.person_id"))
        assert stored == Counter(
            (envelope["patient"]["person_source_value"], row["ecp_code"], row.get("value_code"),
             row.get("value_text"))
            for path in COMMITTED.values() for envelope in _parse(path.read_bytes())
            for row in envelope["values"])


@DIALECTS
def test_synthetic_bundle_reaches_omop(dialect: str, tmp_path: Path) -> None:
    with _database(dialect, tmp_path) as (backend, target):
        assert main(["intake", "ingest", *target, str(SYNTHETIC)]) == 0
        message_id = backend.fetch_one(
            "SELECT MAX(inbound_message_id) FROM intake.inbound_message")[0]
        load = ["intake", "load", *target, "--algorithm", "eod_public", str(message_id)]
        assert main(load) == 0
        assert main(["bridge", *target]) == 0
        assert tuple(backend.fetch_one(
            "SELECT person_source_value, year_of_birth FROM omop.person")) == ("FHIR-0001", 1957)
        assert _count(backend, "omop.measurement") + _count(backend, "omop.observation") == 5
        # The fill-in of the coded answer is kept beside its code.
        assert tuple(backend.fetch_one(
            "SELECT value_source_value, value_as_string FROM omop.observation "
            "WHERE observation_source_value = '900101.1000043'"
        )) == ("900102.1000043", "Synthetic specify text")
        before = _snapshot(backend)
        assert main(["bridge", *target]) == 0
        assert _snapshot(backend) == before
        seeds = tmp_path / "seeds"
        seeds.mkdir()
        header, *rows = (
            ROOT / "database/seed/validate_thresholds.csv").read_text().splitlines()
        (seeds / "validate_thresholds.csv").write_text("\n".join(
            [header, *(f"{row.split(',', 2)[0]},1000,{row.split(',', 2)[2]}" for row in rows)])
            + "\n")
        assert main(["validate", *target, "--seed-dir", str(seeds)]) == 0
