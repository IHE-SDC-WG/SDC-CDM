from __future__ import annotations

import re
from pathlib import Path

import pytest

from sdc_cdm.cli.build import BuildRunner
from sdc_cdm.db.backend import DatabaseBackend
from sdc_cdm.db.manifest import load_manifest
from sdc_cdm.db.sqlite_backend import SQLiteBackend
from sdc_cdm.hl7v2 import parse_hl7
from sdc_cdm.hl7v2 import advisory
from sdc_cdm.intake import ingest_message, load_message


ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "sample_data/test-fixtures/lri-validator"
MODERN = (FIXTURES / "cap-ecp.hl7").read_bytes()
LEGACY = "VOL_V_51_ORU_R01^NAACCR_CP"
PROFILE = MODERN.splitlines()[0].decode().split("|")[20]
NAACCR, COMMON, NG, FRU = PROFILE.split("~")
BALLOT_CONFLICT = "LRI_NG_FRU_Profile_V3^^2.16.840.1.113883.9.195.3.25^ISO"


def _set_field(raw: bytes, segment: str, number: int, value: str, occurrence: int = 1) -> bytes:
    lines = raw.decode().splitlines()
    for i, line in enumerate(lines):
        if not line.startswith(segment + "|"):
            continue
        occurrence -= 1
        if occurrence:
            continue
        index = number - 1 if segment == "MSH" else number
        parts = line.split("|")
        parts.extend([""] * (index + 1 - len(parts)))
        parts[index] = value
        lines[i] = "|".join(parts)
        return ("\n".join(lines) + "\n").encode()
    raise AssertionError(f"missing {segment} occurrence")


def _load(backend: DatabaseBackend, raw: bytes, reports: int, values: int) -> int:
    result = ingest_message(backend, raw, parse_hl7, parser_name="test", parser_version="1")
    assert (result.parse_status, result.envelope_count) == ("parsed", reports)
    message_id = result.inbound_message_id
    loaded = load_message(backend, message_id, algorithm="TEST_ADVISORY")
    assert (loaded.report_count, loaded.value_count) == (reports, values)
    for provenance, count in (("envelope_load", reports), ("envelope_value", values)):
        assert backend.fetch_one(
            f"SELECT COUNT(*) FROM intake.{provenance} p "
            "JOIN intake.inbound_envelope e ON e.inbound_envelope_id = p.inbound_envelope_id "
            "WHERE e.inbound_message_id = ?", (message_id,),
        )[0] == count
    return message_id


def _seed_version(backend: DatabaseBackend) -> None:
    backend.execute(
        "INSERT INTO naaccr.data_dictionary_version (algorithm, version) VALUES ('TEST_ADVISORY', '1')"
    )


def _findings(backend: DatabaseBackend, message_id: int, code: str) -> list[tuple[str, str]]:
    return [tuple(row) for row in backend.fetch_all(
        "SELECT severity, detail FROM intake.inbound_message_diagnostic "
        "WHERE inbound_message_id = ? AND code = ? ORDER BY inbound_message_diagnostic_id",
        (message_id, code),
    )]


@pytest.fixture
def backend(tmp_path: Path):
    with SQLiteBackend(tmp_path / "advisory.db") as database:
        BuildRunner(load_manifest(), database).run()
        _seed_version(database)
        yield database


