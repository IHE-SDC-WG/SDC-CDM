"""`sdc-cdm vocab load-local` and the bridge's local-vocabulary resolution.

A synthetic SYNTH_Q (question) and SYNTH_A (answer) package stands in for a
licensed local vocabulary. The SQL Server cases share test_bridge's dedicated
database, so every test removes the package again on the way out.
"""

from __future__ import annotations

import csv
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from sdc_cdm.bridge import run_bridge, run_validate
from sdc_cdm.bridge.validate import ZERO_CATEGORIES
from sdc_cdm.cli.main import main
from sdc_cdm.db.backend import DatabaseBackend
from sdc_cdm.db.errors import VocabularyError
from sdc_cdm.db.manifest import load_manifest
from sdc_cdm.vocab.local import PACKAGE_SPECS, SOURCE_ROLE_SPEC, load_local_vocab
from test_bridge import (
    DIALECTS,
    RESET,
    _by_label,
    _database,
    _last_run,
    _routing_values,
    _snapshot,
    _Source,
)
from test_validate import COVERAGE, _thresholds

Q1, Q2, Q3, A1, A2 = 2_000_000_001, 2_000_000_002, 2_000_000_003, 2_000_000_011, 2_000_000_012
PACKAGE_VOCABULARIES = ("SYNTH_Q", "SYNTH_A", "SYNTH_B")
PACKAGE_CLASSES = ("Synth Question", "Synth Answer")
EXISTING_RELATIONSHIP = ("9002", "9003", "Is a")  # between two Athena fixture concepts


def _concept(concept_id: int, name: str, vocabulary_id: str, concept_class_id: str,
             code: str, domain_id: str = "Observation", invalid_reason: str = "") -> list[str]:
    return [str(concept_id), name, domain_id, vocabulary_id, concept_class_id, "", code,
            "20260101", "20991231", invalid_reason]


def _map(code: str, source_id: int, vocabulary_id: str, target_id: int,
         target_vocabulary_id: str) -> list[str]:
    return [code, str(source_id), vocabulary_id, f"synthetic {code}", str(target_id),
            target_vocabulary_id, "20260101", "20991231", ""]


def _package_rows() -> dict[str, list[list[str]]]:
    return {
        "vocabulary": [
            ["SYNTH_Q", "Synthetic questions", "test", "synth-q 2026-12", "0"],
            ["SYNTH_A", "Synthetic answers", "test", "synth-a 2026-12", "0"],
        ],
        "concept_class": [
            ["Synth Question", "Synthetic question", "0"],
            ["Synth Answer", "Synthetic answer", "0"],
        ],
        "concept": [
            _concept(Q1, "Tumor size", "SYNTH_Q", "Synth Question", "SYNTH-Q1"),
            _concept(Q2, "Comment", "SYNTH_Q", "Synth Question", "SYNTH-Q2"),
            _concept(Q3, "Receptor status", "SYNTH_Q", "Synth Question", "SYNTH-Q3"),
            _concept(A1, "Positive", "SYNTH_A", "Synth Answer", "SYNTH-A1"),
            _concept(A2, "Cannot be determined", "SYNTH_A", "Synth Answer", "SYNTH-A2"),
        ],
        "concept_relationship": [
            [str(Q1), "9004", "Maps to", "20260101", "20991231", ""],
            [str(Q3), "9001", "Maps to", "20260101", "20991231", ""],
            [str(A1), "9002", "Maps to", "20260101", "20991231", ""],
            # A relationship that starts at an existing (Athena) concept.
            [*EXISTING_RELATIONSHIP, "20260101", "20991231", ""],
        ],
        "source_to_concept_map": [
            _map("SYNTH-Q1", Q1, "SYNTH_Q", 9004, "CDM"),  # Measurement target
            _map("SYNTH-Q2", Q2, "SYNTH_Q", 0, "None"),  # explicit no target
            _map("SYNTH-Q3", Q3, "SYNTH_Q", 9001, "CDM"),  # Observation target
            _map("SYNTH-Q4", 9101, "SYNTH_Q", 9005, "CDM"),  # existing source, other domain
            _map("SYNTH-A1", A1, "SYNTH_A", 9002, "CDM"),
            _map("SYNTH-A2", A2, "SYNTH_A", 0, "None"),
            # The same code means something else as an answer.
            _map("SYNTH-Q1", Q1, "SYNTH_A", 9003, "CDM"),
        ],
        "local_source_role": [["SYNTH_Q", "question"], ["SYNTH_A", "answer"]],
    }


