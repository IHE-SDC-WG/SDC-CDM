"""Only the two permitted CAP templates may be tracked (see NOTICE.md)."""

from __future__ import annotations

import base64
import binascii
import io
import re
import subprocess
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
ALLOWED = {
    "sample_data/sdc_templates/Appendix.Res.135_4.001.001.REL_sdcFDF.xml",
    "sample_data/sdc_templates/Breast.Bmk.169_1.008.021.REL_sdcFDF.xml",
}
# The line every eCC template and form carries: "(c) <year> College of ...".
COPYRIGHT = re.compile(
    rb"\(c\)\s*\d{4}\s+College\s+of\s+American\s+Pathologists", re.IGNORECASE
)
# FHIR attachments carry forms as base64, so the line is not visible in the file itself.
BASE64_RUN = re.compile(rb"[A-Za-z0-9+/]{200,}={0,2}")


def has_cap_copyright(data: bytes) -> bool:
    if COPYRIGHT.search(data):
        return True
    if data.startswith(b"PK\x03\x04"):
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return any(has_cap_copyright(archive.read(name)) for name in archive.namelist())
    for run in BASE64_RUN.findall(data):
        try:
            decoded = base64.b64decode(run + b"=" * (-len(run) % 4))
        except binascii.Error:
            continue
        if COPYRIGHT.search(decoded):
            return True
    return False


def test_only_permitted_files_carry_the_cap_copyright_line():
    listing = subprocess.run(
        ["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=False
    )
    if listing.returncode != 0:
        pytest.skip("not a git checkout")
    tracked = [name for name in listing.stdout.decode().split("\0") if name]
    found = {
        name
        for name in tracked
        if (ROOT / name).is_file() and has_cap_copyright((ROOT / name).read_bytes())
    }
    assert found == ALLOWED


def test_scan_sees_inside_base64_attachments():
    # Assembled so this file does not itself match the scan.
    line = b" ".join([b"(c) 2018", b"College of American Pathologists."])
    form = b"<x/>" * 100 + line
    bundle = b'{"data": "' + base64.b64encode(form) + b'"}'
    assert has_cap_copyright(bundle)
    assert not has_cap_copyright(b'{"data": "' + base64.b64encode(b"<x/>" * 200) + b'"}')