@pytest.mark.parametrize("profile", [PROFILE, LEGACY, ""], ids=["modern", "vol-v", "undeclared"])
@pytest.mark.parametrize(("segment", "field", "value", "occurrence", "rule", "detail"), [
    ("ORC", 2, "PLACE-1", 1, "LRI-23", "ORC-2/OBR-2 line 5"),
    ("ORC", 3, "OTHER-ACCESSION", 1, "LRI-24", "ORC-3/OBR-3 line 5"),
    ("OBR", 25, "P", 1, "STATUS-001", "OBR-25 line 5"),
    ("OBR", 8, "202608260800-0400", 1, "LRI-33", "OBR-8 line 5"),
    ("SPM", 18, "202608260800-0400", 1, "DATE-001", "SPM-18 line 13"),
    ("OBX", 3, "200.100004300^Primary Site^CAPECP", 5, "OBX4-001", "OBX-4 line 10"),
    ("OBX", 4, "999.100004300", 4, "ECP-003", "OBX-4 line 9"),
    ("OBX", 4, "201.100004300", 4, "ECP-003", "OBX-4 line 9"),
    ("OBX", 5, "201.43^Site^CAPECP", 4, "ECP-001", "OBX-5.1 line 9"),
    ("OBX", 3, "200.100004300__2^Procedure^CAPECP.RPT^^^^200.100004300^^CAPECP",
     4, "ECP-002", "OBX-3.1 line 9"),
    ("OBX", 3, "200.100004300__1^Procedure^CAPECP", 4, "ECP-002", "OBX-3 line 9"),
])
def test_advisory_findings_load_reports_and_answers(
    backend, profile, segment, field, value, occurrence, rule, detail,
) -> None:
    raw = _set_field(MODERN, "MSH", 21, profile)
    if rule == "LRI-23":
        raw = _set_field(raw, "OBR", 2, "PLACE-2")
    raw = _set_field(raw, segment, field, value, occurrence)
    message_id = _load(backend, raw, 1, 4)
    assert any(severity == "warning" and text.startswith(f"OBR 1: {detail}")
               for severity, text in _findings(backend, message_id, rule))


def test_upstream_invalid_link_fixture_and_source_line_mapping(backend) -> None:
    raw = (FIXTURES / "invalid-ecp-link.hl7").read_bytes().replace(b"\nOBX|4|", b"\n\nOBX|4|")
    message_id = _load(backend, raw, 1, 4)
    [(severity, detail)] = _findings(backend, message_id, "ECP-003")
    assert severity == "warning"
    assert detail.startswith("OBR 1: OBX-4 line 10 (LRI error)")


@pytest.mark.parametrize("profile", [PROFILE, LEGACY], ids=["modern", "vol-v"])
def test_reordered_cap_metadata_still_extracts_and_checks_links(backend, profile) -> None:
    raw = (FIXTURES / "invalid-ecp-link.hl7").read_bytes()
    raw = _set_field(raw, "MSH", 21, profile)
    lines = raw.splitlines()
    lines.insert(8, lines.pop(5))
    message_id = _load(backend, b"\n".join(lines), 1, 4)
    assert backend.fetch_one("SELECT report_template_id FROM sdc.sdc_report")[0] == "100.100004300"
    assert _findings(backend, message_id, "ECP-003")[0][1].startswith("OBR 1: OBX-4 line 8")


@pytest.mark.parametrize(("profile", "expected"), [
    (PROFILE, {}),
    (PROFILE.replace(FRU, "LAB_FRU_Component^^invalid-oid^ISO"), {"LRI-2": "warning", "LRI-11": "warning"}),
    (PROFILE.replace(FRU, FRU.removesuffix("ISO") + "L"), {"LRI-3": "warning"}),
    ("~".join((COMMON, NG, FRU)), {"LRI-NAACCR-PROFILE": "warning"}),
    ("~".join((NAACCR, COMMON, FRU)), {"LRI-11": "warning"}),
    (f"{NAACCR}~{BALLOT_CONFLICT}", {"LRI-11": "warning", "DRAFT-CONFLICT-01": "info"}),
    (LEGACY, {}),
    ("VOL_V_40_ORU_R01^NAACCR_CP", {}),
    ("", {}),
    ("Unknown^PROFILE~Other^PROFILE", {"UNRECOGNIZED_MESSAGE_PROFILE": "warning"}),
])
def test_profile_findings_and_round_trip(backend, profile, expected) -> None:
    raw = _set_field(MODERN, "MSH", 21, profile)
    message_id = _load(backend, raw, 1, 4)
    stored = backend.fetch_one(
        "SELECT message_profile FROM intake.inbound_message WHERE inbound_message_id = ?",
        (message_id,),
    )[0]
    assert stored == (profile or None)
    rows = backend.fetch_all(
        "SELECT code, severity, detail FROM intake.inbound_message_diagnostic "
        "WHERE inbound_message_id = ? AND detail LIKE 'OBR 1: MSH-21%'", (message_id,),
    )
    assert {code: severity for code, severity, _ in rows} == expected
    assert len(rows) == len(expected)
    assert all("line 1" in detail for _, _, detail in rows)
    assert all("(LRI information)" in detail for _, severity, detail in rows if severity == "info")


