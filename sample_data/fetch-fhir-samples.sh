#!/usr/bin/env bash

set -euxo pipefail

# Set current directory to that of the script, for consistent file IO
SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" >/dev/null 2>&1 && pwd )"
cd "$SCRIPT_DIR"

mkdir -p fhir
pushd fhir
curl -LJO https://github.com/IHE-SDC-WG/ConnectathonSampleData/raw/refs/heads/main/fsh-generated/resources/Bundle-CPDSBundleA.json
curl -LJO https://github.com/IHE-SDC-WG/ConnectathonSampleData/raw/refs/heads/main/fsh-generated/resources/Bundle-CPDSBundleB.json

# The published reports embed a filled-in CAP eCC form (DiagnosticReport.presentedForm).
# It is licensed content and must not be committed, so drop it; see NOTICE.md.
python3 - Bundle-CPDSBundleA.json Bundle-CPDSBundleB.json <<'PY'
import json
import sys

for path in sys.argv[1:]:
    with open(path, encoding="utf-8") as handle:
        bundle = json.load(handle)
    for entry in bundle["entry"]:
        entry["resource"].pop("presentedForm", None)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(bundle, indent=2) + "\n")
PY
popd