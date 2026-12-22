#!/usr/bin/env bash

# Download the 1,000-tumor synthetic NAACCR 25 files published by the naaccr-xml project
# (https://github.com/imsweb/naaccr-xml/wiki) into sample_data/naaccr_xml/synthetic/, which
# is gitignored. The commit and the SHA-256 values are pinned, so a changed file is refused.

set -euo pipefail

SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" >/dev/null 2>&1 && pwd )"
OUTPUT_DIR="$SCRIPT_DIR/naaccr_xml/synthetic"
BASE_URL="https://raw.githubusercontent.com/imsweb/naaccr-xml/1d2ce4510bc2d68ef131fb3824390ba32c84208b/docs/samples"

sha256() {
  if command -v sha256sum >/dev/null; then sha256sum "$1"; else shasum -a 256 "$1"; fi | cut -d ' ' -f 1
}

fetch() {
  local name="$1" expected="$2" actual
  curl --fail --silent --show-error --location --retry 3 \
    --output "$WORK_DIR/$name.gz" "$BASE_URL/$name.gz"
  actual="$(sha256 "$WORK_DIR/$name.gz")"
  if [[ "$actual" != "$expected" ]]; then
    echo "error: $name.gz has SHA-256 $actual, expected $expected" >&2
    exit 1
  fi
  gunzip "$WORK_DIR/$name.gz"
  mv "$WORK_DIR/$name" "$OUTPUT_DIR/$name"
  echo "$OUTPUT_DIR/$name"
}

mkdir -p "$OUTPUT_DIR"
WORK_DIR="$(mktemp -d "$OUTPUT_DIR/.fetch.XXXXXX")"
trap 'rm -rf "$WORK_DIR"' EXIT

fetch naaccr-xml-sample-v250-abstract-1000.xml \
  89002d0000590670492a2c5a30bb097b33cc3cecdabe16b46a83ef52e3705cbe
fetch naaccr-xml-sample-v250-incidence-1000.xml \
  068e463450b0ec32d143d362b164f7fe166b99b201a7fc9576272f268cb9cdf3
