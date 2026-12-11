"""Advisory use of the pinned LRI validator on source ER7 fields."""

from __future__ import annotations

from calendar import isleap, monthrange
from collections import Counter, defaultdict
from datetime import datetime, timedelta

from lri_validator import Finding, validate_message
from lri_validator.validator import CONSTANTS, DT_RE, ECP_RE, Evaluator, Segment

VOL_V_PROFILES = {"VOL_V_40_ORU_R01^NAACCR_CP", "VOL_V_51_ORU_R01^NAACCR_CP"}
PROFILE_OIDS = CONSTANTS["profile_oids"]
METADATA_ORDER = tuple(CONSTANTS["metadata_loincs"])
METADATA_LOINCS = frozenset(METADATA_ORDER)
OBSERVATION_STATUSES = frozenset("ABCDFINPWX")
REPORT_STATUSES = frozenset("ACFIMPX")
INVALID_DATE = "The field contains an invalid date/time."


def _component(value: str, number: int) -> str:
    parts = value.split("^")
    return parts[number - 1] if number <= len(parts) else ""


def _declared_profiles(profile: str) -> tuple[bool, bool]:
    """Return whether MSH-21 declares NAACCR LRI and whether it uses LRI conventions."""
    names = {_component(value, 1).upper() for value in profile.split("~")}
    oids = {_component(value, 3) for value in profile.split("~")}
    naaccr = "LRI_NAACCR_COMPONENT" in names or PROFILE_OIDS["naaccr"] in oids
    lri = bool(oids.intersection(PROFILE_OIDS.values())) or any(
        name.startswith("LRI_") or name == "LAB_FRU_COMPONENT" for name in names
    )
    return naaccr, lri


def _date_interval(value: str) -> tuple[datetime, datetime] | None:
    """Represent a partial-precision HL7 date as a half-open interval."""
    if not value or not DT_RE.fullmatch(value):
        return None
    offset = value[-5:] if value[-5:-4] in {"+", "-"} else ""
    core = value.removesuffix(offset)
    digits, _, fraction = core.partition(".")
    if offset and (len(digits) < 10 or int(offset[1:3]) > 14 or int(offset[3:]) > 59
                   or (offset[1:3] == "14" and offset[3:] != "00")):
        return None
    padded = digits + "0101000000"[len(digits) - 4:]
    try:
        start = datetime.fromisoformat(
            f"{padded[:8]}T{padded[8:]}" + (f".{fraction}" if fraction else "") + offset
        )
    except ValueError:
        return None
    resolution = {
        4: timedelta(days=365 + isleap(start.year)),
        6: timedelta(days=monthrange(start.year, start.month)[1]),
        8: timedelta(days=1), 10: timedelta(hours=1), 12: timedelta(minutes=1),
        14: timedelta(microseconds=10 ** (6 - len(fraction))),
    }
    try:
        return start, start + resolution[len(digits)]
    except OverflowError:
        return None


def _precedes(first: str, second: str) -> bool:
    left, right = _date_interval(first), _date_interval(second)
    return bool(left and right and (left[0].tzinfo is None) == (right[0].tzinfo is None)
                and left[1] <= right[0])


def _dates(
    evaluator: Evaluator, obr: Segment, observations: list[Segment], specimens: list[Segment],
    *, modern: bool,
) -> None:
    for code, field, detail in (
        ("LRI-33", 8, "OBR-8 precedes OBR-7."),
        ("DATE-001", 22, "The report status date precedes OBR-7."),
    ):
        if _precedes(obr.field(field), obr.field(7)):
            evaluator.add(code, f"OBR-{field}", obr.line, detail)
    for specimen in specimens:
        start = _component(specimen.field(17), 1)
        finish = _component(specimen.field(17), 2) or start
        if _precedes(finish, start):
            evaluator.add("DATE-001", "SPM-17.2", specimen.line, "Specimen collection ends before it starts.")
        if _precedes(specimen.field(18), start):
            evaluator.add("DATE-001", "SPM-18", specimen.line, "Specimen receipt precedes collection.")
        if not modern:
            continue
        # These replace the upstream comparisons, which ignore UTC offsets.
        if _precedes(start, obr.field(7)) or _precedes(obr.field(7), start):
            evaluator.add("DATE-001", "SPM-17.1/OBR-7", specimen.line, "SPM-17.1 does not equal OBR-7.")
        for item in observations:
            if _precedes(item.field(14), start) or _precedes(finish, item.field(14)):
                evaluator.add("DATE-001", "OBX-14", item.line, "Observation date is outside SPM-17.")


