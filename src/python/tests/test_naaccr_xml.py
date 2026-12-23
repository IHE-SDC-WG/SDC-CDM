"""IMP-NXML: NAACCR XML files to envelopes, database rows, and OMOP."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from sdc_cdm.cli.intake import detect_format
from sdc_cdm.cli.main import main
from sdc_cdm.db.backend import DatabaseBackend
from sdc_cdm.hl7v2 import parse_envelope, serialize_envelope
from sdc_cdm.intake import episode_key
from sdc_cdm.naaccr_xml import parse_naaccr_xml, read_item_dictionary
from naaccr_xml_fixture import FILES, ROOT, item_dictionary, loaded_items
from test_bridge import DIALECTS, _count, _database, _snapshot

GOLDEN = ROOT / "contracts/golden"
SCHEMA = Draft202012Validator(json.loads((ROOT / "contracts/envelope.schema.json").read_text()))
TWO_TUMORS = (FILES / "two-tumors.xml").read_bytes()
PRIVATE = ("ZZFIXTURENAME", "ZZOTHERNAME", "999887777")
IDENTITY = '<Item naaccrId="tumorRecordNumber">01</Item>'
DATED = IDENTITY + '<Item naaccrId="dateOfDiagnosis">20240115</Item>'


def _file(tumor: str = DATED, patient: str = "", *, root: str = "", after: str = "",
          person: str = '<Item naaccrId="patientIdNumber">00000001</Item>',
          registry: str = '<Item naaccrId="registryId">R1</Item>') -> bytes:
    return (
        '<NaaccrData xmlns="http://naaccr.org/naaccrxml" xmlns:x="urn:example" '
        'baseDictionaryUri="http://naaccr.org/naaccrxml/naaccr-dictionary-250.xml">'
        f"{registry}{root}<Patient>{person}{patient}<Tumor>{tumor}</Tumor></Patient>{after}"
        "</NaaccrData>"
    ).encode()


def _parse(raw: bytes, **kwargs: object) -> list[dict]:
    envelopes = parse_naaccr_xml(raw, item_dictionary(), **kwargs)
    for envelope in envelopes:
        SCHEMA.validate(envelope)
        # Serialization drops empty objects, so the stored form needs its own check.
        SCHEMA.validate(parse_envelope(serialize_envelope(envelope)))
    return envelopes


def _codes(envelope: dict) -> list[str]:
    return [item["code"] for item in envelope.get("diagnostics", [])]


def _value(envelope: dict, item_num: int) -> dict:
    return next(row for row in envelope["values"] if row["item_num"] == item_num)


@pytest.mark.parametrize(("name", "count"), (
    ("two-tumors", 3), ("unknown-item", 1), ("version-mismatch", 1),
))
def test_fixtures_match_their_goldens(name: str, count: int) -> None:
    envelopes = _parse((FILES / f"{name}.xml").read_bytes())
    assert len(envelopes) == count
    for ordinal, envelope in enumerate(envelopes, 1):
        serialized = serialize_envelope(envelope)
        golden = GOLDEN / f"naaccr-xml-{name}.{ordinal}.envelope.json"
        assert serialized == golden.read_bytes()
        assert serialize_envelope(parse_envelope(serialized)) == serialized


def test_two_tumors_share_a_patient_and_differ_in_episode() -> None:
    first, second, other = _parse(TWO_TUMORS)
    assert first["patient"] == second["patient"] == {
        "person_source_value": "00000007", "assigning_authority": "0000099999", "gender": "F",
        "birth_date": {"y": 1957, "m": 3, "d": 4, "precision": "day"},
    }
    assert other["patient"]["gender"] == "9"
    assert len({episode_key(item) for item in (first, second, other)}) == 3
    # The raw sex code and leading zeros survive as written; a blank item is an explicit null.
    assert _value(first, 220) == {"item_num": 220, "value_code": "2"}
    assert _value(first, 60)["value_code"] == "01"
    assert _value(second, 410) == {"item_num": 410, "value_code": None}
    assert _value(first, 2570)["value_text"].endswith("first line.\nSecond line.")
    # Tumor 2 has only a month of diagnosis, so its first contact dates the report.
    assert second["report"]["observation_date"] == {
        "y": 2024, "m": 6, "d": 20, "precision": "day"}


@pytest.mark.parametrize(("name", "code"), (
    ("unknown-item", "UNKNOWN_ITEM"), ("version-mismatch", "DICTIONARY_VERSION_MISMATCH"),
))
def test_unknown_item_and_version_mismatch_give_one_diagnostic(name: str, code: str) -> None:
    (envelope,) = _parse((FILES / f"{name}.xml").read_bytes())
    assert _codes(envelope) == [code]
    assert "SYNTHETIC" not in serialize_envelope(envelope).decode()


def test_tumor_identity_falls_back_to_sequence_numbers() -> None:
    date = '<Item naaccrId="dateOfDiagnosis">20240115</Item>'
    central = '<Item naaccrId="sequenceNumberCentral">00</Item>'
    hospital = '<Item naaccrId="sequenceNumberHospital">02</Item>'
    for items, expected in (
        (IDENTITY + central + hospital, "00000001:tumor-01"),
        (central + hospital, "00000001:central-sequence-00"),
        (hospital, "00000001:hospital-sequence-02"),
    ):
        (envelope,) = _parse(_file(items + date))
        assert envelope["episode"] == {
            "episode_source_value": expected, "assigning_authority": "R1"}
        assert ("TUMOR_RECORD_NUMBER_MISSING" in _codes(envelope)) == (IDENTITY not in items)


def test_repeated_tumor_identity_is_reported() -> None:
    raw = _file().replace(b"</Tumor>", f"</Tumor><Tumor>{DATED}</Tumor>".encode())
    first, second = _parse(raw)
    assert _codes(first) == [] and _codes(second) == ["DUPLICATE_TUMOR"]


def test_registry_id_comes_from_the_file_then_the_option() -> None:
    (envelope,) = _parse(_file(), registry_id="OPTION")
    assert envelope["patient"]["assigning_authority"] == "R1"
    (envelope,) = _parse(_file(registry=""), registry_id="OPTION")
    assert envelope["patient"]["assigning_authority"] == "OPTION"
    assert _codes(envelope) == []
    (envelope,) = _parse(_file(registry=""))
    assert envelope["patient"]["assigning_authority"] == ""
    assert _codes(envelope) == ["REGISTRY_ID_MISSING"]


def test_report_date_needs_a_full_date_and_bad_dates_are_reported() -> None:
    (envelope,) = _parse(_file(
        IDENTITY + '<Item naaccrId="dateOfDiagnosis">2024</Item>',
        '<Item naaccrId="dateOfBirth">19571332</Item>'
        '<Item naaccrId="dateOfLastContact">20250102</Item>'))
    assert envelope["report"]["observation_date"]["y"] == 2025
    assert envelope["patient"]["birth_date"] is None
    assert _codes(envelope) == ["INVALID_DATE"]
    assert "19571332" not in json.dumps(envelope["diagnostics"])

    (envelope,) = _parse(_file(IDENTITY + '<Item naaccrId="dateOfDiagnosis">202401</Item>'))
    assert envelope["report"] == {"observation_date": None}
    assert _codes(envelope) == ["REPORT_DATE_MISSING"]


def test_item_resolution_diagnostics_and_long_values() -> None:
    (envelope,) = _parse(_file(
        DATED
        + '<Item naaccrId="primarySite" naaccrNum="999">C504</Item>'
        + '<Item naaccrId="oldItem" naaccrNum="2785">5</Item>'
        + f'<Item naaccrId="laterality">{"9" * 256}</Item>'
        + "<x:Extra>hidden</x:Extra>"))
    assert _codes(envelope) == ["ITEM_NUMBER_MISMATCH", "RETIRED_ITEM", "UNSUPPORTED_ELEMENT"]
    assert _value(envelope, 400)["value_code"] == "C504"
    assert _value(envelope, 410) == {"item_num": 410, "value_text": "9" * 256}
    assert 2785 not in {row["item_num"] for row in envelope["values"]}
    assert "hidden" not in json.dumps(envelope)


def test_patient_without_tumor_is_reported_on_the_first_envelope() -> None:
    after = '<Patient><Item naaccrId="patientIdNumber">2</Item></Patient>'
    (envelope,) = _parse(_file(after=after))
    assert _codes(envelope) == ["PATIENT_WITHOUT_TUMOR"]


@pytest.mark.parametrize(("raw", "message"), (
    (b'<!DOCTYPE NaaccrData [<!ENTITY a "b">]>' + _file(), "DTD"),
    (_file()[:-5], "not well-formed"),
    (b"<Other/>", "root element is not NaaccrData"),
    (_file().replace(b"http://naaccr.org/naaccrxml\"", b"urn:other\"", 1), "not NaaccrData"),
    (b'<NaaccrData xmlns="http://naaccr.org/naaccrxml"/>', "has no Tumor"),
    (_file(person=""), "Patient 1 has no patient ID"),
    (_file('<Item naaccrId="primarySite">C504</Item>'), "Patient 1, Tumor 1 has none of items"),
    (_file(after='<Item naaccrId="registryId">R2</Item>'), "Item follows a Patient"),
))
def test_untrustworthy_files_are_rejected(raw: bytes, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        _parse(raw)


def test_encodings_and_format_detection() -> None:
    text = TWO_TUMORS.decode()
    utf16 = text.replace('encoding="UTF-8"', 'encoding="UTF-16"').encode("utf-16")
    assert [item["values"] for item in _parse(utf16)] == [
        item["values"] for item in _parse(TWO_TUMORS)]
    for raw in (TWO_TUMORS, b"\xef\xbb\xbf" + TWO_TUMORS, b"\n" + _file(), utf16):
        assert detect_format(raw) == "naaccr-xml"
    for raw in (b"MSH|^~\\&|", b"\x0bMSH|", b""):
        assert detect_format(raw) == "hl7v2"


@contextmanager
def _target(dialect: str, tmp_path: Path) -> Iterator[tuple[DatabaseBackend, list[str]]]:
    with _database(dialect, tmp_path) as (backend, target), loaded_items(backend):
        yield backend, target


def _ingest(target: list[str], *names: str) -> int:
    return main(["intake", "ingest", *target, "--algorithm", "eod_public",
                 *(str(FILES / name) for name in names)])


def _load(backend: DatabaseBackend, target: list[str]) -> None:
    ids = [str(row[0]) for row in backend.fetch_all(
        "SELECT inbound_message_id FROM intake.inbound_message ORDER BY inbound_message_id")]
    assert main(["intake", "load", *target, "--algorithm", "eod_public", *ids]) == 0


@DIALECTS
def test_files_load_with_provenance_and_reach_omop(dialect: str, tmp_path: Path) -> None:
    """IMP-NXML-01: rows match the goldens, and reruns and resends change nothing."""
    with _target(dialect, tmp_path) as (backend, target):
        assert _ingest(target, "two-tumors.xml") == 0
        _load(backend, target)
        envelopes = _parse(TWO_TUMORS)

        assert [tuple(row) for row in backend.fetch_all(
            "SELECT assigning_authority, person_source_value, birth_year, birth_month, "
            "birth_day, gender_source_value FROM intake.patient ORDER BY person_source_value"
        )] == [("0000099999", "00000007", 1957, 3, 4, "F"),
               ("0000099999", "00000008", 1960, None, None, "9")]
        assert [tuple(row) for row in backend.fetch_all(
            "SELECT r.report_accession, r.report_loinc, r.template_name, r.is_duplicate_accession "
            "FROM sdc.sdc_report r ORDER BY r.sdc_report_id"
        )] == [(f"0000000{suffix}", "naaccr-abstract", "naaccr-abstract", 0)
               for suffix in ("7:tumor-01", "7:tumor-02", "8:tumor-01")]
        stored = [tuple(row) for row in backend.fetch_all(
            "SELECT e.ordinal, v.item_num, v.value_code, v.value_text, v.episode_key "
            "FROM naaccr.naaccr_value v JOIN intake.inbound_envelope e "
            "ON e.inbound_envelope_id = v.inbound_envelope_id ORDER BY v.naaccr_value_id")]
        assert sorted(stored, key=str) == sorted((
            (ordinal, row["item_num"], row.get("value_code"), row.get("value_text"),
             episode_key(envelope))
            for ordinal, envelope in enumerate(envelopes, 1) for row in envelope["values"]
        ), key=str)
        assert _count(backend, "naaccr.report_version") == 3

        assert main(["bridge", *target]) == 0
        assert {row[0] for row in backend.fetch_all("SELECT note_text FROM omop.note")} == {
            "NAACCR abstract"}
        assert _count(backend, "omop.person") == 2
        assert _count(backend, "omop.episode") == 3
        assert _count(backend, "omop.condition_occurrence") == 3

        before = _snapshot(backend)
        values = _count(backend, "naaccr.naaccr_value")
        assert main(["bridge", *target]) == 0
        assert _snapshot(backend) == before
        assert _ingest(target, "two-tumors.xml") == 0
        _load(backend, target)
        assert _count(backend, "naaccr.naaccr_value") == values
        assert _count(backend, "sdc.sdc_report") == 3


@DIALECTS
def test_changed_resend_is_an_unselected_version(dialect: str, tmp_path: Path) -> None:
    with _target(dialect, tmp_path) as (backend, target):
        changed = tmp_path / "changed.xml"
        changed.write_bytes(TWO_TUMORS.replace(b"C504", b"C500"))
        assert _ingest(target, "two-tumors.xml") == 0
        assert main(["intake", "ingest", *target, "--algorithm", "eod_public", str(changed)]) == 0
        _load(backend, target)
        assert _count(backend, "intake.patient") == 2
        assert [tuple(row) for row in backend.fetch_all(
            "SELECT g.report_accession, v.is_selected FROM naaccr.report_version v "
            "JOIN naaccr.report_group g ON g.report_group_id = v.report_group_id "
            "ORDER BY v.sdc_report_id"
        )] == [(f"0000000{suffix}", selected) for selected in (1, 0)
               for suffix in ("7:tumor-01", "7:tumor-02", "8:tumor-01")]


@DIALECTS
def test_undated_tumor_loads_and_the_bridge_names_it(
    dialect: str, tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    """IMP-NXML-05: a missing report date stops the bridge, not the load."""
    birth = '<Item naaccrId="dateOfBirth">19570304</Item>'
    undated = ('<Patient><Item naaccrId="patientIdNumber">00000002</Item>' + birth
               + f'<Tumor>{IDENTITY}<Item naaccrId="dateOfDiagnosis">202401</Item></Tumor>'
               + "</Patient>")
    file = tmp_path / "undated.xml"
    file.write_bytes(_file(patient=birth, after=undated))
    with _target(dialect, tmp_path) as (backend, target):
        assert main(["intake", "ingest", *target, "--algorithm", "eod_public", str(file)]) == 0
        _load(backend, target)
        assert _count(backend, "sdc.sdc_report") == 2
        assert _count(backend, "naaccr.report_version") == 2
        assert backend.fetch_one(
            "SELECT COUNT(*) FROM intake.inbound_message_diagnostic "
            "WHERE code = 'REPORT_DATE_MISSING'")[0] == 1

        person = backend.fetch_one(
            "SELECT patient_id FROM intake.patient WHERE person_source_value = '00000002'")[0]
        capsys.readouterr()
        assert main(["bridge", *target]) == 1
        assert (f"intake.patient {person}: no selected report has a day-precision clinical date"
                in capsys.readouterr().err)
        assert _count(backend, "omop.person") == 0


def test_cli_run_keeps_identifiers_in_the_raw_message_only(
    tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    """Names and SSNs stay in intake.inbound_message.raw_blob, through validate and export."""
    with _target("sqlite", tmp_path) as (backend, target):
        assert _ingest(target, "two-tumors.xml", "unknown-item.xml", "version-mismatch.xml") == 0
        _load(backend, target)
        assert main(["bridge", *target]) == 0
        seeds = tmp_path / "seeds"
        seeds.mkdir()
        shipped = (ROOT / "database/seed/validate_thresholds.csv").read_text().splitlines()
        lines = [shipped[0]]
        for line in shipped[1:]:
            name, _limit, note = line.split(",", 2)
            lines.append(f"{name},1000,{note}")
        (seeds / "validate_thresholds.csv").write_text("\n".join(lines) + "\n")
        validated = main(["validate", *target, "--seed-dir", str(seeds)])
        output = capsys.readouterr()
        assert validated == 0, output.out
        assert main(["export", *target, str(tmp_path / "export")]) == 0

        assert all(name.encode() in TWO_TUMORS for name in PRIVATE)
        assert "2230, 2320" in " ".join(row[0] for row in backend.fetch_all(
            "SELECT detail FROM intake.inbound_message_diagnostic "
            "WHERE code = 'CONFIDENTIAL_ITEMS_WITHHELD'"))
        for schema in ("etl", "intake", "omop", "naaccr", "sdc"):
            for (table,) in backend.fetch_all(
                f"SELECT name FROM {schema}.sqlite_master WHERE type = 'table'"
            ):
                columns = [row[1] for row in backend.fetch_all(
                    f"PRAGMA {schema}.table_info('{table}')")]
                kept = [name for name in columns if name != "raw_blob"]
                rows = repr(backend.fetch_all(f"SELECT {', '.join(kept)} FROM {schema}.{table}"))
                assert not [name for name in PRIVATE if name in rows], f"{schema}.{table}"
        exported = b"".join(path.read_bytes() for path in (tmp_path / "export").rglob("*")
                            if path.is_file())
        assert exported and not [name for name in PRIVATE if name.encode() in exported]
        printed = capsys.readouterr()
        assert not [name for name in PRIVATE
                    if name in output.out + output.err + printed.out + printed.err]


def test_cli_requires_a_dictionary_that_defines_the_patient_id(
    tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    with _database("sqlite", tmp_path) as (backend, target):
        with pytest.raises(SystemExit) as usage:
            main(["intake", "ingest", *target, str(FILES / "two-tumors.xml")])
        assert usage.value.code == 2
        assert "--algorithm is required" in capsys.readouterr().err
        assert _ingest(target, "two-tumors.xml") == 1
        assert "load the full NAACCR dictionary" in capsys.readouterr().err
        assert _count(backend, "intake.inbound_message") == 0


def test_corrected_dictionary_lets_a_failed_file_load(tmp_path: Path) -> None:
    """A failed parse is retained but does not make the retry a duplicate."""
    with _target("sqlite", tmp_path) as (backend, target):
        backend.execute("UPDATE naaccr.naaccr_item SET xml_id = 'other' WHERE item_num = 60")
        backend.execute("UPDATE naaccr.naaccr_item SET xml_id = 'other2' WHERE item_num = 380")
        assert _ingest(target, "two-tumors.xml") == 0
        assert backend.fetch_one(
            "SELECT parse_status FROM intake.inbound_message")[0] == "failed"
        backend.execute("UPDATE naaccr.naaccr_item SET xml_id = 'tumorRecordNumber' "
                        "WHERE item_num = 60")
        assert _ingest(target, "two-tumors.xml") == 0
        assert tuple(backend.fetch_one(
            "SELECT parse_status, is_content_duplicate FROM intake.inbound_message "
            "ORDER BY inbound_message_id DESC")) == ("parsed", 0)


def test_dictionary_reader_marks_retired_items(tmp_path: Path) -> None:
    with _target("sqlite", tmp_path) as (backend, _):
        dictionary = read_item_dictionary(backend, "eod_public")
        assert dictionary.naaccr_version == "25"
        assert dictionary.by_number[2785].retired and not dictionary.by_number[400].retired
        assert dictionary.by_xml_id["nameLast"].is_confidential
