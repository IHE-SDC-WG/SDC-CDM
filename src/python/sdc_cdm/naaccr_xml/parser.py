"""NAACCR XML to canonical intake envelopes, one per Tumor.

Items are resolved by `naaccrId` through the loaded dictionary. An item becomes a
value row or is named in a diagnostic; nothing is dropped silently. Diagnostics and
errors never contain an item's value, because values can identify a patient.
"""

from __future__ import annotations

import hashlib
import io
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any
from xml.etree import ElementTree
from xml.parsers import expat

from sdc_cdm.hl7v2.parser import parse_date

from .dictionary import PATIENT_ID, ItemDictionary

PARSER_NAME = "sdc-cdm-naaccr-xml"
PARSER_VERSION = "1"
MEDIA_TYPE = "application/naaccr+xml"
SOURCE_FORMAT = "naaccr-xml"

NAMESPACE = "http://naaccr.org/naaccrxml"
REGISTRY_ID, SEX, BIRTH_DATE = 40, 220, 240
# Tumor record number stays with a tumor. Sequence numbers change when a later
# tumor is found, so they identify a tumor only when 60 is missing.
TUMOR_IDENTITY = ((60, "tumor"), (380, "central-sequence"), (560, "hospital-sequence"))
REPORT_DATES = (390, 580, 1750)  # diagnosis, first contact, last contact
# The bridge maps only M and F; the source code also stays as an item 220 value.
GENDER = {"1": "M", "2": "F"}
CODE_LIMIT = 255  # naaccr_value.value_code, in UTF-16 units on SQL Server
DICTIONARY_URI = re.compile(r"/naaccr-dictionary-(\d+)\.xml$")
NAACCR_DATE = re.compile(r"\d{4}(?:\d{2}){0,2}")


class NaaccrXmlParseError(ValueError):
    """The file cannot produce trustworthy envelopes."""


@dataclass
class _Items:
    """The items directly under one NaaccrData, Patient, or Tumor element."""

    values: list[dict[str, Any]] = field(default_factory=list)
    withheld: list[int] = field(default_factory=list)
    diagnostics: list[dict[str, str]] = field(default_factory=list)

    def first(self, item_num: int) -> str | None:
        for value in self.values:
            if value["item_num"] == item_num:
                text = value.get("value_code") or value.get("value_text") or ""
                return text.strip() or None
        return None


def _warning(code: str, detail: str) -> dict[str, str]:
    return {"severity": "warning", "code": code, "detail": detail}


def _reject_dtd(raw: bytes) -> None:
    """Refuse a DOCTYPE, which is the only way to declare (and expand) entities."""

    class RootReached(Exception):
        pass

    def doctype(*_: Any) -> None:
        raise NaaccrXmlParseError("the file has a DTD, which NAACCR XML does not allow")

    def root(*_: Any) -> None:
        raise RootReached

    parser = expat.ParserCreate()
    parser.StartDoctypeDeclHandler = doctype
    parser.StartElementHandler = root
    try:
        parser.Parse(raw, True)
    except RootReached:
        pass


def _name(element: ElementTree.Element) -> str | None:
    """The NAACCR element name, or None for an extension in another namespace."""

    namespace, brace, name = element.tag.rpartition("}")
    return name if not brace or namespace == "{" + NAMESPACE else None


def _children(raw: bytes) -> Iterator[ElementTree.Element]:
    """Yield the root, then each of its children once complete, keeping one at a time."""

    depth = 0
    root: ElementTree.Element | None = None
    for event, element in ElementTree.iterparse(io.BytesIO(raw), events=("start", "end")):
        if event == "start":
            depth += 1
            if root is None:
                root = element
                yield root
            continue
        depth -= 1
        if depth == 1:
            yield element
            root.clear()


def _read_items(parent: ElementTree.Element, dictionary: ItemDictionary,
                nested: str | None = None) -> _Items:
    items = _Items()
    for element in parent:
        name = _name(element)
        if name == "Item":
            _read_item(element, dictionary, items)
        elif name != nested or name is None:
            label = "an extension" if name is None else name
            items.diagnostics.append(_warning(
                "UNSUPPORTED_ELEMENT", f"{label} element under {_name(parent)} was not loaded"))
    return items


