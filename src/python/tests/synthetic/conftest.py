"""Print what each file produced, so results are readable without reading assertions."""

from __future__ import annotations

import pytest

SUMMARY = pytest.StashKey[list[str]]()



@pytest.fixture(scope="session")
def summary(pytestconfig: pytest.Config) -> list[str]:
    return pytestconfig.stash.setdefault(SUMMARY, [])


def pytest_terminal_summary(terminalreporter, config: pytest.Config) -> None:
    lines = config.stash.get(SUMMARY, [])
    if lines:
        terminalreporter.section("synthetic NAACCR XML")
        for line in lines:
            terminalreporter.write_line(line)