def _legacy_order(evaluator: Evaluator, orc: Segment, obr: Segment) -> None:
    for rule, number in (("LRI-23", 2), ("LRI-24", 3)):
        left, right = orc.field(number).split("^"), obr.field(number).split("^")
        if left[0] and right[0] and any(a and b and a != b for a, b in zip(left, right)):
            evaluator.add(rule, f"ORC-{number}/OBR-{number}", obr.line, "The paired order identifiers disagree.")


def _legacy_observations(evaluator: Evaluator, obr: Segment, observations: list[Segment]) -> None:
    if obr.field(25) in REPORT_STATUSES and all(item.field(11) in OBSERVATION_STATUSES for item in observations):
        evaluator.status(obr, observations)
    keys = [(_component(item.field(3), 1), _component(item.field(3), 3)) for item in observations]
    counts = Counter(keys)
    for item, key in zip(observations, keys):
        if key[0] and key[0] not in METADATA_LOINCS and counts[key] > 1 and not item.field(4):
            evaluator.add("OBX4-001", "OBX-4", item.line, "Repeated OBX-3 identifiers require an Observation Sub-ID.")


def _ecp(
    evaluator: Evaluator, observations: list[Segment], *, modern: bool, checked_upstream: bool,
) -> None:
    """Find CAP metadata by LOINC and check the original answer and link fields."""
    metadata = {_component(item.field(3), 1): item for item in observations
                if _component(item.field(3), 1) in METADATA_LOINCS}
    declaration = metadata.get("60573-3")
    if declaration is None or declaration.field(5) != "CAP eCP":
        return
    template = metadata.get("60572-5")
    template_id = template.field(5) if template else ""
    content = [item for item in observations if _component(item.field(3), 1) not in METADATA_LOINCS]
    if not modern and not ECP_RE.fullmatch(_component(template_id, 1)):
        if not any(ECP_RE.fullmatch(_component(item.field(3), 1))
                   and _component(item.field(3), 3) in {"CAPECP", "CAPECP.RPT"} for item in content):
            return
    if not checked_upstream:
        if template is not None and (
            not ECP_RE.fullmatch(_component(template_id, 1)) or _component(template_id, 3) != "CAPECP"
        ):
            evaluator.add("ECP-001", "OBX-5", template.line, "The eCP template identifier is not a CAPECP Ckey.")
        start = len(evaluator.findings)
        evaluator.ecp(content)
        if not modern:
            # Vol V senders can group a coded answer and its supplemental OBX
            # using the item's numeric answer prefix as the shared sub-ID.
            short_links = {
                (_component(item.field(3), 1), item.field(4))
                for item in content if item.field(2) in {"CE", "CWE"}
                and item.field(4).isdigit() and ECP_RE.fullmatch(_component(item.field(5), 1))
                and _component(item.field(5), 1).partition(".")[0] == item.field(4)
            }
            legacy_lines = {item.line for item in content
                            if (_component(item.field(3), 1), item.field(4)) in short_links}
            evaluator.findings[start:] = [
                finding for finding in evaluator.findings[start:]
                if finding.rule_id != "ECP-003" or finding.line_number not in legacy_lines
            ]

    prior_answers: set[str] = set()
    for item in content:
        if item.field(2) == "CWE":
            answer = _component(item.field(5), 1)
            # Upstream adds the current OBX-5 to its set before checking OBX-4.
            if item.field(4) == answer and ECP_RE.fullmatch(answer) and answer not in prior_answers:
                evaluator.add("ECP-003", "OBX-4", item.line, "A bare LIR link references the current answer.")
            prior_answers.add(answer)


def advisory_diagnostics(raw: bytes, segments: list[Segment]) -> dict[int, list[dict[str, str]]]:
    """Return advisory diagnostics keyed by the envelope's one-based OBR ordinal."""
    try:
        return _evaluate(raw, segments)
    except Exception as exc:
        # Keep intake available and avoid persisting exception text from source data.
        return {1: [{
            "severity": "warning", "code": "HL7_VALIDATION_UNAVAILABLE",
            "detail": f"Advisory HL7 validation could not finish ({type(exc).__name__}).",
        }]}


