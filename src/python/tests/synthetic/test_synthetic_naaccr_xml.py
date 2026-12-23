"""IMP-NXML-SYN: opt-in runs of whole NAACCR XML files, from intake to the bridge.

The expected rows are read from the XML and the dictionary CSV here, without the parser.
The file may be a real one (`SDC_CDM_NAACCR_XML`), so failures name tumors by position and
items by number and never show a value, and the database is deleted afterwards. Compare with
`_require_equal`, not `assert`: conftest.py withholds the details of any other failure.
"""

from __future__ import annotations

import contextlib
import csv
import io
import json
import os
import tempfile
import time
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree

import pytest

from sdc_cdm.bridge import run_validate
from sdc_cdm.cli.main import main
from sdc_cdm.db.manifest import load_manifest
from sdc_cdm.db.sqlite_backend import SQLiteBackend

pytestmark = pytest.mark.synthetic

ROOT = Path(__file__).resolve().parents[4]
SAMPLES = ROOT / "sample_data/naaccr_xml/synthetic"
DICTIONARY = Path(os.environ.get("SDC_CDM_DICTIONARY_DIR") or ROOT / "out-egs")
OWN_FILE = os.environ.get("SDC_CDM_NAACCR_XML")
FILES = [Path(OWN_FILE)] if OWN_FILE else [
    SAMPLES / f"naaccr-xml-sample-v250-{kind}-1000.xml" for kind in ("abstract", "incidence")]
NS = "{http://naaccr.org/naaccrxml}"
PATIENT_ID = "patientIdNumber"
TUMOR_IDS = ("tumorRecordNumber", "sequenceNumberCentral", "sequenceNumberHospital")
TABLES = ("naaccr.naaccr_value", "sdc.sdc_report", "intake.patient", "intake.envelope_load",
          "naaccr.report_version")

Items = list[tuple[str, str]]  # XML ID and text


@dataclass
class Source:
    """What the file holds, read without the parser under test."""

    patients: set[str] = field(default_factory=set)
    # One per Tumor: its identity, its own items, and those of its patient and file.
    tumors: list[tuple[tuple[str, str], Items]] = field(default_factory=list)
    all_items: Counter[str] = field(default_factory=Counter)
    patients_without_tumor: int = 0


@dataclass
class Run:
    source: Source
    dictionary: dict[str, dict[str, str]]
    backend: SQLiteBackend
    cli: Callable[..., None]
    counts: list[dict[str, int]]  # after the first load and after the second

    def is_live(self, xml_id: str) -> bool:
        row = self.dictionary.get(xml_id)
        return row is not None and not row["version_retired"] and not row["year_retired"]

    def is_confidential(self, xml_id: str) -> bool:
        return self.dictionary[xml_id]["section"].lower().endswith("-confidential")

    def number(self, xml_id: str) -> int:
        return int(self.dictionary[xml_id]["item_num"])


def _items(element: ElementTree.Element) -> Items:
    return [(item.get("naaccrId", ""), item.text or "") for item in element.findall(f"{NS}Item")]


def _read_source(path: Path) -> Source:
    source = Source()
    root = ElementTree.parse(path).getroot()
    file_items = _items(root)
    source.all_items.update(xml_id for xml_id, _ in file_items)
    for patient in root.findall(f"{NS}Patient"):
        patient_items = _items(patient)
        source.all_items.update(xml_id for xml_id, _ in patient_items)
        tumors = patient.findall(f"{NS}Tumor")
        if not tumors:
            source.patients_without_tumor += 1
            continue
        patient_id = dict(patient_items)[PATIENT_ID].strip()
        source.patients.add(patient_id)
        for tumor in tumors:
            tumor_items = _items(tumor)
            source.all_items.update(xml_id for xml_id, _ in tumor_items)
            values = dict(tumor_items)
            identity = next(f"{name}:{values[name].strip()}" for name in TUMOR_IDS
                            if values.get(name, "").strip())
            source.tumors.append(
                ((patient_id, identity), [*file_items, *patient_items, *tumor_items]))
    return source


def _dictionary() -> dict[str, dict[str, str]]:
    with (DICTIONARY / "naaccr_item_dictionary.csv").open(encoding="utf-8", newline="") as handle:
        return {row["xml_id"]: row for row in csv.DictReader(handle) if row["xml_id"]}


