"""CLI commands for durable intake and envelope loading."""

from __future__ import annotations

import argparse
import codecs
from functools import partial
from pathlib import Path

from sdc_cdm import fhir, hl7v2, naaccr_xml
from sdc_cdm.cli.target import open_backend
from sdc_cdm.db.backend import DatabaseBackend
from sdc_cdm.db.errors import UsageError
from sdc_cdm.hl7v2.parser import PARSER_NAME, PARSER_VERSION
from sdc_cdm.intake import IntakeResult, ingest_message, load_message

HL7V2 = "hl7v2"
NAACCR_XML = naaccr_xml.SOURCE_FORMAT
FHIR_CPDS = fhir.SOURCE_FORMAT


def detect_format(raw: bytes) -> str:
    """After any byte-order mark, XML starts with `<` and JSON with `{`; the rest is HL7."""

    if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return NAACCR_XML
    first = raw.removeprefix(codecs.BOM_UTF8).lstrip()[:1]
    return {b"<": NAACCR_XML, b"{": FHIR_CPDS}.get(first, HL7V2)


def configure_ingest(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("files", nargs="+", type=Path,
                        help="HL7 ER7, NAACCR XML, or FHIR CPDS files to retain and parse")
    parser.add_argument("--format", choices=("auto", HL7V2, NAACCR_XML, FHIR_CPDS), default="auto",
                        help="source format (default: detect from each file's content)")
    parser.add_argument("--algorithm",
                        help="current NAACCR dictionary algorithm; required for NAACCR XML")
    parser.add_argument("--registry-id",
                        help="patient ID authority for NAACCR XML files without item 40")
    parser.add_argument("--received-by", help="optional intake operator or system identifier")


def _ingest(backend: DatabaseBackend, args: argparse.Namespace, raw: bytes, source_format: str,
            dictionary: naaccr_xml.ItemDictionary | None) -> IntakeResult:
    if source_format == HL7V2:
        return ingest_message(
            backend, raw, hl7v2.parse_hl7, parser_name=PARSER_NAME,
            parser_version=PARSER_VERSION, received_by=args.received_by,
        )
    if source_format == FHIR_CPDS:
        return ingest_message(
            backend, raw, fhir.parse_cpds, parser_name=fhir.PARSER_NAME,
            parser_version=fhir.PARSER_VERSION, source_format=FHIR_CPDS,
            media_type=fhir.MEDIA_TYPE, received_by=args.received_by,
        )
    return ingest_message(
        backend, raw,
        partial(naaccr_xml.parse_naaccr_xml, dictionary=dictionary, registry_id=args.registry_id),
        parser_name=naaccr_xml.PARSER_NAME, parser_version=naaccr_xml.PARSER_VERSION,
        source_format=NAACCR_XML, media_type=naaccr_xml.MEDIA_TYPE, received_by=args.received_by,
    )


def run_ingest(args: argparse.Namespace) -> int:
    formats = [detect_format(path.read_bytes()) if args.format == "auto" else args.format
               for path in args.files]
    if NAACCR_XML in formats and not args.algorithm:
        raise UsageError("--algorithm is required to ingest NAACCR XML")
    with open_backend(args, read_only=False) as backend:
        dictionary = (naaccr_xml.read_item_dictionary(backend, args.algorithm)
                      if NAACCR_XML in formats else None)
        for path, source_format in zip(args.files, formats):
            result = _ingest(backend, args, path.read_bytes(), source_format, dictionary)
            print(f"{path}: intake {result.inbound_message_id}, {result.parse_status}, "
                  f"{result.envelope_count} envelopes, duplicate={result.is_content_duplicate}")
    return 0


def configure_load(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("message_ids", nargs="+", type=int, help="intake message IDs to load")
    parser.add_argument("--algorithm", required=True, help="current NAACCR dictionary algorithm")


def run_load(args: argparse.Namespace) -> int:
    with open_backend(args, read_only=False) as backend:
        for message_id in args.message_ids:
            result = load_message(backend, message_id, algorithm=args.algorithm)
            print(f"intake {message_id}: {result.report_count} reports, "
                  f"{result.value_count} values, {result.skipped_duplicate_messages} duplicate skipped")
    return 0
