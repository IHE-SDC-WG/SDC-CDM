"""Shared NAACCR XML fixtures: item definitions, without and with a database."""

from __future__ import annotations

import csv
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sdc_cdm.db.backend import DatabaseBackend
from sdc_cdm.naaccr_xml import DictionaryItem, ItemDictionary

ROOT = Path(__file__).resolve().parents[3]
FILES = ROOT / "sample_data/naaccr_xml"
ITEMS = ROOT / "sample_data/test-fixtures/naaccr-xml-items/items.csv"
_COLUMNS = ("name", "xml_id", "section", "parent_xml_element", "version_retired")


def item_rows() -> list[dict[str, str | None]]:
    with ITEMS.open(encoding="utf-8", newline="") as handle:
        return [{key: value or None for key, value in row.items()}
                for row in csv.DictReader(handle)]


def item_dictionary(version: str | None = "25") -> ItemDictionary:
    return ItemDictionary(version, (
        DictionaryItem(int(row["item_num"]), row["xml_id"], row["section"],
                       row["version_retired"] is not None)
        for row in item_rows()
    ))


@contextmanager
def loaded_items(backend: DatabaseBackend) -> Iterator[None]:
    """Add the items to the current generation, then restore it.

    The SQL Server test database outlives a test, and other modules count its items.
    """
    generation = backend.fetch_one(
        "SELECT dd_version_id FROM naaccr.data_dictionary_version WHERE is_current = 1")[0]
    names = ", ".join(_COLUMNS)
    assign = ", ".join(f"{name} = ?" for name in _COLUMNS)
    before: dict[int, tuple | None] = {}
    try:
        for row in item_rows():
            number = int(row["item_num"])
            key = (generation, number)
            values = tuple(row[name] for name in _COLUMNS)
            old = backend.fetch_one(
                f"SELECT {names} FROM naaccr.naaccr_item WHERE dd_version_id = ? AND item_num = ?",
                key)
            before[number] = None if old is None else tuple(old)
            if old is None:
                backend.execute(
                    f"INSERT INTO naaccr.naaccr_item (dd_version_id, item_num, {names}) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)", (*key, *values))
            else:
                backend.execute(
                    f"UPDATE naaccr.naaccr_item SET {assign} "
                    "WHERE dd_version_id = ? AND item_num = ?", (*values, *key))
        yield
    finally:
        for number, old in before.items():
            key = (generation, number)
            if old is None:
                backend.execute(
                    "DELETE FROM naaccr.naaccr_item WHERE dd_version_id = ? AND item_num = ?", key)
            else:
                backend.execute(
                    f"UPDATE naaccr.naaccr_item SET {assign} "
                    "WHERE dd_version_id = ? AND item_num = ?", (*old, *key))
