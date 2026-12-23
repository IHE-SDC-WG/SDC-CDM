# NAACCR dictionary and SSDI fetch, load, and verification

The Python `dict` and `ssdi` commands fetch two parts of one versioned NAACCR data set from
SEER\*API. Both producers write deterministic CSVs, each with its own generation stamp, for the same
Python loader. The API key is used only by the two fetch commands; builds, loads, verification, and
tests remain offline.

## Fetch commands and flags

Both fetch commands inherit required `--dialect` for a uniform CLI shape but never open a database.
They require `SEER_API_KEY` and exit 2 before any request when it is missing.

| Command | NAACCR flag | Algorithm | Staging version | Output directory |
| --- | --- | --- | --- | --- |
| `dict fetch` | `--version`, default `25` | `--algorithm`, default `eod_public` | `--staging-version`, default the match for the NAACCR version | `--csv-dir`, default repository-root `out-egs/` |
| `ssdi fetch` | required `--naaccr-version` | `--algorithm`, default `eod_public` | `--staging-version`, default the match for the NAACCR version | `--csv-dir`, default repository-root `out-egs/` |

Without `--staging-version`, both commands use the staging version that SEER lists for the same year
as the NAACCR version: `eod_public` 3.2 for NAACCR 25 and 3.3 for NAACCR 26. If SEER lists none, as
for `tnm` and `cs`, or more than one, the command fails and asks for the flag.

`SSDI_ALGORITHM` and `SSDI_VERSION` are not read. Pass non-default values as flags to both commands.
`dict fetch` records its generation in `data_dictionary_version.csv` and `ssdi fetch` records its
generation in `ssdi_version.csv`; `dict load` refuses a directory whose two stamps disagree on
algorithm, staging version, or NAACCR version. `SEER_API_KEY` is the only fetch credential.

```bash
export SEER_API_KEY='your key'

python -m sdc_cdm dict fetch --dialect sqlite --version 26
python -m sdc_cdm ssdi fetch --dialect sqlite --naaccr-version 26
```

The same commands can target an explicit directory from any working directory:

```bash
python -m sdc_cdm dict fetch --dialect sqlite --version 26 --csv-dir /tmp/naaccr-26
python -m sdc_cdm ssdi fetch --dialect sqlite --naaccr-version 26 \
  --csv-dir /tmp/naaccr-26
```

## Endpoint order and request bounds

`dict fetch` calls:

1. `GET /rest/naaccr/versions`
2. `GET /rest/staging/{algorithm}/versions`, unless `--staging-version` is given
3. `GET /rest/naaccr/{version}`
4. `GET /rest/naaccr/{version}/{key}` once per index entry

The detail key is `entry.get("id") or entry["item"]` because retired index entries can omit `id`.

`ssdi fetch` calls:

1. `GET /rest/naaccr/versions` and validates `--naaccr-version`
2. `GET /rest/staging/{algorithm}/versions`, unless `--staging-version` is given
3. `GET /rest/staging/{algorithm}/{staging-version}/schemas`
4. `GET /rest/staging/{algorithm}/{staging-version}/schema/{id}` once per unique projection ID
5. `GET /rest/staging/{algorithm}/{staging-version}/table/{id}` once per unique involved table

NAACCR validation finishes before any staging request. Schema and table details use eight concurrent
requests by default, capped at 16. Dictionary items use the same bound. The shared transport retries
HTTP 429, 500, 502, 503, and 504 responses, URL errors, and timeouts up to four times. It honours
`Retry-After`; authentication and not-found errors are not retried.

Schemas are emitted in numeric `naaccr_schema_id` order. A schema without that output ID is fetched
once and omitted. Involved tables include each retained schema's selection table plus every input
and output table. Table catalog and link order first preserves the former producer order: selection
table, SSDI inputs by item number, then API-order numeric NAACCR outputs. Tables on non-NAACCR
outputs follow that prefix. Non-SSDI input tables are appended in sorted-schema and API-input order.
Shared table IDs are fetched and emitted once.

## CSV contract