def _write_package(directory: Path, rows: dict[str, list[list[str]]] | None = None) -> Path:
    rows = _package_rows() if rows is None else rows
    directory.mkdir(parents=True, exist_ok=True)
    for spec in (*PACKAGE_SPECS, SOURCE_ROLE_SPEC):
        if spec.table_name not in rows:
            continue
        with (directory / spec.file_name).open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
            writer.writerow(column.upper() for column in spec.columns)
            writer.writerows(rows[spec.table_name])
    return directory


def _drop_local(backend: DatabaseBackend) -> None:
    """Remove every clinical row and every trace of the synthetic package."""
    for table in RESET:
        backend.execute(f"DELETE FROM {table}")
    vocabularies = ", ".join(f"'{vocabulary}'" for vocabulary in PACKAGE_VOCABULARIES)
    backend.execute(
        f"DELETE FROM omop.source_to_concept_map WHERE source_vocabulary_id IN ({vocabularies})"
    )
    backend.execute(
        "DELETE FROM omop.concept_relationship "
        "WHERE concept_id_1 BETWEEN 2000000000 AND 2099999999 "
        "OR concept_id_2 BETWEEN 2000000000 AND 2099999999 "
        "OR (concept_id_1 = ? AND concept_id_2 = ? AND relationship_id = ?)",
        tuple(EXISTING_RELATIONSHIP),
    )
    backend.execute("DELETE FROM omop.concept WHERE concept_id BETWEEN 2000000000 AND 2099999999")
    backend.execute(
        "DELETE FROM omop.concept_class WHERE concept_class_id IN (?, ?)", PACKAGE_CLASSES
    )
    backend.execute(f"DELETE FROM omop.vocabulary WHERE vocabulary_id IN ({vocabularies})")
    backend.execute("DELETE FROM etl.local_vocabulary")


@contextmanager
def _local_database(dialect: str, tmp_path: Path) -> Iterator[
        tuple[DatabaseBackend, list[str]]]:
    with _database(dialect, tmp_path) as (backend, target):
        _drop_local(backend)
        try:
            yield backend, target
        finally:
            _drop_local(backend)


def _local_counts(backend: DatabaseBackend) -> tuple[int, ...]:
    return tuple(int(backend.fetch_one(sql)[0]) for sql in (
        "SELECT COUNT(*) FROM omop.vocabulary",
        "SELECT COUNT(*) FROM omop.concept_class",
        "SELECT COUNT(*) FROM omop.concept",
        "SELECT COUNT(*) FROM omop.concept_relationship",
        "SELECT COUNT(*) FROM omop.source_to_concept_map",
        "SELECT COUNT(*) FROM etl.local_vocabulary",
    ))


def _values() -> list[dict]:
    return [
        {"obx_sub_id": "q1-size", "ecp_code": "SYNTH-Q1", "value_num": "2.5",
         "unit_source": "cm"},
        {"obx_sub_id": "q2-text", "ecp_code": "SYNTH-Q2", "value_text": "Free comment"},
        {"obx_sub_id": "q3-answer", "ecp_code": "SYNTH-Q3", "value_code": "SYNTH-A1"},
        {"obx_sub_id": "q3-no-target", "ecp_code": "SYNTH-Q3", "value_code": "SYNTH-A2"},
        {"obx_sub_id": "q3-role", "ecp_code": "SYNTH-Q3", "value_code": "SYNTH-Q1"},
        {"obx_sub_id": "q3-case", "ecp_code": "SYNTH-Q3", "value_code": "synth-a1"},
        {"obx_sub_id": "q4-existing", "ecp_code": "SYNTH-Q4", "value_code": "SYNTH-A9"},
        {"obx_sub_id": "unknown", "ecp_code": "SYNTH-Q9", "value_code": "SYNTH-A1"},
        {"obx_sub_id": "item-precedence", "item_num": 3605, "value_code": "SYNTH-A1"},
    ]


