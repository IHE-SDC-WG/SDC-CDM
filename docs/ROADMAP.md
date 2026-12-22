# Roadmap

The intake-envelope rebuild ([`REBUILD_PLAN.md`](REBUILD_PLAN.md)) deliberately left the work below
out of scope. Each entry says what the code does today and what the item would add. Nothing here
is scheduled; an entry with an issue number has a place to discuss it.

The current design is in [`database/SCHEMA_ARCHITECTURE.md`](../database/SCHEMA_ARCHITECTURE.md),
and the checks that wait on these items are marked `(roadmap-blocked)` in
[`TEST_PLAN.md`](../TEST_PLAN.md).

## Clinical content

### ICD-O-3 combination concepts for `condition_occurrence`

**Today:** each selected report group with a non-blank primary-site value (item 400) gets one
thin condition from that value alone. `condition_concept_id` is the value map's
Condition-domain target or `0`. A group without one, such as a narrative-only report, gets no
condition. No histology or behavior is read.

**Adds:** deriving the ICD-O-3 site + histology + behavior combination concept, and the standard
condition it maps to, from the group's captured values.

### UCUM `unit_concept_id`

**Today:** the bridge copies the source unit text to `unit_source_value` and leaves
`unit_concept_id` NULL. No unit mapping table exists.

**Adds:** resolving source units to UCUM concepts, with a reviewed map for the units that do not
match a UCUM code exactly.

### `PV1` → `visit_occurrence`

**Today:** the HL7 v2 parser does not read `PV1`. Every visit column the bridge writes is NULL and
`visit_occurrence` is empty.

**Adds:** an envelope field for the encounter, a `visit_occurrence` row per encounter, and the
visit link on notes, measurements, observations, and conditions.

### `SPM` → `specimen`

**Today:** the HL7 v2 parser does not read `SPM`, and the bridge writes no `omop.specimen` rows.
The `sdc.sdc_specimen` and `sdc.observation_specimens` tables belong to the SDC XML path and have
no writer today.

**Adds:** specimen identity in the envelope and `omop.specimen` rows linked to the report's
clinical rows.

### Full SEER staging-schema resolution

**Today:** `intake load` stamps a captured value's `schema_id_number` only when the report carries
every schema-selection input and exactly one rule matches; otherwise it stays NULL and a
`STAGING_SCHEMA_UNRESOLVED` diagnostic is recorded.

**Adds:** running the SEER staging algorithm so every case resolves to its site-specific schema.
This is also what would let the schema-scoped value meanings behind #100 be told apart.

## Source formats

Each format below would be a Python parser that emits the canonical envelope
([`contracts/envelope.schema.json`](../contracts/envelope.schema.json)). Loading, the bridge,
validation, and export do not change. SDC XML is the one current format outside the envelope;
the C# importer writes the `sdc` tables directly.

### FHIR intake and export

**Today:** `intake ingest` accepts CPDS bundles, one envelope per DiagnosticReport (#7).
`IMP-FHIR-01..06` pass. There is no mCODE or IPS intake and no FHIR export: `IMP-FHIR-07..12`,
`NAACCR-02`, and `EXP-01..04` are roadmap-blocked.

**Adds:** mCODE bundles and a FHIR export beside the CSV bundle. IPS needs a new
envelope and bridge design. See #6.

### NAACCR XML

**Today:** `intake ingest` accepts NAACCR XML, one envelope per tumor (#151). `IMP-NXML-01..02` pass.

**Adds:** an opt-in suite over published synthetic files at realistic volume (#152), and superseding
many changed abstracts in one step. Registries resend abstracts routinely, and today each changed one
needs its own `reports supersede`.

### CCDA

**Today:** no importer and no fixture. `IMP-CCDA-01` and `NAACCR-04` are roadmap-blocked.

**Adds:** a CCDA parser and a fixture under `sample_data/ccda/`. See #5.

## Platform

### PostgreSQL support end to end

**Today:** the dialect is removed. SQLite and SQL Server are the only executable dialects. The
pristine OHDSI PostgreSQL CDM `v5.4.2` files are kept as reference copies under
`database/schemas/omop/upstream/postgresql/`, outside the manifest's DDL inventory, so no driver
applies them (see [`VENDORED.md`](../database/schemas/omop/VENDORED.md)).

**Adds:** DDL for all five schemas, a backend, bulk load, the bridge and validation scripts, and
export, plus a CI job. The starting point is the SQLite DDL and the vendored CDM, not the deleted
files.

### C# SDC importer on the SDC Object Model

**Today:** `ImportXmlForm` is a hand-rolled XML walk that supports sections, questions, selected
list items, and string, integer, and decimal responses. Other SDC item and response types are
outside its subset.

**Adds:** refactoring the importer onto the SDC Object Model (`SDC.Schema`), so that what it
persists is checked against what the model says a form contains. `SDCOM-01..12` are the
acceptance checks for that refactor.

### SDC template-driven answer validation

**Today:** the SDC reference tables (`sdc.template_*`) are intake-only. Nothing checks a captured
answer against its template, and the eCP path is driven by the NAACCR dictionary instead.

**Adds:** validating answers against the template that defines them: allowed list items, data
types, required questions, and cardinality.

## Identity

### Cross-authority person linkage

**Today:** `intake.patient` matches on `(assigning_authority, person_source_value)` only. The same
person under two authorities is two patients and two `omop.person` rows.

**Adds:** a reviewed linkage step that merges patients across authorities, with the bridge moving
their clinical rows to one person. See #46 for the related tumor-identity question.