def _read_item(element: ElementTree.Element, dictionary: ItemDictionary, items: _Items) -> None:
    xml_id = element.get("naaccrId") or ""
    number_text = (element.get("naaccrNum") or "").strip()
    number = int(number_text) if number_text.isascii() and number_text.isdigit() else None
    item = dictionary.by_xml_id.get(xml_id)
    if item is None:
        # Some retired items have no XML ID in the dictionary, only a number.
        numbered = dictionary.by_number.get(number) if number is not None else None
        if numbered is not None and numbered.retired:
            item = numbered
    label = f"item {xml_id or '(no naaccrId)'}"
    if item is None:
        suffix = f" ({number})" if number is not None else ""
        items.diagnostics.append(_warning(
            "UNKNOWN_ITEM", f"{label}{suffix} is not in the loaded dictionary and was not loaded"))
        return
    if item.retired:
        items.diagnostics.append(_warning(
            "RETIRED_ITEM", f"{label} ({item.item_num}) is retired and was not loaded"))
        return
    if number_text and number != item.item_num:
        items.diagnostics.append(_warning(
            "ITEM_NUMBER_MISMATCH",
            f"{label} is number {item.item_num} in the dictionary but the file has another "
            "naaccrNum; the dictionary number was used"))
    if item.is_confidential:
        items.withheld.append(item.item_num)
        return
    text = element.text or ""
    if not text.strip():
        # Present but blank: the contract's explicit null keeps it distinct from absent.
        items.values.append({"item_num": item.item_num, "value_code": None})
        return
    is_long = len(text.encode("utf-16-le")) // 2 > CODE_LIMIT
    column = "value_text" if item.is_text or is_long else "value_code"
    items.values.append({"item_num": item.item_num, column: text})