def _two_reports() -> bytes:
    lines = MODERN.splitlines()
    second_order = b"\n".join(lines[3:]).replace(b"FILL0001", b"FILL0002").replace(b"OBR|1|", b"OBR|2|")
    return MODERN + second_order + b"\n"


def check_long_multi_report_profile(backend: DatabaseBackend) -> None:
    _seed_version(backend)
    long_profile = PROFILE + "~Synthetic_Extra_Component^^2.16.840.1.113883.19.77^L"
    assert len(long_profile) > 255
    raw = _set_field(_two_reports(), "MSH", 21, long_profile)
    raw = _set_field(raw, "OBX", 4, "+bad", 11)
    message_id = _load(backend, raw, 2, 8)
    assert backend.fetch_one(
        "SELECT message_profile FROM intake.inbound_message WHERE inbound_message_id = ?", (message_id,)
    )[0] == long_profile
    [(severity, detail)] = _findings(backend, message_id, "LRI-3")
    assert severity == "warning" and detail.startswith("OBR 1: MSH-21.4 line 1")
    [(severity, detail)] = _findings(backend, message_id, "ECP-003")
    assert severity == "warning" and detail.startswith("OBR 2: OBX-4 line 19")


def test_modern_multi_report_validates_once(tmp_path, monkeypatch) -> None:
    original = advisory.validate_message
    calls = []

    def validate(text):
        calls.append(text)
        return original(text)

    monkeypatch.setattr(advisory, "validate_message", validate)
    with SQLiteBackend(tmp_path / "modern.db") as database:
        BuildRunner(load_manifest(), database).run()
        check_long_multi_report_profile(database)
    assert len(calls) == 1


def test_unknown_profile_on_multiple_reports_is_recorded_once(backend) -> None:
    raw = _set_field(_two_reports(), "MSH", 21, "UNKNOWN_PROFILE")
    message_id = _load(backend, raw, 2, 8)
    assert _findings(backend, message_id, "UNRECOGNIZED_MESSAGE_PROFILE") == [
        ("warning", "OBR 1: MSH-21 line 1: Unrecognized message profile declaration."),
    ]


def test_legacy_order_check_skips_ambiguous_and_incomplete_pairs(backend) -> None:
    incomplete = _set_field(_set_field(MODERN, "MSH", 21, LEGACY), "ORC", 3, "")
    message_id = _load(backend, incomplete, 1, 4)
    assert _findings(backend, message_id, "LRI-24") == []
    ambiguous = re.sub(rb"\nORC\|[^\n]*", b"", _set_field(_two_reports(), "MSH", 21, LEGACY), count=0)
    # Put back only the first ORC for two distinct accessions in one order span.
    orc = MODERN.splitlines()[3] + b"\n"
    ambiguous = ambiguous.replace(b"OBR|1|", orc + b"OBR|1|")
    message_id = _load(backend, ambiguous, 2, 8)
    assert _findings(backend, message_id, "LRI-24") == []


