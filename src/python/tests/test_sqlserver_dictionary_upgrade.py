from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile

import pytest

from sdc_cdm.cli.build import BuildRunner, BuildStatus
from sdc_cdm.db.errors import MigrationHashMismatch
from sdc_cdm.db.manifest import load_manifest
from sdc_cdm.db.sqlserver_backend import SqlServerBackend
from test_hl7_advisory import check_long_multi_report_profile


BASELINE = "8174614518f36428d4ac5fc89a83ab7cbaa972fa"
ROOT = Path(__file__).resolve().parents[3]
DICTIONARY_TABLES = {
    "data_dictionary_version", "staging_schema", "schema_selection_rule", "naaccr_item",
    "naaccr_item_allowed_code", "naaccr_item_registry_requirement", "schema_item", "registry",
    "schema_item_requirement", "schema_item_code", "staging_table", "staging_table_column",
    "staging_table_row", "schema_involved_table",
}
CHANGED_DDL = {
    "1_etl_sqlserver_ddl.sql",
    "1_intake_sqlserver_ddl.sql", "0_naaccr_dictionary_sqlserver.sql",
    "1_naaccr_sqlserver_ddl.sql", "2_naaccr_concept_maps_sqlserver.sql",
}
# Re-vendored in #159; immutable, so an upgrade accepts their hashes without running them.
CHANGED_OMOP_DDL = {
    f"{number}_OMOPCDM_sqlserver_5.4_{part}.sql"
    for number, part in enumerate(("ddl", "primary_keys", "constraints", "indices"), start=1)
}


def _build_baseline(tmp_path: Path, connection_string: str) -> None:
    archive = tmp_path / "baseline.zip"
    subprocess.run(
        ["git", "archive", "--format=zip", "-o", str(archive), BASELINE, "database", "src/python"],
        cwd=ROOT, check=True,
    )
    with ZipFile(archive) as source:
        source.extractall(tmp_path)
    subprocess.run(
        [sys.executable, "-m", "sdc_cdm", "build", "--dialect", "sqlserver"],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(tmp_path / "src/python"),
             "SDC_CDM_SQLSERVER_CONNECTION_STRING": connection_string},
        check=True,
    )


def _dictionary_objects(backend: SqlServerBackend) -> dict[str, int]:
    return {
        name: object_id for name, object_id in backend.fetch_all(
            "SELECT name, object_id FROM sys.tables WHERE schema_id = SCHEMA_ID(N'naaccr')"
        ) if name.lower() in DICTIONARY_TABLES
    }


def _seed_dictionary(backend: SqlServerBackend) -> tuple[int, int]:
    # The fresh and baseline databases use the same case-insensitive collation.
    version = backend.execute(
        "INSERT INTO naaccr.data_dictionary_version (algorithm, version) "
        "OUTPUT INSERTED.dd_version_id VALUES ('UPGRADE_TEST', '26')", return_scalar=True,
    )
    backend.execute(
        "INSERT INTO naaccr.naaccr_item (dd_version_id, item_num, name, section) "
        "VALUES (?, 400, 'Primary Site', 'Cancer Identification')", (version,),
    )
    backend.execute(
        "INSERT INTO naaccr.naaccr_item_allowed_code (dd_version_id, item_num, code_seq, code) "
        "VALUES (?, 400, 1, 'C500')", (version,),
    )
    backend.execute(
        "INSERT INTO naaccr.concept_map_build_state (singleton_id, algorithm, dd_version_id, built_at) "
        "VALUES (1, 'UPGRADE_TEST', ?, '2026-12-07')", (version,),
    )
    for schema, description in (("100", "First meaning"), ("101", "Second meaning")):
        backend.execute(
            "INSERT INTO naaccr.staging_schema (dd_version_id, schema_id_number, schema_id) "
            "VALUES (?, ?, ?)", (version, schema, schema),
        )
        backend.execute(
            "INSERT INTO naaccr.schema_item (dd_version_id, schema_id_number, item_num) "
            "VALUES (?, ?, 400)", (version, schema),
        )
        backend.execute(
            "INSERT INTO naaccr.schema_item_code (dd_version_id, schema_id_number, item_num, code, description) "
            "VALUES (?, ?, 400, 'C500', ?)", (version, schema, description),
        )
    value = backend.execute(
        "INSERT INTO naaccr.naaccr_value (person_id, episode_key, item_num, dd_version_id, value_code) "
        "OUTPUT INSERTED.naaccr_value_id VALUES (1, 'seeded', 400, ?, 'C500')",
        (version,), return_scalar=True,
    )
    return version, value


