# SDC-CDM

SDC-CDM models CAP eCP and NAACCR data in one physical database with five logical schemas:

- `etl` records schema migrations and pipeline runs.
- `intake` stores source identity, exact inbound payloads, and canonical envelopes.
- `omop` contains unmodified OMOP CDM 5.4 tables.
- `naaccr` contains the NAACCR dictionary, captured values, and concept maps.
- `sdc` contains SDC templates, form answers, and report metadata.

The active design is documented in
[database/SCHEMA_ARCHITECTURE.md](database/SCHEMA_ARCHITECTURE.md). The diagrams directory is
still named [`three-schema/`](diagrams/three-schema/) for continuity, but its overview covers
all five current schemas. Work that is deliberately out of scope is listed in
[docs/ROADMAP.md](docs/ROADMAP.md).

## Database build

Python 3.11 or later is required. From the repository root:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[test]"

python -m sdc_cdm build --dialect sqlite --db out/demo.db
python -m sdc_cdm build --dialect sqlite --db out/demo.db
python -m sdc_cdm build --dialect sqlite --db out/demo.db --list
```

To use the CLI without a checkout, install a wheel. It contains the DDL, bridge SQL, and seed files:

```bash
python -m pip install "sdc-cdm @ git+https://github.com/IHE-SDC-WG/SDC-CDM.git"
```

From a wheel, `dict fetch` and `ssdi fetch` write to `out-egs/` in the working directory.

The SQLite build creates `out/demo.db` as the control database and five sibling files named
`demo.etl.db`, `demo.intake.db`, `demo.omop.db`, `demo.naaccr.db`, and `demo.sdc.db`. The second
build reads `etl.schema_migration` and skips every unchanged file.

SQL Server uses the same ordered [`database/manifest.json`](database/manifest.json). Install
the optional driver and provide a complete ODBC connection string:

```bash
python -m pip install -e ".[sqlserver]"
export SDC_CDM_SQLSERVER_CONNECTION_STRING='DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;DATABASE=sdc_cdm;UID=user;PWD=password;Encrypt=yes;TrustServerCertificate=yes'
python -m sdc_cdm build --dialect sqlserver
```

Only SQLite and SQL Server are supported executable dialects. The OMOP DDL is rendered from a
pinned OHDSI CommonDataModel release; the pristine upstream files, including the unexecuted
reference copy for the removed dialect, live under `database/schemas/omop/upstream/`, outside the
manifest. See [`database/schemas/omop/VENDORED.md`](database/schemas/omop/VENDORED.md).

## NAACCR dictionary

The item dictionary and SSDI staging metadata come from SEER\*API. The Python fetch commands write
one shared, deterministic CSV generation under gitignored repository-root `out-egs/`; load uses one
transaction and the same files for SQLite or SQL Server. Verify compares counts with the committed
NAACCR 25 expectations.

```bash
export SEER_API_KEY='your key'
python -m sdc_cdm dict fetch --dialect sqlite --version 25
python -m sdc_cdm ssdi fetch --dialect sqlite --naaccr-version 25
python -m sdc_cdm dict load --dialect sqlite --db out/demo.db
python -m sdc_cdm dict verify --dialect sqlite --db out/demo.db \
  --expect expectations/naaccr-25.json
```

Both fetch commands inherit `--dialect` for a uniform command shape but do not connect to a
database. The API sequence, flag mapping, 12-file SSDI contract, SQL Server commands, and rebuild
guidance are in
[`database/schemas/naaccr/DICTIONARY_LOAD.md`](database/schemas/naaccr/DICTIONARY_LOAD.md).

## HL7 v2 intake

After building the database and loading a current NAACCR dictionary version, retain and parse
each ER7 file, then load its OBR envelopes. `intake ingest` prints the message ID for `intake load`.

```bash
python -m sdc_cdm intake ingest --dialect sqlite --db out/demo.db path/to/message.hl7
python -m sdc_cdm intake load --dialect sqlite --db out/demo.db --algorithm eod_public 1
```

The algorithm must match a current row in `naaccr.data_dictionary_version`; replace the example
message ID `1` with the ID printed by intake. SQL Server accepts the same commands with
`--dialect sqlserver` and the connection string described above. One inbound message stores its
exact bytes and one ordered envelope per OBR. Loading produces one `sdc_report` per envelope;
the narrative and synoptic reports remain separate. Each `sdc_report` and `naaccr_value` row
carries `inbound_envelope_id`, so a row joins through `intake.inbound_envelope` to the exact
`inbound_message.raw_blob`; `intake.envelope_load` and `intake.envelope_value` are the load
ledger. Identical-byte resends are recorded but do not
produce another report or value. Source date precision and offsets remain in the envelope;
`naaccr_value.observation_date` receives only the calendar day when one was supplied. Staging
schema selection currently accepts complete NAACCR item inputs and one unambiguous exact rule;
otherwise `schema_id_number` stays null with an intake diagnostic. HL7 eCP input never resolves a
staging schema today, because its answers carry CAP codes rather than NAACCR item numbers.

Loading also records a report version in `naaccr.report_version` for each accessioned report. A
report group is one accession for one patient at one sending facility, and its report LOINC is the
report type. The first version of each type stays selected until you name a successor, so a
corrected report that arrives later never takes over by itself:

```bash
python -m sdc_cdm reports supersede --dialect sqlite --db out/demo.db 12 15
```

Both arguments are `sdc_report_id` values: the selected predecessor, then an unselected version
of the same group and type. The command rejects cross-group and cross-type pairs, cycles, and
links that already exist. It names the broken rule and changes nothing. `build` backfills versions
for reports loaded before this table existed.

## FHIR CPDS intake

`intake ingest` also accepts FHIR R4 Cancer Pathology Data Sharing (CPDS) bundles in JSON:

```bash
python -m sdc_cdm intake ingest --dialect sqlite --db out/demo.db \
  sample_data/fhir/Bundle-SyntheticCpds.json