def test_legacy_date_compares_offsets_and_partial_precision(backend) -> None:
    raw = _set_field(MODERN, "MSH", 21, LEGACY)
    # The offset puts OBR-8 after OBR-7 despite the earlier local hour.
    raw = _set_field(raw, "OBR", 8, "202608270800-0600")
    # A day-precision timestamp overlaps the collection instant.
    raw = _set_field(raw, "OBR", 22, "20260827")
    message_id = _load(backend, raw, 1, 4)
    assert _findings(backend, message_id, "LRI-33") == []
    assert _findings(backend, message_id, "DATE-001") == []


def test_validator_failure_retains_parse_and_load(backend) -> None:
    # The upstream boundary counts every line starting with MSH as a header.
    # CDM's boundary matches the complete MSH segment name.
    message_id = _load(backend, MODERN + b"MSHX|extra segment\n", 1, 4)
    [(severity, detail)] = _findings(backend, message_id, "HL7_VALIDATION_UNAVAILABLE")
    assert severity == "warning"
    assert "UnsupportedInputError" in detail


def test_old_two_report_message_loads_27_values(backend) -> None:
    raw = (ROOT / "sample_data/naaccr_v2/24-11-000312-2.txt.hl7").read_bytes()
    message_id = _load(backend, raw, 2, 27)
    assert _findings(backend, message_id, "UNRECOGNIZED_MESSAGE_PROFILE") == []
    assert _findings(backend, message_id, "ECP-003") == []


@pytest.mark.parametrize("profile", [PROFILE, LEGACY], ids=["modern", "vol-v"])
def test_oversized_repeat_suffix_is_refused_before_validation(backend, profile) -> None:
    raw = _set_field(MODERN, "MSH", 21, profile)
    question = "200.100004300__5000000^Primary Site^CAPECP.RPT^^^^200.100004300^^CAPECP"
    message_id = _load(backend, _set_field(raw, "OBX", 3, question, 4), 1, 4)
    [(severity, detail)] = _findings(backend, message_id, "HL7_VALIDATION_UNAVAILABLE")
    assert severity == "warning" and "ValueError" in detail
    assert _findings(backend, message_id, "ECP-002") == []


def test_modern_dates_compare_offsets_and_keep_invalid_date_findings(backend) -> None:
    # OBR-8 and SPM-18 follow collection once their offsets are applied, and
    # SPM-17 names the OBR-7 instant in UTC.
    raw = _set_field(MODERN, "OBR", 8, "202608270800-0600")
    raw = _set_field(raw, "SPM", 17, "202608271300+0000")
    raw = _set_field(raw, "SPM", 18, "202608270830-0500")
    message_id = _load(backend, raw, 1, 4)
    assert _findings(backend, message_id, "LRI-33") == []
    assert _findings(backend, message_id, "DATE-001") == []
    message_id = _load(backend, _set_field(MODERN, "OBR", 22, "20261340"), 1, 4)
    [(_, detail)] = _findings(backend, message_id, "DATE-001")
    assert detail.startswith("OBR 1: OBR-22 line 5") and "invalid date/time" in detail
    message_id = _load(backend, _set_field(MODERN, "SPM", 17, "202608271400+0000"), 1, 4)
    [(_, detail)] = _findings(backend, message_id, "DATE-001")
    assert detail.startswith("OBR 1: SPM-17.1/OBR-7 line 13")


def test_modern_misplaced_version_metadata_gets_one_set_of_ecp_findings(backend) -> None:
    lines = _set_field(MODERN, "OBX", 4, "+bad", 5).splitlines()
    lines.insert(11, lines.pop(7))
    # The blank line makes upstream segment numbers differ from source lines.
    raw = b"\n".join(lines).replace(b"\nPV1|", b"\n\nPV1|") + b"\n"
    message_id = _load(backend, raw, 1, 4)
    assert _findings(backend, message_id, "ECP-001") == []
    [(_, detail)] = _findings(backend, message_id, "ECP-003")
    assert detail.startswith("OBR 1: OBX-4 line 10")
    assert len(_findings(backend, message_id, "STYLE-002")) == 1