@DIALECTS
def test_local_maps_resolve_ckey_questions_and_answers_by_role(
    dialect: str, tmp_path: Path,
) -> None:
    with _local_database(dialect, tmp_path) as (backend, _target):
        report = load_local_vocab(backend, _write_package(tmp_path / "pkg"), "\t")
        assert not report.already_loaded
        assert report.row_counts == {"vocabulary": 2, "concept_class": 2, "concept": 5,
                                     "concept_relationship": 4, "source_to_concept_map": 7}
        assert {(v.vocabulary_id, v.vocabulary_version, v.source_role)
                for v in report.vocabularies} == {
            ("SYNTH_Q", "synth-q 2026-12", "question"), ("SYNTH_A", "synth-a 2026-12", "answer")}
        assert backend.fetch_one(
            "SELECT COUNT(*) FROM omop.concept_relationship "
            "WHERE concept_id_1 = ? AND concept_id_2 = ? AND relationship_id = ?",
            EXISTING_RELATIONSHIP,
        )[0] == 1

        source = _Source(backend)
        source.patient("local", _values())
        run_bridge(backend, load_manifest())
        events = _by_label(backend)
        shape = {label: (event["event_table"], event["route"], event["concept_id"],
                         event["source_concept_id"], event["value_target"],
                         event["value_as_concept_id"], event["value_source_value"])
                 for label, event in events.items()}
        assert {label: value for label, value in shape.items() if label != "item-precedence"} == {
            "q1-size": ("measurement", "local_target", 9004, Q1, "none", None, None),
            "q2-text": ("observation", "local_no_target", 0, Q2, "none", None, "Free comment"),
            "q3-answer": ("observation", "local_target", 9001, Q3, "mapped", 9002, "SYNTH-A1"),
            "q3-no-target": ("observation", "local_target", 9001, Q3, "unmapped", None,
                             "SYNTH-A2"),
            # SYNTH-Q1 as an answer takes its answer-role map, not its question map.
            "q3-role": ("observation", "local_target", 9001, Q3, "mapped", 9003, "SYNTH-Q1"),
            # Codes match exactly: no case folding.
            "q3-case": ("observation", "local_target", 9001, Q3, "unmapped", None, "synth-a1"),
            # An existing source concept is kept; a Condition target is not routed.
            "q4-existing": ("measurement", "local_no_target", 0, 9101, "unmapped", None,
                            "SYNTH-A9"),
            "unknown": ("measurement", "default_ecp_code", 0, 0, "mapped", 9002, "SYNTH-A1"),
        }
        # NAACCR item rows never consult local maps.
        precedence = events["item-precedence"]
        assert not str(precedence["route"]).startswith("local_")
        assert (precedence["value_target"], precedence["value_as_concept_id"]) == (
            "unmapped", None)

        result = run_validate(backend, load_manifest(),
                              seed_dir=_thresholds(tmp_path / "seeds",
                                                   dict.fromkeys(COVERAGE, 100)))
        assert result.passed, result.failures
        checks = {check.name: check for check in result.checks}
        assert all(check.actual == 0 for check in result.checks
                   if check.category in ZERO_CATEGORIES)
        assert checks["unmapped_ckey_values"].actual == 3
        assert {name: check.actual for name, check in checks.items()
                if name.startswith("local_") or name == "unmapped_ckey_answers"} == {
            "local_questions_resolved:SYNTH_Q": 5,
            "local_questions_unresolved:SYNTH_Q": 2,
            "local_answers_resolved:SYNTH_A": 3,
            "local_answers_unresolved:SYNTH_A": 1,
            "unmapped_ckey_answers": 3,
        }


@DIALECTS
def test_bridge_output_is_unchanged_until_a_local_code_matches(
    dialect: str, tmp_path: Path,
) -> None:
    """NAACCR maps keep precedence; without matching codes nothing moves."""
    with _local_database(dialect, tmp_path) as (backend, _target):
        source = _Source(backend)
        source.patient("routed", [*_routing_values(),
                                  {"obx_sub_id": "item-code", "item_num": 3605,
                                   "value_code": "SYNTH-A1"}])
        run_bridge(backend, load_manifest())
        before = _snapshot(backend)
        load_local_vocab(backend, _write_package(tmp_path / "pkg"), "\t")
        run_bridge(backend, load_manifest())
        assert _snapshot(backend) == before