def _version_diagnostic(uri: str | None, dictionary: ItemDictionary) -> dict[str, str] | None:
    match = DICTIONARY_URI.search(uri or "")
    loaded = dictionary.naaccr_version or "unknown"
    if match is None:
        return _warning("DICTIONARY_VERSION_MISMATCH",
                        f"baseDictionaryUri names no NAACCR version; dictionary {loaded} was used")
    # The URI carries version 25 as 250.
    version = str(int(match.group(1)) // 10)
    if version == loaded:
        return None
    return _warning("DICTIONARY_VERSION_MISMATCH",
                    f"the file uses NAACCR {version}; dictionary {loaded} was used")


def _date(value: str | None, location: str,
          diagnostics: list[dict[str, str]]) -> dict[str, Any] | None:
    if value is None:
        return None
    if not NAACCR_DATE.fullmatch(value):
        diagnostics.append(_warning("INVALID_DATE", f"{location} has an unparseable date"))
        return None
    return parse_date(value, diagnostics, location)


def _patient(person_id: str, authority: str, items: _Items) -> dict[str, Any]:
    patient: dict[str, Any] = {"person_source_value": person_id, "assigning_authority": authority}
    sex = items.first(SEX)
    if sex is not None:
        patient["gender"] = GENDER.get(sex, sex)
    birth = items.first(BIRTH_DATE)
    if birth is not None:
        patient["birth_date"] = _date(birth, f"item {BIRTH_DATE}", items.diagnostics)
    return patient


def _episode(person_id: str, authority: str, tumor: _Items, where: str,
             diagnostics: list[dict[str, str]]) -> dict[str, Any]:
    for item_num, label in TUMOR_IDENTITY:
        number = tumor.first(item_num)
        if number is None:
            continue
        if item_num != TUMOR_IDENTITY[0][0]:
            diagnostics.append(_warning(
                "TUMOR_RECORD_NUMBER_MISSING",
                f"item {item_num} identifies the tumor; it can change when a later tumor is found"))
        episode = {"episode_source_value": f"{person_id}:{label}-{number}"}
        if authority:
            episode["assigning_authority"] = authority
        return episode
    raise NaaccrXmlParseError(f"{where} has none of items 60, 380, or 560 to identify it")


def _report(items: tuple[_Items, ...], diagnostics: list[dict[str, str]]) -> dict[str, Any]:
    for item_num in REPORT_DATES:
        value = next(filter(None, (level.first(item_num) for level in items)), None)
        parsed = _date(value, f"item {item_num}", diagnostics)
        if parsed is not None and parsed["precision"] == "day":
            return {"observation_date": parsed}
    diagnostics.append(_warning(
        "REPORT_DATE_MISSING", "none of items 390, 580, or 1750 is a full date; "
        "the bridge will reject this report"))
    # Serialization drops an empty object, and the envelope requires a report.
    return {"observation_date": None}


def parse_naaccr_xml(raw: bytes, dictionary: ItemDictionary, *,
                     registry_id: str | None = None) -> list[dict[str, Any]]:
    """Parse one NAACCR XML file to one envelope per Tumor in source order.

    `registry_id` is used only when the file has no registry ID (item 40).
    """

    try:
        _reject_dtd(raw)
        return _parse(raw, dictionary, registry_id)
    except (ElementTree.ParseError, expat.ExpatError) as exc:
        raise NaaccrXmlParseError(f"not well-formed XML: {exc}") from exc


def _parse(raw: bytes, dictionary: ItemDictionary, registry_id: str | None) -> list[dict[str, Any]]:
    raw_info = {"sha256": hashlib.sha256(raw).hexdigest(), "byte_length": len(raw),
                "media_type": MEDIA_TYPE}
    children = _children(raw)
    root = next(children)
    if _name(root) != "NaaccrData":
        raise NaaccrXmlParseError("the root element is not NaaccrData")
    uri = root.get("baseDictionaryUri")
    source = {"format": SOURCE_FORMAT, **({"message_profile": uri} if uri else {})}

    file_items = _Items()
    file_diagnostics = [item for item in (_version_diagnostic(uri, dictionary),) if item]
    authority: str | None = None
    envelopes: list[dict[str, Any]] = []
    seen: set[str] = set()
    patient_count = 0
    for element in children:
        if _name(element) != "Patient":
            wrapper = ElementTree.Element(root.tag)
            wrapper.append(element)
            level = _read_items(wrapper, dictionary)
            if envelopes and (level.values or level.withheld):
                raise NaaccrXmlParseError("a NaaccrData Item follows a Patient")
            file_items.values += level.values
            file_items.withheld += level.withheld
            file_diagnostics += level.diagnostics
            continue
        if authority is None:
            authority = file_items.first(REGISTRY_ID) or registry_id or ""
            if not authority:
                file_diagnostics.append(_warning(
                    "REGISTRY_ID_MISSING",
                    "no registry ID (item 40); patients from other registries with the same "
                    "patient ID would merge unless ingested with --registry-id"))
        patient_count += 1
        where = f"Patient {patient_count}"
        patient_items = _read_items(element, dictionary, nested="Tumor")
        tumors = [child for child in element if _name(child) == "Tumor"]
        if not tumors:
            file_diagnostics += patient_items.diagnostics
            file_diagnostics.append(_warning(
                "PATIENT_WITHOUT_TUMOR", f"{where} has no Tumor and was not loaded"))
            continue
        person_id = patient_items.first(PATIENT_ID)
        if person_id is None:
            raise NaaccrXmlParseError(f"{where} has no patient ID (item {PATIENT_ID})")
        patient = _patient(person_id, authority, patient_items)
        for index, tumor in enumerate(tumors, 1):
            items = _read_items(tumor, dictionary)
            # Patient-level findings are reported once, on the patient's first tumor.
            diagnostics = [*(patient_items.diagnostics if index == 1 else ()), *items.diagnostics]
            episode = _episode(person_id, authority, items, f"{where}, Tumor {index}", diagnostics)
            if episode["episode_source_value"] in seen:
                diagnostics.append(_warning(
                    "DUPLICATE_TUMOR", "an earlier Tumor in this file has the same identity; "
                    "this one loads as an unselected version"))
            seen.add(episode["episode_source_value"])
            levels = (items, patient_items, file_items)
            report = _report(levels, diagnostics)
            withheld = [number for level in reversed(levels) for number in level.withheld]
            if withheld:
                diagnostics.append({
                    "severity": "info", "code": "CONFIDENTIAL_ITEMS_WITHHELD",
                    "detail": "not loaded: items " + ", ".join(map(str, sorted(withheld)))})
            envelope: dict[str, Any] = {
                "envelope_version": "1",
                "source": {**source, "obr_ordinal": len(envelopes) + 1},
                "raw": raw_info,
                "patient": patient,
                "episode": episode,
                "report": report,
                "values": [*file_items.values, *patient_items.values, *items.values],
            }
            if diagnostics:
                envelope["diagnostics"] = diagnostics
            envelopes.append(envelope)
    if not envelopes:
        raise NaaccrXmlParseError("the file has no Tumor")
    if file_diagnostics:
        envelopes[0]["diagnostics"] = [*file_diagnostics, *envelopes[0].get("diagnostics", ())]
    return envelopes