python -m sdc_cdm intake load --dialect sqlite --db out/demo.db --algorithm eod_public 2
```

- Each `DiagnosticReport` becomes one report, identified by its specimen's accession number. Each
  Observation with a CAP eCC code and a value becomes an answer. Text or a number typed for an
  "Other (specify)" answer is kept on the same row.
- Section Observations, attachments, and other resource types are not loaded. Each is named in
  `intake.inbound_message_diagnostic`, including which questions a section groups. The exact bundle
  stays in `intake.inbound_message.raw_blob`, with any names in it, so protect that table.
- A report with no accession gets no report version, and `bridge` leaves it out. `bridge` stops if
  that leaves a patient with no report, or if a report has no full date on it or on its
  Observations. Ingest warns about both (`ACCESSION_MISSING`, `REPORT_DATE_MISSING`).
- `bridge` stops if any patient in the database has no birth year. The two published bundles,
  `Bundle-CPDSBundleA.json` and `Bundle-CPDSBundleB.json`, have no birth date, so load them into a
  database you do not need to bridge.
- mCODE and IPS bundles are not supported.

## NAACCR XML intake

The same two commands load NAACCR XML. `intake ingest` detects the format from the file's content
(`--format` overrides it) and needs `--algorithm`, because items are matched to the loaded
dictionary by XML ID. Load the full dictionary first.

```bash
python -m sdc_cdm intake ingest --dialect sqlite --db out/demo.db --algorithm eod_public \
  --registry-id 0000099999 path/to/abstracts.xml