@DIALECTS
def test_an_identical_reload_is_a_no_op_and_changed_files_are_refused(
    dialect: str, tmp_path: Path,
) -> None:
    with _local_database(dialect, tmp_path) as (backend, _target):
        package = _write_package(tmp_path / "pkg")
        first = load_local_vocab(backend, package, "\t")
        loaded = _local_counts(backend)
        again = load_local_vocab(backend, package, "\t")
        assert again.already_loaded and again.package_sha256 == first.package_sha256
        assert again.row_counts == {}
        assert _local_counts(backend) == loaded
        assert _last_run(backend)[:3] == ("vocab load-local", "succeeded", None)

        rows = _package_rows()
        rows["vocabulary"][0][3] = "synth-q 2027-01"
        changed = _write_package(tmp_path / "changed", rows)
        with pytest.raises(VocabularyError, match="already loaded from different files"):
            load_local_vocab(backend, changed, "\t")
        assert _local_counts(backend) == loaded
        assert _last_run(backend)[:2] == ("vocab load-local", "failed")


def _with(table: str, row: list[str]):
    def change(rows: dict[str, list[list[str]]]) -> None:
        rows[table].append(row)
    return change


def _set(table: str, index: int, column: int, value: str):
    def change(rows: dict[str, list[list[str]]]) -> None:
        rows[table][index][column] = value
    return change


def _drop_roles(rows: dict[str, list[list[str]]]) -> None:
    del rows["local_source_role"]


@pytest.mark.parametrize(("change", "defect"), [
    (_with("concept", _concept(1_999_999_999, "Low", "SYNTH_Q", "Synth Question", "L")),
     "concept_id below 2000000000 (1): 1999999999"),
    (_with("concept", _concept(2_100_000_005, "NAACCR range", "SYNTH_Q", "Synth Question", "N")),
     "concept_id inside the NAACCR_LOCAL range"),
    (_with("concept", _concept(Q1, "Twin", "SYNTH_Q", "Synth Question", "T")),
     f"duplicate concept_id (1): {Q1}"),
    (_with("vocabulary", ["CDM", "Athena CDM", "test", "x", "0"]),
     "vocabulary already in the database (1): 'CDM'"),
    (_with("source_to_concept_map", _map("SYNTH-Q5", Q1, "SYNTH_Q", 9101, "NAACCR")),
     "map target is not standard (1): SYNTH_Q:SYNTH-Q5 -> 9101"),
    (_with("concept", _concept(2_000_000_099, "Retired", "SYNTH_A", "Synth Answer", "R",
                               invalid_reason="D")),
     None),  # an invalid local concept is fine on its own
    (_with("source_to_concept_map", _map("SYNTH-Q6", Q1, "SYNTH_Q", 777, "CDM")),
     "map target not found (1): SYNTH_Q:SYNTH-Q6 -> 777"),
    (_with("concept_relationship", [str(Q2), "9101", "Maps to", "20260101", "20991231", ""]),
     f"relationship target is not standard (1): {Q2} -[Maps to]-> 9101"),
    (_with("concept_relationship", [str(Q2), "9001", "Relates", "20260101", "20991231", ""]),
     "unknown relationship_id"),
    (_with("concept_relationship", ["9101", "9001", "Maps to", "20260101", "20991231", ""]),
     "concept_relationship row already in the database (1): (9101, 9001, 'Maps to')"),
    (_with("source_to_concept_map", _map("SYNTH-Q1", Q2, "SYNTH_Q", 9001, "CDM")),
     "more than one valid map for one code and role (1): question:SYNTH-Q1"),
    (_with("source_to_concept_map", _map("SYNTH-Q7", Q1, "SYNTH_Q", 9004, "None")),
     "map target_vocabulary_id does not match its concept"),
    (_with("source_to_concept_map", _map("SYNTH-Qé", Q1, "SYNTH_Q", 9004, "CDM")),
     "map source_code is not ASCII"),
    (_set("concept", 0, 2, "Nowhere"), f"concept with an unknown domain_id (1): {Q1}"),
    (_set("concept", 0, 3, "CDM"), f"concept in a vocabulary outside this package (1): {Q1}"),
    (_drop_roles, "map source_vocabulary_id has no LOCAL_SOURCE_ROLE.csv row"),
])
def test_invalid_packages_are_rejected_before_any_write(
    tmp_path: Path, change, defect: str | None,
) -> None:
    rows = _package_rows()
    change(rows)
    with _local_database("sqlite", tmp_path) as (backend, _target):
        before = _local_counts(backend)
        package = _write_package(tmp_path / "pkg", rows)
        if defect is None:
            load_local_vocab(backend, package, "\t")
            return
        with pytest.raises(VocabularyError, match="nothing was loaded") as raised:
            load_local_vocab(backend, package, "\t")
        assert defect in str(raised.value)
        assert _local_counts(backend) == before
        assert _last_run(backend)[:2] == ("vocab load-local", "failed")


