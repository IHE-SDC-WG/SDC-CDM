# Canonical envelope serialization

Envelope JSON uses this profile so conforming implementations produce byte-identical output.

1. Encode as UTF-8 without a byte-order mark.
2. Sort object keys lexicographically at every nesting level.
3. Indent nested values with two spaces.
4. Use `\n` line endings.
5. End the file with exactly one trailing newline.
6. Use `": "` between keys and values and `","` between members, with no trailing whitespace.
7. Normalize strings to Unicode NFC and emit Unicode characters literally rather than as `\uXXXX` escapes.
8. Omit optional fields when absent. Use `null` only when a field is present and explicitly empty.
9. Omit empty arrays and objects. Emit booleans and integers as native JSON values.

Decimal source values, including `value_num`, are JSON strings. Preserve the exact source lexeme,
including trailing zeroes and exponent notation. Parsers must not convert those strings through a
binary floating-point type before serialization.

Each `values[]` answer has exactly one question identifier. CAP eCC/eCP answers carry the full
OBX-3.1 identifier as `ecp_code` (for example, `2118.1000043`) and omit `item_num`.
`item_num` is reserved for a verified NAACCR data item number. A CAP code's numeric prefix is
never a NAACCR item number by inference.

For HL7 v2, each OBR group emits one envelope. `source.obr_ordinal` is its
one-based position in the message. Envelopes from the same byte stream repeat
the same `raw.sha256` and are stored in ordinal order beneath one
`intake.inbound_message`. A narrative OBR keeps its own `report_loinc` and
`report.narrative`; a synoptic OBR keeps its own `report_loinc` and answers.

For NAACCR XML (`source.format` is `naaccr-xml`), each `<Tumor>` emits one
envelope and `source.obr_ordinal` is its one-based position in the file. The
field keeps its HL7 name in v1; read it as the report's position in its source.

- `values[]` holds the NaaccrData, Patient, and Tumor items, in that order, so
  file- and patient-level items repeat on each tumor. Values are kept as written
  in `value_code`; items in a `Text-*` section and values over 255 characters go
  in `value_text`. A blank item is an explicit `"value_code": null`.
- `episode.episode_source_value` is the patient ID, a colon, and the tumor's
  identity: `tumor-` plus item 60, else `central-sequence-` plus item 380, else
  `hospital-sequence-` plus item 560. `episode.assigning_authority` is the
  registry ID.
- `report.report_loinc` and `report.accession` are absent, because an abstract
  has neither. The loader stores the report type `naaccr-abstract` and uses
  `episode_source_value` as the accession.
- `report.observation_date` is the first full date among items 390, 580, and
  1750. It is an explicit null when none is a full date, so `report` is never
  empty and rule 9 does not drop it.
- Items in the `Patient-Confidential`, `Hospital-Confidential`, and
  `Other-Confidential` sections are left out. One `CONFIDENTIAL_ITEMS_WITHHELD`
  diagnostic lists their numbers. No diagnostic contains an item's value.

For FHIR CPDS bundles (`source.format` is `fhir-cpds`), each `DiagnosticReport`
emits one envelope and `source.obr_ordinal` is its one-based position among the
bundle's reports.

- `values[]` holds, in bundle order, the Observations that have a CAP eCC code
  and a value. A coded answer uses its eCC coding, else its first coding. A
  quantity keeps its source digits, and one with a comparator such as `<` is
  text. An empty string is an explicit `"value_text": null`.
- The text or number typed for an "Other (specify)" answer joins the row of its
  coded answer, in `value_text` or `value_num`. It is read from the Observation's
  single `component` when that component's code repeats the answer and its value
  is a string, quantity, or integer. Any other component is named in a
  `COMPONENT_NOT_LOADED` diagnostic and the answer still loads.
- `report.accession` is the report's `Specimen.accessionIdentifier`. If the
  bundle has one report and it links no specimen, the bundle's specimens are used.
- `patient.person_source_value` is the first identifier typed `MR`, else the
  first one. A Social Security number is never used. FHIR `male` and `female`
  become `M` and `F`; other codes stay as written.
- Sections, resources that are not read, and anything else left out are named in
  `diagnostics`, by entry position and never by content or resource ID. A
  section's code is quoted only when it is a plain token such as `TUMOR`.

Date precision is `year`, `month`, `day`, `hour`, `minute`, or `second`.
Components below the stated precision are null. An HL7 timezone offset, when
present, is preserved as `±HH:MM` without UTC conversion. Parsing a timestamp
must not fill missing minutes or seconds with zero.

The optional `episode` object carries a source episode identifier and its
optional authority and sequence. Loaders derive the non-null
`naaccr_value.episode_key` in this order:

1. `e:` followed by SHA-256 of NFC-normalized
   `assigning_authority + U+001F + episode_source_value + U+001F + sequence_number`;
   absent authority and sequence use empty strings.
2. Otherwise, `a:` followed by SHA-256 of NFC-normalized `report.accession`.
3. Otherwise, `m:` followed by `raw.sha256`.

Hashes are lowercase hexadecimal. This keeps the key within SQL Server's
100-character column limit and makes identical source identities deterministic.
