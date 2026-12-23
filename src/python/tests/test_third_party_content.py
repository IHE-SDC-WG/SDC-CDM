"""Only the permitted CAP templates and forms may be tracked (see NOTICE.md)."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
ALLOWED = {
    "sample_data/sdc_templates/Adrenal.Bx.Res.129_3.007.011.REL_sdcFDF.xml",
    "sample_data/sdc_templates/Appendix.Res.135_4.001.001.REL_sdcFDF.xml",
    "sample_data/sdc_templates/Breast.Bmk.169_1.008.021.REL_sdcFDF.xml",
    "sample_data/sdc_xml/ADRENAL_GLAND.xml",
}
# The line every eCC template and form carries: "(c) <year> College of ...".
COPYRIGHT = re.compile(rb"\(c\) \d{4} College of American Pathologists")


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
        if (ROOT / name).is_file() and COPYRIGHT.search((ROOT / name).read_bytes())
    }
    assert found == ALLOWED
