"""The naaccr and sdc diagrams show every table and column the build creates."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from sdc_cdm.cli.build import BuildRunner
from sdc_cdm.db.manifest import load_manifest
from sdc_cdm.db.sqlite_backend import SQLiteBackend

DIAGRAMS = Path(__file__).resolve().parents[3] / "diagrams"
# Multi-line entities only: a one-line entity is a stub for a table shown elsewhere.
ENTITY = re.compile(r"^  (\w+) \{\n(.*?)^  \}", re.MULTILINE | re.DOTALL)
COLUMN = re.compile(r"^    (\w+) (\w+)", re.MULTILINE)


@pytest.fixture(scope="module")
def backend(tmp_path_factory: pytest.TempPathFactory):
    backend = SQLiteBackend(tmp_path_factory.mktemp("diagrams") / "build.db")
    BuildRunner(load_manifest(), backend).run()
    yield backend
    backend.close()


@pytest.mark.parametrize("schema", ("naaccr", "sdc"))
def test_diagram_matches_the_built_tables(schema: str, backend: SQLiteBackend) -> None:
    built = {
        table: {(row[1], row[2].upper())
                for row in backend.fetch_all(f"PRAGMA {schema}.table_info('{table}')")}
        for (table,) in backend.fetch_all(
            f"SELECT name FROM {schema}.sqlite_master "
            "WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")
    }
    text = (DIAGRAMS / f"three-schema/{schema}.mmd").read_text(encoding="utf-8")
    drawn = {
        name.lower(): {(column, kind.upper()) for kind, column in COLUMN.findall(body)}
        for name, body in ENTITY.findall(text)
    }
    assert drawn == built
    readme = (DIAGRAMS / "README.md").read_text(encoding="utf-8")
    assert f"All {len(built)} `{schema}` tables" in readme
