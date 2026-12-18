"""Append a licensed local vocabulary to an already-loaded Athena vocabulary.

A package directory holds Athena-shaped files for one or more new vocabularies:
VOCABULARY.csv (required), and optionally CONCEPT_CLASS.csv, CONCEPT.csv,
CONCEPT_RELATIONSHIP.csv, SOURCE_TO_CONCEPT_MAP.csv, and LOCAL_SOURCE_ROLE.csv.
LOCAL_SOURCE_ROLE.csv is the one SDC-CDM addition: it tags each source
vocabulary of SOURCE_TO_CONCEPT_MAP.csv with the code it matches in
naaccr.naaccr_value, 'question' (ecp_code) or 'answer' (value_code).

Every check runs before any row is written. New concepts must sit in
LOCAL_CONCEPT_RANGE, below the NAACCR_LOCAL allocation range, and belong to a
package vocabulary. Relationship and map targets must exist and be valid;
"Maps to" and "Maps to value" relationship targets and nonzero map targets must
also be standard. Relationships may start at existing Athena concepts. The
package is recorded in etl.local_vocabulary, so loading the same files again
changes nothing; loading different files for a loaded vocabulary is refused.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sdc_cdm.cdm.tables import TABLE_SPECS, VOCABULARY_SCHEMA, TableSpec, expected_headers
from sdc_cdm.db.backend import DatabaseBackend
from sdc_cdm.db.bulk import suspend_constraints, verify_constraints
from sdc_cdm.db.errors import VocabularyError
from sdc_cdm.db.run_log import RunLog
from sdc_cdm.maps.allocation import LOCAL_RANGE
from sdc_cdm.vocab.extract import _read_header, iter_table_rows

LOCAL_CONCEPT_RANGE = (2_000_000_000, LOCAL_RANGE[0] - 1)
ROLES = ("question", "answer")
STANDARD_RELATIONSHIPS = ("Maps to", "Maps to value")
_MAX_LISTED = 10
_CHUNK = 500

_SPECS = {spec.table_name: spec for spec in TABLE_SPECS}
SOURCE_TO_CONCEPT_MAP_SPEC = TableSpec(
    "SOURCE_TO_CONCEPT_MAP.csv",
    "source_to_concept_map",
    (
        "source_code",
        "source_concept_id",
        "source_vocabulary_id",
        "source_code_description",
        "target_concept_id",
        "target_vocabulary_id",
        "valid_start_date",
        "valid_end_date",
        "invalid_reason",
    ),
    ("text", "integer", "text", "text", "integer", "text", "date", "date", "text"),
)
SOURCE_ROLE_SPEC = TableSpec(
    "LOCAL_SOURCE_ROLE.csv",
    "local_source_role",
    ("source_vocabulary_id", "source_role"),
    ("text", "text"),
)
# Insert order; SOURCE_ROLE_SPEC is metadata, not an omop table.
PACKAGE_SPECS = (
    _SPECS["vocabulary"],
    _SPECS["concept_class"],
    _SPECS["concept"],
    _SPECS["concept_relationship"],
    SOURCE_TO_CONCEPT_MAP_SPEC,
)
REQUIRED_FILES = ("VOCABULARY.csv",)


@dataclass(frozen=True)
class LocalVocabulary:
    vocabulary_id: str
    vocabulary_version: str | None
    source_role: str | None


@dataclass(frozen=True)
class LocalLoadReport:
    row_counts: dict[str, int]
    vocabularies: tuple[LocalVocabulary, ...]
    package_sha256: str
    already_loaded: bool


@dataclass(frozen=True)
class _Package:
    rows: dict[str, list[tuple[Any, ...]]]
    roles: dict[str, str]
    sha256: str


def _read_package(package_dir: Path, delimiter: str) -> _Package:
    if not package_dir.is_dir():
        raise VocabularyError(f"Local vocabulary directory does not exist: {package_dir}")
    errors: list[str] = []
    paths: dict[str, Path] = {}
    for spec in (*PACKAGE_SPECS, SOURCE_ROLE_SPEC):
        path = package_dir / spec.file_name
        if not path.is_file():
            if spec.file_name in REQUIRED_FILES:
                errors.append(f"missing {spec.file_name}")
            continue
        actual = _read_header(path, delimiter)
        expected = expected_headers(spec)
        if actual != expected:
            errors.append(
                f"{spec.file_name} header mismatch\n"
                f"  expected: {delimiter.join(expected)}\n"
                f"  actual:   {delimiter.join(actual)}"
            )
            continue
        paths[spec.table_name] = path
    if errors:
        raise VocabularyError("Local vocabulary preflight failed:\n- " + "\n- ".join(errors))

    digest = hashlib.sha256()
    for spec in (*PACKAGE_SPECS, SOURCE_ROLE_SPEC):
        if spec.table_name in paths:
            digest.update(spec.file_name.encode("utf-8") + b"\x00")
            digest.update(paths[spec.table_name].read_bytes() + b"\x00")
    rows = {
        spec.table_name: (
            list(iter_table_rows(spec, paths[spec.table_name], delimiter))
            if spec.table_name in paths else []
        )
        for spec in PACKAGE_SPECS
    }
    role_rows = (
        list(iter_table_rows(SOURCE_ROLE_SPEC, paths["local_source_role"], delimiter))
        if "local_source_role" in paths else []
    )
    roles: dict[str, str] = {}
    role_errors: list[str] = []
    for vocabulary_id, role in role_rows:
        if vocabulary_id in roles:
            role_errors.append(f"LOCAL_SOURCE_ROLE.csv repeats {vocabulary_id!r}")
        elif role not in ROLES:
            role_errors.append(
                f"LOCAL_SOURCE_ROLE.csv gives {vocabulary_id!r} role {role!r}; "
                f"expected one of {', '.join(ROLES)}"
            )
        else:
            roles[str(vocabulary_id)] = str(role)
    if role_errors:
        raise VocabularyError(
            "Local vocabulary preflight failed:\n- " + "\n- ".join(role_errors)
        )
    return _Package(rows=rows, roles=roles, sha256=digest.hexdigest())


def _chunks(values: Sequence[Any]) -> Iterable[Sequence[Any]]:
    for start in range(0, len(values), _CHUNK):
        yield values[start:start + _CHUNK]


def _table(backend: DatabaseBackend, name: str) -> str:
    return backend.qualified_name(VOCABULARY_SCHEMA, name)


def _existing_concepts(
    backend: DatabaseBackend, concept_ids: Iterable[int]
) -> dict[int, tuple[str, str | None, str | None]]:
    """Return {concept_id: (vocabulary_id, standard_concept, invalid_reason)}."""
    ids = sorted(set(concept_ids))
    found: dict[int, tuple[str, str | None, str | None]] = {}
    for chunk in _chunks(ids):
        markers = ", ".join("?" for _ in chunk)
        for row in backend.fetch_all(
            "SELECT concept_id, vocabulary_id, standard_concept, invalid_reason "
            f"FROM {_table(backend, 'concept')} WHERE concept_id IN ({markers})",
            tuple(chunk),
        ):
            found[int(row[0])] = (str(row[1]), row[2], row[3])
    return found


def _existing_relationships(
    backend: DatabaseBackend, source_ids: Iterable[int]
) -> set[tuple[int, int, str]]:
    ids = sorted(set(source_ids))
    found: set[tuple[int, int, str]] = set()
    for chunk in _chunks(ids):
        markers = ", ".join("?" for _ in chunk)
        for row in backend.fetch_all(
            "SELECT concept_id_1, concept_id_2, relationship_id "
            f"FROM {_table(backend, 'concept_relationship')} "
            f"WHERE concept_id_1 IN ({markers})",
            tuple(chunk),
        ):
            found.add((int(row[0]), int(row[1]), str(row[2])))
    return found


def _ids(backend: DatabaseBackend, table: str, column: str) -> set[str]:
    return {
        str(row[0])
        for row in backend.fetch_all(f"SELECT {column} FROM {_table(backend, table)}")
    }


def _registered(backend: DatabaseBackend) -> dict[str, str]:
    return {
        str(row[0]): str(row[1])
        for row in backend.fetch_all(
            "SELECT vocabulary_id, package_sha256 FROM "
            f"{backend.qualified_name('etl', 'local_vocabulary')}"
        )
    }


def _existing_role_codes(backend: DatabaseBackend) -> set[tuple[str, str]]:
    return {
        (str(row[0]), str(row[1]))
        for row in backend.fetch_all(
            "SELECT r.source_role, s.source_code "
            f"FROM {_table(backend, 'source_to_concept_map')} s "
            f"JOIN {backend.qualified_name('etl', 'local_vocabulary')} r "
            "ON r.vocabulary_id = s.source_vocabulary_id "
            "WHERE r.source_role IS NOT NULL AND s.invalid_reason IS NULL"
        )
    }


class _Errors:
    def __init__(self) -> None:
        self.items: dict[str, list[str]] = {}

    def add(self, kind: str, detail: str) -> None:
        self.items.setdefault(kind, []).append(detail)

    def raise_if_any(self) -> None:
        if not self.items:
            return
        lines = []
        for kind, details in self.items.items():
            shown = ", ".join(details[:_MAX_LISTED])
            more = len(details) - _MAX_LISTED
            lines.append(f"{kind} ({len(details)}): {shown}" + (f", +{more} more" if more > 0 else ""))
        raise VocabularyError(
            "Local vocabulary validation failed; nothing was loaded:\n- " + "\n- ".join(lines)
        )


def _duplicates(values: Iterable[Any]) -> list[Any]:
    return sorted((value for value, count in Counter(values).items() if count > 1), key=str)


def _validate(backend: DatabaseBackend, package: _Package, vocab_ids: set[str]) -> None:
    rows = package.rows
    errors = _Errors()

    existing_vocabularies = _ids(backend, "vocabulary", "vocabulary_id")
    for vocabulary_id in sorted(vocab_ids & existing_vocabularies):
        errors.add("vocabulary already in the database", repr(vocabulary_id))
    for vocabulary_id in _duplicates(row[0] for row in rows["vocabulary"]):
        errors.add("duplicate vocabulary_id", repr(vocabulary_id))
    for vocabulary_id in sorted(set(package.roles) - vocab_ids):
        errors.add("LOCAL_SOURCE_ROLE.csv names a vocabulary not in VOCABULARY.csv",
                   repr(vocabulary_id))

    existing_classes = _ids(backend, "concept_class", "concept_class_id")
    package_classes = {str(row[0]) for row in rows["concept_class"]}
    for class_id in sorted(package_classes & existing_classes):
        errors.add("concept class already in the database", repr(class_id))
    for class_id in _duplicates(row[0] for row in rows["concept_class"]):
        errors.add("duplicate concept_class_id", repr(class_id))
    classes = existing_classes | package_classes
    domains = _ids(backend, "domain", "domain_id")
    relationships = _ids(backend, "relationship", "relationship_id")

    new_concepts = {
        int(row[0]): (str(row[3]), row[5], row[9]) for row in rows["concept"]
    }
    for concept_id in _duplicates(row[0] for row in rows["concept"]):
        errors.add("duplicate concept_id", str(concept_id))
    low, high = LOCAL_CONCEPT_RANGE
    for row in rows["concept"]:
        concept_id = int(row[0])
        if concept_id < low:
            errors.add(f"concept_id below {low}", str(concept_id))
        elif concept_id >= LOCAL_RANGE[0]:
            errors.add(
                f"concept_id inside the NAACCR_LOCAL range {LOCAL_RANGE[0]}..{LOCAL_RANGE[1]}",
                str(concept_id),
            )
        if row[3] not in vocab_ids:
            errors.add("concept in a vocabulary outside this package", f"{concept_id} ({row[3]})")
        if row[2] not in domains:
            errors.add("concept with an unknown domain_id", f"{concept_id} ({row[2]})")
        if row[4] not in classes:
            errors.add("concept with an unknown concept_class_id", f"{concept_id} ({row[4]})")
        if row[5] not in (None, "S", "C"):
            errors.add("concept with an invalid standard_concept", f"{concept_id} ({row[5]!r})")

    referenced = (
        {int(row[4]) for row in rows["vocabulary"]}
        | {int(row[2]) for row in rows["concept_class"]}
        | {int(row[0]) for row in rows["concept_relationship"]}
        | {int(row[1]) for row in rows["concept_relationship"]}
        | {int(row[1]) for row in rows["source_to_concept_map"]}
        | {int(row[4]) for row in rows["source_to_concept_map"]}
    )
    existing = _existing_concepts(backend, set(new_concepts) | referenced)
    for concept_id in sorted(set(new_concepts) & set(existing)):
        errors.add("concept_id already in the database", str(concept_id))
    known = {**existing, **new_concepts}

    for row in rows["vocabulary"]:
        if int(row[4]) not in known:
            errors.add("vocabulary_concept_id not found", f"{row[0]} -> {row[4]}")
    for row in rows["concept_class"]:
        if int(row[2]) not in known:
            errors.add("concept_class_concept_id not found", f"{row[0]} -> {row[2]}")

    relationship_keys = [(int(row[0]), int(row[1]), str(row[2]))
                         for row in rows["concept_relationship"]]
    for key in _duplicates(relationship_keys):
        errors.add("duplicate concept_relationship row", str(key))
    existing_sources = {key[0] for key in relationship_keys if key[0] in existing}
    for key in sorted(set(relationship_keys)
                      & _existing_relationships(backend, existing_sources)):
        errors.add("concept_relationship row already in the database", str(key))
    for source_id, target_id, relationship_id in relationship_keys:
        label = f"{source_id} -[{relationship_id}]-> {target_id}"
        if relationship_id not in relationships:
            errors.add("unknown relationship_id", label)
        if source_id not in known:
            errors.add("relationship source not found", label)
        target = known.get(target_id)
        if target is None:
            errors.add("relationship target not found", label)
        elif target[2] is not None:
            errors.add("relationship target is invalid", label)
        elif relationship_id in STANDARD_RELATIONSHIPS and target[1] != "S":
            errors.add("relationship target is not standard", label)

    claimed: list[tuple[str, str]] = []
    for row in rows["source_to_concept_map"]:
        source_code, source_id, source_vocab = str(row[0]), int(row[1]), str(row[2])
        target_id, target_vocab, invalid_reason = int(row[4]), str(row[5]), row[8]
        label = f"{source_vocab}:{source_code}"
        if source_vocab not in vocab_ids:
            errors.add("map source_vocabulary_id outside this package", label)
        elif source_vocab not in package.roles:
            errors.add("map source_vocabulary_id has no LOCAL_SOURCE_ROLE.csv row", label)
        if not source_code.isascii() or len(source_code) > 50:
            errors.add("map source_code is not ASCII of at most 50 characters", label)
        if source_id not in known:
            errors.add("map source concept not found", f"{label} -> {source_id}")
        target = known.get(target_id)
        if target is None:
            errors.add("map target not found", f"{label} -> {target_id}")
        elif target[0] != target_vocab:
            errors.add("map target_vocabulary_id does not match its concept",
                       f"{label} -> {target_id} ({target_vocab} vs {target[0]})")
        elif target_id != 0 and target[2] is not None:
            errors.add("map target is invalid", f"{label} -> {target_id}")
        elif target_id != 0 and target[1] != "S":
            errors.add("map target is not standard", f"{label} -> {target_id}")
        if invalid_reason is None and source_vocab in package.roles:
            claimed.append((package.roles[source_vocab], source_code))
    for role, code in _duplicates(claimed):
        errors.add("more than one valid map for one code and role", f"{role}:{code}")
    for role, code in sorted(set(claimed) & _existing_role_codes(backend)):
        errors.add("code and role already mapped by a loaded local vocabulary", f"{role}:{code}")

    errors.raise_if_any()


def load_local_vocab(
    backend: DatabaseBackend, package_dir: Path, delimiter: str
) -> LocalLoadReport:
    """Validate a local vocabulary package and append it in one transaction."""

    package = _read_package(package_dir, delimiter)
    vocabularies = tuple(
        LocalVocabulary(str(row[0]), row[3], package.roles.get(str(row[0])))
        for row in package.rows["vocabulary"]
    )
    vocab_ids = {vocabulary.vocabulary_id for vocabulary in vocabularies}
    if not vocab_ids:
        raise VocabularyError("VOCABULARY.csv names no vocabulary")
    for spec in PACKAGE_SPECS:
        if not backend.table_exists(VOCABULARY_SCHEMA, spec.table_name):
            raise VocabularyError(f"Target is missing omop.{spec.table_name}")
    if not backend.table_exists("etl", "local_vocabulary"):
        raise VocabularyError("Target is missing etl.local_vocabulary; run `sdc-cdm build`")

    table_names = tuple(spec.table_name for spec in PACKAGE_SPECS)
    run_log = RunLog(backend)
    run_id = run_log.start("vocab load-local")
    try:
        registered = {
            vocabulary_id: sha for vocabulary_id, sha in _registered(backend).items()
            if vocabulary_id in vocab_ids
        }
        if registered and set(registered) == vocab_ids and set(registered.values()) == {
            package.sha256
        }:
            run_log.finish(run_id)
            return LocalLoadReport({}, vocabularies, package.sha256, already_loaded=True)
        if registered:
            raise VocabularyError(
                "Local vocabulary already loaded from different files: "
                + ", ".join(sorted(registered))
                + ". Load the new package into a fresh vocabulary target."
            )
        if backend.fetch_one(f"SELECT 1 FROM {_table(backend, 'concept')}") is None:
            raise VocabularyError(
                "omop.concept is empty; run `sdc-cdm vocab load` with an Athena "
                "extract before `sdc-cdm vocab load-local`"
            )
        with suspend_constraints(backend, VOCABULARY_SCHEMA, table_names):
            with backend.transaction():
                _validate(backend, package, vocab_ids)
                row_counts = {
                    spec.table_name: backend.bulk_insert(
                        VOCABULARY_SCHEMA, spec.table_name, spec.columns,
                        package.rows[spec.table_name],
                    )
                    for spec in PACKAGE_SPECS
                }
                backend.bulk_insert(
                    "etl", "local_vocabulary",
                    ("vocabulary_id", "vocabulary_version", "source_role",
                     "package_sha256", "run_id"),
                    [
                        (vocabulary.vocabulary_id, vocabulary.vocabulary_version,
                         vocabulary.source_role, package.sha256, run_id)
                        for vocabulary in vocabularies
                    ],
                )
                verify_constraints(backend, VOCABULARY_SCHEMA, table_names)
        run_log.finish(run_id)
        return LocalLoadReport(row_counts, vocabularies, package.sha256, already_loaded=False)
    except Exception as exc:
        run_log.finish(run_id, error=str(exc))
        raise
