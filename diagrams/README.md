# Diagrams

Mermaid sources for the data model and its data flows. `.mmd` source only — no rendered images are
committed. GitHub renders `.mmd` files natively; you can also paste one into
[mermaid.live](https://mermaid.live).

## `three-schema/`: current project model

Matches the design in [../database/SCHEMA_ARCHITECTURE.md](../database/SCHEMA_ARCHITECTURE.md).
The directory name predates the `intake` and `etl` schemas and is retained to avoid breaking links.

| File | Covers |
| --- | --- |
| [`three-schema-data-flow.mmd`](three-schema/three-schema-data-flow.mmd) | High-level clinical data flow through the three core schemas, with `intake` and `etl` as supporting context. Start here. |
| [`three-schema-overview.mmd`](three-schema/three-schema-overview.mmd) | Entity-relationship orientation map across all five schemas. Key tables only. |
| [`naaccr.mmd`](three-schema/naaccr.mmd) | All 24 `naaccr` tables: versioned dictionary, staging catalog, concept maps, captured values, report versions, bridge provenance. |
| [`sdc.mmd`](three-schema/sdc.mmd) | All 10 `sdc` tables: form design, template instances, `sdc_report`, `sdc_form_answer`, note links, specimens. |
| [`naaccr-sdc-to-omop-bridge.mmd`](three-schema/naaccr-sdc-to-omop-bridge.mmd) | The `naaccr` + `sdc` → stock OMOP transform: what it reads, what it writes, and the guards. |

## `original-omop/` — upstream reference

Stock, unmodified OMOP CDM v5.4 (37 tables), as a full ERD plus five by-domain views.
**Do not edit these** — they document upstream OHDSI, not this project. The `omop` schema is
deliberately vanilla, so these stay accurate as-is.

## Conventions

- **Flowchart arrows carry meaning.** Solid arrows show data being written, read, or transformed.
  Dotted arrows show logical identity or provenance links that are not enforced cross-schema foreign
  keys, or mark a current system boundary.
- **Line style carries meaning.** Solid (`||--o{`) is an enforced foreign key. **Dotted
  (`||..o{`) is a logical pointer or key join with no enforced FK.** Every cross-schema link is
  dotted: this model has no crosswalk table and adds no columns to OMOP core, so those
  relationships exist only as join keys. The concept maps are dotted for a second reason — they
  are version-independent (keyed on `item_num` alone), so they cannot carry a composite FK to the
  version-scoped `naaccr_item`.
- **Entity names are UPPERCASE.** In single-schema diagrams they are bare table names; in
  mixed-schema diagrams they are prefixed with the owning schema (`NAACCR_VALUE`, `SDC_REPORT`,
  `OMOP_NOTE`).
- **PK-only stub entities** appear where a diagram needs to show a link to a table another file
  owns. Attribute types mirror the SQLite DDL (`INTEGER` / `TEXT` / `REAL`).
- Mermaid gotcha: a comment line containing only `%%` is a parse error, and comments must come
  *after* the `erDiagram` line, not before it.

## Keeping these current

**These diagrams are hand-maintained; there is no generator.** Update them in the same commit as
the DDL. CI checks only part of them: `../src/python/tests/test_diagrams.py` compares the tables,
columns, and column types in `naaccr.mmd` and `sdc.mmd` with a fresh SQLite build. Nothing checks
key markers, relationships, or the other diagrams.

Source of truth is the **SQLite** DDL. Each schema's tables are in one file, except `naaccr`,
which has two:

- `../database/schemas/etl/ddl/sqlite/1_etl_sqlite_ddl.sql`
- `../database/schemas/intake/ddl/sqlite/1_intake_sqlite_ddl.sql`
- `../database/schemas/naaccr/ddl/sqlite/1_naaccr_sqlite_ddl.sql`
- `../database/schemas/naaccr/ddl/sqlite/3_naaccr_report_version_sqlite.sql` (report groups, report versions, condition and episode provenance)
- `../database/schemas/sdc/ddl/sqlite/1_sdc_sqlite_ddl.sql`
- `../database/schemas/omop/ddl/sqlite/1_OMOPCDM_sqlite_5.4_ddl.sql`
- `../database/etl/sqlite/1_person_and_period.sql` through `4_condition_and_episode.sql` (the bridge, in manifest order)

SQL Server and SQLite implement the same logical model. Type and identity syntax differ by dialect.

To check your edits parse before committing (one-off, adds no project dependency). Keep the
version pin: Mermaid 12 draws some dotted lines as solid, which changes their meaning.

```bash
for f in diagrams/three-schema/*.mmd; do
  npx -y @mermaid-js/mermaid-cli@11.17.1 -i "$f" -o "/tmp/$(basename "$f").svg" || echo "FAIL $f"
done
```
