# OMOP CDM DDL provenance

The OMOP DDL is OHDSI Common Data Model 5.4, pinned to one upstream release and rendered by a
script. Nothing under `ddl/` is edited by hand.

| | |
|---|---|
| Repository | <https://github.com/OHDSI/CommonDataModel> |
| Tag | `v5.4.2` |
| Commit | `aa047a3c620b5c842b4370a0c965e2aa72203b1d` |
| Source directory | `inst/ddl/5.4/<dialect>/` |

## Layout

- `upstream/<dialect>/OMOPCDM_<dialect>_5.4_<part>.sql` — the upstream files, byte-identical, with
  upstream file names. `.gitattributes` marks them `-text` so Git never normalizes them (three of the
  `ddl` files have no trailing newline). `upstream/UPSTREAM.json` records the pin and checksums
  machine-readably.
- `ddl/sqlite/` and `ddl/sqlserver/` — the executable files the manifest applies. They are the output
  of `python -m sdc_cdm.cdm.render_ddl` (`src/python/sdc_cdm/cdm/render_ddl.py`) and are committed
  so the build ledger can hash them. `src/python/tests/test_omop_vendor.py` fails if they differ
  from a fresh render.
- `upstream/postgresql/` is a reference copy only. PostgreSQL is not a supported dialect; nothing
  renders or applies it, and it sits outside the manifest's DDL inventory.

SQLite is an upstream OHDSI dialect (`inst/ddl/5.4/sqlite`). The SQLite files are rendered from it,
not hand-written.

## Checksums (SHA-256 of the upstream files)

| File | SHA-256 |
|---|---|
| `sql_server/OMOPCDM_sql_server_5.4_ddl.sql` | `91c5367f49fc5c8403003daea9789ca40c0ac244b7f34d55a2cddbda59604083` |
| `sql_server/OMOPCDM_sql_server_5.4_primary_keys.sql` | `612bbace443b7fb1b9fc9ef831b991dfa88b511ddb7d1d9be1784756e58a61fc` |
| `sql_server/OMOPCDM_sql_server_5.4_constraints.sql` | `cbf9e55968b247c119ffd2ed125e3eeaa92c5e996a193f7252c53f47dc36a59f` |
| `sql_server/OMOPCDM_sql_server_5.4_indices.sql` | `b449f68e1cfcbe51f1bbca1b3d4b6201e314ba83a291a809afa7c30e5ca8b33b` |
| `sqlite/OMOPCDM_sqlite_5.4_ddl.sql` | `a740bbde73972347ff66966d07a4b75c0ecd34e3c27183f2b79e0b258341de86` |
| `sqlite/OMOPCDM_sqlite_5.4_primary_keys.sql` | `3274341d4d85a6824c6e32c54986eef4a5fea73294e9c303719f907b73cab4de` |
| `sqlite/OMOPCDM_sqlite_5.4_constraints.sql` | `da170f623d790de4bf83b3cf333605343ce7b53fd57ab319eebed9fc054e281b` |
| `sqlite/OMOPCDM_sqlite_5.4_indices.sql` | `c1e5be50cd9a4165df1ea00252964b57b157e1628645ab2940e6aff3ed76ffff` |
| `postgresql/OMOPCDM_postgresql_5.4_ddl.sql` | `ae99be6e79edfad5f17ef71edda176281b45e3aa9e400e7a9f829103f5ec4771` |
| `postgresql/OMOPCDM_postgresql_5.4_primary_keys.sql` | `ffe6cc10f04a713ea86825dccfc1d8b8a981ba6037fc69cb9df4c80ce2f1970d` |
| `postgresql/OMOPCDM_postgresql_5.4_constraints.sql` | `dedae8072ef585e25e0ab2624f557e37e5ddd2d51e75810af58b02e990a4f293` |
| `postgresql/OMOPCDM_postgresql_5.4_indices.sql` | `8a3537f971c75e9e33c3d1d13b041d4e5de8532dc1607bc31349af3679a66eec` |

## Local modifications (the complete render rules)

Every dialect: `@cdmDatabaseSchema.` becomes `omop.`; output is LF with one trailing newline. The
renderer raises if the placeholder survives. The `ddl`, `primary_keys`, and `constraints` files are
parsed strictly: every line of an upstream `ddl` file must be a `CREATE TABLE`, a column, a comment,
or blank, and every non-comment line of a `primary_keys` or `constraints` file must be one statement
of the expected shape. A reformatted line or a missing named column raises, so a re-vendor that
changes upstream's shape fails instead of dropping a key or rendering quietly. The `indices` files
are substituted, not parsed: `test_omop_vendor.py` checks every rendered SQL Server index statement,
and the SQLite build rejects an index the rule did not qualify.

SQL Server:

- `ddl`: `IDENTITY(1,1)` is inserted on the six keys the bridge lets SQL Server generate, scoped to
  each key's own table: `note.note_id`, `measurement.measurement_id`, `observation.observation_id`,
  `condition_occurrence.condition_occurrence_id`, `episode.episode_id`, and
  `observation_period.observation_period_id`. `concept_id` is not an identity because Athena loads
  supply canonical IDs; `person_id` is not one because the bridge preserves the one-to-one
  `intake.patient_id`. Other surrogate keys stay explicit so SQL Server accepts the values SQLite
  accepts.
- `primary_keys`, `constraints`: every table and column name is rewritten to its spelling in the
  `CREATE TABLE` statement, and a name with no declaration raises. Upstream declares lowercase
  names but writes `REFERENCES` targets in uppercase (`omop.CONCEPT (CONCEPT_ID)`), which would
  not resolve on a case-sensitive collation.
- `indices`: schema substitution only. No `CREATE SCHEMA` wrapper is added; the SQL Server backend
  creates every schema before any file runs.

SQLite:

- `ddl`: wrapped in `PRAGMA foreign_keys = ON; BEGIN TRANSACTION; … COMMIT;`. Because SQLite cannot
  `ALTER TABLE … ADD CONSTRAINT`, keys are declared inline: each `integer` primary key from upstream
  `primary_keys` gets `PRIMARY KEY AUTOINCREMENT` (24 of 28), and each `NOT NULL` column with an
  upstream foreign key to one of those integer keys gets `REFERENCES <table>(<column>)` (76 of 176).
- `primary_keys`, `constraints`: a fixed preamble explaining the above, then every upstream line
  commented out with `-- `.
- `indices`: index names are qualified with the attached `omop` database (`CREATE INDEX omop.…`).

Not enforced in SQLite (accepted): the four text primary keys (`vocabulary`, `domain`,
`concept_class`, `relationship`) and the other 100 foreign keys, which are nullable columns or point
at text keys. SQL Server enforces all of them.

## Before this re-vendor

Until #159 the files had no recorded upstream revision (first committed in the squashed import
`c29d01d`) and carried a stale SDC-suffixed version header. Comparison against upstream showed:

- SQL Server was upstream `v5.4.0` plus the identity columns above, `EPISODE.person_id` changed to
  `integer`, the reversed `COHORT_DEFINITION` → `COHORT` foreign key removed, uppercase table names,
  and a `CREATE SCHEMA` wrapper. Upstream `v5.4.2` already declares `EPISODE.person_id` as `integer`
  and omits that foreign key, so neither needs a render rule. Moving to it also changes
  `*_event_id` and the episode IDs from `bigint` to `integer`, era dates from `datetime` to `date`,
  and drops the erroneous `fpk_payer_plan_period_payer_plan_period_id` foreign key.
- SQLite was upstream `v5.4.2` with the adaptation the render rules now perform. The only other
  differences were whitespace, a dangling trailing `--HINT` comment, and the index
  `idx_concept_vocabulary_id`, which now takes upstream's spelling `idx_concept_vocabluary_id`.
- The PostgreSQL reference was a mixed, lowercased copy with two foreign keys removed.

`v5.4.3` is not usable as-is: it drops the `VOCABULARY` primary key but keeps two foreign keys that
reference it.

Databases built before this change: see
[Upgrading past the OMOP re-vendor](../../README.md#upgrading-past-the-omop-re-vendor).

## Re-vendor procedure

1. Pick an upstream tag and its commit. For each dialect directory (`sql_server`, `sqlite`,
   `postgresql`) and part (`ddl`, `primary_keys`, `constraints`, `indices`), fetch the file
   unchanged:

   ```bash
   gh api -H "Accept: application/vnd.github.raw" \
     "repos/OHDSI/CommonDataModel/contents/inst/ddl/5.4/<dialect>/OMOPCDM_<dialect>_5.4_<part>.sql?ref=<commit>" \
     > database/schemas/omop/upstream/<dialect>/OMOPCDM_<dialect>_5.4_<part>.sql
   ```

2. Update the tag, commit, and checksums in `upstream/UPSTREAM.json` and in this file
   (`shasum -a 256`).
3. Run `python -m sdc_cdm.cdm.render_ddl` from `src/python` (or with it on `PYTHONPATH`). If a rule
   raises, review the upstream change and update `render_ddl.py` deliberately.
4. Review `git diff database/schemas/omop/ddl` as a schema change, then run `python -m pytest`.
   Update the statement counts in `test_sqlscript.py` and the key counts in `test_omop_vendor.py`
   if upstream changed them.
5. The OMOP manifest entries are immutable (`reapply_on_change: false`), so existing databases need
   the documented upgrade step; update it for the new release.