All CSVs use UTF-8 without a BOM, LF endings, always-quoted fields, empty cells for null scalar
values, and atomic replacement. Embedded newlines and quotes are retained. Table row cells use
compact JSON arrays, including `null` positions.

`dict fetch` writes three dictionary files plus the dictionary generation row that it alone owns:

| File | Contents |
| --- | --- |
| `naaccr_item_dictionary.csv` | One scalar item row, with compact JSON `record_types` and `alternate_names` cells |
| `naaccr_item_allowed_code.csv` | Ordered allowed codes; zero-based `code_seq` preserves duplicates |
| `naaccr_item_registry_requirement.csv` | Present SEER, NPCR, COC, and CCCR collection text |
| `data_dictionary_version.csv` | One algorithm, staging version, NAACCR version, and source API row |

`ssdi fetch` writes these twelve files:

| File | Contents |
| --- | --- |
| `ssdi_version.csv` | One-row SSDI generation stamp with the same four columns; must match `data_dictionary_version.csv` |
| `staging_schema.csv` | Numeric schema ID, API schema ID, and name |
| `schema_selection_rule.csv` | Site, histology, behavior, sex, discriminators, and diagnosis-year ranges |
| `naaccr_item.csv` | SSDI input and NAACCR output items with unit and decimal metadata |
| `schema_item.csv` | SSDI inputs and numeric NAACCR outputs; input wins on collisions |
| `registry.csv` | Static SEER, NPCR, COC, and CCCR rows |
| `schema_item_requirement.csv` | Four lowercase-Boolean registry rows per SSDI input |
| `schema_item_code.csv` | First-column codes and case-insensitive description-column text |
| `staging_table.csv` | Ordered, unique involved-table catalog |
| `staging_table_column.csv` | Ordered column definitions per table |
| `staging_table_row.csv` | Ordered rows as compact JSON cell arrays |
| `schema_involved_table.csv` | Ordered schema-to-table links, including non-SSDI inputs |

Only inputs carrying `metadata.name == "SSDI"` become `schema_item` input rows. All numeric NAACCR
outputs are included unless the same schema and item already appeared as an input. Non-NAACCR
outputs do not become item rows, but their tables remain involved. No flat compatibility files or
`--flat` mode are provided.

Each producer removes its own stamp before rewriting its data files and writes the stamp last, so an
interrupted refresh leaves a set that `dict load` rejects as incomplete rather than a mixed
generation.

The complete fetched output stays in gitignored `out-egs/`. The repository contains only small,
independently synthetic test fixtures under `sample_data/test-fixtures/ssdi/` and a reduced
NAACCR dictionary excerpt under `sample_data/test-fixtures/naaccr-dict/`.

## SQLite workflow

```bash
export SEER_API_KEY='your key'
python -m sdc_cdm dict fetch --dialect sqlite --version 25
python -m sdc_cdm ssdi fetch --dialect sqlite --naaccr-version 25
python -m sdc_cdm build --dialect sqlite --db out/demo.db
python -m sdc_cdm dict load --dialect sqlite --db out/demo.db
python -m sdc_cdm dict verify --dialect sqlite --db out/demo.db \
  --expect expectations/naaccr-25.json
```

Use an expectation file matching the fetched NAACCR version. The committed acceptance file is for
version 25.

SQLite cannot conditionally add columns. If a database was built with the older `naaccr_item`
shape, `dict load` fails before opening its transaction with a rebuild message. Delete the control
database and its sibling schema database files, rebuild, and load again.

## SQL Server workflow

Install the optional dependency and supply a complete connection string. There are no server,
database, user, password, port, or certificate defaults.

```bash
python -m pip install -e '.[sqlserver]'
export SDC_CDM_SQLSERVER_CONNECTION_STRING='DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;DATABASE=sdc_cdm;UID=user;PWD=password;Encrypt=yes;TrustServerCertificate=yes'

python -m sdc_cdm dict fetch --dialect sqlserver --version 25
python -m sdc_cdm ssdi fetch --dialect sqlserver --naaccr-version 25
python -m sdc_cdm build --dialect sqlserver
python -m sdc_cdm dict load --dialect sqlserver
python -m sdc_cdm dict verify --dialect sqlserver \
  --expect expectations/naaccr-25.json
```

