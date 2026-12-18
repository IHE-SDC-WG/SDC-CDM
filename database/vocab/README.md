# Athena Vocabulary Files

This directory is the local staging location for an OHDSI Athena vocabulary
extract. Downloaded archives and extracted vocabulary data are ignored by Git.
Only this README and the directory's `.gitignore` belong in the repository.

## Licensing

> Athena vocabulary packages are not covered by this repository's license.
> Each included vocabulary remains subject to its own license and permitted-use
> terms. You are responsible for obtaining and complying with every required
> license. Do not commit or redistribute downloaded Athena files through this
> repository.

Athena marks restricted content with **License required**. Complete that process
and provide any requested proof of authorization before including the
vocabulary in a download. Selecting a vocabulary in Athena does not replace or
change its underlying license. CPT4 users must also complete the local name
reconstruction step supplied with the Athena package and comply with the
applicable use agreement.

See the official references:

- [Athena vocabulary downloads](https://athena.ohdsi.org/vocabulary/list)
- [OHDSI guidance for accessing standardized vocabularies](https://ohdsi.github.io/BookOfOhdsi-2ndEdition/representation/vocabularies.html#access-to-the-standardized-vocabularies)
- [OHDSI Athena CSV loader format](https://ohdsi.github.io/ETL-Synthea/reference/LoadVocabFromCsv.html)

## Download from Athena

1. Create or sign into an Athena account.
2. Open **Download** and choose **Download Vocabularies**.
3. Select NAACCR and the standard vocabularies required for your source data
   and mappings. Complete every **License required** step that applies.
4. Name and submit the bundle, then wait for Athena to prepare the ZIP file.
5. Download and extract the ZIP.
6. If the bundle contains the CPT4 reconstruction scripts, follow the
   instructions included by Athena before loading the files.
7. Copy the following extracted files directly into this directory:

```text
CONCEPT.csv
CONCEPT_ANCESTOR.csv
CONCEPT_CLASS.csv
CONCEPT_RELATIONSHIP.csv
CONCEPT_SYNONYM.csv
DOMAIN.csv
DRUG_STRENGTH.csv
RELATIONSHIP.csv
VOCABULARY.csv
```

Athena uses tab-delimited data despite the `.csv` file extension. The loader
expects tabs by default. `SOURCE_TO_CONCEPT_MAP.csv` is not part of this
nine-table load; a local vocabulary can supply one (see below).

## Validate the Extract

From the repository root:

```bash
python -m sdc_cdm vocab check \
  --dialect sqlite \
  --vocab-dir database/vocab
```

The check verifies all required files and headers, parses every row, and reports
the row counts without connecting to a database.

## Load SQLite

Create the database through the manifest first, then pass the same control
database to the vocabulary loader:

```bash
python -m sdc_cdm build --dialect sqlite --db quickstart.db
```

```bash
python -m sdc_cdm vocab load \
  --dialect sqlite \
  --db quickstart.db \
  --vocab-dir database/vocab

python -m sdc_cdm dict load \
  --dialect sqlite \
  --db quickstart.db \
  --csv-dir .context/naaccr-25

python -m sdc_cdm constants resolve \
  --dialect sqlite \
  --db quickstart.db

python -m sdc_cdm maps build \
  --dialect sqlite \
  --db quickstart.db
```

A fresh manifest build leaves the OMOP vocabulary tables empty. The loader
requires all nine target vocabulary tables to be empty and stops if it finds any
existing rows.

## Load SQL Server

Install a system ODBC manager and a Microsoft SQL Server ODBC driver for your
platform first. Then install the optional Python driver and provide a complete
connection string either as an argument or through the shared environment
variable:

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install ".[sqlserver]"

export SDC_CDM_SQLSERVER_CONNECTION_STRING='DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;DATABASE=cdm;UID=user;PWD=password;TrustServerCertificate=yes'
python -m sdc_cdm vocab load \
  --dialect sqlserver \
  --vocab-dir database/vocab

python -m sdc_cdm dict load \
  --dialect sqlserver \
  --csv-dir .context/naaccr-25

python -m sdc_cdm constants resolve \
  --dialect sqlserver

python -m sdc_cdm maps build \
  --dialect sqlserver
```

Use `--connection-string` on either command to override the environment
variable.

## Safety and Load Order

The loader is for the initial load into a fresh OMOP vocabulary schema. It
stops if any of the nine target vocabulary tables contains existing rows. It
does not silently merge, delete, or refresh an existing vocabulary.

For this repository, use the following order:

1. Build the `etl`, `intake`, `omop`, `naaccr`, and `sdc` schemas from the manifest.
2. Load the Athena vocabulary files with this loader.
3. Load the current NAACCR dictionary with `sdc-cdm dict load`.
4. Resolve the tracked concept pairs with `sdc-cdm constants resolve`.
5. Build local NAACCR source concepts and targets with `sdc-cdm maps build`.
6. Import the source report data and run the NAACCR-to-OMOP bridge.

The Athena extract may lack `NAACCR`. In that case `maps build` still creates
local source concepts and reports zero `athena_standard` targets. See
[`CONCEPT_MAPS.md`](../schemas/naaccr/CONCEPT_MAPS.md).

The load runs in a transaction, checks source and database row counts, verifies
the tracked vocabulary/code pairs, checks vocabulary references, and reports
the loaded versions from `VOCABULARY.csv`. Constant resolution fails without
modifying `etl.concept_constant` if any tracked pair is missing or ambiguous.

## Add a Local Vocabulary

A site can append its own licensed vocabulary (for example, a licensed eCP
vocabulary) on top of a loaded Athena vocabulary. The bridge then resolves the
question and answer codes that HL7 OBX segments carry (`naaccr_value.ecp_code`
and `value_code`) through it. Nothing from such a vocabulary belongs in this
repository: keep the files outside it, as with Athena files.

```bash
python -m sdc_cdm vocab load-local \
  --dialect sqlite \
  --db quickstart.db \
  --dir /path/to/local-vocabulary
```

Run it after `vocab load` and before the bridge. The directory holds
tab-delimited, Athena-shaped files with Athena headers:

| File | Required | Content |
|---|---|---|
| `VOCABULARY.csv` | yes | one row per new vocabulary; `vocabulary_version` is recorded |
| `CONCEPT_CLASS.csv` | no | new concept classes only |
| `CONCEPT.csv` | no | new concepts, each in a vocabulary of this package |
| `CONCEPT_RELATIONSHIP.csv` | no | new relationships; a row may start at an existing Athena concept |
| `SOURCE_TO_CONCEPT_MAP.csv` | no | the OMOP CDM table: exact message code → source and target concept |
| `LOCAL_SOURCE_ROLE.csv` | with maps | `SOURCE_VOCABULARY_ID`, `SOURCE_ROLE`: which code a map vocabulary matches |

`LOCAL_SOURCE_ROLE.csv` is the one SDC-CDM addition. OMOP's
`source_to_concept_map` has no column saying whether a code is a question or an
answer, so give questions and answers separate source vocabularies and tag
each `question` (matched against `ecp_code`) or `answer` (matched against
`value_code`). The same code string may then map differently in each role.

Every check runs before anything is written, and one failure loads nothing:

- New concept IDs must be from 2,000,000,000 to 2,099,999,999. IDs from
  2,100,000,000 up belong to the `NAACCR_LOCAL` concepts that `maps build`
  allocates.
- New concept IDs, vocabularies, concept classes, and relationships must not
  already exist.
- Relationship and map targets must exist and be valid. `Maps to` and
  `Maps to value` targets and nonzero map targets must be standard concepts.
  A map target of `0` records a known code with no target.
- Each valid map must be the only one for its code and role, across every
  loaded local vocabulary. Map codes must be ASCII, at most 50 characters.

Loading the same files again changes nothing. Loading different files for an
already loaded vocabulary is refused; load the new package into a fresh
vocabulary target. Loaded packages are listed in `etl.local_vocabulary`.

The bridge consults local maps only for `ecp_code` values, which no NAACCR map
applies to, so NAACCR results never change and the bridge's output is unchanged
until a loaded code matches. A matched question sets the row's
`*_source_concept_id` and, for a standard `Measurement` or `Observation` target,
its `*_concept_id` and table (route `local_target`); any other target leaves `0`
(route `local_no_target`). A matched answer with a standard target sets
`value_as_concept_id`. Rerun `sdc-cdm bridge` after loading. `sdc-cdm validate`
reports resolved and unresolved counts for each local vocabulary;
`validate_thresholds.csv` stays the no-local-vocabulary fixture baseline, so
supply your own thresholds with `--seed-dir`.