def _require_inputs(path: Path) -> None:
    if OWN_FILE and not path.is_file():
        pytest.fail(f"SDC_CDM_NAACCR_XML names {path}, which is not a file", pytrace=False)
    if not path.is_file():
        pytest.skip(f"{path.name} is missing; run sample_data/fetch-naaccr-xml-samples.sh")
    if not all((DICTIONARY / name).is_file()
               for name in ("naaccr_item_dictionary.csv", "ssdi_version.csv")):
        pytest.skip(
            f"no NAACCR dictionary in {DICTIONARY}; run `sdc-cdm dict fetch --dialect sqlite "
            "--version 25 --staging-version 3.2` and `sdc-cdm ssdi fetch --dialect sqlite "
            "--naaccr-version 25 --staging-version 3.2`, or set SDC_CDM_DICTIONARY_DIR")


def _require_equal(what: str, actual: object, expected: object) -> None:
    """Fail with both sides shown, so pass only counts and the names of tables or checks."""

    if actual != expected:
        pytest.fail(f"{what}: {actual}, expected {expected}", pytrace=False)


def _counts(backend: SQLiteBackend) -> dict[str, int]:
    return {table: backend.fetch_one(f"SELECT COUNT(*) FROM {table}")[0] for table in TABLES}


@pytest.fixture(scope="module", params=FILES, ids=lambda path: path.stem)
def run(request: pytest.FixtureRequest, summary: list[str]) -> Iterator[Run]:
    path: Path = request.param
    _require_inputs(path)
    with tempfile.TemporaryDirectory(prefix="sdc-cdm-synthetic-") as directory:
        database = Path(directory) / "synthetic.db"
        steps: list[tuple[float, str]] = []

        def cli(*command: str, options: tuple[str, ...] = ()) -> None:
            output = io.StringIO()
            started = time.perf_counter()
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
                code = main([*command, "--dialect", "sqlite", "--db", str(database), *options])
            steps.append((time.perf_counter() - started, " ".join(command)))
            if code:
                # An error can quote the file: the bridge names dates that are out of order.
                shown = ("output withheld because SDC_CDM_NAACCR_XML is set" if OWN_FILE
                         else output.getvalue())
                pytest.fail(f"{' '.join(command)} exited {code}:\n{shown}", pytrace=False)

        ingest = ("--algorithm", "eod_public", "--registry-id", "SYNTHETIC", str(path))
        cli("build")
        cli("vocab", "load", options=("--vocab-dir", str(ROOT / "sample_data/demo-vocab")))
        cli("dict", "load", options=("--csv-dir", str(DICTIONARY)))
        cli("constants", "resolve")
        cli("maps", "build")
        backend = SQLiteBackend(database)
        try:
            counts = []
            for message_id in ("1", "2"):
                cli("intake", "ingest", options=ingest)
                cli("intake", "load", options=("--algorithm", "eod_public", message_id))
                counts.append(_counts(backend))
            source = _read_source(path)
            summary.append(
                f"{path.name}: {len(source.patients)} patients, {len(source.tumors)} tumors, "
                f"{source.all_items.total()} items, {counts[0]['naaccr.naaccr_value']} value rows")
            for code, severity, count in backend.fetch_all(
                "SELECT code, severity, COUNT(*) FROM intake.inbound_message_diagnostic "
                "WHERE inbound_message_id = 1 GROUP BY code, severity ORDER BY code"
            ):
                summary.append(f"  {severity} {code}: {count}")
            yield Run(source, _dictionary(), backend, cli, counts)
        finally:
            backend.close()
        seconds, step = max(steps)
        summary.append(f"  slowest step: {step}, {seconds:.1f} s")


def _loaded(run: Run) -> list[tuple[dict, Counter]]:
    """Each envelope's JSON and its value rows, in file order."""

    rows: dict[int, Counter] = {}
    for envelope_id, item_num, code, text in run.backend.fetch_all(
        "SELECT inbound_envelope_id, item_num, value_code, value_text FROM naaccr.naaccr_value"
    ):
        value = code if code is not None else text
        rows.setdefault(envelope_id, Counter())[item_num, value] += 1
    return [
        (json.loads(envelope), rows.get(envelope_id, Counter()))
        for envelope_id, envelope in run.backend.fetch_all(
            "SELECT inbound_envelope_id, envelope_json FROM intake.inbound_envelope "
            "WHERE inbound_message_id = 1 ORDER BY ordinal")
    ]