The SQL Server dictionary DDL is guarded and re-applicable, so an existing built database gains the
new columns and tables when `build` runs again.

## Transaction and current-version rules

If any SSDI CSV is present, `dict load` requires the complete 12-file SSDI set, including
`ssdi_version.csv`, in addition to `data_dictionary_version.csv`. A dictionary-only load is valid
when none is present. The loader validates CSV headers, target columns, agreement between the two
generation stamps, and every `schema_item.item_num` before opening its transaction.

`schema_item_code.csv` keeps every row SEER\*API returns, including rows with a blank code that say
when an item may be left blank ("Must be blank if diagnosis year is before 2021"). Those define no
code, so the loader skips them.

A staging version from another year can use items the dictionary does not have, which fails the
`schema_item.item_num` check above. For example, staging 3.3 uses items 1176, 1178, and 1179, which
are not in the NAACCR 25 dictionary.

Within one transaction it resolves the version row, demotes the previous current row for that
algorithm, clears the selected generation child-first, loads item definitions before staging
membership, and checks foreign keys before commit. Repeating the same load replaces that generation
with identical counts. A failure restores the prior generation and its `is_current` value.

Consumers select a current version by algorithm:

```sql
SELECT dd_version_id
FROM naaccr.data_dictionary_version
WHERE algorithm = ? AND is_current = 1;
```

## Value-code collisions across staging schemas

`naaccr_value_concept_map` is keyed `(item_num, code)`, but SSDI answer sets are schema-specific:
`schema_item_code` is keyed `(dd_version_id, schema_id_number, item_num, code)`. One value concept
can therefore stand for several site-specific meanings (#100). The `naaccr.value_code_collision`
view lists, for each algorithm's `is_current` generation, every `(item_num, code)` whose
descriptions differ across schemas, with `schema_count`, `description_count`, `obsolete_count`,
two sample meanings (`description_min`, `description_max`: trimmed original descriptions of two
distinct normalized meanings), and the map row the pair currently resolves to, if any.
Map fields are populated only when the singleton build record matches that current
algorithm and dictionary generation.

Descriptions are trimmed and case-folded before counting, and NULL or blank descriptions are
ignored, so the count can be lower than the raw 155 colliding pairs recorded in #100 for
`eod_public` 3.3. The value-map key stays `(item_num, code)` in Phase 2 (#92).
`maps coverage` (#119) reports a separate aggregate collision count.

```sql
SELECT item_num, code, schema_count, description_count, obsolete_count
FROM naaccr.value_code_collision
WHERE algorithm = 'eod_public'
ORDER BY schema_count DESC;
```

Against a live `eod_public` load, item 772 code `100` should be near the top with about 106
distinct descriptions, and code `700` should report a nonzero `obsolete_count`.

### SSDI Manual Appendix A

SSDI Manual v3.3 Appendix A lists, per schema, the Schema ID, selection criteria, staging systems,
EOD schema, SSDIs with their active years, and grade table. Two findings:

- Year-split schemas already have distinct Schema IDs (Brain `00721` for 2018-2022 vs `09721` for
  2023+; CNS Other `00722` vs `09722`), so `schema_id_number` separates versioned meanings and the
  view needs no extra version axis.
- Per-item active years within a schema (Breast 3828 2018-2022, 3894/3895 2018-2025, 1178/1179
  2026+) and grade tables bounded by diagnosis year (Table 23 has 2018-2022 and 2023+ variants)
  are not captured by `schema_item` or `schema_item_code`. That is a dictionary-layer gap, not a
  map-key gap, and is left for a follow-up issue.

## NAACCR 25 acceptance anchor

`expectations/naaccr-25.json` contains counts and section labels only. The live anchor is 946 items:
780 non-retired and 166 retired, 17 populated sections for every non-retired item, 3,900
allowed-code rows, 3,122 registry-requirement rows, and zero staging-item orphans.

TODO(phase-6): define an owned credential-rotation and refresh policy before adding any scheduled,
key-gated dictionary check. Do not add a disabled workflow or a schedule tied to a personal key.