python -m sdc_cdm intake load --dialect sqlite --db out/demo.db --algorithm eod_public 3
```

- Each tumor becomes one report of type `naaccr-abstract`, identified by registry ID, patient ID,
  and tumor record number. A changed resend of a tumor becomes an unselected version, as for HL7.
- `--registry-id` applies only when the file has no registry ID (item 40). Set it on the first
  ingest. Without either, patients from different registries that share a patient ID would merge, and
  loading identical bytes again is skipped as a duplicate.
- Items in the dictionary's three `*-Confidential` sections (names, Social Security number, street
  address, physicians, and similar) are not loaded. They remain in
  `intake.inbound_message.raw_blob`, which holds the exact file, so protect that table accordingly.
- **The loaded data is not de-identified.** Birth date, patient ID, postal codes, facility numbers,
  and the free-text `Text-*` items do load, and free text can contain names.
- An unknown, retired, or user-defined item is not loaded and is named in
  `intake.inbound_message_diagnostic`.
- `bridge` needs a birth year for each patient and a full date of diagnosis, first contact, or last
  contact for each tumor.

## OMOP bridge

The bridge derives stock OMOP rows from the loaded `naaccr` and `sdc` data. It runs the ordered
`bridge` entries in [`database/manifest.json`](database/manifest.json) inside one transaction:

```bash
python -m sdc_cdm vocab load --dialect sqlite --db out/demo.db
python -m sdc_cdm constants resolve --dialect sqlite --db out/demo.db
python -m sdc_cdm maps build --dialect sqlite --db out/demo.db
python -m sdc_cdm bridge --dialect sqlite --db out/demo.db
```

Before it writes anything, `bridge` checks the seed files, the concept constants its scripts need,
the loaded vocabulary version, and a concept map built for the current dictionary. It names every
missing prerequisite and exits non-zero. A script that finds unusable source rows, such as a
patient with no birth year, names them and rolls back the whole run. Either way, `etl.run` keeps
the failed run and its error. A successful run prints each script's row counts, and an unchanged
rerun changes nothing.

The first script writes `omop.person` from `intake.patient` with
`person_id = patient_id`, and it keeps a year-only birth date as `year_of_birth` alone. It writes
one unpadded `observation_period` per person from the selected report versions: it uses NAACCR
date of diagnosis (item 390) to date of last contact (item 1750) when both are full dates, and
otherwise the earliest and latest day-precision clinical dates. Clinical dates are the value
observation dates plus the report date of any selected report with no NAACCR values, such as a
narrative report, or with a value that has no day-precision date of its own (the third script dates
that value by its report). The method and the source `naaccr_value` or `inbound_envelope` ID for each
boundary are recorded in `etl.observation_period_derivation`.
`omop.cdm_source` comes from [`database/seed/cdm_source.csv`](database/seed/cdm_source.csv), a
synthetic test source. A real deployment replaces that file, or passes `--seed-dir`, with its own
source metadata.

The second script writes one `omop.note` for every group with selected reports, including
narrative-only groups. Its anchor is the selected synoptic report, then another non-narrative
report, then a narrative report; the lowest `sdc_report_id` breaks ties. Text comes from the first
non-empty selected narrative, then the anchor comment, then `Synoptic report` or `Narrative report`.
The note date is the anchor's earliest day-precision value observation date, falling back to its
envelope report date. A missing date or accession longer than 50 characters fails the whole run
and names the group and anchor. SQL Server also rejects accessions whose encoded value exceeds
`varchar(50)`'s 50-byte limit, before any narrowing conversion. `sdc.note_report` links each note
to every selected contributor and marks one anchor. Late complementary reports update that note and its links while keeping
`note_id`. Accession-less reports get no note.

The third script writes one `omop.measurement` or `omop.observation` for every NAACCR value of a
selected report, including repeated identical answers. Maps join on `item_num` only; an
`ecp_code` is kept in `*_source_value` and never parsed. A standard target in the
`Measurement` or `Observation` domain routes the value to that table. Any other value keeps
`0` in `*_concept_id` and goes to `observation` when it carries text, otherwise to
`measurement`. Coded values use the value map's standard target in `value_as_concept_id`,
except for #100 collision codes; numbers use `value_as_number` and `unit_source_value`; text
uses `observation.value_as_string`. Text longer than the OMOP column is cut and flagged. The
date is the value's own day, then its report's day; a value with neither fails the run.
`naaccr.value_event` links every value to its row and records how it was routed and typed, so
unmapped and suppressed values can be counted. `*_event_id` points at the group's note.

The fourth script writes one thin `omop.condition_occurrence` for each selected group with a
primary-site value (item 400): the group's lowest non-blank one, dated and cut like its
script-3 row. `condition_source_concept_id` holds the value map's source concept, and
`condition_concept_id` is that map's target only when it is a standard `Condition` concept and
not a #100 collision; otherwise it is `0`. There is no ICD-O-3 combination logic. Each
`(person, naaccr_value.episode_key)` gets one disease `omop.episode`, so the same accession under
two patients is two episodes and one source tumor identity across accessions is one. Its
`omop.episode_event` rows link every measurement, observation, and condition of that tumor.
`naaccr.group_condition` and `naaccr.person_episode` name the rows the bridge owns.

For a group already linked to a note, `reports supersede` moves selection and runs the **full
bridge** in one transaction. This also bridges pending loads and recalculates observation periods.
A prerequisite or source-data failure rolls back selection and every derived change. For an
unbridged group it only moves selection and needs no bridge prerequisites. The command accepts
`--seed-dir` with the same default as `bridge`, and records an `etl.run` row with command
`supersede` whether it succeeds or fails.

## Validation

`validate` checks the bridge's output against its sources. It runs the ordered `validate` entries in
[`database/manifest.json`](database/manifest.json) in one consistent read (`SERIALIZABLE` on SQL Server) and writes only its
`etl.run` row:

```bash
python -m sdc_cdm validate --dialect sqlite --db out/demo.db --seed-dir path/to/seeds
```

It prints every check as `check | category | actual | limit | PASS/FAIL` and exits non-zero on any
failure. Checks fall into five categories:

- **Structural** checks must be zero. They cover orphan rows, event links, and link rows, and check
  each concept slot against its OMOP contract: standard targets, source concepts, and
  type/field constants.
- **Provenance** checks must be zero. Every bridge-owned row must trace to an
  `intake.inbound_message`.
- **Reconciliation** checks must be zero. Selected, historical, and accession-less inputs must
  match the OMOP rows they produce or explain.
- **Coverage** counts unmapped CKey values, items, value codes, and conditions, plus item numbers
  missing from the dictionary. Each count may not exceed its row in
  [`database/seed/validate_thresholds.csv`](database/seed/validate_thresholds.csv).
- **Report** counts are printed and never fail. They cover selected, historical, and excluded
  reports, one-day periods, #100 suppressions, truncations, and OMOP rows the bridge does not own.

The tracked thresholds are the baseline for the `sample_data/naaccr_v2` fixtures. A deployment
passes `--seed-dir` with its own reviewed copy, so raising a limit is a reviewed change. `bridge`
does not need this file.

## Export

`export` writes the OMOP tables to a new or empty directory as one CSV each plus
`manifest.json`:

```bash
python -m sdc_cdm export --dialect sqlite --db out/demo.db out/omop-csv --include-vocabulary
```

The bundle always holds `PERSON`, `OBSERVATION_PERIOD`, `NOTE`, `MEASUREMENT`, `OBSERVATION`,
`CONDITION_OCCURRENCE`, `EPISODE`, `EPISODE_EVENT`, and `CDM_SOURCE`. `--include-vocabulary` adds
the nine Athena vocabulary tables. A bundle that includes them is an Athena redistribution and
falls under Athena's license terms. Each CSV is UTF-8 without a BOM, comma-delimited with `\n` line
endings and RFC 4180 quoting. It has upper-case headers in CDM 5.4 column order and `YYYY-MM-DD`
dates, and NULL is an empty field. Rows are sorted by every column, so re-exporting an unchanged
database gives byte-identical files.
`manifest.json` records the CDM version, export time, source database (file name or server and
database name, never the connection string), the export's and the latest bridge's `etl.run` IDs,
the vocabulary versions, concept-map coverage counts, and each file's row count and sha256. The
command prints `file | rows | sha256` for each table.

Export reads every table in one consistent snapshot (`SERIALIZABLE` on SQL Server). It needs exactly
one `omop.cdm_source` row, so run `bridge` first; it does not require a passing `validate`. A text
value that is an empty string fails the export by table and column, because the CSV cannot tell
it from NULL. Any failure leaves no bundle and records a failed `export` run.

**What the bundle carries.** Export reads `omop.*` only, so raw message bytes and the PID name,
SSN, address, and phone held in `intake` never reach it. The bundle is **not de-identified**:
`person_source_value` is the MRN, `note_source_value` is the accession, and `note_text` is the
narrative report. Handle it as PHI.

## Tool support

| Tool | SQLite | SQL Server |
| --- | --- | --- |
| Python `sdc_cdm build` | Supported | Supported |
| Python `sdc_cdm dict load` / `dict verify` | Supported | Supported |
| Python `sdc_cdm dict fetch` | Network-only; target ignored | Network-only; target ignored |
| Python `sdc_cdm ssdi fetch` | Network-only; target ignored | Network-only; target ignored |
| Python `sdc_cdm vocab load` / `vocab check` | Supported | Supported |
| Python `sdc_cdm constants resolve` | Supported | Supported |
| Python `sdc_cdm maps build` / `maps coverage` | Supported | Supported |
| Python `sdc_cdm intake ingest` / `intake load` | Supported | Supported |
| Python `sdc_cdm reports supersede` | Supported | Supported |
| Python `sdc_cdm bridge` | Supported | Supported |
| Python `sdc_cdm validate` | Supported | Supported |
| Python `sdc_cdm export` | Supported | Supported |
| C# SDC XML importer | Supported | Not supported |

The C# project is deliberately limited to SDC XML template and response persistence. It uses
an isolated SQLite store and does not build or run the broader database pipeline.

## Vocabulary data

The OMOP DDL creates empty vocabulary tables. Download an OHDSI Athena extract, place its nine
files under [`database/vocab/`](database/vocab/README.md), and follow that directory's licensing,
validation, and load instructions. Athena files are not covered by this repository's license and
must not be committed or redistributed through this repository.

## Tests

```bash
python -m pytest -ra
dotnet test src/csharp/SdcCdm.Sdc.Tests
```

The Python suite covers the manifest, migration ledger, schema contracts, NAACCR dictionary client
and transaction behavior, parser utilities, the bridge runner, `validate`, and the HL7 fixture-to-OMOP end-to-end run.
SQL Server runs
the same suite for pull requests and pushes to `main` when database, Python, or tool paths change.
The C# suite covers only the SDC XML library.

Historical artifacts from the retired combined OMOP-SDC model are available in Git at commit
[`6304b3e`](https://github.com/IHE-SDC-WG/SDC-CDM/tree/6304b3e).

## License

Licensed under the [Apache License 2.0](LICENSE). Some bundled third-party material, including the
CAP templates and forms, is not covered; see [NOTICE.md](NOTICE.md). Contributions follow
[CONTRIBUTING.md](CONTRIBUTING.md).
