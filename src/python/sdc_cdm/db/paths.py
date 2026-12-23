"""Locate the files under `database/` in a checkout or an installed wheel."""

from __future__ import annotations

from pathlib import Path


_PACKAGE = Path(__file__).resolve().parents[1]
# Not parents[2]: that raises IndexError for a shallow install such as /app/sdc_cdm.
_CHECKOUT = _PACKAGE.parent.parent.parent


def _is_checkout(root: Path) -> bool:
    return (root / "pyproject.toml").is_file() and (root / "database" / "manifest.json").is_file()


IS_CHECKOUT = _is_checkout(_CHECKOUT)
# The directory that contains `database/`. The wheel ships a copy (pyproject.toml,
# force-include); a checkout or editable install always reads the working tree.
REPO_ROOT = _CHECKOUT if IS_CHECKOUT else _PACKAGE / "_data"
DEFAULT_MANIFEST_PATH = REPO_ROOT / "database" / "manifest.json"


def repository_path(relative_path: str) -> Path:
    """Resolve a validated repo-relative POSIX path."""

    return REPO_ROOT / Path(relative_path)


def output_path(relative_path: str) -> Path:
    """Resolve a default output: the checkout root, or the working directory for a wheel."""

    return (_CHECKOUT if IS_CHECKOUT else Path.cwd()) / Path(relative_path)
