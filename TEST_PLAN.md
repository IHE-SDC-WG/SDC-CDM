# SDC-CDM Test Plan

Tracking issue: [#82 — Create ETL Tests](https://github.com/IHE-SDC-WG/SDC-CDM/issues/82)

This is a TDD-style catalog of the tests this repo should have. Each test has an ID so it
can be referenced from PRs and checked off as it is implemented. Status legend:
`[x]` implemented, `[ ]` not currently implemented, `(blocked)` waiting on a missing
fixture or feature inside the current scope, `(roadmap-blocked)` waiting on an item in
[`docs/ROADMAP.md`](docs/ROADMAP.md) and not expected to run until that item is built,
`(coverage regression)` previously implemented but removed, and `(retired)` no longer
applicable.

## Architecture under test

Data flows through five logical schemas (see `database/SCHEMA_ARCHITECTURE.md`):

```
HL7v2 / FHIR / SDC XML / CCDA / NAACCR XML          (Import layer)
        │
        ├─► intake.*                                 (source identity + immutable payload)
        ├─► naaccr.naaccr_value                     ("To NAACCR": raw captured answers)
        ├─► sdc.sdc_report                          (eCP report metadata)
        └─► sdc.sdc_form_answer, sdc.template_*     (SDC XML forms and answers)
        │
        ▼  sdc-cdm bridge: database/etl/{sqlite,sqlserver}/ in manifest order (Phase 4)
   omop.person, observation_period, cdm_source, note, measurement, observation,
   condition_occurrence, episode, episode_event     ("To OMOP": vanilla CDM 5.4)

etl.schema_migration + etl.run                      (build and run provenance)
```

"To NAACCR" tests therefore assert on `intake.*`, `naaccr.*`, and `sdc.*` after an import;
"To OMOP" tests assert on `omop.*` after running the bridge ETL. The SDC XML form tables
carry their own answer values; eCP answer values remain in `naaccr.naaccr_value`.

`sdc-cdm bridge` runs the manifest's ordered `bridge` entries,
`database/etl/<dialect>/1_person_and_period.sql` through `4_condition_and_episode.sql`.
Script 2 combines selected reports into one note per group and records contributors
in `sdc.note_report`. Supersession of a bridged group runs the full bridge atomically with
selection. `sdc-cdm validate` runs the `validate` entry, `9_validate.sql`, and judges its checks.
Phase 4.5 retired the pre-rebuild `1_naaccr_sdc_to_omop.sql` and its validation script; every
bridge test now runs the manifest scripts.

## Folder layout

```
src/csharp/SdcCdm.Sdc.Tests/   IMP-SDC-*
src/python/tests/    MANIFEST-*, BUILD-*, IMP-HL7-*, INT-*, MAPS-*, OMOP-*, BRIDGE-*, CSV-*, schema tests
tools/tests/         OMOP-01 attached-database layout test (pytest)
contracts/golden/    frozen importer outputs
sample_data/         single source of truth for fixtures (see Cleanup)
```

## Conventions

- Python database tests build a fresh throwaway SQLite control database through the manifest;
  no test depends on another test's database.
- C# SDC tests use a fresh in-memory `SdcSqliteStore`.
- Fixtures should live in `sample_data/` only. The remaining C# test fixture copy is tracked by
  CLEAN-01 below.
- Import tests must assert on **row contents**, not just "ran without throwing" — the
  focused SDC importer tests are the floor, not the bar.
- Each ETL test that mutates state gets a matching **idempotency** test (run twice,
  same row counts).

---

## 1. Import tests

### 1.1 HL7v2 (NAACCR Vol V) (Python intake and loader)

Fixtures: synthetic `sample_data/naaccr_v2/two-obr-synthetic.hl7` plus the committed
`sample_data/naaccr_v2/24-11-000312-2.txt.hl7` and `obx-Adrenal.hl7` profiles.

- [x] **IMP-HL7-01** Intake and load complete on both committed Vol V profiles and the
  synthetic two-OBR message. Raw bytes remain available after a failed parse.
- [x] **IMP-HL7-02** PID creates one authority-qualified `intake.patient` identity with
  source identifier, birth date components, and source gender. OMOP `person` mapping is Phase 4.1
  (OMOP-11, BRIDGE-04).
- [x] **IMP-HL7-03** Each OBR creates its own `sdc.sdc_report` with accession and LOINC;
  the narrative OBR and synoptic OBR remain distinct and have ordered envelope provenance.
- [x] **IMP-HL7-04** Each logical answer yields one `naaccr.naaccr_value` row with the right
  full OBX-3.1 `ecp_code`, NULL `item_num`, `obx_sub_id`, `value_code`/`value_num`/`value_text`, `report_accession`, and
  the originating `sdc_report_id`. CWE plus numeric/text OBX components sharing OBX-4 are
  combined. A missing OBR-3 accession is stored as NULL (not `''`).
  *(coverage regression: Phase 0 deleted `SdcImporterTests.cs` and the C# HL7 importer.)*
- [x] **IMP-HL7-05** The eCP path does not create `sdc.sdc_form_answer`, `template_sdc`, or
  `template_instance` rows; those tables are reserved for SDC XML form intake.
  *(coverage regression: Phase 0 deleted `SdcImporterTests.cs` and the C# HL7 importer.)*
- [x] **IMP-HL7-06** Re-importing identical bytes marks the inbound message as a duplicate
  and skips loading its reports and values. Corrected bytes with the same accession remain
  separate intake events; repeat accession and LOINC carry report-level duplicate provenance.
- [x] **IMP-HL7-07** *(regression, review finding #5)* An OBX-3 question identifier that is
  not a CAP eCC/eCP code (e.g. a LOINC code) is either imported or rejected **with a
  logged warning** so an answer is not silently omitted from `naaccr.naaccr_value`.
- [x] **IMP-HL7-08** Malformed message records a failed parse and diagnostic without
  a half-written report; exact raw bytes remain stored.
- [x] **IMP-HL7-09** Units on numeric OBX values land in `value_unit_source`.

### 1.1a Intake contract (Python `hl7v2` and `intake`)

Fixtures: the same three `sample_data/naaccr_v2/` messages, plus stub parsers for inputs
the HL7 parser cannot produce.

- [x] **INT-01** Every committed `sample_data/naaccr_v2/*.hl7` message parses to
  schema-valid envelopes that are a serialization fixed point, and the synthetic two-OBR
  envelopes equal their goldens byte for byte. Stored `inbound_envelope.envelope_json` is the
  canonical serialization.
  `test_every_committed_fixture_parses_to_schema_valid_fixed_point`,
  `test_synthetic_two_obr_envelopes_match_goldens_and_schema`,
  `test_exact_bytes_envelopes_duplicate_flag_and_diagnostics`.
- [x] **INT-02** Partial dates keep year, month, day, hour, minute, or second precision
  and any source offset; an invalid date becomes NULL with an `INVALID_DATE` diagnostic.
  `test_dates_preserve_precision_and_offset`, `test_invalid_date_is_null_and_diagnostic`.
- [x] **INT-03** Provenance walk: a `naaccr_value` row and a narrative `sdc_report` row
  join on `inbound_envelope_id` through `intake.inbound_envelope` to an
  `inbound_message.raw_blob` that contains the originating OBX bytes. No loaded row has a NULL
  `inbound_envelope_id`, and the `envelope_load` / `envelope_value` ledger agrees on both dialects.
  `test_provenance_walks_from_rows_to_originating_raw_bytes`,
  `test_sqlserver_two_obr_and_19_value_load`.
- [x] **INT-04** Identical bytes are stored again with `first_seen_inbound_message_id` and a
  `DUPLICATE_BYTES` diagnostic, and loading them writes no report or value.
  `test_exact_bytes_envelopes_duplicate_flag_and_diagnostics`,
  `test_two_reports_narrative_values_provenance_and_duplicate_bytes`.
- [x] **INT-05** The same source patient ID under two assigning authorities yields two
  `intake.patient` rows. `test_patient_key_is_authority_qualified`.
- [x] **INT-06** Any parser exception lands the message as `failed` with a `PARSE_FAILED`
  diagnostic and intact raw bytes; exceptions other than `ValueError` are then re-raised.
  `test_failed_parse_keeps_raw_bytes`, `test_unexpected_parser_exception_is_recorded_then_raised`.
- [x] **INT-07** `schema_id_number` resolves when complete NAACCR item inputs match one exact
  selection rule. Otherwise it is NULL with one `STAGING_SCHEMA_UNRESOLVED` diagnostic per
  envelope that has values; HL7 eCP input always takes this path.
  `test_staging_schema_resolves_from_complete_item_inputs`,
  `test_staging_schema_is_null_with_diagnostic_for_hl7_ecp_input`.

### 1.1b Advisory HL7 data quality (#158)

- [x] **IMP-HL7-10** Store applicable offline findings with the rule ID, field, source line
  when available, and upstream severity. Upstream errors and warnings are ETL warnings.
  Store upstream information as `info` with its severity in the detail. Intake and load tests
  assert persisted diagnostics and report and value counts.
- [x] **IMP-HL7-11** Exercise broken parent-link syntax, a missing prior answer, eCP repeat
  numbering and coding, mismatched order IDs, conflicting statuses, impossible date order,
  and repeated OBX identifiers with missing sub-IDs. The historical 19-value and 27-value
  fixtures still load. Reordered CAP metadata still yields the same template and answer count.
- [x] **IMP-HL7-12** Accept both Vol V declarations and omitted MSH-21. Keep the undeclared
  two-OBR goldens byte-identical. Warn on unknown standalone declarations and exercise the
  upstream LRI profile syntax, type, composition, and ballot-conflict checks. Verify one
  header finding across two OBRs, correct routing of the second report's finding, preservation
  of MSH-21 past 255 characters, and successful load when advisory validation cannot finish.
- [x] **IMP-HL7-13** Compare dates with their UTC offsets for modern LRI as well as Vol V,
  keeping upstream's invalid-date findings. Refuse an eCP repeat suffix larger than the segment
  count before validation, recording `HL7_VALIDATION_UNAVAILABLE`. When CAP metadata is out of
  position, record one set of eCP findings from the LOINC-based recheck and keep the
  metadata-order warning.

The catalog below is pinned to ruleset `LRI-NAACCR-E6-2026-05-v2` at commit `6edab843`.
Modern LRI declares the NAACCR component by name or OID. A declaration containing other
recognized LRI components still gets the MSH-21 checks. Vol V and undeclared messages get
the listed subset when the source fields establish the condition. Optional registry-content
checks require a separate decision about reference data and network use. The CDM diagnostic
column lists existing checks and calls out overlaps where coverage differs.
[Upstream rule catalog](https://github.com/IHE-SDC-WG/LRI-Validator/blob/6edab843f24ceb5ca15e6b58b15010c77507b509/src/lri_validator/catalog.json)

| Rule | Message family | ETL disposition | Existing CDM diagnostic or check |
|---|---|---|---|
| `INPUT-001` | All input families | Parser rejection, or `HL7_VALIDATION_UNAVAILABLE` if only the advisory validator rejects the input boundary. | `PARSE_FAILED` for a CDM framing or input rejection. |
| `ER7-001` | Modern LRI | Advisory warning. | `PARSE_FAILED` when CDM also fails to parse. |
| `LRI-13` | Modern LRI | The CDM framing/parser gate enforces the separator before advisory checks run. | `PARSE_FAILED` for an unsupported separator. |
| `LRI-14` | Modern LRI | Advisory warning. | None. |
| `LRI-15` | Modern LRI | The CDM parser gate enforces message identity before advisory checks run. | `PARSE_FAILED` for an unsupported message type. |
| `LRI-16` | Modern LRI | Advisory warning. | None. |
| `LRI-11` | LRI-style MSH-21 | Advisory warning. | None. |
| `LRI-2` | LRI-style MSH-21 | Advisory warning. | None. |
| `LRI-3` | LRI-style MSH-21 | Advisory warning. | None. |
| `LRI-NAACCR-PROFILE` | LRI-style MSH-21 | Advisory warning. | None. |
| `DRAFT-CONFLICT-01` | LRI-style MSH-21 | Advisory info. The accompanying `LRI-11` is a warning. | None. |
| `STRUCTURE-001` | Modern LRI | Advisory warning. | `PARSE_FAILED` for a missing MSH, PID, or OBR. |
| `DSC-001` | Modern LRI | Advisory warning. | None. |
| `FIELD-R` | Modern LRI | Advisory warning. | `PARSE_FAILED` for a missing usable PID-3 identifier. |
| `COMPONENT-R` | Modern LRI | Advisory warning. | None. |
| `COMPONENT-X` | Modern LRI | Advisory warning. | None. |
| `FIELD-RE` | Modern LRI | Advisory warning. | None. |
| `CARDINALITY-001` | Modern LRI | Advisory warning. | None. |
| `SETID-001` | Modern LRI | Advisory warning. | None. |
| `LRI-23` | Modern LRI, Vol V, undeclared | Advisory warning. When a single OBR belongs to the ORC and both placer IDs are comparable. | None. |
| `LRI-24` | Modern LRI, Vol V, undeclared | Advisory warning. When a single OBR belongs to the ORC and both filler IDs are comparable. | None. |
| `LRI-25` | Modern LRI | Advisory warning. | None. |
| `LRI-28` | Modern LRI | Advisory warning. | None. |
| `LRI-33` | Modern LRI, Vol V, undeclared | Advisory warning. When comparable OBR-8 precedes OBR-7, compared with UTC offsets. | None. |
| `LRI-34` | Modern LRI | Advisory warning. | None. |
| `STATUS-001` | Modern LRI, Vol V, undeclared | Advisory warning. When populated and recognized OBR-25 and OBX-11 codes conflict. | None. |
| `DATE-001` | Modern LRI, Vol V, undeclared | Advisory warning. For impossible order of comparable OBR or specimen dates, compared with UTC offsets. Modern LRI also keeps upstream's invalid-date findings and the SPM-17 checks against OBR-7 and OBX-14. | `INVALID_DATE` for invalid dates in fields CDM extracts. |
| `OBR4-001` | Modern LRI | Advisory warning. | None. |
| `STYLE-001` | Modern LRI | Advisory warning. | None. |
| `STYLE-002` | Modern LRI | Advisory warning. | None. |
| `NARRATIVE-001` | Modern LRI | Advisory warning. | None. |
| `OBX4-001` | Modern LRI, Vol V, undeclared | Advisory warning. When repeated non-metadata OBX-3 identifiers lack OBX-4. | `REPEATED_OBX_COMPONENT` covers a different case, repeated normalized components of one value. |
| `ECP-001` | Modern LRI, Vol V, undeclared | Advisory warning. For full CAP eCP identifiers and coding systems. | `NON_CAP_IDENTIFIER` for unsupported OBX-3 question codes. |
| `ECP-002` | Modern LRI, Vol V, undeclared | Advisory warning. For full CAP eCP repeat suffixes and coding. A suffix larger than the segment count yields `HL7_VALIDATION_UNAVAILABLE` instead. | None. |
| `ECP-003` | Modern LRI, Vol V, undeclared | Advisory warning. For full CAP eCP parent-link syntax and references to prior answers. | None. |
| `DEPRECATED-001` | Modern LRI | Advisory warning. | None. |
| `LRI-NAACCR-01` | Modern LRI | Advisory warning. | None. |
| `LRI-NAACCR-02` | Modern LRI | Advisory warning. | None. |
| `LRI-NAACCR-03` | Modern LRI | Advisory warning. | None. |
| `LRI-NAACCR-04` | Modern LRI | Advisory warning. | None. |
| `LRI-NAACCR-05` | Modern LRI | Advisory warning. | None. |
| `LRI-NAACCR-06` | Modern LRI | Advisory warning. | None. |
| `HD04-001` | Modern LRI | Advisory warning. | None. |
| `LRI-NAACCR-07` | Modern LRI | Advisory warning. | None. |
| `LRI-NAACCR-08` | Modern LRI | Advisory warning. | None. |
| `SPM9-001` | Modern LRI | Advisory warning. | None. |
| `CONTENT-EXTRACT-01` | Optional registry content | Outside automatic intake. | None. |
| `CONTENT-SITE-01` | Optional registry content | Outside automatic intake. | None. |
| `CONTENT-COMBO-01` | Optional registry content | Outside automatic intake. | `STAGING_SCHEMA_UNRESOLVED` covers absence of a unique local staging match. |
| `CONTENT-COMBO-02` | Optional registry content | Outside automatic intake. | None. |
| `CONTENT-COMBO-03` | Optional registry content | Outside automatic intake. | None. |
| `CONTENT-FIELD-01` | Optional registry content | Outside automatic intake. | None. |
| `CONTENT-FIELD-02` | Optional registry content | Outside automatic intake. | None. |
| `CONTENT-FIELD-03` | Optional registry content | Outside automatic intake. | None. |
| `CONTENT-HEME-01` | Optional registry content | Outside automatic intake. | None. |
| `CONTENT-HEME-02` | Optional registry content | Outside automatic intake. | None. |
| `CONTENT-RECODE-01` | Optional registry content | Outside automatic intake. | None. |
| `CONTENT-RECODE-02` | Optional registry content | Outside automatic intake. | None. |
| `CONTENT-DICT-01` | Optional registry content | Outside automatic intake. | Bridge checks item numbers against the local dictionary. |
| `CONTENT-MPH-01` | Optional registry content | Outside automatic intake. | None. |
| `CONTENT-API-01` | Optional registry content | Outside automatic intake. | None. |

### 1.2 HL7 FHIR (CPDS bundles and mCODE) — *(roadmap-blocked: FHIR intake)*

> The C# FHIR importer was removed in Phase 0 and no FHIR parser exists. These rows keep the
> intended coverage. They were written against the pre-rebuild tables, so when FHIR intake is
> built (`docs/ROADMAP.md`, "FHIR intake and export") they are retargeted at the canonical
> envelope and `intake load`, the same boundary as IMP-HL7 and INT.

Fixtures: `sample_data/fhir/Bundle-CPDSBundleA.json`, `Bundle-CPDSBundleB.json`;
mCODE example bundles (patient + staging + tumor marker) to be added under
`sample_data/fhir/mcode/` from the [mCODE IG](https://hl7.org/fhir/us/mcode/) examples.

- [ ] **IMP-FHIR-01** *(roadmap-blocked)* Import of a CPDS bundle completes and creates one `sdc.sdc_report`
  per DiagnosticReport/Composition.
- [ ] **IMP-FHIR-02** *(roadmap-blocked)* Patient resource maps to one `person` (no duplicate person on
  re-import of a bundle referencing the same patient).
- [ ] **IMP-FHIR-03** *(roadmap-blocked)* Each Observation in the bundle produces an answer row with the correct
  question identifier and value (coded → code, quantity → number + unit, string → text).
- [ ] **IMP-FHIR-04** *(roadmap-blocked)* Observation `hasMember`/section grouping is preserved as SDC
  section/parent context in `sdc_form_answer`.
- [ ] **IMP-FHIR-05** *(roadmap-blocked)* A bundle with an unsupported resource type is skipped gracefully with
  a warning, not a crash.
- [ ] **IMP-FHIR-06** *(roadmap-blocked)* Invalid JSON / non-Bundle input produces a clear error and no writes.

mCODE IG bundles (profiles the importer should recognize by `meta.profile` and map to the
same canonical NAACCR + SDC shape):

- [ ] **IMP-FHIR-07** *(roadmap-blocked)* Import an mCODE patient bundle: `CancerPatient` maps to one `person`
  and a `PrimaryCancerCondition` Condition produces a report/answer row carrying the
  primary-site and histology codings (ICD-O-3 topography/morphology → the corresponding
  NAACCR items, e.g. 400/522).
- [ ] **IMP-FHIR-08** *(roadmap-blocked)* mCODE staging observations (`TNMStageGroup`,
  `TNMPrimaryTumorCategory`, `TNMRegionalNodesCategory`, `TNMDistantMetastasesCategory`)
  map to the matching NAACCR staging items in `naaccr_value`, preserving clinical vs.
  pathologic distinction from the profile/method.
- [ ] **IMP-FHIR-09** *(roadmap-blocked)* `TumorMarkerTest` observations import as answer rows with coded or
  quantity values typed correctly (mirrors IMP-FHIR-03 for the mCODE profile).
- [ ] **IMP-FHIR-10** *(roadmap-blocked)* mCODE `HumanSpecimen` resources referenced by observations land in
  `sdc.sdc_specimen` / `observation_specimens` with the specimen linkage intact.
- [ ] **IMP-FHIR-11** *(roadmap-blocked)* A bundle mixing mCODE-profiled and unprofiled resources imports the
  recognized profiles and logs (not crashes on) the rest — profile detection is per
  resource, not per bundle.
- [ ] **IMP-FHIR-12** *(roadmap-blocked)* Equivalence: an mCODE bundle and a CPDS bundle describing the same
  case converge to equivalent `naaccr_value` rows where their data elements overlap
  (companion to NAACCR-02).

### 1.3 SDC XML form submissions — `XmlFormImporter.ProcessXmlForm`

Fixtures: `sample_data/sdc_xml/ADRENAL_GLAND.xml`, templates in `sample_data/sdc_templates/`

> The importer hand-parses SDC XML with `XElement` and handles a tested subset of the SDC
> item model. Section 7 proposes a broader differential test against the official IHE SDC
> object model (`SDC.Schema`).

- [x] **IMP-SDC-01** Import completes without error on a valid submission package (exists as smoke test).
- [x] **IMP-SDC-02** Template metadata (name, version, instance GUID) lands in
  `sdc.template_*`.
- [x] **IMP-SDC-03** Every selected list item and every supported typed response in the XML
  produces a `sdc_form_answer`, with its value and units retrievable.
- [x] **IMP-SDC-04** Unanswered direct response children do not produce value rows.
- [x] **IMP-SDC-05** Importing a template FDF (`ImportTemplate`) then a matching submission
  links the instance to the template.
- [ ] **IMP-SDC-06** Re-import of the same submission package is detected (duplicate
  instance GUID) rather than duplicated.

#### CAP template row-data CSV

- [x] **IMP-SDC-CSV-01** Re-importing `TemplateHistory-small.csv` preserves both item row IDs,
  the parent link, and the item count.
- [x] **IMP-SDC-CSV-02** A child-only import attaches to an existing parent in the same
  template. If historical rows share that CKey, it uses the lowest matching row ID.
- [x] **IMP-SDC-CSV-03** Two versions of the same template can share question and parent CKeys,
  with separate item rows and within-version parent links. This follows the NAACCR forms
  generator's versioned form IDs and item-number-based question IDs.
  [Form builder](https://github.com/IHE-SDC-WG/NAACCR-SDC-Forms/blob/b118e7505685f9fe13ed1f342893cef44a7497bf/src/NaaccrSdc.Core/NaaccrFormBuilder.cs#L43-L97)
- [x] **IMP-SDC-CSV-04** A child seen before its parent, in the same file or an earlier
  import, is linked once the parent has a row. No item rows are added and existing parent
  links are left alone. Item lookups use an index on `(template_sdc_id, template_item_sdcid)`.

### 1.4 NAACCR XML (Python intake and loader)

Fixtures: `sample_data/naaccr_xml/*.xml`, with item definitions from
`sample_data/test-fixtures/naaccr-xml-items/`. Tests are in `test_naaccr_xml.py`.

- [x] **IMP-NXML-01** Each tumor gives one envelope that matches its golden, one report, and its
  value rows with an item number and envelope link. Two tumors give two episode keys under one
  patient, every patient in the file loads, and a resend or second `bridge` run changes nothing.
  `test_fixtures_match_their_goldens`, `test_files_load_with_provenance_and_reach_omop`.
- [x] **IMP-NXML-02** Items map through `naaccr.naaccr_item` xml_id. An unknown item and a dictionary
  version mismatch each give exactly one diagnostic.
  `test_unknown_item_and_version_mismatch_give_one_diagnostic`.
- [x] **IMP-NXML-03** Names and Social Security numbers appear in `intake.inbound_message.raw_blob`
  and nowhere else: not in another column, a diagnostic, CLI output, or the export.
  `test_cli_run_keeps_identifiers_in_the_raw_message_only`.
- [x] **IMP-NXML-04** A changed resend of a tumor becomes an unselected report version.
  `test_changed_resend_is_an_unselected_version`.
- [x] **IMP-NXML-05** A tumor without a full report date loads with the rest of its file. `bridge` then
  fails and names the patient. `test_undated_tumor_loads_and_the_bridge_names_it`.

#### Opt-in: synthetic files at volume

These are not CI-gated. Run them with `python -m pytest -m synthetic` after fetching the files and
the dictionary (see the README); otherwise they skip. They cover two 1,000-tumor NAACCR 25 files, or
the file named by `SDC_CDM_NAACCR_XML`, on SQLite. Tests are in
`synthetic/test_synthetic_naaccr_xml.py`, which reads the expected rows without the parser.

- [x] **IMP-NXML-SYN-01** Every `Patient` and `Tumor` in the file has its patient, envelope, and
  episode key. `test_every_patient_and_tumor_loads`.
- [x] **IMP-NXML-SYN-02** Every `Item` is a row with exactly the file's value, a withheld
  confidential item, or an unknown or retired item with a diagnostic.
  `test_every_item_is_a_matching_row_or_a_diagnostic`.
- [x] **IMP-NXML-SYN-03** Loading the same file again adds no rows.
  `test_loading_the_same_file_twice_adds_no_rows`.
- [x] **IMP-NXML-SYN-04** The bridge runs, a second run changes nothing, and every `validate` check
  passes except coverage, which is printed. `test_bridge_runs_and_reruns`.
- [x] **IMP-NXML-SYN-05** With `SDC_CDM_NAACCR_XML` set, a failed assertion, exception, setup, or
  teardown shows no value from the file. This one runs in CI, on a made-up failing suite.
  `test_synthetic_privacy.py`: `test_own_file_failures_show_no_values`,
  `test_sample_failures_keep_their_tracebacks`.

### 1.5 CCDA — *(roadmap-blocked: importer not implemented)*

- [ ] **IMP-CCDA-01** *(roadmap-blocked)* Import a CCDA document; patient + report + answers assertions
  mirroring 1.1/1.2. Needs a fixture in `sample_data/ccda/`.

---

## 2. ETL "To NAACCR" tests

These verify that **every import source converges to the same canonical NAACCR + SDC
shape**, so the OMOP bridge only has to be tested once. FHIR and CCDA checks are outside
Phase 4.

- [x] **NAACCR-01** *(from HL7v2)* Importing `obx-Adrenal.hl7` yields the expected
  `naaccr_value` rows, including grouped code/number and code/text answers, source units,
  OBX-14 dates, and OBX-4 sub-IDs.
  *(coverage regression: Phase 0 deleted `SdcImporterTests.cs` and the C# HL7 importer;
  the expected rows remain frozen under `contracts/golden/`.)*
- [ ] **NAACCR-02** *(roadmap-blocked; from FHIR)* Importing the CPDS bundle for the same case yields
  equivalent `naaccr_value` rows to NAACCR-01 where items overlap.
- [ ] **NAACCR-03** *(from SDC XML; out of scope)* Importing `ADRENAL_GLAND.xml` retains CAP
  question identifiers such as `2129.1000043` in `ecp_code`. CKey-to-NAACCR mapping belongs
  outside this project, so no crosswalk, mapping seed, or mapping fixture is added here;
  verified `item_num` values arrive only from external preprocessing.
- [ ] **NAACCR-04** *(roadmap-blocked; from CCDA)* Same golden comparison once the importer exists.
- [x] **NAACCR-05** *(Phase 4.5, `validate`)* Dictionary integrity: every non-NULL `naaccr_value.item_num` written by any
  importer exists in `naaccr.naaccr_item` (or is explicitly reported as unmapped);
  `ecp_code` rows cannot join by their numeric prefix. `validate` counts
  `item_numbers_not_in_dictionary` as coverage, and its route checks fail any CKey row that carries
  a map's concept. `naaccr_value` takes exactly one of `item_num` and `ecp_code`.
  `test_validate.py`: `test_unknown_items_and_unmapped_pairs_are_counted_and_fail_only_by_threshold`;
  `test_concept_map_ddl.py`: `test_naaccr_value_takes_exactly_one_item_identifier`.
- [x] **NAACCR-06** *(Phase 4.5, `validate`)* Concept-map coverage: every item/value pair used
  by the fixtures has a row in `naaccr_concept_map` / `naaccr_value_concept_map`, or appears in
  the unmapped report — so bridge output never silently maps to concept 0 for known items.
  Unmapped `ecp_code` input is a supported case and is counted, not failed. `validate` counts
  unmapped CKey values, unmapped and other-domain items, and unmapped value codes against
  `validate_thresholds.csv`.
  `test_validate.py`: `test_unknown_items_and_unmapped_pairs_are_counted_and_fail_only_by_threshold`,
  `test_hl7_fixtures_flow_through_intake_bridge_and_validate_to_expected_omop_rows`.

---

## 3. ETL "To OMOP" tests

Target: the Phase 4 bridge scripts run by `sdc-cdm bridge` and the validation run by
`sdc-cdm validate` (see `docs/REBUILD_PLAN.md`, "OMOP breadth, domain-routed"). Every ID names its
runner test. Each ID names the Phase 4 child that owns it. Every Phase 4 check runs on SQLite and SQL Server and asserts equal behavior, not equal concept IDs.

- [x] **OMOP-01** *(4.5 retarget: layout only)* Attached-database layout
  (`tools/tests/test_three_schema_sqlite.py`: `test_sqlite_three_schema_layout`): OMOP tables
  carry **no** `sdc_*` columns. The bridge half retired with the pre-rebuild bridge; the runner
  tests below and OMOP-08 cover a seeded report producing OMOP rows.
- [x] **OMOP-02** *(4.2)* Selected narrative and synoptic reports in one report group combine
  into one `omop.note`, anchored to the synoptic report, with an `sdc.note_report` link to each
  contributing report. Constants are resolved and optional note fields stay NULL.
  `test_bridge.py`: `test_combined_note_and_every_contributor_recover_exact_message_bytes`,
  `test_note_anchor_text_and_date_precedence_and_unowned_notes`,
  `test_unusable_note_data_names_group_and_anchor_and_rolls_back`,
  `test_unchanged_non_ascii_note_rerun_does_not_issue_an_update`,
  `test_supersession_and_reconciliation_preserve_case_and_trailing_spaces`,
  `test_utf8_accession_byte_limit_is_checked_before_narrowing` (SQL Server UTF-8 database),
  `test_accession_less_reports_have_no_note_or_provenance_link`, `test_note_sql_loinc_sets_match_parser`.
- [x] **OMOP-03** *(4.3)* One `omop.measurement`/`observation` per answered item, with
  `*_source_value` = the full CAP code or verified NAACCR item number. For rows with
  `item_num`, the NAACCR source concept goes in `*_source_concept_id` and the standard target,
  or `0`, goes in `*_concept_id`. Rows with only `ecp_code` use zero in both slots. `*_event_id`
  points at the note, with the event field concept resolved from `field_note_note_id`.
  `test_bridge.py`: `test_values_route_to_their_domain_tables_with_both_concept_slots`,
  `test_ckey_values_are_kept_never_joined_by_prefix_and_counted`.
- [x] **OMOP-04** *(4.3)* Value typing: coded answers use the standard target from
  `naaccr_value_concept_map` in `value_as_concept_id`, or NULL when its target is zero, absent,
  or suppressed under #100; numeric → `value_as_number` + `unit_source_value` with
  `unit_concept_id` NULL; text → `observation.value_as_string`. One test per shape, using
  synthetic NAACCR input. Text over the OMOP column limit is cut and flagged.
  `test_bridge.py`: `test_coded_numeric_and_text_values_take_their_omop_shapes`,
  `test_over_length_text_is_cut_to_omop_limits_and_flagged`,
  `test_utf8_text_is_cut_on_character_boundaries_and_long_ckeys_fail` (SQL Server UTF-8 database).
- [x] **OMOP-05** *(regression, review finding #2a; 4.0/4.3 retarget)* Repeated reports do
  **not** fan out: measurement count equals the selected version's answer count, not N×M
  across retained versions sharing a group. The runner asserts it through version selection,
  and `validate` reconciles historical values against the rows they must not produce.
  `test_bridge.py`: `test_supersession_replaces_clinical_rows_and_an_unchanged_rerun_updates_nothing`.
- [x] **OMOP-06** *(regression, review finding #2b; 4.1–4.4 extend)* Idempotency: running the
  bridge repeatedly leaves row counts unchanged in every OMOP table it writes.
  `test_bridge.py`: `test_bridge_derives_person_period_and_source_and_reruns_unchanged`,
  `test_supersession_replaces_clinical_rows_and_an_unchanged_rerun_updates_nothing`,
  `test_unchanged_non_ascii_and_truncated_values_rerun_without_updates`.
- [x] **OMOP-06a** *(regression, pre-bridge duplicate double-counting; 4.3 keep)* When the same
  message is imported twice **before** the bridge runs, the re-import's rows do **not** bridge:
  measurement count equals the single-import count, not 2×.
  `test_bridge.py`: `test_exact_byte_resend_before_the_first_bridge_does_not_double_rows`.
- [x] **OMOP-06b** *(regression, empty-accession collisions; 4.5 retarget)* Accession-less reports
  (OBR-3 stored as NULL, and `''`) form no group and never bridge: no note is created and their
  values do not fan out. `validate` reports the exclusion count as
  `reports_excluded_accessionless` and `values_excluded`.
  `test_bridge.py`: `test_accession_less_reports_have_no_note_or_provenance_link`;
  `test_validate.py`: `test_validate_passes_and_reconciles_selected_historical_and_excluded_inputs`.
- [x] **OMOP-07** *(4.2; 4.3/4.4 extend)* Provenance walk: from any bridge-owned OMOP row,
  recover the note, its contributing `sdc_report` rows, their `inbound_envelope` rows, and the
  exact `raw_blob` bytes containing the originating OBX. Recover a NAACCR item name only for
  rows with `item_num`, with no stored cross-schema FK. Note-to-message and (4.3)
  measurement/observation-to-message walks are implemented, the latter through
  `naaccr.value_event`; 4.4 extends this to conditions and episodes, and dictionary names follow.
  `test_bridge.py`: `test_combined_note_and_every_contributor_recover_exact_message_bytes`,
  `test_late_complementary_report_keeps_note_id_and_reconciles_anchor_and_provenance`,
  `test_every_clinical_row_walks_to_its_exact_message_bytes`.
- [x] **OMOP-08** *(4.5)* End-to-end: HL7v2 fixture → intake → bridge → expected OMOP rows
  (golden-file comparison). Every `sample_data/naaccr_v2` fixture bridges, `validate` passes with
  the shipped thresholds, and the normalized rows equal `contracts/expected/naaccr_v2.omop.json`.
  That file stores surrogate IDs as ordinals and concepts as `vocabulary_id/concept_code`, so it
  pins no concept ID. The FHIR repeat is outside Phase 4.
  `test_validate.py`: `test_hl7_fixtures_flow_through_intake_bridge_and_validate_to_expected_omop_rows`.
- [x] **OMOP-09** *(regression, review finding #3; 4.5 retarget)* The SQL Server bridge and
  validation scripts only reference objects the manifest-built SQL Server DDL creates:
  `naaccr_concept_map`, `naaccr_value_concept_map`, and `local_concept_allocation` come from
  `2_naaccr_concept_maps_sqlserver.sql`, not from the excluded NAACCR2026 supplement. Every
  `test_bridge.py` and `test_validate.py` case runs all four bridge scripts (and
  `9_validate.sql`) on both dialects with no test-side table stubs, and the episode constants
  resolve without the supplement. `test_concept_map_ddl` pins the two-slot column contract and the
  `concept_map_coverage` and `value_code_collision` views in both dialects.
  `test_bridge.py`: `test_episode_constants_resolve_without_naaccr2026`;
  `test_vocab.py`: `test_bridge_and_validate_scripts_carry_no_concept_id_literals`.
- [x] **OMOP-10** *(regression, review finding #4; 4.5)* The validation SQL passes against a
  database produced by the shipped bridge on both dialects; its type-concept filters and
  expected tables (`episode`/`episode_event`) match what the bridge actually writes. Constants
  come from `etl.concept_constant` by name.
  `test_validate.py`: `test_validate_passes_and_reconciles_selected_historical_and_excluded_inputs`,
  `test_hl7_fixtures_flow_through_intake_bridge_and_validate_to_expected_omop_rows`.
- [x] **OMOP-11** *(4.1)* Person boundary: `omop.person` count equals `intake.patient` count,
  with `person_id = patient_id`; intake and load write zero `omop` rows; a second bridge run adds
  no rows. Linkage of notes, measurements, observations, conditions, and episodes to that
  `person_id` is checked by the phase that writes each table (OMOP-07, BRIDGE-11).
  `test_bridge.py`: `test_bridge_derives_person_period_and_source_and_reruns_unchanged`;
  4.4 conditions and episodes: `test_one_thin_condition_per_selected_group_with_a_primary_site`,
  `test_episodes_group_by_tumor_within_a_person_and_link_every_event`.
- [x] **OMOP-12** *(4.3–4.5)* Concept slots follow their OMOP contracts. Standard-target slots
  (`measurement_concept_id`, `observation_concept_id`, `condition_concept_id`,
  `value_as_concept_id`, `episode_concept_id`, `episode_object_concept_id`) contain only
  standard concepts when nonzero or non-NULL. Source slots may contain non-standard NAACCR
  concepts. Type and event-field slots hold their resolved constants. 4.3 checks measurement
  and observation slots in `test_bridge.py`:
  `test_values_route_to_their_domain_tables_with_both_concept_slots`. 4.4 checks condition and
  episode slots, including Condition-domain targets and `episode_event` field constants:
  `test_one_thin_condition_per_selected_group_with_a_primary_site`,
  `test_episodes_group_by_tumor_within_a_person_and_link_every_event`. 4.5 checks every owned
  row's slots in `validate` (`*_constant_slots`, `*_not_standard`, `*_route_mismatch`,
  `condition_target_mismatch`), and a non-standard target or a wrong type constant fails it:
  `test_validate.py`: `test_a_damaged_bridge_output_fails_and_names_the_check` (also a #100
  collision value or site recorded as mapped),
  `test_a_different_standard_target_in_the_same_domain_fails`.

### 3.1 Phase 4 bridge checks

Each check names its owning child issue under #94: 4.0 #141, 4.1 #142, 4.2 #143, 4.3 #144,
4.4 #145, 4.5 #146. #94 closes when every check passes on both
dialects.

- [x] **BRIDGE-01** *(4.0)* Backfill records version relationships for every loaded report
  without deleting source rows; the first version of each report type in a group is selected;
  a newer receipt alone does not change selection.
  `test_report_versions.py`: `test_loads_version_reports_and_keep_the_first_of_each_type_selected`,
  `test_backfill_replays_load_selection_without_rewriting_sources`,
  `test_backfill_names_reports_missing_source_links_and_writes_nothing`.
- [x] **BRIDGE-02** *(4.0)* Supersession rejects cross-group and cross-type pairs, cycles, and a
  second successor for the same predecessor, and writes nothing on rejection.
  `test_report_versions.py`: `test_invalid_supersessions_name_their_rule_and_change_nothing`,
  `test_supersession_chain_advances_selection_one_version_at_a_time`.
- [x] **BRIDGE-03** *(4.1)* `sdc-cdm bridge` executes the manifest's ordered bridge entries in
  one transaction; every `database/etl/<dialect>/*.sql` file is listed or excluded; a missing
  seed, constant, or built map exits non-zero before any write and names it; `etl.run` records
  both success and failure.
  `test_manifest.py`: `test_bridge_entries_are_ordered_and_every_etl_script_is_declared`,
  `test_an_undeclared_etl_script_is_rejected`; `test_bridge.py`:
  `test_missing_prerequisites_fail_before_any_write_and_are_named`,
  `test_a_later_script_failure_rolls_back_every_earlier_script`,
  `test_cdm_source_seed_defects_are_named`.
- [x] **BRIDGE-04** *(4.1)* `observation_period` follows the documented derivation order,
  records its derivation per row, and never pads; `cdm_source` comes from
  `database/seed/cdm_source.csv`; a year-only birth date yields `year_of_birth` with NULL month
  and day.
  `test_bridge.py`: `test_bridge_derives_person_period_and_source_and_reruns_unchanged`,
  `test_tracked_cdm_source_seed_is_the_synthetic_test_source`,
  `test_report_day_of_an_undated_value_bounds_the_period_and_dates_the_event` (4.3).
- [x] **BRIDGE-05** *(4.1)* A missing required birth year or clinical date fails the run, rolls
  back every derived change, and names the offending rows; no date is replaced with today's
  date.
  `test_bridge.py`: `test_missing_birth_year_or_clinical_date_rolls_back_and_names_rows`,
  `test_undated_values_use_their_report_day_or_fail_and_roll_back` (4.3).
- [x] **BRIDGE-06** *(4.2)* Narrative and synoptic reports sent in separate messages form one
  group and one note; a late narrative refreshes text and links without changing `note_id`.
  A narrative-only group also gets a note; a late synoptic moves its anchor and retains its ID.
  The same accession under another patient or sending facility forms a separate group.
  Supersession refreshes notes, links, and periods atomically; a failed refresh rolls back selection.
  `test_bridge.py`: `test_late_complementary_report_keeps_note_id_and_reconciles_anchor_and_provenance`,
  `test_same_accession_for_other_patients_or_facilities_gets_separate_notes`,
  `test_supersession_refreshes_notes_links_periods_and_pending_loads_atomically`,
  `test_failed_supersession_refresh_rolls_back_selection_note_and_links`.
- [x] **BRIDGE-07** *(4.3)* Domain routing: a `Measurement`-domain target writes
  `measurement`, an `Observation`-domain target writes `observation`, and unmapped rows follow
  the documented default (`observation` with non-blank text, otherwise `measurement`).
  `test_bridge.py`: `test_values_route_to_their_domain_tables_with_both_concept_slots`.
- [x] **BRIDGE-08** *(4.3)* A coded value listed in `naaccr.value_code_collision` (#100) gets no
  coded target; its source value and source concept are kept, and the row is reported.
  `test_bridge.py`: `test_collision_codes_are_suppressed_kept_and_reported`.
- [x] **BRIDGE-09** *(4.3)* Unmapped CKey input (`ecp_code` with NULL `item_num`) is retained in
  `*_source_value`, is never joined by numeric prefix, and is counted as unmapped.
  `test_bridge.py`: `test_ckey_values_are_kept_never_joined_by_prefix_and_counted`.
- [x] **BRIDGE-10** *(4.3, 4.4)* After explicit supersession, the group's bridge-owned rows are
  replaced atomically. No obsolete clinical rows or orphan event links remain, unrelated OMOP rows
  are unchanged, and source history is preserved. Repeated identical answers survive as
  distinct occurrences, and an unchanged rerun adds no rows. 4.4 extends this to conditions and
  episodes.
  `test_bridge.py`: `test_supersession_replaces_clinical_rows_and_an_unchanged_rerun_updates_nothing`,
  `test_a_clinical_row_without_a_link_is_never_adopted_or_changed`,
  `test_superseded_clinical_ids_are_never_reused`; 4.4:
  `test_supersession_replaces_condition_episode_and_events_atomically`,
  `test_unowned_conditions_episodes_and_events_are_never_adopted_or_changed`.
- [x] **BRIDGE-11** *(4.4)* One thin primary-site `condition_occurrence` per selected group with
  a primary-site value; one episode per `(person, episode_key)`, so the same accession under two
  patients yields two episodes and one source tumor identity across accessions yields one;
  every `episode_event` references an existing measurement, observation, or condition with its
  field constant. Episode constants resolve without the `NAACCR2026` supplement. After
  supersession no obsolete condition, episode, or orphan event remains, and a rerun adds no rows.
  `test_bridge.py`: `test_one_thin_condition_per_selected_group_with_a_primary_site`,
  `test_episodes_group_by_tumor_within_a_person_and_link_every_event`,
  `test_episode_constants_resolve_without_naaccr2026`,
  `test_supersession_replaces_condition_episode_and_events_atomically`,
  `test_unowned_conditions_episodes_and_events_are_never_adopted_or_changed`.
- [x] **BRIDGE-12** *(4.5)* `sdc-cdm validate` reports zero structural and provenance errors;
  reconciles selected, historical, excluded, and unmapped inputs; counts one-day periods and
  #100 suppressions; and checks unmapped coverage against `validate_thresholds.csv` separately
  from structural checks. Any failure exits non-zero. A deliberately orphaned row, a
  non-standard target, a wrong type constant, a broken envelope link, a lost value link, or an
  owned row moved to another patient each fail and are named. On SQL Server every unit reads one
  database state. A missing, malformed, incomplete, or stale threshold file is named too.
  `test_validate.py`: `test_validate_passes_and_reconciles_selected_historical_and_excluded_inputs`,
  `test_a_damaged_bridge_output_fails_and_names_the_check`,
  `test_coverage_is_judged_by_threshold_separately_from_structural_checks`,
  `test_an_unreadable_threshold_file_is_named_and_nothing_is_judged`,
  `test_threshold_seed_defects_are_named`, `test_shipped_thresholds_cover_exactly_the_coverage_checks`,
  `test_sqlserver_validation_reads_serializably_and_restores_isolation`,
  `test_run_validate_returns_every_check_once_in_script_order`. The retired old-bridge
  regressions for partial-load repair and a late appended value moved to
  `test_bridge.py`: `test_a_deleted_owned_row_is_repaired_and_a_late_value_is_appended`.

### Phase 2.2 concept map checks

- [x] **MAPS-01** Fresh SQLite fixture builds local item and value source concepts.
- [x] **MAPS-02** Athena `Maps to` targets use the standard slot; ambiguous targets choose the lowest ID.
- [x] **MAPS-03** Target-only overrides replace Athena targets, including an explicit zero target.
- [x] **MAPS-04** Excluded items and their values receive no map rows.
- [x] **MAPS-05** Rebuilds and deleted map rows reuse ledger source IDs.
- [x] **MAPS-06** Multiple classes have distinct allocations and local IDs remain within SQL Server `INT`.
- [x] **MAPS-07** Long allowed codes retain their full ledger key and use bounded OMOP concept codes.
- [x] **MAPS-08** Unknown active overrides report physical CSV lines, including after multiline fields.
- [x] **MAPS-09** Coverage groups by section and layer, rejects a different built
  algorithm or dictionary generation, validates the expected NAACCR version, and prints
  every expected and actual check with PASS/FAIL before a failing exit.
- [x] **MAPS-10** Old SQLite map schemas request a rebuild. A dedicated SQL Server CI database is configured; that arm remains to be verified by CI.

---

## 4. Export / round-trip tests (roadmap-blocked)

> The FHIR importer and exporter were removed in Phase 0. These tests are roadmap-blocked with
> the FHIR work; they are not Phase 5 CSV-export tests and cannot run until those paths are rebuilt. EXP-01 previously blamed a
> `GetSdcObsClasses` projection that had already been corrected; the active defect was on
> the response write path, now covered by IMP-SDC-03.

- [ ] **EXP-01** *(roadmap-blocked, review finding #1)* Full round trip: import an SDC XML
  submission, export via `ExportFhirCpds`, and assert every answered question reappears
  in the FHIR output **with its value**.
- [ ] **EXP-02** *(roadmap-blocked)* Round trip preserves units and numeric precision.
- [ ] **EXP-03** *(roadmap-blocked)* Exported bundle validates against the CPDS profile (or minimally: is
  parseable by the Firely SDK and every Observation has status/code/subject).
- [ ] **EXP-04** *(roadmap-blocked)* FHIR → import → export → compare against the original bundle for the
  supported subset (lossless where the model supports it, documented losses elsewhere).

### 4.1 Phase 5 CSV export checks

`sdc-cdm export` (#95) writes one CSV per OMOP table plus `manifest.json`. All six run on both
dialects in `src/python/tests/test_export.py`; the SQL Server arms run in CI only.

- [x] **CSV-01** Export, load every CSV with the vocabulary reader into an empty OMOP schema, and
  compare row for row, including a narrative longer than csv's default 131,072-character field
  limit; a second export of the reloaded schema is byte-identical. SQLite loads a
  brand-new database, vocabulary included; SQL Server reloads the emptied clinical tables of the
  bridge test database with `IDENTITY_INSERT`.
  `test_export_round_trips_row_for_row_and_reexports_byte_identically`.
- [x] **CSV-02** `manifest.json` row counts equal `COUNT(*)`, each sha256 equals its file's bytes,
  every #95 field is present, and `etl.run` has a succeeded `export` row with the manifest's ID.
  `test_manifest_matches_the_database_and_every_file`.
- [x] **CSV-03** The sample HL7 messages' PID name, SSN, street address, and phone are in
  `intake.inbound_message.raw_blob` and in no bundle byte; on SQLite, no statement of the CSV
  phase names `intake`, `sdc`, or `naaccr`. `test_no_byte_outside_omop_reaches_the_bundle`.
- [x] **CSV-04** Each file's header is its spec's upper-case column list, and every clinical and
  vocabulary spec matches its table's column order in both dialects' OMOP DDL.
  `test_each_file_header_is_its_spec`, `test_every_spec_matches_the_ddl_column_order`.
- [x] **CSV-05** A non-empty output directory, a missing `omop.cdm_source` row, and an
  empty-string text value each fail by name, leave no bundle or temporary directory, and record
  a failed `export` run; a failed final `etl.run` update publishes no bundle.
  `test_a_failed_export_is_named_leaves_no_bundle_and_records_the_run`,
  `test_a_failed_final_run_update_publishes_no_bundle`.
- [x] **CSV-06** Without `--include-vocabulary` the bundle is nine CSVs plus the manifest, with
  it eighteen; two exports of an unchanged database have equal sha256s, and text that differs
  only by trailing spaces sorts shortest first on both dialects.
  `test_vocabulary_is_opt_in_and_unchanged_data_hashes_the_same`,
  `test_text_that_differs_only_by_trailing_spaces_sorts_by_length`.

---

## 5. Schema / DDL tests — `src/python/tests/`

- [x] **MANIFEST-01** `database/manifest.json` validates, names every executable DDL file
  exactly once, and applies files in `etl`, `intake`, `omop`, `naaccr`, `sdc` order.
- [x] **BUILD-01** A SQLite build succeeds twice against the same control database; the
  second run creates no duplicate objects.
- [x] **BUILD-02** The migration ledger records applied hashes and the second build reports
  every unchanged file as skipped. A changed immutable file fails with `MigrationHashMismatch`
  unless `--accept-changed-hashes` is passed; the flag covers immutable files only, so a changed
  re-applicable file re-runs even when hashes are accepted (`test_migration_ledger.py`).
- [x] **SCHEMA-01** Manifest builds create all five schemas in SQLite and SQL Server, while OMOP
  stays vanilla. SQLite uses attached files; the SQL Server job executes the same Python suite.
- [x] **SCHEMA-02** Dictionary tables written by `dict load` use aligned table and column names in
  both dialects. Tests normalize checked `INTEGER` to `BIT`, generated integer syntax, Unicode text
  storage, and the intentional SQLite `INTEGER` versus SQL Server `SMALLINT` registry identity.
- [x] **SCHEMA-03** Essential concept resolution: every `concept_id` literal referenced by
  the bridge ETLs resolves through `etl.concept_constant`, and `constants resolve` fails
  by name when a tracked vocabulary/code pair is missing.
- (retired) **SCHEMA-04** Phase 0 removed the `update-ddl-files.py` tombstone; there is no
  generated DDL output to compare.
- (retired) **SCHEMA-05** Phase 0 removed the full C# schema builder. The manifest is now
  the only complete database apply order; the surviving C# store builds only its SDC tables.
- [x] **SCHEMA-06** The pristine OHDSI files under `database/schemas/omop/upstream/` match the
  SHA-256 values in `UPSTREAM.json`, with no extra `.sql`, and `VENDORED.md` records the commit,
  tag, and every checksum (`test_omop_vendor.py`).
- [x] **SCHEMA-07** Each committed SQLite and SQL Server OMOP DDL file is byte-for-byte the output
  of `python -m sdc_cdm.cdm.render_ddl` on the pristine files, and a render rule that no longer
  matches upstream raises instead of rendering. A reformatted upstream statement raises rather than
  silently dropping a key. No stale SDC-suffixed version string remains.
- [x] **SCHEMA-08** Static key checks on the rendered DDL: SQL Server identity columns are exactly
  the six bridge-generated keys (by table and column); every SQL Server key, foreign key, and index
  names a declared table and column with the declared spelling (case-sensitive), and every foreign
  key references a declared primary key of the same column type; SQLite declares 24 integer primary
  keys and 76 inline references. This stands in locally for SQL Server, which runs only in CI.

The former `VocabImporterTests` surface is retired. No vocabulary content remains there to
edit; Athena import and concept resolution are covered by `src/python/tests/test_vocab.py`.

- [x] **VOCAB-01** Extract preflight requires all nine Athena files, exact headers, and
  parseable values, then reports each row count without opening a database.
- [x] **VOCAB-02** A fresh manifest-built target loads all nine tables, preserves values,
  and reports vocabulary versions on SQLite and SQL Server.
- [x] **VOCAB-03** Row counts, required concept pairs, 13 reference queries, and dialect FK
  checks run before commit; a rejected load rolls back every vocabulary row.
- [x] **VOCAB-04** A load refuses any target where one of the nine vocabulary tables already
  contains rows.
- [x] **VOCAB-05** The shared batch path handles date/decimal conversion and a
  `drug_strength` row whose first numeric field is NULL on both dialects.
- [x] **CONST-01** All eight tracked vocabulary/code pairs resolve into
  `etl.concept_constant`.
- [x] **CONST-02** A missing pair exits 1, names the pair and remedy command, and does not
  modify `etl.concept_constant`.
- [x] **CONST-03** Ambiguous valid candidates fail and name every candidate concept ID.
- [x] **CONST-04** Re-running constant resolution produces the same eight mappings.
- [x] **CONST-05** Every 4-or-more-digit integer literal in both bridge ETLs is pinned to the
  expected set and appears in `etl.concept_constant` after resolution.

### 5.1 NAACCR dictionary

The SQL Server job runs `test_sqlserver_dictionary_build_and_rebuild` against two isolated
databases. The fresh case checks the current manifest from empty. The upgrade case first runs
the build at `8174614` and seeds a dictionary version, item, allowed code, staging rows, and a
linked NAACCR value. Both cases verify exact lowercase names, repeat-build ledger skips,
working concept-map views, a trusted and nullable `dd_version_id` foreign key that rejects
unknown versions, and round-trip storage for long MSH-21 values. The upgrade case also compares
dictionary table object IDs and the seeded data and row IDs across the migration. Because the
OMOP DDL was re-vendored after the baseline (#159), the upgrade case first checks that a dry run
raises `MigrationHashMismatch`, then builds with `accept_changed_hashes=True`: the changed
re-applicable files are re-applied, the four SQL Server OMOP files are hash-accepted, and every
other file is skipped. Both cases check that `omop.note` keeps its identity column.

Fixtures: `sample_data/test-fixtures/naaccr-dict/` and `sample_data/test-fixtures/ssdi/`; live
count anchor: `expectations/naaccr-25.json`.

- [x] **DICT-01** Client calls versions, the thin index, then one detail endpoint per item, using
  `entry.get('id') or entry['item']` for retired entries.
- [x] **DICT-02** Detail fetch concurrency defaults to 8, is capped at 16, and output ordering is
  deterministic by numeric item number.
- [x] **DICT-03** HTTP 429/500/502/503/504, URL errors, and timeouts retry four times with backoff;
  `Retry-After` takes precedence.
- [x] **DICT-04** HTTP 401/403/404 do not retry, and the SEER error envelope message reaches the
  caller.
- [x] **DICT-05** `dict fetch` without `SEER_API_KEY` exits 2 before any request.
- [x] **DICT-06** CSV output is UTF-8 without BOM, LF, always quoted, null-preserving, and retains
  embedded newlines, quotes, commas, non-ASCII text, and compact JSON arrays.
- [x] **DICT-07** CI recomputes the four committed dictionary CSVs byte-for-byte from raw fixture
  JSON without an API key.
- [x] **DICT-08** Both DDLs contain the 17 SEER fields, two child tables, filtered current-version
  index, and aligned loader columns; a stale SQLite item table requests a rebuild.
- [x] **DICT-09** Before its transaction, load rejects any `schema_item.item_num` absent from the
  dictionary and names the first offenders.
- [x] **DICT-10** The same CSV set loads in SQLite and SQL Server with matching table counts and
  zero foreign-key orphans.
- [x] **DICT-11** A repeated code within one item survives as two rows with distinct `code_seq`
  values.
- [x] **DICT-12** Registry collection requirements retain their source text rather than coercing it
  to a Boolean.
- [x] **DICT-13** Loading the same generation twice keeps the same version ID and row counts; only
  one current row exists per algorithm.
- [x] **DICT-14** A failure during generation B restores generation A, including its current flag,
  and leaves no B version row.
- [x] **DICT-15** `dict verify` prints each expected and actual count plus PASS/FAIL, checks section
  labels and counts, and reports the first failed check.
- [x] **DICT-16** `ssdi fetch` validates NAACCR before staging calls, fetches each schema and unique
  involved table once with bounded concurrency, and regenerates all 12 committed synthetic CSVs
  byte-for-byte. Coverage includes numeric schema ordering, missing schema IDs, shared and non-SSDI
  input tables, input/output item collisions, non-NAACCR outputs, case-insensitive description
  columns, lowercase Booleans, compact escaped JSON, and retained null cell positions.
- [x] **DICT-17** `ssdi fetch` writes `ssdi_version.csv` rather than the dictionary's shared row.
  `dict load` rejects a directory whose two stamps disagree on algorithm, staging version, or NAACCR
  version before opening a transaction, treats a missing stamp as an incomplete SSDI set, and an
  interrupted refresh by either producer leaves no stamp.
- [x] **DICT-18** `naaccr.value_code_collision` lists, in both dialects, each current-generation
  `(item_num, code)` whose trimmed, case-folded `schema_item_code` descriptions differ across
  schemas, with schema, description, and OBSOLETE counts and any matching build's value-map row. Superseded
  generations, single-schema codes, NULL descriptions, and whitespace or case differences do not
  count. The `naaccr-dict` fixture's second schema, `00580`, produces one collision through
  `dict load`.

---

## 6. Retired port-parity IDs

The C# HL7 importer was deleted in Phase 0, so there is no second implementation to keep in
parity. The assertions these IDs described now run against the Python parser.

- (retired) **PY-01** The 19-value count, OBX-4 grouping, and corrected full CAP identifiers
  are asserted by `test_retired_csharp_19_value_and_obx4_contract`.
- (retired) **PY-02** Non-CAP OBX-3 identifiers are asserted by
  `test_orc_episode_identifier_and_non_cap_warning` (see also IMP-HL7-07).
- (retired) **PY-03** The former public CCR JSON importer and its eight-test module were removed;
  its private project now owns that coverage.
- (retired) **PY-04** The one-time legacy map conversion produced the tracked seeds; its converter
  and test were then removed.

---

## 7. SDC Object Model refactor checks *(roadmap-blocked)*

Target: the refactor of the C# SDC XML importer onto the SDC Object Model (`docs/ROADMAP.md`,
"C# SDC importer on the SDC Object Model"). These twelve IDs are that refactor's acceptance
checks. None can run until `SdcCdm.Sdc` references the library, so all are roadmap-blocked.

Library: [`rmoldwin/SDC_ObjectModel`](https://github.com/rmoldwin/SDC_ObjectModel/tree/Features/NET10/Net10Main),
project `SDC.Schema` — the official IHE SDC object model. It deserializes SDC XML into a
typed tree rooted at `FormDesignType : ITopNode`, validates it (`SdcValidate` /
`SdcValidationReport`), navigates/retrieves nodes (`SdcUtil` — `GetSortedSubtreeList`,
node dictionaries, get-by-name/id), and re-serializes / diffs (`TopNodeSerializer`, the
IComparer utilities).

Why this belongs in the plan: `ImportXmlForm.cs` is a hand-rolled `XElement` parser
(namespace `urn:ihe:qrph:sdc:2016`). It traverses nested sections, questions, and selected
list items, and supports string, integer/int, and decimal response children. Other SDC item
and response types remain outside its supported subset. The refactor replaces that walk with
the OM's typed tree. The OM tells us *what a form actually contains*, so these checks assert
the refactored importer is **complete against the model**, not merely that it "ran without
throwing." The response persistence defect is pinned today by IMP-SDC-03; these checks
extend it across every fixture.

Fixtures: the existing `sample_data/sdc_xml/*.xml` submissions and
`sample_data/sdc_templates/*` templates; expected sets are **derived from the OM at test
time**, so no new golden files are needed for the core checks (SDCOM-03/04).

- [ ] **SDCOM-01** *(roadmap-blocked; build/dependency setup)* `SdcCdm.Sdc` references `SDC.Schema`, and
  `XmlFormImporter` deserializes a fixture to `FormDesignType` and reads the typed tree
  instead of walking `XElement`. The existing IMP-SDC tests pass unchanged.
- [ ] **SDCOM-02** *(roadmap-blocked; fixture validity)* Every SDC XML fixture (`sdc_xml/` submissions and
  `sdc_templates/` templates) deserializes into the OM and passes `SdcValidate` with zero
  errors. Guards the whole SDC test surface against malformed / hand-edited XML so later
  assertions are trustworthy.
- [ ] **SDCOM-03** *(roadmap-blocked; question inventory oracle → strengthens IMP-SDC-03/04)* Deserialize the
  form with the OM, enumerate its Question/ListItem nodes via `SdcUtil`, and assert the
  refactored importer wrote **exactly one** `sdc_form_answer` per answered question, **none** for
  unanswered ones, and that the full question identifiers match the OM-derived
  set. No hand-maintained expected list — the OM is the expected list.
- [ ] **SDCOM-04** *(roadmap-blocked; answer value oracle, review finding #1)* For every answered
  `Response`/selected `ListItem`/`ResponseUnits` the OM exposes, the value that lands in
  `sdc.sdc_form_answer` equals the OM's value. This extends the import-side IMP-SDC-03 check; FHIR
  re-export remains the roadmap-blocked EXP-01 test.
- [ ] **SDCOM-05** *(roadmap-blocked; multi-select lists)* For a multi-select `ListField`, the OM's count of
  `selected="true"` `ListItem`s equals the number of answer rows; deselected items produce
  zero rows and never leak a value.
- [ ] **SDCOM-06** *(roadmap-blocked; coded list items)* `ListItem` codings surfaced by the OM (coded
  value / code system, not just `title`/`name`) are captured, so coded answers can map to
  NAACCR / OMOP concepts instead of degrading to free text.
- [ ] **SDCOM-07** *(roadmap-blocked; response data types)* `ResponseField` `dataType` coverage: the OM
  distinguishes typed responses (string, integer, decimal, date/dateTime, boolean, …). One
  assertion per dataType a fixture exercises, that it imports with the correct value shape.
  The hand-rolled parser reads only string, integer/int, and decimal children. *(some
  variants blocked pending fixtures that exercise them.)*
- [ ] **SDCOM-08** *(roadmap-blocked; "other, specify" — `ListItemResponseField`)* A fill-in list item (a
  `ListItem` carrying a `ListItemResponseField`) must persist **both** the selected item and
  the typed-in response — the OM shows both; the importer path
  (`ProcessListField → ProcessResponseField`) must not keep one and drop the other.
- [ ] **SDCOM-09** *(roadmap-blocked; repeating sections / repeated items)* Where the OM reports a repeating
  section or repeated question (multiple instances), the importer produces one answer row
  per instance with distinct section/instance context — not a single collapsed row.
- [ ] **SDCOM-10** *(roadmap-blocked; item types the importer ignores — mirrors IMP-HL7-07 philosophy)*
  Enumerate the OM item types **not** handled by the refactored importer
  (e.g. `DisplayedItem`, injected/lookup lists, blob/attachment responses). Each must be
  either handled or logged as a warning — never silently dropped. *(blocked on fixtures that
  contain these item types.)*
- [ ] **SDCOM-11** *(roadmap-blocked; structural parity)* The section/parent nesting the importer flattens
  into `section_id`/`section_guid`/parent-observation context matches the OM's tree
  parentage from `SdcUtil` navigation for the same nodes — guards the flattened hierarchy
  against the model's actual tree.
- [ ] **SDCOM-12** *(roadmap-blocked; export re-serialization round trip — companion to EXP-03)* If/when the
  pipeline emits SDC XML, that output deserializes and passes `SdcValidate`, and compares
  equal to a canonical serialization via the library's compare utility for the
  supported/documented-loss subset.

> Dependency: the refactor makes `SDC.Schema`, a large package, a dependency of `SdcCdm.Sdc`.
> All current C# projects target `net10.0`.

## 8. Documentation checks (Phase 6)

- [x] **DOC-01** *(review check, #157)* No statement in `README.md`,
  `database/SCHEMA_ARCHITECTURE.md`, `docs/ROADMAP.md`, or this file contradicts the code at
  the four drift points named in `docs/REBUILD_PLAN.md` "Doc drift": the deleted ECP mapping
  document, the EXP-01 claim, the architecture document's contracts, and removed-dialect
  claims. Repeat the spot-check in any PR that changes a schema or a CLI verb.
- [x] **DOC-02** The removed dialect is named only in the declared reference files, which
  include the roadmap and the pristine upstream reference copies under
  `database/schemas/omop/upstream/` (the removed-dialect guard module in `src/python/tests/`:
  `test_removed_dialect_text_is_limited_to_declared_references`,
  `test_only_four_vendored_reference_paths_remain`).

- [x] **NB-01** `notebooks/01_quickstart.ipynb` executes top to bottom in the CI `notebooks` job:
  `build` through `export` on the demo vocabulary and dictionary fixture, with `validate`
  passing and a non-empty `measurement` export (#160).
- [x] **NB-02** `notebooks/02_provenance_walk.ipynb` executes in the same job after NB-01. It walks
  one bridged measurement to its `inbound_message` hop by hop, checks that both provenance
  queries in `database/SCHEMA_ARCHITECTURE.md` agree with the walk, and asserts that the
  value's identifier is in an OBX-3 of the retained `raw_blob`, whose SHA-256 matches.
- [x] **NB-03** `notebooks/03_concept_map_coverage.ipynb` executes in the same job after NB-01:
  `maps coverage`, the `naaccr.concept_map_coverage` pivot, and `validate`'s coverage rows.
- [x] **NB-04** `notebooks/` holds no import logic and no committed outputs: the only `.py` file is
  `serve_db.py`, notebooks import nothing from `sdc_cdm` except `sdc_cdm.cli.main` and
  `sdc_cdm.db.sqlite_backend`, every code cell has no outputs or execution count, and
  `notebooks/README.md` names only files that exist
  (`test_notebooks_hold_no_import_logic`, `test_notebooks_are_committed_without_outputs`,
  `test_notebooks_readme_names_only_existing_files`).
- [x] **NB-05** `sample_data/demo-vocab/` matches the bytes `vocab_fixture._write_extract` writes
  (`test_demo_vocab_matches_fixture_writer`).

## Cleanup (from issue #82)

- [ ] **CLEAN-01** Deduplicate fixtures. Python fixtures, including the synthetic two-OBR
  message, all live under `sample_data/`. The only copy left is
  `src/csharp/SdcCdm.Sdc.Tests/TestData/SDC_Form.xml`: move it into `sample_data/` and link it
  from the test csproj the way `TemplateHistory-small.csv` already is.
- [x] **CLEAN-02** Frozen importer outputs live under `contracts/golden/` for the Python
  conformance tests. The Phase 0 C# suite does not consume shared golden files.
- [x] **CLEAN-03** CI has independent `python-sqlite`, `csharp-sdc`, and
  `python-sqlserver` jobs for pull requests and pushes to `main`. The SQL Server job is
  limited to database and Python changes.

## Suggested implementation order

1. **Phase 4 in child order** (#94): 4.0 `BRIDGE-01/02`; 4.1 `BRIDGE-03..05`, `OMOP-11`;
   4.2 `OMOP-02`, `OMOP-07`, `BRIDGE-06`; 4.3 `OMOP-03/04`, `BRIDGE-07..10`; 4.4 `BRIDGE-11`;
   4.5 `OMOP-08`, `OMOP-10`, `OMOP-12`, `NAACCR-05/06`, `BRIDGE-12`, then retire the old bridge
   (done).
2. **CLEAN-01** alongside, so new tests are written against `sample_data/` from day one.
3. Phase 5 CSV-export checks `CSV-01..06` (#95) (done).
4. **Phase 6 in child order** (#96) starts with 6.1 `DOC-01/02` (#157, done). Phase 6.2 covers
   advisory HL7 intake, template CSV re-import, and SQL Server dictionary migration (#158).
   Phase 6.3 covers vendored-DDL pins `SCHEMA-06..08` (#159, done), followed by notebook
   execution checks `NB-01..05` in 6.4 (#160, done).
5. Remaining SDC XML content tests (`IMP-SDC-06`).
6. Roadmap-blocked items as their roadmap work lands: `IMP-FHIR-*`, `NAACCR-02`, and
   `EXP-01..04` with FHIR intake and export, `IMP-CCDA-01` and `NAACCR-04` with
   CCDA, and **SDCOM-01/02** then **SDCOM-03/04** with the SDC Object Model refactor. Once that refactor lands, the SDCOM checks replace
   hand-maintained SDC XML expected sets.
