"""Data files resolve in a checkout and in an installed package."""

from __future__ import annotations

import importlib.util
import shutil
import tomllib
from pathlib import Path

from sdc_cdm.db import paths

ROOT = Path(__file__).resolve().parents[3]


def test_checkout_reads_the_working_tree():
    assert paths.IS_CHECKOUT
    assert paths.REPO_ROOT == ROOT
    assert paths.output_path("out-egs") == ROOT / "out-egs"


def test_installed_package_reads_its_own_copy(tmp_path, monkeypatch):
    package = tmp_path / "lib" / "python3.12" / "site-packages" / "sdc_cdm"
    (package / "db").mkdir(parents=True)
    installed = package / "db" / "paths.py"
    shutil.copy(paths.__file__, installed)
    spec = importlib.util.spec_from_file_location("installed_paths", installed)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    monkeypatch.chdir(tmp_path)
    assert not module.IS_CHECKOUT
    assert module.repository_path("database/seed") == package.resolve() / "_data/database/seed"
    assert module.output_path("out-egs") == Path.cwd() / "out-egs"


def test_package_near_the_filesystem_root_imports():
    # `pip install --target=/app`; tmp_path is too deep to reproduce this layout.
    installed = Path("/app/sdc_cdm/db/paths.py")
    source = Path(paths.__file__).read_text(encoding="utf-8")
    module = {"__name__": "shallow_paths", "__file__": str(installed)}
    exec(compile(source, str(installed), "exec"), module)

    assert not module["IS_CHECKOUT"]
    assert module["REPO_ROOT"] == installed.resolve().parents[1] / "_data"


def test_wheel_lists_only_run_time_data():
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    included = config["tool"]["hatch"]["build"]["targets"]["wheel"]["force-include"]
    assert included == {
        source: f"sdc_cdm/_data/{source}"
        for source in ("database/manifest.json", "database/etl", "database/schemas", "database/seed")
    }