def test_every_patient_and_tumor_loads(run: Run) -> None:
    """IMP-NXML-SYN-01"""
    _require_equal("patients", run.counts[0]["intake.patient"], len(run.source.patients))
    _require_equal("loaded envelopes", run.counts[0]["intake.envelope_load"],
                   len(run.source.tumors))
    episodes = run.backend.fetch_one(
        "SELECT COUNT(*) FROM (SELECT DISTINCT person_id, episode_key FROM naaccr.naaccr_value)")
    _require_equal("episodes", episodes[0], len({identity for identity, _ in run.source.tumors}))
    without_tumor = run.backend.fetch_one(
        "SELECT COUNT(*) FROM intake.inbound_message_diagnostic "
        "WHERE inbound_message_id = 1 AND code = 'PATIENT_WITHOUT_TUMOR'")
    _require_equal("patients without a tumor", without_tumor[0], run.source.patients_without_tumor)


def test_every_item_is_a_matching_row_or_a_diagnostic(run: Run) -> None:
    """IMP-NXML-SYN-02"""
    loaded = _loaded(run)
    _require_equal("envelopes", len(loaded), len(run.source.tumors))
    wrong: list[str] = []
    for position, ((_, items), (envelope, actual)) in enumerate(
            zip(run.source.tumors, loaded, strict=True), 1):
        live = [(xml_id, text) for xml_id, text in items if run.is_live(xml_id)]
        # A present but blank item is a row with no value.
        expected = Counter((run.number(xml_id), text if text.strip() else None)
                           for xml_id, text in live if not run.is_confidential(xml_id))
        different = {number for number, _ in (expected - actual) + (actual - expected)}
        if different:
            wrong.append(f"tumor {position}: rows differ for items {sorted(different)}")
        withheld = sorted(run.number(xml_id) for xml_id, _ in live if run.is_confidential(xml_id))
        details = [item["detail"] for item in envelope.get("diagnostics", ())
                   if item["code"] == "CONFIDENTIAL_ITEMS_WITHHELD"]
        if details != (["not loaded: items " + ", ".join(map(str, withheld))] if withheld else []):
            wrong.append(f"tumor {position}: the withheld items are not the ones reported")
    not_loaded = sum(count for xml_id, count in run.source.all_items.items()
                     if not run.is_live(xml_id))
    reported = run.backend.fetch_one(
        "SELECT COUNT(*) FROM intake.inbound_message_diagnostic "
        "WHERE inbound_message_id = 1 AND code IN ('UNKNOWN_ITEM', 'RETIRED_ITEM')")
    if reported[0] != not_loaded:
        wrong.append(f"{not_loaded} unknown or retired items, {reported[0]} reported")
    if wrong:
        pytest.fail(f"{len(wrong)} problems:\n" + "\n".join(wrong[:20]), pytrace=False)


def test_loading_the_same_file_twice_adds_no_rows(run: Run) -> None:
    """IMP-NXML-SYN-03"""
    _require_equal("rows after the second load", run.counts[1], run.counts[0])


def test_bridge_runs_and_reruns(run: Run, summary: list[str]) -> None:
    """IMP-NXML-SYN-04: unmapped inputs are printed, because they depend on the vocabulary."""
    run.cli("bridge")
    tables = ("omop.person", "omop.note", "omop.measurement", "omop.observation",
              "omop.condition_occurrence", "omop.episode", "omop.episode_event")

    def snapshot() -> dict[str, list[tuple]]:
        return {table: sorted(map(repr, run.backend.fetch_all(f"SELECT * FROM {table}")))
                for table in tables}

    first = snapshot()
    run.cli("bridge")
    second = snapshot()
    _require_equal("tables changed by the second bridge run",
                   [table for table in tables if first[table] != second[table]], [])
    _require_equal("persons", len(first["omop.person"]), len(run.source.patients))
    clinical = len(first["omop.measurement"]) + len(first["omop.observation"])
    selected = run.backend.fetch_one(
        "SELECT COUNT(*) FROM naaccr.naaccr_value v JOIN naaccr.report_version r "
        "ON r.sdc_report_id = v.sdc_report_id WHERE r.is_selected = 1")
    _require_equal("measurements and observations", clinical, selected[0])
    checks = run_validate(run.backend, load_manifest()).checks
    summary.append("  bridged with the demo vocabulary: " + ", ".join(
        f"{check.name} {check.actual}" for check in checks if check.category == "coverage"))
    _require_equal("failed validate checks",
                   [check.name for check in checks
                    if check.status == "FAIL" and check.category != "coverage"], [])
