# NAACCR XML test items

`items.csv` holds the item numbers, XML IDs, and sections that the files in
`sample_data/naaccr_xml/` use. The 12-item SEER excerpt in `../naaccr-dict/` has none of the
identity items the NAACCR XML parser needs, and its CSVs must recompute byte-for-byte from
verbatim API JSON, so these rows are kept apart. Tests read them directly or add them to the
loaded generation. It is not a NAACCR dictionary.
