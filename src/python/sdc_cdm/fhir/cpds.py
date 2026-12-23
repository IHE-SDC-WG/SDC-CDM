"""FHIR Cancer Pathology Data Sharing (CPDS) bundles to envelopes, one per DiagnosticReport.

An Observation with a CAP eCC code and a value becomes a value row, with the text or
number of an "Other (specify)" answer on the same row. Everything else is named in a
diagnostic. Diagnostics and errors give an entry's position, never its content or
resource ID, because those can identify a patient.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from sdc_cdm.hl7v2.parser import CAP_CODE, NUMBER, parse_date

PARSER_NAME = "sdc-cdm-fhir-cpds"
PARSER_VERSION = "1"
MEDIA_TYPE = "application/fhir+json"
SOURCE_FORMAT = "fhir-cpds"

LOINC = "http://loinc.org"
# The IG's examples use both schemes for the same code system.
ECC = {"http://cap.org/eCC", "https://cap.org/eCC"}
SECTION_SYSTEM = "us-pathology-codesystem"
SSN = {"http://hl7.org/fhir/sid/us-ssn", "urn:oid:2.16.840.1.113883.4.1"}
READ_TYPES = {"DiagnosticReport", "Observation", "Patient", "Specimen"}
WITHDRAWN = {"cancelled", "entered-in-error"}
# The bridge maps only M and F, the codes HL7 v2 sends.
GENDER = {"male": "M", "female": "F"}
RESOURCE_TYPE = re.compile(r"[A-Z][A-Za-z]{1,63}")
# A section code is quoted in diagnostics, so it must look like one.
SECTION_CODE = re.compile(r"[A-Za-z][A-Za-z0-9-]{0,63}")
FILL_IN_VALUES = ("valueString", "valueQuantity", "valueInteger")
FHIR_DATE = re.compile(
    r"(\d{4})(?:-(\d\d)(?:-(\d\d)(?:T(\d\d):(\d\d):(\d\d)(?:\.\d+)?(Z|[+-]\d\d:\d\d))?)?)?")


class FhirParseError(ValueError):
    """The bundle cannot produce trustworthy envelopes."""


class _Number(str):
    """A JSON number, kept as the source wrote it."""


@dataclass(frozen=True)
class _Entry:
    position: int
    resource: dict[str, Any]

    @property
    def type(self) -> str:
        return self.resource["resourceType"].strip()

    def __str__(self) -> str:
        return f"{self.type} at entry {self.position}"


def _diagnostic(severity: str, code: str, detail: str) -> dict[str, str]:
    return {"severity": severity, "code": code, "detail": detail}


def _object(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _objects(value: Any) -> list[dict[str, Any]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _text(value: Any) -> str | None:
    return (value.strip() or None) if isinstance(value, str) else None


def _codings(concept: Any) -> list[dict[str, Any]]:
    return [item for item in _objects(_object(concept).get("coding")) if _text(item.get("code"))]


def _ecc_code(concept: Any) -> str | None:
    return next((code for item in _codings(concept) if _text(item.get("system")) in ECC
                 and CAP_CODE.fullmatch(code := item["code"].strip())), None)


def _date(value: Any, location: str, diagnostics: list[dict[str, str]]) -> dict[str, Any] | None:
    match = FHIR_DATE.fullmatch(value.strip()) if isinstance(value, str) else None
    if match is None:
        diagnostics.append(_diagnostic(
            "warning", "INVALID_DATE", f"{location} has an unparseable date"))
        return None
    *digits, zone = match.groups()
    offset = "" if zone is None else "+0000" if zone == "Z" else zone.replace(":", "")
    return parse_date("".join(filter(None, digits)) + offset, diagnostics, location)


def _load_json(raw: bytes) -> dict[str, Any]:
    def constant(name: str) -> None:
        raise ValueError(f"{name} is not JSON")

    try:
        bundle = json.loads(raw.decode("utf-8-sig"), parse_float=_Number, parse_int=_Number,
                            parse_constant=constant)
    except json.JSONDecodeError as exc:
        raise FhirParseError(
            f"not valid JSON: {exc.msg} at line {exc.lineno}, column {exc.colno}") from exc
    except ValueError as exc:
        raise FhirParseError(f"not valid JSON: {exc.__class__.__name__}") from exc
    if _object(bundle).get("resourceType") != "Bundle":
        raise FhirParseError("the JSON is not a FHIR Bundle")
    return bundle


class _Bundle:
    def __init__(self, bundle: dict[str, Any]):
        self.entries: list[_Entry] = []
        self._by_reference: dict[str, _Entry] = {}
        for position, item in enumerate(_objects(bundle.get("entry")), 1):
            resource = _object(item.get("resource"))
            # The type is quoted in diagnostics, so it must look like one.
            if not RESOURCE_TYPE.fullmatch(_text(resource.get("resourceType")) or ""):
                raise FhirParseError(f"entry {position} has no resource")
            entry = _Entry(position, resource)
            self.entries.append(entry)
            references = [item.get("fullUrl")]
            if isinstance(resource.get("id"), str):
                references.append(f"{entry.type}/{resource['id']}")
            # A fullUrl may equal the type and ID, and neither is always a string.
            for reference in dict.fromkeys(
                    value for value in references if isinstance(value, str)):
                if reference in self._by_reference:
                    raise FhirParseError(
                        f"entries {self._by_reference[reference].position} and {position} "
                        "have the same identity")
                self._by_reference[reference] = entry

    def of_type(self, resource_type: str) -> list[_Entry]:
        return [entry for entry in self.entries if entry.type == resource_type]

    def resolve(self, reference: Any, resource_type: str) -> _Entry | None:
        target = _object(reference).get("reference")
        if not isinstance(target, str):
            return None
        entry = self._by_reference.get(target.split("/_history/", 1)[0])
        return entry if entry is not None and entry.type == resource_type else None


def _patient(entry: _Entry, diagnostics: list[dict[str, str]]) -> dict[str, Any]:
    resource = entry.resource
    # A Social Security number is withheld, as in NAACCR XML.
    identifiers = [item for item in _objects(resource.get("identifier"))
                   if _text(item.get("value")) and _text(item.get("system")) not in SSN
                   and not any(code["code"] == "SS" for code in _codings(item.get("type")))]
    if not identifiers:
        raise FhirParseError(f"{entry} has no usable identifier")
    record_numbers = [item for item in identifiers
                      if any(code["code"] == "MR" for code in _codings(item.get("type")))]
    chosen = (record_numbers or identifiers)[0]
    if len(record_numbers or identifiers) > 1:
        diagnostics.append(_diagnostic(
            "info", "MULTIPLE_PATIENT_IDENTIFIERS",
            f"{entry} has {len(identifiers)} identifiers; the first "
            f"{'medical record number' if record_numbers else 'one'} was used"))
    patient: dict[str, Any] = {
        "person_source_value": _text(chosen["value"]),
        "assigning_authority": _text(chosen.get("system")) or "",
    }
    gender = _text(resource.get("gender"))
    if gender:
        patient["gender"] = GENDER.get(gender, gender)
    if "birthDate" in resource:
        patient["birth_date"] = _date(resource["birthDate"], f"{entry} birthDate", diagnostics)
    else:
        diagnostics.append(_diagnostic(
            "warning", "BIRTH_DATE_MISSING",
            f"{entry} has no birthDate; the bridge stops until it has one"))
    return patient


def _accession(report: _Entry, bundle: _Bundle, only_report: bool,
               diagnostics: list[dict[str, str]]) -> tuple[str | None, list[_Entry]]:
    references = _objects(report.resource.get("specimen"))
    specimens = [entry for item in references if (entry := bundle.resolve(item, "Specimen"))]
    if not references and only_report:
        # The IG's own examples do not link the specimen to the report.
        specimens = bundle.of_type("Specimen")
    accessions = list(dict.fromkeys(filter(None, (
        _text(_object(entry.resource.get("accessionIdentifier")).get("value"))
        for entry in specimens))))
    if not accessions:
        diagnostics.append(_diagnostic(
            "warning", "ACCESSION_MISSING",
            f"{report} has no Specimen with an accessionIdentifier, so it gets no report "
            "version; the bridge stops if the patient has no other report"))
        return None, specimens
    if len(accessions) > 1:
        diagnostics.append(_diagnostic(
            "warning", "MULTIPLE_ACCESSIONS",
            f"{report} has specimens with {len(accessions)} accessions; the first was used"))
    return accessions[0], specimens


def _report(entry: _Entry, accession: str | None,
            diagnostics: list[dict[str, str]]) -> dict[str, Any]:
    resource = entry.resource
    report: dict[str, Any] = {
        "report_loinc": next((item["code"].strip() for item in _codings(resource.get("code"))
                              if item.get("system") == LOINC), None),
        "accession": accession,
    }
    for name, value in (
        ("effectiveDateTime", resource.get("effectiveDateTime")),
        ("effectivePeriod.start", _object(resource.get("effectivePeriod")).get("start")),
        ("issued", resource.get("issued")),
    ):
        if value is not None:
            report["observation_date"] = _date(value, f"{entry} {name}", diagnostics)
            break
    if (report.get("observation_date") or {}).get("d") is None:
        diagnostics.append(_diagnostic(
            "warning", "REPORT_DATE_MISSING",
            f"{entry} has no full date in effectiveDateTime, effectivePeriod.start, or issued; "
            "the bridge stops unless its observations carry their own"))
    narrative = _text(resource.get("conclusion"))
    if narrative:
        report["narrative"] = narrative
    if resource.get("presentedForm"):
        diagnostics.append(_diagnostic(
            "info", "PRESENTED_FORM_NOT_LOADED", f"{entry} has an attachment that was not loaded"))
    return report


def _answer(concept: Any) -> dict[str, Any] | None:
    """The coding a coded answer is stored by: its eCC coding, else its first."""

    codings = _codings(concept)
    return next((item for item in codings if _text(item.get("system")) in ECC),
                codings[0] if codings else None)


def _value(resource: dict[str, Any]) -> dict[str, Any] | None:
    """The envelope fields for `value[x]`, or None for a type that is not supported."""

    if "valueCodeableConcept" in resource:
        concept = resource["valueCodeableConcept"]
        chosen = _answer(concept)
        if chosen:
            return {"value_code": chosen["code"].strip()}
        return {"value_text": _text(_object(concept).get("text"))}
    if "valueQuantity" in resource:
        quantity = _object(resource["valueQuantity"])
        number = quantity.get("value")
        if not isinstance(number, _Number):
            return None
        comparator = _text(quantity.get("comparator"))
        # "<5" is not the number 5, so it stays text.
        fields: dict[str, Any] = ({"value_text": f"{comparator}{number}"} if comparator
                                  else {"value_num": str(number)})
        unit = _text(quantity.get("code")) or _text(quantity.get("unit"))
        if unit:
            fields["unit_source"] = unit
        return fields
    if "valueString" in resource:
        text = _text(resource["valueString"])
        # As for an HL7 v2 ST answer, a plain number is numeric.
        return {"value_num": text} if text and NUMBER.fullmatch(text) else {"value_text": text}
    if isinstance(resource.get("valueInteger"), _Number):
        return {"value_num": str(resource["valueInteger"])}
    if isinstance(resource.get("valueBoolean"), bool):
        return {"value_text": "true" if resource["valueBoolean"] else "false"}
    for name in ("valueDateTime", "valueTime"):
        if name in resource:
            return {"value_text": _text(resource[name])}
    return None


def _fill_in(resource: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
    """The envelope fields for an "Other (specify)" entry, or why no component was loaded.

    The profile puts the typed text or number in one component whose code repeats the
    coded answer. Anything else could belong to another question, so it is not guessed at.
    """

    source = resource.get("component")
    if not source:
        return {}, None
    components = _objects(source)
    if len(components) != 1:
        return {}, f"has {len(components)} components where one fill-in is expected"
    (component,) = components
    answer = _answer(resource.get("valueCodeableConcept"))
    code = answer and answer["code"].strip()
    system = answer and _text(answer.get("system"))
    if not any(item["code"].strip() == code
               and (_text(item.get("system")) == system
                    or ECC.issuperset((_text(item.get("system")), system)))
               for item in _codings(component.get("code"))):
        return {}, "has a component that does not repeat a coded answer"
    fields = _value(component) if any(name in component for name in FILL_IN_VALUES) else None
    if fields is None or "value_code" in fields:
        return {}, "has a component whose value is not text or a number"
    return fields, None


def _observations(entries: list[_Entry], bundle: _Bundle, report_date: dict[str, Any] | None,
                  diagnostics: list[dict[str, str]]) -> Iterator[dict[str, Any]]:
    undated = 0
    for entry in entries:
        resource = entry.resource
        status = _text(resource.get("status"))
        if status in WITHDRAWN:
            diagnostics.append(_diagnostic(
                "warning", "OBSERVATION_WITHDRAWN", f"{entry} is {status} and was not loaded"))
            continue
        code = _ecc_code(resource.get("code"))
        if not any(name.startswith("value") for name in resource):
            section = next((item["code"].strip() for item in _codings(resource.get("code"))
                            if (_text(item.get("system")) or "").endswith(SECTION_SYSTEM)), None)
            if section or resource.get("hasMember"):
                if section and not SECTION_CODE.fullmatch(section):
                    section = None
                members = [_ecc_code(member.resource.get("code")) or "a question with no eCC code"
                           for item in _objects(resource.get("hasMember"))
                           if (member := bundle.resolve(item, "Observation"))]
                diagnostics.append(_diagnostic(
                    "info", "GROUPER_NOT_LOADED",
                    f"{entry} is section {section or 'unnamed'} ({code or 'no eCC code'}), "
                    f"which groups {', '.join(members) or 'no observations'}"))
            else:
                diagnostics.append(_diagnostic(
                    "warning", "OBSERVATION_WITHOUT_VALUE",
                    f"{entry} ({code or 'no eCC code'}) has no value and was not loaded"))
            continue
        if code is None:
            diagnostics.append(_diagnostic(
                "warning", "NON_CAP_IDENTIFIER", f"{entry} has no CAP eCC code and was not loaded"))
            continue
        fields = _value(resource)
        if fields is None:
            diagnostics.append(_diagnostic(
                "warning", "UNSUPPORTED_VALUE",
                f"{entry} ({code}) has a value type that was not loaded"))
            continue
        fill_in, problem = _fill_in(resource)
        if problem:
            diagnostics.append(_diagnostic(
                "warning", "COMPONENT_NOT_LOADED",
                f"{entry} ({code}) {problem}; only its own value was loaded"))
        value = {"ecp_code": code, **fields, **fill_in}
        if "effectiveDateTime" in resource:
            value["observation_date"] = _date(
                resource["effectiveDateTime"], f"{entry} effectiveDateTime", diagnostics)
        elif report_date is not None:
            value["observation_date"] = report_date
            undated += 1
        yield value
    if undated:
        diagnostics.append(_diagnostic(
            "info", "OBSERVATION_DATE_FALLBACK", f"{undated} observations use the report's date"))


def _members(report: _Entry, bundle: _Bundle,
             diagnostics: list[dict[str, str]]) -> dict[int, _Entry]:
    """Observations reachable from the report through `result` and `hasMember`."""

    found: dict[int, _Entry] = {}
    unresolved = 0
    pending = _objects(report.resource.get("result"))
    while pending:
        entry = bundle.resolve(pending.pop(), "Observation")
        if entry is None:
            unresolved += 1
        elif entry.position not in found:
            found[entry.position] = entry
            pending += _objects(entry.resource.get("hasMember"))
    if unresolved:
        diagnostics.append(_diagnostic(
            "warning", "UNRESOLVED_REFERENCE",
            f"{report} refers to {unresolved} observations that are not in the bundle"))
    return found


def parse_cpds(raw: bytes) -> list[dict[str, Any]]:
    """Parse one CPDS bundle to one envelope per DiagnosticReport in bundle order."""

    source_bundle = _load_json(raw)
    bundle = _Bundle(source_bundle)
    reports = bundle.of_type("DiagnosticReport")
    if not reports:
        raise FhirParseError("the bundle has no DiagnosticReport")
    raw_info = {"sha256": hashlib.sha256(raw).hexdigest(), "byte_length": len(raw),
                "media_type": MEDIA_TYPE}
    message_id = (_text(_object(source_bundle.get("identifier")).get("value"))
                  or _text(source_bundle.get("id")))
    only_report = len(reports) == 1
    used: set[int] = set()
    envelopes: list[dict[str, Any]] = []
    for ordinal, report in enumerate(reports, 1):
        diagnostics: list[dict[str, str]] = []
        status = _text(report.resource.get("status"))
        if status in WITHDRAWN:
            raise FhirParseError(f"{report} is {status}")
        subject = bundle.resolve(report.resource.get("subject"), "Patient")
        if subject is None:
            raise FhirParseError(f"{report} has no subject Patient in the bundle")
        patient = _patient(subject, diagnostics)
        accession, specimens = _accession(report, bundle, only_report, diagnostics)
        used |= {subject.position, *(entry.position for entry in specimens)}
        members = _members(report, bundle, diagnostics)
        if only_report:
            # With one report there is no doubt which report a loose observation is for.
            loose = [entry for entry in bundle.of_type("Observation")
                     if entry.position not in members]
            members |= {entry.position: entry for entry in loose}
            if loose:
                diagnostics.append(_diagnostic(
                    "info", "OBSERVATION_NOT_LINKED",
                    f"{len(loose)} observations are in no result or hasMember and were read as "
                    "part of the only DiagnosticReport"))
        used |= members.keys()
        own: list[_Entry] = []
        for _, entry in sorted(members.items()):
            reference = entry.resource.get("subject")
            if reference is None or bundle.resolve(reference, "Patient") is subject:
                own.append(entry)
            else:
                diagnostics.append(_diagnostic(
                    "warning", "SUBJECT_MISMATCH",
                    f"{entry} is not about the report's patient and was not loaded"))
        report_fields = _report(report, accession, diagnostics)
        values = list(_observations(
            own, bundle, report_fields.get("observation_date"), diagnostics))
        source: dict[str, Any] = {"format": SOURCE_FORMAT, "obr_ordinal": ordinal}
        if message_id:
            source["message_control_id"] = message_id
        profile = _object(report.resource.get("meta")).get("profile")
        if isinstance(profile, list) and profile and _text(profile[0]):
            source["message_profile"] = _text(profile[0])
        envelope: dict[str, Any] = {
            "envelope_version": "1", "source": source, "raw": raw_info, "patient": patient,
            "report": report_fields,
        }
        if values:
            envelope["values"] = values
        envelope["diagnostics"] = diagnostics
        envelopes.append(envelope)

    # Findings about the whole bundle are reported once, on the first report.
    whole = [_diagnostic("warning", "RESOURCE_NOT_USED",
                         f"{entry} belongs to no DiagnosticReport and was not loaded")
             for entry in bundle.entries
             if entry.type in READ_TYPES - {"DiagnosticReport"} and entry.position not in used]
    unsupported = Counter(entry.type for entry in bundle.entries if entry.type not in READ_TYPES)
    whole += [_diagnostic("warning", "UNSUPPORTED_RESOURCE", f"{count} {name} not loaded")
              for name, count in sorted(unsupported.items())]
    envelopes[0]["diagnostics"] = [*whole, *envelopes[0]["diagnostics"]]
    for envelope in envelopes:
        if not envelope["diagnostics"]:
            del envelope["diagnostics"]
    return envelopes
