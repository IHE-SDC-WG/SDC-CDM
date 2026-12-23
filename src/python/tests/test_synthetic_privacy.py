"""IMP-NXML-SYN-05: failures on a user's own NAACCR XML file never show its values."""

from __future__ import annotations

from pathlib import Path

import pytest

pytest_plugins = ("pytester",)

CONFTEST = Path(__file__).parent / "synthetic/conftest.py"
SECRET = "SECRET-PATIENT-ID"
# The secret is assembled at run time, so a traceback's source lines alone do not contain it.
FAILURES = '''
import pytest

SECRET = "-".join(("SECRET", "PATIENT", "ID"))


@pytest.fixture
def source():
    print(SECRET)
    yield {SECRET}


@pytest.fixture
def broken_setup(source):
    raise ValueError(SECRET)


@pytest.fixture
def broken_teardown():
    yield
    raise ValueError(SECRET)


def load(envelope):
    raise KeyError(envelope)


def test_assertion(source):
    assert len(source) == 2


def test_exception(source):
    load(SECRET)


def test_setup(broken_setup):
    pass


def test_teardown(broken_teardown):
    pass


def test_message(source):
    pytest.fail("patients: 1, expected 2", pytrace=False)


def test_skip():
    pytest.skip("no dictionary")
'''


def _run(pytester: pytest.Pytester, *options: str) -> str:
    pytester.makeconftest(CONFTEST.read_text(encoding="utf-8"))
    pytester.makepyfile(FAILURES)
    result = pytester.runpytest("-rA", "--junitxml=report.xml", *options)
    result.assert_outcomes(failed=3, errors=2, passed=1, skipped=1)
    return result.stdout.str() + (pytester.path / "report.xml").read_text(encoding="utf-8")


@pytest.mark.parametrize("options", [(), ("-l", "-vv"), ("--full-trace",), ("--tb=native",)],
                         ids=" ".join)
def test_own_file_failures_show_no_values(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, options: tuple[str, ...]
) -> None:
    monkeypatch.setenv("SDC_CDM_NAACCR_XML", "own.xml")
    output = _run(pytester, *options)
    # A plain boolean, so that a failure here stays short.
    leaked = SECRET in output
    assert not leaked
    assert "patients: 1, expected 2" in output
    assert "no dictionary" in output
    assert "AssertionError at test_own_file_failures_show_no_values.py:" in output
    assert "KeyError at test_own_file_failures_show_no_values.py:" in output
    assert output.count("ValueError at test_own_file_failures_show_no_values.py:") >= 2


def test_sample_failures_keep_their_tracebacks(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SDC_CDM_NAACCR_XML", raising=False)
    output = _run(pytester)
    assert SECRET in output
    assert "withheld" not in output
