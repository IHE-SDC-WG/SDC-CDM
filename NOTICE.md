# Notice

The code, schemas, documentation, and invented test fixtures in this repository are licensed
under the [Apache License 2.0](LICENSE). The license does **not** cover the third-party material
below. Each item keeps its owner's terms.

## CAP electronic Cancer Checklists

- `sample_data/sdc_templates/Appendix.Res.135_4.001.001.REL_sdcFDF.xml`
- `sample_data/sdc_templates/Breast.Bmk.169_1.008.021.REL_sdcFDF.xml`

These two templates are copyright College of American Pathologists (CAP), all rights reserved, and
are included with CAP's permission. Any other use requires a license from CAP. No other CAP
template, completed form, or template export may be committed here;
`src/python/tests/test_third_party_content.py` enforces this.

The sample HL7 v2 messages, sample FHIR bundles, and their expected outputs contain some CAP eCC
identifiers and item text. Those remain CAP's.

## OHDSI Athena vocabularies

Athena vocabulary files are not distributed here and must not be committed. Each vocabulary has its
own license; see [`database/vocab/README.md`](database/vocab/README.md). The files under
`sample_data/demo-vocab/` and `sample_data/test-fixtures/CONCEPT.csv` are test fixtures, not an
Athena extract.

## NAACCR data dictionary and SEER data

`sample_data/test-fixtures/naaccr-dict/` contains a 12-item excerpt of the NAACCR data dictionary,
as returned by SEER\*API, for automated testing only. SEER\*API use is governed by the terms at
<https://api.seer.cancer.gov/terms>. This project is not operated, sponsored, or endorsed by the
National Cancer Institute, the SEER Program, or NAACCR.

## OMOP Common Data Model DDL

`database/schemas/omop/` contains DDL from the
[OHDSI Common Data Model](https://github.com/OHDSI/CommonDataModel), unmodified under `upstream/`
and rendered under `ddl/`. It is distributed under OHDSI's terms; see
[`VENDORED.md`](database/schemas/omop/VENDORED.md) for the pinned release and the changes made.
