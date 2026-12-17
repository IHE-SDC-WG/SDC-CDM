# Notebooks

Three thin notebooks that drive the `sdc-cdm` CLI end to end on demo data. They call CLI verbs
through `sdc_cdm.cli.main` and read results through a read-only `SQLiteBackend`; none of them
carries import logic of its own. CI executes all three, in order, in the `notebooks` job.

| Notebook | What it shows |
|---|---|
| `01_quickstart.ipynb` | Builds `public/sdc_cdm.db` from nothing: `build` → `vocab load` → `dict load` → `constants resolve` → `maps build` → `intake ingest` → `intake load` → `bridge` → `validate` → `export` (to `out/omop-csv/`). |
| `02_provenance_walk.ipynb` | Follows one bridged measurement back through `naaccr.value_event`, `naaccr.naaccr_value`, the note and report links, and the envelope to the retained HL7 bytes, marks the source OBX segment, and lists the message's parse diagnostics. |
| `03_concept_map_coverage.ipynb` | Concept-map coverage by mapping layer and dictionary section, from `maps coverage`, the `naaccr.concept_map_coverage` view, and `validate`'s coverage checks. |

Run them in order: 01 builds the database that 02 and 03 read. Rerunning 01 deletes and rebuilds
only its own outputs (`public/sdc_cdm*.db` and `out/omop-csv/`).

## Demo data

The notebooks run offline from a clean checkout:

- **Vocabulary:** `sample_data/demo-vocab/`, a small synthetic extract in the Athena layout. It is
  not Athena data.
- **NAACCR dictionary:** the 12-item test fixture in `sample_data/test-fixtures/naaccr-dict/csv/`,
  instead of `sdc-cdm dict fetch` (which needs a SEER\*API key).
- **Messages:** the HL7 files in `sample_data/naaccr_v2/`.

The resulting counts show the shape of each report, not real coverage. For a real build, see the
command sequence under "Verification" in `docs/REBUILD_PLAN.md`.

## Install

From the repository root, in a Python 3.11+ environment:

```bash
pip install -e ".[notebooks]"
pip install jupyterlab   # optional, for interactive use
```

The install must be editable (`-e`): the CLI finds `database/` and its seed files relative to the
installed package, and the notebooks' first cell checks that it resolves to this checkout.

## Run

Interactively, open the notebooks in JupyterLab or VS Code and run all cells.

Headless, the way CI does, from this directory:

```bash
jupyter execute --timeout=600 01_quickstart.ipynb 02_provenance_walk.ipynb 03_concept_map_coverage.ipynb
```

Any failing cell, including a failing `validate` check or a broken provenance round trip, makes the
command exit non-zero. Commit notebooks without outputs; `src/python/tests/test_notebooks.py`
checks this.

## Browse the database: `serve_db.py`

`serve_db.py` serves `public/` over HTTP with CORS enabled, so
[Datasette Lite](https://lite.datasette.io/) can open the database files in the browser. Run it
from this directory after `01_quickstart.ipynb`:

```bash
python serve_db.py
```

It prints a Datasette Lite URL that opens all five attached schema files (`sdc_cdm.etl.db`,
`sdc_cdm.intake.db`, `sdc_cdm.omop.db`, `sdc_cdm.naaccr.db`, `sdc_cdm.sdc.db`) at once. The
logical model behind them is described in `database/SCHEMA_ARCHITECTURE.md`. Stop the server with
Ctrl+C.
