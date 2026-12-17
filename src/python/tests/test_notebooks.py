"""Guards for the recreated notebooks (#160).

The notebooks themselves execute in the CI ``notebooks`` job; these checks keep them thin,
committed without outputs, documented accurately, and fed by a demo vocabulary that matches
the test fixture writer byte for byte.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

from vocab_fixture import _write_extract

from sdc_cdm.cdm.tables import TABLE_SPECS


ROOT = Path(__file__).resolve().parents[3]
NOTEBOOKS = ROOT / "notebooks"
DEMO_VOCAB = ROOT / "sample_data/demo-vocab"
EXPECTED_NOTEBOOKS = {
    "01_quickstart.ipynb",
    "02_provenance_walk.ipynb",
    "03_concept_map_coverage.ipynb",
}
ALLOWED_SDC_CDM_MODULES = {"sdc_cdm.cli.main", "sdc_cdm.db.sqlite_backend"}


def _notebooks() -> list[Path]:
    return sorted(NOTEBOOKS.glob("*.ipynb"))


def _code_cells(path: Path) -> list[dict]:
    document = json.loads(path.read_text(encoding="utf-8"))
    return [cell for cell in document["cells"] if cell["cell_type"] == "code"]


def test_demo_vocab_matches_fixture_writer(tmp_path: Path) -> None:
    _write_extract(tmp_path / "v")

    expected = {spec.file_name for spec in TABLE_SPECS}
    committed = {path.name for path in DEMO_VOCAB.glob("*.csv")}
    assert committed == expected
    for name in sorted(expected):
        assert (DEMO_VOCAB / name).read_bytes() == (tmp_path / "v" / name).read_bytes(), (
            f"sample_data/demo-vocab/{name} differs from vocab_fixture._write_extract; "
            "regenerate it"
        )


def test_notebooks_hold_no_import_logic() -> None:
    assert {path.name for path in _notebooks()} == EXPECTED_NOTEBOOKS
    python_files = {
        path.relative_to(NOTEBOOKS).as_posix() for path in NOTEBOOKS.rglob("*.py")
    }
    assert python_files == {"serve_db.py"}

    for path in _notebooks():
        for cell in _code_cells(path):
            tree = ast.parse("".join(cell["source"]))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    modules = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    modules = [node.module or ""]
                else:
                    continue
                for module in modules:
                    if module.split(".")[0] == "sdc_cdm":
                        assert module in ALLOWED_SDC_CDM_MODULES, f"{path.name}: {module}"


def test_notebooks_are_committed_without_outputs() -> None:
    for path in _notebooks():
        for cell in _code_cells(path):
            assert cell["outputs"] == [], f"{path.name}: cell {cell.get('id')} has outputs"
            assert cell["execution_count"] is None, f"{path.name}: cell {cell.get('id')}"


def test_notebooks_readme_names_only_existing_files() -> None:
    readme = (NOTEBOOKS / "README.md").read_text(encoding="utf-8")
    names = set(re.findall(r"`([^`\s]+\.(?:ipynb|py|sh))`", readme))
    assert EXPECTED_NOTEBOOKS <= names
    for name in sorted(names):
        assert (NOTEBOOKS / name).is_file() or (ROOT / name).is_file(), name
