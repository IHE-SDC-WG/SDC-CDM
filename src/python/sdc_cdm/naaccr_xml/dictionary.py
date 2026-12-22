"""The item definitions the NAACCR XML parser needs, read from the loaded dictionary."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from sdc_cdm.db.backend import DatabaseBackend

PATIENT_ID = 20


@dataclass(frozen=True)
class DictionaryItem:
    item_num: int
    xml_id: str | None
    section: str | None
    retired: bool = False

    @property
    def is_confidential(self) -> bool:
        """Patient-, Hospital-, and Other-Confidential items identify people."""
        return (self.section or "").strip().lower().endswith("-confidential")

    @property
    def is_text(self) -> bool:
        return (self.section or "").strip().lower().startswith("text-")


class ItemDictionary:
    def __init__(self, naaccr_version: str | None, items: Iterable[DictionaryItem]):
        self.naaccr_version = naaccr_version
        self.by_number = {item.item_num: item for item in items}
        self.by_xml_id = {item.xml_id: item for item in self.by_number.values() if item.xml_id}


def read_item_dictionary(backend: DatabaseBackend, algorithm: str) -> ItemDictionary:
    """Read the current generation; it must define the patient ID item."""

    version = backend.fetch_one(
        "SELECT dd_version_id, naaccr_version FROM naaccr.data_dictionary_version "
        "WHERE algorithm = ? AND is_current = 1", (algorithm,),
    )
    if version is None:
        raise ValueError(f"no current data dictionary version for {algorithm}")
    dictionary = ItemDictionary(
        None if version[1] is None else str(version[1]),
        (
            DictionaryItem(int(row[0]), row[1], row[2], row[3] is not None or row[4] is not None)
            for row in backend.fetch_all(
                "SELECT item_num, xml_id, section, version_retired, year_retired "
                "FROM naaccr.naaccr_item WHERE dd_version_id = ? ORDER BY item_num",
                (int(version[0]),),
            )
        ),
    )
    patient_id = dictionary.by_number.get(PATIENT_ID)
    if patient_id is None or not patient_id.xml_id:
        raise ValueError(
            f"the {algorithm} dictionary has no XML ID for item {PATIENT_ID} (patient ID); "
            "load the full NAACCR dictionary before ingesting NAACCR XML"
        )
    return dictionary
