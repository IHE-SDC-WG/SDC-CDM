"""SCHEMA-06..08: the OMOP DDL is pinned upstream text plus a recorded render."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path

import pytest

from sdc_cdm.cdm.render_ddl import (
    PARTS,
    SQLSERVER_IDENTITY_COLUMNS,
    UPSTREAM_DIRECTORY,
    RenderError,
    render_all,
    render_sqlserver_ddl,
    render_sqlite_ddl,
    rendered_path,
)
from sdc_cdm.db.paths import REPO_ROOT, repository_path


UPSTREAM = json.loads(
    repository_path(f"{UPSTREAM_DIRECTORY}/UPSTREAM.json").read_text(encoding="utf-8")
)
VENDORED_MD = repository_path("database/schemas/omop/VENDORED.md").read_text(
    encoding="utf-8"
)

_CREATE_TABLE = re.compile(r"^CREATE TABLE omop\.(\w+) \($", re.IGNORECASE)
_COLUMN = re.compile(r"^\s+(\w+) (\S+) (?:IDENTITY\(1,1\) )?(?:NOT NULL|NULL)")
_PRIMARY_KEY = re.compile(
    r"^ALTER TABLE omop\.(\w+) ADD CONSTRAINT \w+ PRIMARY KEY NONCLUSTERED \((\w+)\);$"
)
_FOREIGN_KEY = re.compile(
    r"^ALTER TABLE omop\.(\w+) ADD CONSTRAINT (\w+) FOREIGN KEY \((\w+)\) "
    r"REFERENCES omop\.(\w+) \((\w+)\);$"
)


def _rendered(dialect: str, part: str) -> str:
    return repository_path(rendered_path(dialect, part)).read_text(encoding="ascii")


def _column_types(ddl: str) -> dict[tuple[str, str], str]:
    types: dict[tuple[str, str], str] = {}
    table = None
    for line in ddl.splitlines():
        created = _CREATE_TABLE.match(line)
        if created:
            table = created.group(1).lower()
            continue
        column = _COLUMN.match(line)
        if column and table:
            types[(table, column.group(1).lower())] = column.group(2).lower()
    return types


def test_upstream_files_match_their_recorded_checksums() -> None:
    root = repository_path(UPSTREAM_DIRECTORY)
    on_disk = {path.relative_to(root).as_posix() for path in root.rglob("*.sql")}

    assert UPSTREAM["tag"] == "v5.4.2"
    assert re.fullmatch(r"[0-9a-f]{40}", UPSTREAM["commit"])
    assert on_disk == set(UPSTREAM["files"])
    for relative_path, expected in UPSTREAM["files"].items():
        assert hashlib.sha256((root / relative_path).read_bytes()).hexdigest() == expected


def test_committed_ddl_is_the_render_of_the_pristine_files() -> None:
    rendered = render_all()

    assert set(rendered) == {
        rendered_path(dialect, part)
        for dialect in ("sqlite", "sqlserver")
        for part in PARTS
    }
    for relative_path, text in rendered.items():
        assert repository_path(relative_path).read_bytes() == text.encode("ascii"), (
            f"{relative_path} is stale; run python -m sdc_cdm.cdm.render_ddl"
        )


def test_vendored_md_records_the_pin_and_every_checksum() -> None:
    assert UPSTREAM["commit"] in VENDORED_MD
    assert UPSTREAM["tag"] in VENDORED_MD
    for relative_path, digest in UPSTREAM["files"].items():
        assert digest in VENDORED_MD, relative_path


def test_sqlserver_identity_columns_are_exactly_the_bridge_generated_keys() -> None:
    identity: set[tuple[str, str]] = set()
    table = None
    for line in _rendered("sqlserver", "ddl").splitlines():
        created = _CREATE_TABLE.match(line)
        if created:
            table = created.group(1).lower()
        elif "IDENTITY(1,1)" in line:
            assert table is not None
            identity.add((table, line.split()[0].lower()))

    assert identity == SQLSERVER_IDENTITY_COLUMNS


def test_sqlserver_foreign_keys_reference_a_declared_key_of_the_same_type() -> None:
    """Static stand-in for SQL Server, which cannot run locally."""
    types = _column_types(_rendered("sqlserver", "ddl"))
    primary_keys = {
        match.group(1).lower(): match.group(2).lower()
        for match in map(_PRIMARY_KEY.match, _rendered("sqlserver", "primary_keys").splitlines())
        if match
    }
    foreign_keys = [
        match.groups()
        for match in map(_FOREIGN_KEY.match, _rendered("sqlserver", "constraints").splitlines())
        if match
    ]

    assert len(primary_keys) == 28
    assert len(foreign_keys) == 176
    assert all(key in types for key in primary_keys.items())
    for table, name, column, parent, parent_column in foreign_keys:
        parent, parent_column = parent.lower(), parent_column.lower()
        assert primary_keys.get(parent) == parent_column, name
        assert types[(table.lower(), column.lower())] == types[(parent, parent_column)], name


def test_sqlite_ddl_inlines_integer_keys_and_their_not_null_references() -> None:
    ddl = _rendered("sqlite", "ddl")

    assert ddl.count("PRIMARY KEY AUTOINCREMENT") == 24
    assert ddl.count(" REFERENCES ") == 76
    assert "@cdmDatabaseSchema" not in ddl


def test_render_rules_fail_loudly_when_upstream_changes_shape() -> None:
    pristine = repository_path(
        f"{UPSTREAM_DIRECTORY}/sql_server/OMOPCDM_sql_server_5.4_ddl.sql"
    ).read_text(encoding="ascii")
    with pytest.raises(RenderError, match="note"):
        render_sqlserver_ddl(pristine.replace("note_id integer NOT NULL,", "note_id bigint NOT NULL,"))

    lite = {
        part: repository_path(
            f"{UPSTREAM_DIRECTORY}/sqlite/OMOPCDM_sqlite_5.4_{part}.sql"
        ).read_text(encoding="ascii")
        for part in ("ddl", "primary_keys", "constraints")
    }
    extra_key = "ALTER TABLE @cdmDatabaseSchema.nope ADD CONSTRAINT xpk_nope PRIMARY KEY (nope_id);\n"
    with pytest.raises(RenderError, match="nope.nope_id has no column"):
        render_sqlite_ddl(lite["ddl"], lite["primary_keys"] + extra_key, lite["constraints"])


def test_no_stale_sdc_version_string_remains() -> None:
    completed = subprocess.run(
        ("git", "grep", "--untracked", "-n", "-F", "5.4-" + "SDC"),
        cwd=REPO_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )

    assert completed.returncode == 1, completed.stdout
