"""What the source format of an envelope means for its report row."""

from __future__ import annotations

from typing import Any

NAACCR_XML = "naaccr-xml"
FHIR_CPDS = "fhir-cpds"
# An abstract has no LOINC. This marks its report type in sdc_report.report_loinc and
# report_version.report_loinc; the envelope's own report_loinc stays absent.
ABSTRACT_REPORT_TYPE = "naaccr-abstract"


def report_label(source_format: str) -> str:
    """What one envelope of this format came from, for diagnostics."""

    return {NAACCR_XML: "Tumor", FHIR_CPDS: "DiagnosticReport"}.get(source_format, "OBR")


def report_identity(envelope: dict[str, Any]) -> tuple[str | None, str | None]:
    """Return the accession and report type the loader stores for an envelope.

    An abstract has no accession either. Its tumor identity stands in, so a changed
    resend of the same tumor becomes a new version instead of a second report.
    """

    report = envelope["report"]
    if envelope["source"]["format"] == NAACCR_XML:
        return envelope["episode"]["episode_source_value"], ABSTRACT_REPORT_TYPE
    return report.get("accession"), report.get("report_loinc")
