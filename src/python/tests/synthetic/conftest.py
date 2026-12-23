"""Print what each file produced, and keep the values of a user's own file out of failures."""

from __future__ import annotations

import os
from collections.abc import Generator
from pathlib import Path

import pytest

SUMMARY = pytest.StashKey[list[str]]()


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(
    call: pytest.CallInfo[None],
) -> Generator[None, pytest.TestReport, pytest.TestReport]:
    """Withhold tracebacks for the user's own file: they show fixtures, arguments, and locals."""

    report = yield
    if not os.environ.get("SDC_CDM_NAACCR_XML"):
        return report
    report.sections = []
    if report.failed and call.excinfo is not None:
        error = call.excinfo.value
        if isinstance(error, pytest.fail.Exception) and not error.pytrace:
            report.longrepr = str(error.msg)  # written by the suite, without values
        else:
            entry = call.excinfo.traceback[-1]
            report.longrepr = (
                f"{type(error).__name__} at {Path(entry.path).name}:{entry.lineno + 1}; "
                "details withheld because SDC_CDM_NAACCR_XML is set")
    return report


@pytest.fixture(scope="session")
def summary(pytestconfig: pytest.Config) -> list[str]:
    return pytestconfig.stash.setdefault(SUMMARY, [])


def pytest_terminal_summary(terminalreporter, config: pytest.Config) -> None:
    lines = config.stash.get(SUMMARY, [])
    if lines:
        terminalreporter.section("synthetic NAACCR XML")
        for line in lines:
            terminalreporter.write_line(line)