def _report_groups(segments: list[Segment]) -> tuple[list[list[Segment]], dict[int, Segment]]:
    """Group segments by report and pair each ORC that has exactly one OBR."""
    report_segments: list[list[Segment]] = []
    paired_orders: dict[int, Segment] = {}
    order: Segment | None = None
    previous_count = 0

    for segment in segments:
        if segment.name in {"ORC", "PID"}:
            if order is not None and len(report_segments) - previous_count == 1:
                paired_orders[len(report_segments)] = order
            order = segment if segment.name == "ORC" else None
            previous_count = len(report_segments)
        elif segment.name == "OBR":
            report_segments.append([segment])
        elif len(report_segments) > previous_count and segment.name in {"OBX", "SPM", "NTE", "TQ1", "TQ2", "PRT"}:
            report_segments[-1].append(segment)
    if order is not None and len(report_segments) - previous_count == 1:
        paired_orders[len(report_segments)] = order
    return report_segments, paired_orders


def _evaluate(raw: bytes, segments: list[Segment]) -> dict[int, list[dict[str, str]]]:
    # Upstream expands range(1, suffix) for each repeated question. A contiguous
    # run cannot be longer than the message, so larger suffixes are refused here.
    for segment in segments:
        match = ECP_RE.fullmatch(_component(segment.field(3), 1)) if segment.name == "OBX" else None
        if match and match.group(2) and (len(match.group(2)) > 9 or int(match.group(2)) > len(segments)):
            raise ValueError("repeat suffix exceeds the segment count")
    profile = segments[0].field(21)
    modern, lri_style = _declared_profiles(profile)
    evaluator = Evaluator(segments)
    diagnostics: dict[int, list[dict[str, str]]] = defaultdict(list)
    report_segments, paired_orders = _report_groups(segments)
    locations = {orc.line: ordinal for ordinal, orc in paired_orders.items()}
    paired_obr_lines = {report_segments[ordinal - 1][0].line for ordinal in paired_orders}

    # The upstream API numbers nonempty segments. Map its findings back to
    # source lines, which the subset checks already use.
    findings: list[tuple[Finding, int | None]] = []
    if modern:
        report = validate_message(raw.decode("utf-8-sig"))
        for finding in report.findings:
            line = segments[finding.line_number - 1].line if finding.line_number else None
            if finding.rule_id in {"LRI-23", "LRI-24", "LRI-25"} and line not in paired_obr_lines:
                continue
            # Upstream compares dates without their UTC offsets; _dates repeats those checks.
            if finding.rule_id == "LRI-33" or (finding.rule_id == "DATE-001" and finding.message != INVALID_DATE):
                continue
            findings.append((finding, line))
    elif lri_style:
        evaluator.profile()
    elif any(value and value not in VOL_V_PROFILES for value in profile.split("~")):
        diagnostics[1].append({
            "severity": "warning", "code": "UNRECOGNIZED_MESSAGE_PROFILE",
            "detail": f"MSH-21 line {segments[0].line}: Unrecognized message profile declaration.",
        })

    rechecked: set[int] = set()
    for ordinal, (obr, *group) in enumerate(report_segments, 1):
        locations.update((item.line, ordinal) for item in (obr, *group))
        observations = [item for item in group if item.name == "OBX"]
        if not modern:
            if ordinal in paired_orders:
                _legacy_order(evaluator, paired_orders[ordinal], obr)
            _legacy_observations(evaluator, obr, observations)
        if not modern or ordinal in paired_orders:
            _dates(evaluator, obr, observations, [item for item in group if item.name == "SPM"], modern=modern)
        # Upstream assumes the first three OBXs contain the metadata. Find them
        # by LOINC when the report does not follow that ordering or has no ORC pair.
        metadata_prefix = tuple(_component(item.field(3), 1) for item in observations[:3])
        checked_upstream = modern and ordinal in paired_orders and metadata_prefix == METADATA_ORDER
        _ecp(evaluator, observations, modern=modern, checked_upstream=checked_upstream)
        if not checked_upstream:
            rechecked.update(item.line for item in observations)

    # Upstream's positional eCP findings are replaced by the LOINC-based recheck.
    findings = [(finding, line) for finding, line in findings
                if not (finding.rule_id.startswith("ECP-") and line in rechecked)]
    findings.extend((finding, finding.line_number) for finding in evaluator.findings)
    for finding, line in dict.fromkeys(findings):
        location = finding.location + (f" line {line}" if line is not None else "")
        detail = f"{location} (LRI {finding.severity}): {finding.message}"
        diagnostic = {"severity": "info" if finding.severity == "information" else "warning",
                      "code": finding.rule_id, "detail": detail}
        diagnostics[locations.get(line, 1)].append(diagnostic)
    return diagnostics