@pytest.mark.parametrize("mode", ["fresh", "upgrade"])
def test_sqlserver_dictionary_build_and_rebuild(mode: str, tmp_path: Path) -> None:
    env_var = f"SDC_CDM_{mode.upper()}_SQLSERVER_CONNECTION_STRING"
    connection_string = os.environ.get(env_var)
    if not connection_string:
        pytest.skip(f"{env_var} is not set")
    import pyodbc

    if mode == "upgrade":
        _build_baseline(tmp_path, connection_string)
    with SqlServerBackend(connection_string) as backend:
        runner = BuildRunner(load_manifest(), backend)
        if mode == "upgrade":
            old_objects = _dictionary_objects(backend)
            assert set(old_objects) == {name.upper() for name in DICTIONARY_TABLES}
            version, value = _seed_dictionary(backend)
            assert backend.fetch_one(
                "SELECT COL_LENGTH(N'intake.inbound_message', N'message_profile')"
            )[0] == 510

            with pytest.raises(MigrationHashMismatch, match="OMOPCDM_sqlserver_5.4"):
                runner.run(dry_run=True)
            runner = BuildRunner(load_manifest(), backend, accept_changed_hashes=True)

        actions = runner.run()
        objects = _dictionary_objects(backend)
        assert set(objects) == DICTIONARY_TABLES
        if mode == "upgrade":
            assert objects == {name.lower(): object_id for name, object_id in old_objects.items()}
            assert {Path(action.path).name for action in actions if action.status is BuildStatus.REAPPLIED} == CHANGED_DDL
            assert {
                Path(action.path).name for action in actions
                if action.status is BuildStatus.HASH_ACCEPTED
            } == CHANGED_OMOP_DDL
            assert all(action.status in (BuildStatus.REAPPLIED, BuildStatus.HASH_ACCEPTED,
                                         BuildStatus.SKIPPED)
                       for action in actions)
        else:
            assert all(action.status is BuildStatus.APPLIED for action in actions)
            version, value = _seed_dictionary(backend)

        flagless = BuildRunner(load_manifest(), backend)
        assert all(action.status is BuildStatus.SKIPPED for action in flagless.run())
        # Fresh or upgraded, the bridge may write the local-vocabulary routes.
        assert backend.fetch_one(
            "SELECT COUNT(*) FROM sys.check_constraints "
            "WHERE parent_object_id = OBJECT_ID(N'naaccr.value_event') "
            "AND name = N'CK_value_event_route' AND definition LIKE N'%local_no_target%'"
        )[0] == 1
        assert backend.fetch_one("SELECT OBJECT_ID(N'etl.local_vocabulary', N'U')")[0] is not None
        # Bridge-generated keys keep IDENTITY whether built fresh or upgraded.
        assert backend.fetch_one(
            "SELECT OBJECTPROPERTY(OBJECT_ID(N'omop.note'), 'TableHasIdentity')"
        )[0] == 1
        assert tuple(backend.fetch_one(
            "SELECT v.naaccr_value_id, d.dd_version_id, d.version, i.name, v.value_code "
            "FROM naaccr.naaccr_value AS v "
            "JOIN naaccr.data_dictionary_version AS d ON v.dd_version_id = d.dd_version_id "
            "JOIN naaccr.naaccr_item AS i ON i.dd_version_id = d.dd_version_id AND i.item_num = v.item_num "
            "WHERE v.episode_key = 'seeded'"
        )) == (value, version, "26", "Primary Site", "C500")
        assert [tuple(row) for row in backend.fetch_all(
            "SELECT scope, section, mapping_layer, item_count FROM naaccr.concept_map_coverage "
            "WHERE algorithm = 'UPGRADE_TEST' ORDER BY scope"
        )] == [("item", "Cancer Identification", "unmapped", 1),
               ("value", "Cancer Identification", "unmapped", 1)]
        assert tuple(backend.fetch_one(
            "SELECT item_num, code, schema_count, description_count FROM naaccr.value_code_collision "
            "WHERE dd_version_id = ?", (version,),
        )) == (400, "C500", 2, 2)

        assert tuple(backend.fetch_one(
            "SELECT fk.is_disabled, fk.is_not_trusted, parent.is_nullable, parent.name, referenced.name "
            "FROM sys.foreign_keys fk "
            "JOIN sys.foreign_key_columns fkc ON fkc.constraint_object_id = fk.object_id "
            "JOIN sys.columns parent ON parent.object_id = fkc.parent_object_id "
            "    AND parent.column_id = fkc.parent_column_id "
            "JOIN sys.columns referenced ON referenced.object_id = fkc.referenced_object_id "
            "    AND referenced.column_id = fkc.referenced_column_id "
            "WHERE fk.parent_object_id = OBJECT_ID(N'naaccr.naaccr_value') "
            "AND fk.referenced_object_id = OBJECT_ID(N'naaccr.data_dictionary_version') "
            "AND fk.name = N'FK_naaccr_value_dd_version'"
        )) == (False, False, True, "dd_version_id", "dd_version_id")
        backend.execute(
            "INSERT INTO naaccr.naaccr_value (person_id, episode_key, item_num, dd_version_id) "
            "VALUES (1, 'nullable', 400, NULL)"
        )
        with pytest.raises(pyodbc.IntegrityError, match="FK_naaccr_value_dd_version"):
            backend.execute(
                "INSERT INTO naaccr.naaccr_value (person_id, episode_key, item_num, dd_version_id) "
                "VALUES (1, 'orphan', 400, -1)"
            )
        assert backend.fetch_one(
            "SELECT COL_LENGTH(N'intake.inbound_message', N'message_profile')"
        )[0] == -1
        check_long_multi_report_profile(backend)