def test_an_inactive_map_target_is_rejected(tmp_path: Path) -> None:
    rows = _package_rows()
    rows["concept"].append(_concept(2_000_000_099, "Retired", "SYNTH_A", "Synth Answer", "R",
                                    invalid_reason="D"))
    rows["source_to_concept_map"].append(
        _map("SYNTH-A3", A1, "SYNTH_A", 2_000_000_099, "SYNTH_A"))
    with _local_database("sqlite", tmp_path) as (backend, _target):
        with pytest.raises(VocabularyError, match=r"map target is invalid \(1\): SYNTH_A:SYNTH-A3"):
            load_local_vocab(backend, _write_package(tmp_path / "pkg", rows), "\t")


def test_a_second_package_cannot_reuse_ids_or_role_codes(tmp_path: Path) -> None:
    with _local_database("sqlite", tmp_path) as (backend, _target):
        load_local_vocab(backend, _write_package(tmp_path / "pkg"), "\t")
        second = {
            "vocabulary": [["SYNTH_B", "Second package", "test", "b1", "0"]],
            "concept": [_concept(Q1, "Collision", "SYNTH_B", "Synth Question", "B1")],
            "source_to_concept_map": [_map("SYNTH-Q3", 9102, "SYNTH_B", 9001, "CDM")],
            "local_source_role": [["SYNTH_B", "question"]],
        }
        before = _local_counts(backend)
        with pytest.raises(VocabularyError) as raised:
            load_local_vocab(backend, _write_package(tmp_path / "second", second), "\t")
        assert f"concept_id already in the database (1): {Q1}" in str(raised.value)
        assert ("code and role already mapped by a loaded local vocabulary (1): "
                "question:SYNTH-Q3") in str(raised.value)
        assert _local_counts(backend) == before


def test_preflight_names_missing_files_and_header_defects(tmp_path: Path) -> None:
    with _local_database("sqlite", tmp_path) as (backend, _target):
        empty = tmp_path / "empty"
        empty.mkdir()
        with pytest.raises(VocabularyError, match="missing VOCABULARY.csv"):
            load_local_vocab(backend, empty, "\t")
        package = _write_package(tmp_path / "pkg")
        (package / "LOCAL_SOURCE_ROLE.csv").write_text(
            "SOURCE_VOCABULARY_ID\tROLE\nSYNTH_Q\tquestion\n", encoding="utf-8")
        with pytest.raises(VocabularyError, match="LOCAL_SOURCE_ROLE.csv header mismatch"):
            load_local_vocab(backend, package, "\t")
        (package / "LOCAL_SOURCE_ROLE.csv").write_text(
            "SOURCE_VOCABULARY_ID\tSOURCE_ROLE\nSYNTH_Q\tquery\n", encoding="utf-8")
        with pytest.raises(VocabularyError, match="role 'query'"):
            load_local_vocab(backend, package, "\t")


def test_load_local_needs_a_loaded_athena_vocabulary(tmp_path: Path) -> None:
    from sdc_cdm.cli.build import BuildRunner
    from sdc_cdm.db.sqlite_backend import SQLiteBackend

    with SQLiteBackend(tmp_path / "empty.db") as backend:
        BuildRunner(load_manifest(), backend).run()
        with pytest.raises(VocabularyError, match="omop.concept is empty"):
            load_local_vocab(backend, _write_package(tmp_path / "pkg"), "\t")


def test_cli_load_local_reports_rows_versions_and_roles(
    tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    with _local_database("sqlite", tmp_path) as (_backend, target):
        package = _write_package(tmp_path / "pkg")
        assert main(["vocab", "load-local", *target, "--dir", str(package)]) == 0
        output = capsys.readouterr().out
        assert "Local vocabulary load completed." in output
        assert "  source_to_concept_map: 7 rows" in output
        assert "  SYNTH_Q: synth-q 2026-12, question codes" in output
        assert main(["vocab", "load-local", *target, "--dir", str(package)]) == 0
        assert "already loaded from these files; nothing changed" in capsys.readouterr().out
